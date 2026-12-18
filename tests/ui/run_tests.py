#!/usr/bin/env python3
"""Native (host PC) verification of the ECG-Gen on-board Chinese instrument UI.

Run from the worktree root:

    python tests/ui/run_tests.py          (add --rebuild to force a rebuild)

Builds tests/ui/build/uitest.dll with MSVC if sources changed: the real
engine, protocol parser, App/Src/ui.c, the generated Chinese font/string
table App/Src/ui_zh_font.c and the PC board backend tests/ui/pcboard.c
(240x240 RGB565 canvas, simulated millisecond clock).  Feeds key sequences,
checks engine state / UI state / 30-cell LCD rows / draw statistics and
writes PNG snapshots to tests/ui/snapshots/.  No pytest, no new dependencies.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import time
import traceback

import numpy as np

import hostlib

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SNAP_DIR = HERE / "snapshots"

WIDE_CONT = 0xFFFFFFFF
SEG_BLANK = 0xFFFF

# Board key numbers passed to inject_key()/tap(): 1..16 keypad matrix,
# 17 = BOARD_KEY_MINUS ('-', left independent key, silkscreen KEY18),
# 18 = BOARD_KEY_PLUS  ('+', right independent key, silkscreen KEY17).
KEY_MINUS = 17
KEY_PLUS = 18

CHAR_KEY = {
    "0": 14, "1": 1, "2": 2, "3": 3, "4": 5,
    "5": 6, "6": 7, "7": 9, "8": 10, "9": 11, ".": 13,
}


def rgb565(r: int, g: int, b: int) -> int:
    """Same RGB565 packing as UI_RGB565() in App/Src/ui.c."""
    return ((((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)) & 0xFFFF)


# colours from App/Src/ui.c
BG = rgb565(0, 0, 0)
TEXT = rgb565(255, 255, 255)
LABEL = rgb565(148, 198, 232)
HDR_BG = rgb565(0, 44, 92)
ON = rgb565(96, 255, 128)
OFF = rgb565(255, 104, 72)
CLIP_BG = rgb565(255, 204, 0)
CLIP_FG = rgb565(0, 0, 0)
SEL_BG = rgb565(255, 255, 255)
SEL_FG = rgb565(0, 0, 0)
INPUT_BG = rgb565(255, 196, 0)
INPUT_FG = rgb565(0, 0, 0)
AMBER = rgb565(255, 196, 0)
HINT = rgb565(150, 168, 176)
FOOT_BG = rgb565(20, 28, 36)
FOOT_FG = rgb565(190, 220, 228)
WAVE = rgb565(96, 255, 128)
GRID = rgb565(0, 104, 112)
SCALE = rgb565(0, 176, 184)
AXIS = rgb565(96, 104, 112)
BORDER = rgb565(96, 116, 124)
HELP_KEY = rgb565(120, 224, 232)
HELP_FG = rgb565(255, 255, 255)
HB_DIM = rgb565(20, 72, 48)
HB_OFF = rgb565(64, 28, 28)
ARB_TEXT = rgb565(96, 108, 118)
HB_X0, HB_Y0, HB_SIZE = 122, 5, 6

# UI strings from tools/ui_strings.json (kept literal here so the tests
# verify what the firmware actually displays)
S_TITLE = "心电发生器"
S_OUT_ON = "输出:开"
S_OUT_OFF = "输出:关"
S_CLIP = "削顶"
S_LBL_RHYTHM = "心电节律"
S_LBL_HR = "心率"
S_LBL_AMP = "波形幅度"
S_LBL_BIAS = "直流偏置"
S_LBL_HUM = "工频干扰"
S_UNIT_BPM = "次/分"
RHYTHM_NAMES = [
    "正常窦性", "室早二联律", "室早三联律", "成对室早", "室性心动过速",
    "心房颤动", "左束支阻滞", "右束支阻滞",
]
S_HOLD_RESET = "按住16恢复默认"
S_INPUT_HINT = "15确认 12退格"
S_HINT_RHYTHM = "按1-8直选  18减/17加切换"
S_HINT_NUM = "数字输入+15确认  18-/17+"
S_FOOTER = "4上 8下 12帮助 16启停/长按复位"
S_HELP_TITLE = "按键说明 (4x4矩阵)"
S_HELP_DIGIT = "数字"
S_HELP_UP = "上项"
S_HELP_DOWN = "下项"
S_HELP_BACK = "退/帮"
S_HELP_DOT = "小数点"
S_HELP_CONFIRM = "确认"
S_HELP_RUN = "启停"
S_HELP_INDEP = "独立键: K18(左)=减 K17(右)=加"
S_HELP_LONG = "长按K16(2秒): 恢复全部默认"
S_HELP_FOOTER = "按任意键返回主界面"
S_ARB_PLAYING = "自定义波形播放中"
S_ARB_RETURN = "按任意键返回"

HELP_REPLY = ("OK commands: PING INFO GET LIST HELP | SET AMP <0.1..3.3 Vpp> | "
              "SET BIAS <0..3.3 V> | SET HUM <0..3.3 Vpp> | SET HR <bpm> | "
              "SET CI <150..1500 ms> | SET RHYTHM <key> | "
              "SET RUN <0|1> | SET STREAM <0|1> | "
              "ARB [BEGIN <n> <fs>|DATA <hex>|END|STOP]")


# ---------------------------------------------------------------------------
# helpers: layout mirror, assertions, host setup
# ---------------------------------------------------------------------------
class Chk:
    """Small assertion collector: counts assertions and keeps failures."""

    def __init__(self) -> None:
        self.n = 0
        self.fails = []

    def ok(self, cond, label):
        self.n += 1
        if not cond:
            self.fails.append(label)

    def eq(self, got, want, label):
        self.n += 1
        if got != want:
            self.fails.append(f"{label}: got {got!r}, want {want!r}")

    def approx(self, got, want, label, tol=1e-4):
        self.n += 1
        if abs(got - want) > tol:
            self.fails.append(f"{label}: got {got!r}, want {want!r} (+-{tol})")

    def result(self, summary):
        msg = f"{self.n - len(self.fails)}/{self.n} assertions: {summary}"
        if self.fails:
            msg += "; FAILURES: " + " | ".join(self.fails[:8])
        return not self.fails, msg


def wide_width(s: str) -> int:
    return sum(2 if ord(ch) >= 0x80 else 1 for ch in s)


def layout_row(*placements):
    """Build the 30-cell main-page grid row.  placements: (col, text).  A wide
    (non-ASCII) character occupies two cells; the right cell is the None
    sentinel (UI_CP_WIDE_CONT in the C code)."""
    cells = [" "] * 30
    for col, text in placements:
        for ch in text:
            w = 2 if ord(ch) >= 0x80 else 1
            cells[col] = ch
            if w == 2:
                cells[col + 1] = None
            col += w
    return cells


def row_str(*placements) -> str:
    return "".join(c for c in layout_row(*placements) if c is not None)


def row_cells(*placements):
    return [WIDE_CONT if c is None else ord(c) for c in layout_row(*placements)]


def right_aligned_row(label: str, value: str) -> str:
    return row_str((1, label), (29 - wide_width(value), value))


def edit_row(label: str, buf: str, unit: str) -> str:
    return right_aligned_row(label, f" {buf}_ {unit}")


def line_row(text: str) -> str:
    return row_str((0, text))


def _place_cells(cells, col, text):
    for ch in text:
        w = 2 if ord(ch) >= 0x80 else 1
        cells[col] = ch
        if w == 2:
            cells[col + 1] = None
        col += w


def row13_cells_for(left: str):
    """Expected row 13: contextual prompt centered across the 30 columns."""
    lw = wide_width(left)
    left_col = (30 - lw) // 2 if lw < 30 else 0
    cells = [" "] * 30
    _place_cells(cells, left_col, left)
    return [WIDE_CONT if c is None else ord(c) for c in cells]


def row13_text_for(left: str) -> str:
    cells = row13_cells_for(left)
    return "".join(chr(cp) for cp in cells if cp != WIDE_CONT)


def hb_pixel(img) -> int:
    return int(img[HB_Y0 + 2, HB_X0 + 2])


def rhythm_value(idx: int) -> str:
    return f"{idx + 1} {RHYTHM_NAMES[idx]}"


def rhythm_row(idx: int) -> str:
    return right_aligned_row(S_LBL_RHYTHM, rhythm_value(idx))


def param_row(label: str, value: str) -> str:
    return right_aligned_row(label, value)


def header_placements(run: bool, clip: bool):
    p = [(0, S_TITLE), (17, S_OUT_ON if run else S_OUT_OFF)]
    if clip:
        p.append((26, S_CLIP))
    return p


def header_row(run: bool = True, clip: bool = False) -> str:
    return row_str(*header_placements(run, clip))


def header_cells(run: bool = True, clip: bool = False):
    return row_cells(*header_placements(run, clip))


def colors_in(arr):
    return set(int(x) for x in np.unique(arr))


def band(img, row):
    return img[row * 16:(row + 1) * 16, :]


def fresh(host, **cfg):
    """Engine at defaults (streaming off so protocol replies stand alone),
    canvas/clock/UI reset, main page fully drawn."""
    host.configure(**cfg)
    host.ui_init()
    host.pump()
    return host


def select_row(host, row: int):
    for _ in range(8):
        if host.state()["sel"] == row:
            return
        host.tap(8)
    raise AssertionError(f"cannot select row {row}: {host.state()}")


def check_wide_markers(c: Chk, row: int, cells, label: str):
    c.eq(len(cells), 30, f"{label}: 30 cells")
    ok = True
    i = 0
    while i < len(cells):
        cp = cells[i]
        if cp == WIDE_CONT:
            ok = False
            break
        if cp >= 0x80:
            if i + 1 >= len(cells) or cells[i + 1] != WIDE_CONT:
                ok = False
                break
            i += 2
        else:
            if not (0x20 <= cp <= 0x7E):
                ok = False
                break
            i += 1
    c.ok(ok, f"{label}: wide glyphs followed by UI_CP_WIDE_CONT, ASCII elsewhere")


def check_selected_band(c: Chk, host, sel: int, label: str):
    img = host.canvas()
    for r in range(8, 13):
        b = band(img, r)
        white = int(np.count_nonzero(b == SEL_BG))
        black = int(np.count_nonzero(b == SEL_FG))
        if r == 8 + sel:
            c.ok(white > 3000, f"{label}: sel {sel} row {r} white bg ({white})")
            c.ok(30 < black < 1500, f"{label}: sel {sel} row {r} black ink ({black})")
            c.eq(colors_in(b), {SEL_BG, SEL_FG}, f"{label}: sel {sel} row {r} colors")
        else:
            c.ok(white < 800, f"{label}: non-selected row {r} not white bg ({white})")


def help_captions():
    d = S_HELP_DIGIT
    return [
        d + "1", d + "2", d + "3", S_HELP_UP,
        d + "4", d + "5", d + "6", S_HELP_DOWN,
        d + "7", d + "8", d + "9", S_HELP_BACK,
        S_HELP_DOT, d + "0", S_HELP_CONFIRM, S_HELP_RUN,
    ]


def help_text_items():
    items = [S_HELP_TITLE, S_HELP_FOOTER]
    caps = help_captions()
    for i in range(16):
        items.append(f"K{i + 1}")
        items.append(caps[i])
    items.append(S_HELP_INDEP)
    items.append(S_HELP_LONG)
    return items


def help_expected_px() -> int:
    px = 240 * 240                                  # background chunks
    px += 16 * (2 * (60 + 42))                      # box borders (top+bottom, left+right)
    for s in help_text_items():
        px += sum(256 if ord(ch) >= 0x80 else 128 for ch in s)
    return px


def validate_help_canvas(c: Chk, img: np.ndarray, label: str):
    c.eq(img.shape, (240, 240), f"{label}: canvas 240x240")
    c.ok(colors_in(img) <= {BG, HDR_BG, FOOT_BG, BORDER, HELP_KEY, HELP_FG, FOOT_FG},
         f"{label}: help page colors")
    hdr = img[0:16, :]
    foot = img[224:240, :]
    c.eq(colors_in(hdr), {HDR_BG, TEXT}, f"{label}: header colours")
    c.ok(int(np.count_nonzero(hdr == HDR_BG)) > 3000, f"{label}: header bg COL_HDR_BG")
    c.ok(int(np.count_nonzero(hdr == TEXT)) > 100, f"{label}: centered title white ink")
    c.eq(colors_in(foot), {FOOT_BG, FOOT_FG}, f"{label}: footer colours")
    c.ok(int(np.count_nonzero(foot == FOOT_BG)) > 3000, f"{label}: footer bg COL_FOOT_BG")
    c.ok(int(np.count_nonzero(foot == FOOT_FG)) > 100, f"{label}: centered footer ink")
    for idx in range(16):
        x0 = (idx % 4) * 60
        y0 = 18 + (idx // 4) * 42
        x1 = x0 + 59
        y1 = y0 + 41
        border_ok = (np.all(img[y0, x0:x1 + 1] == BORDER) and
                     np.all(img[y1, x0:x1 + 1] == BORDER) and
                     np.all(img[y0:y1 + 1, x0] == BORDER) and
                     np.all(img[y0:y1 + 1, x1] == BORDER))
        c.ok(bool(border_ok), f"{label}: box {idx} 60x42 grey border")
        interior = img[y0 + 1:y1, x0 + 1:x1]
        c.ok(int(np.count_nonzero(interior == BG)) > 1500, f"{label}: box {idx} black fill")
        c.ok(int(np.count_nonzero(interior == HELP_KEY)) > 20, f"{label}: box {idx} cyan K ink")
        c.ok(int(np.count_nonzero(interior == HELP_FG)) > 50, f"{label}: box {idx} white glyph ink")
        c.ok(colors_in(interior) <= {BG, HELP_KEY, HELP_FG}, f"{label}: box {idx} interior colours")
    c.eq(int(np.count_nonzero(img == BORDER)), 16 * 200,
         f"{label}: 16 boxes unique border pixels (4x4 grid 60x42)")
    c.eq(int(np.count_nonzero(img[16:18, :])), 0, f"{label}: gap y16..17 black")
    c.eq(int(np.count_nonzero(img[186:192, :])), 0, f"{label}: gap y186..191 black")
    for y0, y1, name in ((192, 208, "independent-key line"), (208, 224, "long-press line")):
        b = img[y0:y1, :]
        c.ok(int(np.count_nonzero(b == FOOT_FG)) > 300, f"{label}: {name} ink")
        c.eq(colors_in(b), {BG, FOOT_FG}, f"{label}: {name} colours")


def wave_min_y_by_col(img):
    """Minimum trace y in each of the 214 preview columns (x=26..239)."""
    wave = img[16:128, 26:240]
    mins = []
    for rel in range(214):
        ys = np.nonzero(wave[:, rel] == WAVE)[0] + 16
        mins.append(int(ys.min()) if len(ys) else 999)
    return mins


def peak_groups(img, thresh: int):
    """Contiguous column groups whose highest trace pixel is above thresh
    (y < thresh), as (x0, x1, min_y, center_x)."""
    mins = wave_min_y_by_col(img)
    cols = [r for r, m in enumerate(mins) if m < thresh]
    groups = []
    for r in cols:
        if not groups or r > groups[-1][-1] + 1:
            groups.append([r])
        else:
            groups[-1].append(r)
    return [(g[0] + 26, g[-1] + 26, min(mins[i] for i in g),
             round((g[0] + g[-1]) / 2.0 + 26, 1)) for g in groups]


def expected_peak_x(beat_ms: float, twin_ms: int, peak_ms: float = 319.4) -> float:
    return 26.0 + (beat_ms + peak_ms) / twin_ms * 214.0


# ===========================================================================
# 1. Main page: initial layout, Chinese text, wide cells, header/footer
# ===========================================================================
def check_main_layout(host):
    c = Chk()
    fresh(host)
    c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, "initial UI state")

    cells0 = host.peek_cells(0)
    c.eq(cells0, header_cells(True, False), "row 0 header cells")
    c.eq(host.peek_row(0), header_row(True, False), "row 0 header text")
    c.eq(cells0[17:24], [ord("输"), WIDE_CONT, ord("出"), WIDE_CONT, ord(":"), ord("开"), WIDE_CONT],
         "输出:开 at cols 17..23")
    c.eq(cells0[26:30], [32, 32, 32, 32], "cols 26..29 blank, no 削顶")
    c.ok("削顶" not in host.peek_row(0), "no 削顶 in header at defaults")
    c.ok(host.peek_row(0).startswith(S_TITLE), "title 心电发生器 at col 0")
    check_wide_markers(c, 0, cells0, "initial row 0")

    rows = [
        (8, S_LBL_RHYTHM, "1 正常窦性"),
        (9, S_LBL_HR, "75 次/分"),
        (10, S_LBL_AMP, "3.00 Vpp"),
        (11, S_LBL_BIAS, "1.65 V"),
        (12, S_LBL_HUM, "0.00 Vpp"),
    ]
    for r, label, value in rows:
        cells = host.peek_cells(r)
        c.eq(cells, row_cells((1, label), (29 - wide_width(value), value)), f"row {r} cells")
        c.eq(host.peek_row(r), right_aligned_row(label, value), f"row {r} text")
        check_wide_markers(c, r, cells, f"initial row {r}")

    c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM), "row 13 idle hint for sel 0")
    c.eq(host.peek_cells(13), row13_cells_for(S_HINT_RHYTHM), "row 13 hint cells")
    c.ok(not host.peek_row(13).rstrip().endswith("s"), f"row 13 has no time window label: {host.peek_row(13)!r}")
    check_wide_markers(c, 13, host.peek_cells(13), "initial row 13")
    c.eq(host.peek_row(14), line_row(S_FOOTER), "row 14 footer text")
    c.eq(wide_width(S_FOOTER), 30, "footer text is 30 cells wide")
    c.eq(host.peek_cells(14), row_cells((0, S_FOOTER)), "row 14 footer cells")
    check_wide_markers(c, 14, host.peek_cells(14), "initial row 14")

    for r in range(15):
        c.eq(len(host.peek_cells(r)), 30, f"row {r} has 30 cells")
    open_cont = [i for i, cp in enumerate(cells0) if cp == WIDE_CONT]
    c.eq(open_cont, [1, 3, 5, 7, 9, 18, 20, 23], "row 0 wide continuation cells")
    c.eq(cells0[1], WIDE_CONT, "心 continuation at col 1")
    c.eq(cells0[9], WIDE_CONT, "器 continuation at col 9")

    img = host.canvas()
    hdr = band(img, 0)
    foot = band(img, 14)
    c.ok(int(np.count_nonzero(hdr == HDR_BG)) > 3000,
         f"header bg COL_HDR_BG ({int(np.count_nonzero(hdr == HDR_BG))} px)")
    c.eq(colors_in(hdr), {HDR_BG, TEXT, ON}, "header pixels are bg/title/output only")
    c.eq(hb_pixel(img), ON, "heartbeat dot bright COL_ON at t=0")
    c.eq(int(np.count_nonzero(hdr[5:11, HB_X0:HB_X0 + HB_SIZE] == ON)), HB_SIZE * HB_SIZE,
         "heartbeat 6x6 block at x=122..127, y=5..10")
    c.eq(int(np.count_nonzero(hdr[0:16, 80:HB_X0] == HDR_BG)), (HB_X0 - 80) * 16,
         "header blank span left of heartbeat all COL_HDR_BG")
    c.eq(int(np.count_nonzero(hdr[0:16, HB_X0 + HB_SIZE:136] == HDR_BG)), (136 - HB_X0 - HB_SIZE) * 16,
         "header blank span right of heartbeat all COL_HDR_BG")
    c.ok(int(np.count_nonzero(foot == FOOT_BG)) > 3000,
         f"footer bg COL_FOOT_BG ({int(np.count_nonzero(foot == FOOT_BG))} px)")
    c.eq(colors_in(foot), {FOOT_BG, FOOT_FG}, "footer pixels are bg/fg only")
    c.ok(int(np.count_nonzero(foot == FOOT_FG)) > 100, "footer text ink present")

    for r in range(8, 13):
        b = band(img, r)
        white = int(np.count_nonzero(b == SEL_BG))
        black = int(np.count_nonzero(b == SEL_FG))
        if r == 8:
            c.ok(white > 3000, f"row 8 selected white bg ({white})")
            c.ok(30 < black < 1500, f"row 8 black text ink ({black})")
            c.eq(colors_in(b), {SEL_BG, SEL_FG}, "row 8 selected colors")
        else:
            c.ok(white < 800, f"row {r} unselected not white bg ({white})")
            c.ok(black > 2000, f"row {r} unselected black bg ({black})")
            c.eq(colors_in(b), {BG, LABEL, TEXT}, f"row {r} unselected label/value colors")
    c.eq(colors_in(band(img, 13)), {BG, HINT}, "row 13 hint colour/background")
    c.ok(int(np.count_nonzero(band(img, 13) == HINT)) > 100, "row 13 hint ink present")
    return c.result("main page layout: title/输出:开, five Chinese parameter rows, idle hint, "
                    "footer, wide continuation cells, header/footer and selected-row colours")


# ===========================================================================
# 2. Row selection sel 0..4, cyclic wrap, hint changes, no rotation
# ===========================================================================
def check_selection(host):
    c = Chk()
    fresh(host)
    c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, "initial state sel 0")
    hints = {0: S_HINT_RHYTHM, 1: S_HINT_NUM, 2: S_HINT_NUM,
             3: S_HINT_NUM, 4: S_HINT_NUM}
    check_selected_band(c, host, 0, "initial")

    # KEY8 moves down cyclic 0 -> 1 -> 2 -> 3 -> 4 -> 0
    seen = [host.state()["sel"]]
    for _ in range(5):
        host.tap(8)
        sel = host.state()["sel"]
        seen.append(sel)
        c.eq(host.peek_row(13), row13_text_for(hints[sel]), f"hint row for sel {sel}")
        check_selected_band(c, host, sel, f"KEY8 sel {sel}")
    c.eq(seen, [0, 1, 2, 3, 4, 0], "KEY8 moves down cyclically 0,1,2,3,4,0")

    # KEY4 moves up cyclic 0 -> 4 -> 3 -> 2 -> 1 -> 0
    seen = [host.state()["sel"]]
    for _ in range(5):
        host.tap(4)
        sel = host.state()["sel"]
        seen.append(sel)
        c.eq(host.peek_row(13), row13_text_for(hints[sel]), f"hint row after KEY4 sel {sel}")
    c.eq(seen, [0, 4, 3, 2, 1, 0], "KEY4 moves up cyclically 0,4,3,2,1,0")

    # row 13 never rotates over time: frozen clock 0 / 3000 / 6000 ms
    fresh(host)
    base_text = host.peek_row(13)
    base_cells = host.peek_cells(13)
    c.eq(base_text, row13_text_for(S_HINT_RHYTHM), "row 13 text at t=0")
    host.stats_reset()
    for t in (0, 3000, 6000, 9000):
        host.set_time(t)
        host.ui_task()
        c.eq(host.peek_row(13), base_text, f"row 13 text unchanged at {t} ms")
        c.eq(host.peek_cells(13), base_cells, f"row 13 cells unchanged at {t} ms")
        c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, f"state unchanged at {t} ms")
    st = host.stats()
    c.eq(st["text_calls"], 0, "zero text draw calls at 0/3000/6000/9000 ms")
    c.eq(st["op_px"], 36 * st["op_calls"], "only possible ops are 6x6 heartbeat fills")
    c.ok(st["max_op_px"] <= 36, f"no waveform repaint ops at 0/3000/6000/9000 ms (max {st['max_op_px']} px)")
    return c.result("KEY8/KEY4 wrap sel 0..4 both ways; white selected row and per-sel hints; "
                    "row 13 static across 0/3/6 s clock boundaries")


# ===========================================================================
# 3. Rhythm row: direct digit keys, plus/minus cycling, all eight names
# ===========================================================================
def check_rhythm_row(host):
    c = Chk()
    fresh(host)
    c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, "rhythm row selected at start")
    digit_map = [(1, 0), (2, 1), (3, 2), (5, 3), (6, 4),
                 (7, 5), (9, 6), (10, 7)]
    for key, idx in digit_map:
        host.tap(key)
        c.eq(host.lib.shim_get_rhythm(), idx, f"KEY {key} selects rhythm index {idx}")
        c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, f"KEY {key} stays rhythm row not editing")
        c.eq(host.peek_row(8), rhythm_row(idx), f"KEY {key} rhythm row text")
        c.eq(host.peek_cells(8),
             row_cells((1, S_LBL_RHYTHM), (29 - wide_width(rhythm_value(idx)), rhythm_value(idx))),
             f"KEY {key} rhythm row cells")
    host.tap(6)
    c.ok("5 室性心动过速" in host.peek_row(8), f"KEY6 shows 5 室性心动过速: {host.peek_row(8)!r}")
    host.tap(10)
    c.ok("8 右束支阻滞" in host.peek_row(8), f"KEY10 shows 8 右束支阻滞: {host.peek_row(8)!r}")

    # KEY_PLUS (18, silkscreen KEY17 '+') cycles forward with wrap over 8 rhythms
    host.tap(1)
    c.eq(host.lib.shim_get_rhythm(), 0, "KEY1 selects normal")
    fwd = []
    for _ in range(8):
        host.tap(KEY_PLUS)
        fwd.append(host.lib.shim_get_rhythm())
        c.eq(host.peek_row(8), rhythm_row(fwd[-1]), f"row after plus -> rhythm {fwd[-1]}")
    c.eq(fwd, [1, 2, 3, 4, 5, 6, 7, 0], "KEY_PLUS(18) cycles 8 rhythms forward and wraps")

    # KEY_MINUS (17, silkscreen KEY18 '-') cycles backward with wrap over 8 rhythms
    host.tap(1)
    back = []
    for _ in range(8):
        host.tap(KEY_MINUS)
        back.append(host.lib.shim_get_rhythm())
        c.eq(host.peek_row(8), rhythm_row(back[-1]), f"row after minus -> rhythm {back[-1]}")
    c.eq(back, [7, 6, 5, 4, 3, 2, 1, 0], "KEY_MINUS(17) cycles 8 rhythms backward and wraps")

    # digits 9 (KEY11), 0 (KEY14) and '.' (KEY13) are ignored on the rhythm row
    host.tap(10)    # rhythm 8 rbbb
    before = [host.peek_row(r) for r in range(15)]
    cells_before = [host.peek_cells(r) for r in range(15)]
    host.tap(11)
    c.eq(host.lib.shim_get_rhythm(), 7, "KEY11 (9) ignored on rhythm row")
    host.tap(14)
    c.eq(host.lib.shim_get_rhythm(), 7, "KEY14 (0) ignored on rhythm row")
    host.tap(13)
    c.eq(host.lib.shim_get_rhythm(), 7, "KEY13 (.) ignored on rhythm row")
    c.eq(host.state()["editing"], 0, "9, 0 and . do not start editing on sel 0")
    c.eq([host.peek_row(r) for r in range(15)], before, "rows unchanged by ignored 9, 0 and .")
    c.eq([host.peek_cells(r) for r in range(15)], cells_before, "cells unchanged by ignored 9, 0 and .")
    return c.result("digit keys 1..8 select rhythms 0..7 directly; KEY_PLUS/KEY_MINUS cycle 8 rhythms with wrap; "
                    "all eight Chinese rhythm names shown; 9, 0 and . ignored")


# ===========================================================================
# 4. Numeric direct input on sel 1..4, clamping, cancel, HR always editable
# ===========================================================================
def check_numeric_input(host):
    c = Chk()

    # ---- HR: type 120, amber input box, confirm
    fresh(host)
    select_row(host, 1)
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 0}, "HR row selected")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM), "HR idle hint")
    host.tap(1)
    c.eq(host.state()["editing"], 1, "digit starts HR editing")
    c.approx(host.lib.shim_get_hr(), 75.0, "draft does not change engine HR")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "1", S_UNIT_BPM), "HR draft shows 1_")
    c.eq(host.peek_row(13), row13_text_for(S_INPUT_HINT + " 15-300"), "HR editing hint range 15-300")
    host.tap(2)
    host.tap(14)
    c.eq(host.state()["editing"], 1, "still editing after digits 120")
    c.approx(host.lib.shim_get_hr(), 75.0, "unconfirmed 120 leaves engine HR 75")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "120", S_UNIT_BPM), "HR row 120_ 次/分")
    c.eq(host.peek_row(9), " 心率              120_ 次/分 ", "HR row exact edit layout")
    img = host.canvas()
    row9 = band(img, 9)
    c.ok(int(np.count_nonzero(row9 == INPUT_BG)) > 400,
         f"amber input box bg in HR row ({int(np.count_nonzero(row9 == INPUT_BG))} px)")
    c.ok(int(np.count_nonzero(row9 == INPUT_FG)) > 30,
         f"black input text ink in amber box ({int(np.count_nonzero(row9 == INPUT_FG))} px)")
    amber_xs = np.nonzero(row9 == INPUT_BG)[1]
    c.ok(len(amber_xs) > 0 and int(amber_xs.min()) == 18 * 8 and int(amber_xs.max()) == 29 * 8 - 1,
         f"amber box spans cols 18..28 (x 144..231)")
    c.eq(colors_in(band(img, 13)), {BG, AMBER}, "editing hint amber colour")
    c.eq(colors_in(row9), {SEL_BG, SEL_FG, INPUT_BG, INPUT_FG}, "HR row edit colors")
    host.tap(15)
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 0}, "KEY15 confirms and exits editing")
    c.approx(host.lib.shim_get_hr(), 120.0, "engine HR becomes 120")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "120 次/分"), "HR row shows 120 次/分")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM), "hint back to idle after confirm")
    c.eq(host.seg_value(), 120, "7-seg shows 120 after confirm")
    c.eq(int(np.count_nonzero(host.canvas() == INPUT_BG)), 0, "amber gone after confirm")
    check_selected_band(c, host, 1, "after HR confirm")

    # ---- AMP: '.' on empty -> "0.", 0.5 -> 0.50 Vpp
    fresh(host)
    select_row(host, 2)
    c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM), "AMP idle hint")
    host.tap(13)
    c.eq(host.state()["editing"], 1, "AMP dot starts editing")
    c.eq(host.peek_row(10), edit_row(S_LBL_AMP, "0.", "Vpp"), "dot-on-empty auto 0.")
    c.eq(host.peek_row(13), row13_text_for(S_INPUT_HINT + " 0.1-3.3"), "AMP editing hint range 0.1-3.3")
    host.tap(6)     # '5'
    c.eq(host.peek_row(10), edit_row(S_LBL_AMP, "0.5", "Vpp"), "AMP row 0.5_ Vpp")
    host.tap(13)    # duplicate '.' ignored
    c.eq(host.peek_row(10), edit_row(S_LBL_AMP, "0.5", "Vpp"), "duplicate dot rejected")
    c.eq(host.state()["editing"], 1, "still editing after duplicate dot")
    c.approx(host.lib.shim_get_amp(), 3.0, "AMP draft leaves engine at 3.0")
    host.tap(15)
    c.eq(host.state()["editing"], 0, "AMP confirm exits editing")
    c.approx(host.lib.shim_get_amp(), 0.50, "engine AMP 0.50 Vpp")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "0.50 Vpp"), "AMP row 0.50 Vpp")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM), "AMP hint back to idle")

    # ---- decimal rules: max 2 decimals, max 5 chars
    fresh(host)
    select_row(host, 2)
    for k in (13, 1, 2):    # '.', '1', '2' -> 0.12
        host.tap(k)
    c.eq(host.peek_row(10), edit_row(S_LBL_AMP, "0.12", "Vpp"), "AMP draft 0.12")
    host.tap(3)             # third decimal '3' rejected
    c.eq(host.peek_row(10), edit_row(S_LBL_AMP, "0.12", "Vpp"), "third decimal rejected")
    host.tap(13)            # duplicate dot rejected
    c.eq(host.peek_row(10), edit_row(S_LBL_AMP, "0.12", "Vpp"), "duplicate dot after decimals rejected")
    c.eq(host.state()["editing"], 1, "still editing after rejected chars")
    fresh(host)
    select_row(host, 3)
    for k in (1, 2, 13, 3, 5):   # '1','2','.','3','4' -> "12.34" (5 chars)
        host.tap(k)
    c.eq(host.peek_row(11), edit_row(S_LBL_BIAS, "12.34", "V"), "BIAS 5-char draft 12.34")
    host.tap(7)             # '6' sixth char rejected
    c.eq(host.peek_row(11), edit_row(S_LBL_BIAS, "12.34", "V"), "6th char rejected (max 5)")
    host.tap(13)            # dot as 6th char rejected
    c.eq(host.peek_row(11), edit_row(S_LBL_BIAS, "12.34", "V"), "dot as 6th char rejected (max 5)")
    c.approx(host.lib.shim_get_bias(), 1.65, "BIAS draft leaves engine unchanged")

    # ---- HR: '.' ignored, max 3 digits, backspace deletes / exits editing
    fresh(host)
    select_row(host, 1)
    host.tap(13)
    c.eq(host.state()["editing"], 0, "'.' ignored on HR row")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "75 次/分"), "HR row unchanged by dot")
    host.tap(15)
    c.eq(host.state()["editing"], 0, "KEY15 on empty draft ignored (not editing)")
    c.approx(host.lib.shim_get_hr(), 75.0, "KEY15 on empty draft leaves HR")
    for k in (1, 2, 3):     # 123
        host.tap(k)
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "123", S_UNIT_BPM), "HR 3 digits accepted")
    host.tap(5)             # '4' fourth digit rejected
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "123", S_UNIT_BPM), "HR 4th digit rejected (max 3)")
    c.eq(host.state()["editing"], 1, "still editing after rejected 4th digit")
    host.tap(12)            # KEY12 backspace while editing
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 1},
         "KEY12 while editing is backspace, does not open help")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "12", S_UNIT_BPM), "backspace deletes one char (12)")
    host.tap(12)
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "1", S_UNIT_BPM), "backspace deletes one char (1)")
    host.tap(12)
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 0},
         "backspace deleting last char exits editing, stays on main")
    c.approx(host.lib.shim_get_hr(), 75.0, "backspace to empty leaves engine HR unchanged")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "75 次/分"), "HR row restored after backspace exit")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM), "hint restored after backspace exit")
    host.tap(15)
    c.eq(host.state()["editing"], 0, "KEY15 on empty draft ignored")
    c.approx(host.lib.shim_get_hr(), 75.0, "KEY15 after backspace-exit leaves HR")

    # ---- BIAS "1.25" and HUM "0.5"
    fresh(host)
    select_row(host, 3)
    for k in (1, 13, 2, 6):     # 1 . 2 5
        host.tap(k)
    c.eq(host.peek_row(11), edit_row(S_LBL_BIAS, "1.25", "V"), "BIAS draft 1.25")
    c.eq(host.peek_row(13), row13_text_for(S_INPUT_HINT + " 0-3.3"), "BIAS editing hint range 0-3.3")
    host.tap(15)
    c.approx(host.lib.shim_get_bias(), 1.25, "engine BIAS 1.25 V")
    c.eq(host.peek_row(11), param_row(S_LBL_BIAS, "1.25 V"), "BIAS row 1.25 V")
    c.eq(host.state()["editing"], 0, "BIAS confirm exits editing")

    fresh(host)
    select_row(host, 4)
    for k in (14, 13, 6):       # 0 . 5
        host.tap(k)
    c.eq(host.peek_row(12), edit_row(S_LBL_HUM, "0.5", "Vpp"), "HUM draft 0.5")
    c.eq(host.peek_row(13), row13_text_for(S_INPUT_HINT + " 0-3.3"), "HUM editing hint range 0-3.3")
    host.tap(15)
    c.approx(host.lib.shim_get_hum(), 0.50, "engine HUM 0.50 Vpp")
    c.eq(host.peek_row(12), param_row(S_LBL_HUM, "0.50 Vpp"), "HUM row 0.50 Vpp")
    c.eq(host.state()["editing"], 0, "HUM confirm exits editing")

    # ---- out-of-range input clamps through the engine
    fresh(host)
    select_row(host, 1)
    for k in (11, 11, 11):
        host.tap(k)             # 999
    host.tap(15)
    c.approx(host.lib.shim_get_hr(), 300.0, "HR input 999 clamps to 300")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "300 次/分"), "HR row 300 次/分")
    c.eq(host.seg_value(), 300, "7-seg 300")

    fresh(host)
    select_row(host, 1)
    for k in (1, 14):
        host.tap(k)             # 10
    host.tap(15)
    c.approx(host.lib.shim_get_hr(), 15.0, "HR input 10 clamps to 15")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "15 次/分"), "HR row 15 次/分")
    c.eq(host.seg_value(), 15, "7-seg 15")

    fresh(host)
    select_row(host, 2)
    for k in (14, 13, 14, 6):   # 0.05
        host.tap(k)
    host.tap(15)
    c.approx(host.lib.shim_get_amp(), 0.10, "AMP input 0.05 clamps to 0.10")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "0.10 Vpp"), "AMP row 0.10 Vpp")

    fresh(host)
    select_row(host, 2)
    for k in (3, 13, 6):        # 3.5
        host.tap(k)
    host.tap(15)
    c.approx(host.lib.shim_get_amp(), 3.30, "AMP input 3.5 clamps to 3.30")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "3.30 Vpp"), "AMP row 3.30 Vpp")

    fresh(host)
    select_row(host, 3)
    host.tap(6)                 # 5
    host.tap(15)
    c.approx(host.lib.shim_get_bias(), 3.30, "BIAS input 5 clamps to 3.30")
    c.eq(host.peek_row(11), param_row(S_LBL_BIAS, "3.30 V"), "BIAS row 3.30 V")

    fresh(host)
    select_row(host, 4)
    host.tap(11)                # 9
    host.tap(15)
    c.approx(host.lib.shim_get_hum(), 3.30, "HUM input 9 clamps to 3.30")
    c.eq(host.peek_row(12), param_row(S_LBL_HUM, "3.30 Vpp"), "HUM row 3.30 Vpp")

    # ---- row switch KEY8/KEY4 cancels draft, engine unchanged
    fresh(host)
    select_row(host, 1)
    host.tap(1)
    host.tap(2)
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 1}, "HR draft active")
    host.tap(8)
    c.eq(host.state(), {"page": "main", "sel": 2, "editing": 0}, "KEY8 cancels draft and moves to sel 2")
    c.approx(host.lib.shim_get_hr(), 75.0, "KEY8 cancel leaves engine HR unchanged")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "75 次/分"), "HR row shows engine value after cancel")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "3.00 Vpp"), "AMP row selected after KEY8")
    c.eq(int(np.count_nonzero(host.canvas() == INPUT_BG)), 0, "no amber after KEY8 cancel")
    host.tap(1)
    host.tap(13)
    host.tap(6)                 # AMP draft 1.5
    c.eq(host.peek_row(10), edit_row(S_LBL_AMP, "1.5", "Vpp"), "AMP draft 1.5 active")
    host.tap(4)
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 0}, "KEY4 cancels draft and moves to sel 1")
    c.approx(host.lib.shim_get_amp(), 3.0, "KEY4 cancel leaves engine AMP unchanged")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "3.00 Vpp"), "AMP row shows engine value after cancel")
    c.eq(int(np.count_nonzero(host.canvas() == INPUT_BG)), 0, "no amber after KEY4 cancel")

    # ---- HR stays editable and independent for all eight built-in rhythms
    for key, idx in ((1, 0), (2, 1), (3, 2), (5, 3),
                     (6, 4), (7, 5), (9, 6), (10, 7)):
        fresh(host)
        host.tap(key)
        c.eq(host.lib.shim_get_rhythm(), idx, f"KEY {key} selects rhythm {idx}")
        c.eq(host.peek_row(8), rhythm_row(idx), f"rhythm row {rhythm_value(idx)}")
        select_row(host, 1)
        c.eq(host.state(), {"page": "main", "sel": 1, "editing": 0},
             f"HR row selected under rhythm {idx}")
        c.eq(host.peek_row(9), param_row(S_LBL_HR, "75 次/分"),
             f"HR row shows 75 次/分 under rhythm {idx}")
        c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM),
             f"HR idle hint + 示意 under rhythm {idx}")
        c.eq(colors_in(band(host.canvas(), 9)), {SEL_BG, SEL_FG},
             f"selected HR row normal white/black under rhythm {idx}")
        host.tap(1)
        host.tap(2)
        host.tap(14)
        c.eq(host.state()["editing"], 1, f"HR digit starts editing under rhythm {idx}")
        c.eq(host.peek_row(9), edit_row(S_LBL_HR, "120", S_UNIT_BPM),
             f"HR draft 120_ under rhythm {idx}")
        host.tap(15)
        c.eq(host.state()["editing"], 0, f"HR confirm exits editing under rhythm {idx}")
        c.approx(host.lib.shim_get_hr(), 120.0, f"engine HR 120 under rhythm {idx}")
        c.eq(host.lib.shim_get_rhythm(), idx, f"rhythm unchanged by HR confirm under rhythm {idx}")
        c.eq(host.peek_row(9), param_row(S_LBL_HR, "120 次/分"),
             f"HR row 120 次/分 under rhythm {idx}")
        c.eq(host.seg_value(), 120, f"7-seg 120 under rhythm {idx}")
        host.tap(KEY_PLUS)
        c.approx(host.lib.shim_get_hr(), 121.0, f"KEY_PLUS steps HR under rhythm {idx}")
        c.eq(host.peek_row(9), param_row(S_LBL_HR, "121 次/分"),
             f"HR row 121 次/分 after plus under rhythm {idx}")
    return c.result("direct numeric input HR/AMP/BIAS/HUM with amber box, dot/decimal/max-length rules, "
                    "clamping, backspace, row-switch cancel, editing hints 15-300/0.1-3.3/0-3.3/0-3.3, "
                    "and HR always editable/stepped under all 8 rhythms")


# ===========================================================================
# 5. Independent keys KEY_MINUS(17) / KEY_PLUS(18), auto-repeat timing
# ===========================================================================
def check_independent_keys(host):
    c = Chk()

    # ---- HR: '-' (bot key 17) decreases, '+' (board key 18) increases
    fresh(host)
    select_row(host, 1)
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_hr(), 74.0, "KEY_MINUS(17) decreases HR 75 -> 74")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "74 次/分"), "HR row 74 次/分")
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_hr(), 75.0, "KEY_PLUS(18) increases HR 74 -> 75")
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_hr(), 76.0, "KEY_PLUS(18) increases HR to 76")
    c.eq(host.seg_value(), 76, "7-seg follows independent-key HR step")
    host.lib.shim_set_hr(15.0)
    host.pump()
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_hr(), 15.0, "HR minus clamps at 15")
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_hr(), 16.0, "HR plus from 15 -> 16")
    host.lib.shim_set_hr(300.0)
    host.pump()
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_hr(), 300.0, "HR plus clamps at 300")
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_hr(), 299.0, "HR minus from 300 -> 299")

    # ---- AMP +-0.05 Vpp, clamp 0.10..3.30
    fresh(host)
    select_row(host, 2)
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_amp(), 2.95, "KEY_MINUS decreases AMP 3.00 -> 2.95")
    host.tap(KEY_PLUS)
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_amp(), 3.05, "KEY_PLUS increases AMP to 3.05")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "3.05 Vpp"), "AMP row 3.05 Vpp")
    host.lib.shim_set_amp(0.10)
    host.pump()
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_amp(), 0.10, "AMP minus clamps at 0.10")
    host.lib.shim_set_amp(0.12)
    host.pump()
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_amp(), 0.10, "AMP 0.12 - 0.05 clamps to 0.10")
    host.lib.shim_set_amp(3.30)
    host.pump()
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_amp(), 3.30, "AMP plus clamps at 3.30")

    # ---- BIAS +-0.05 V, clamp 0.00..3.30
    fresh(host)
    select_row(host, 3)
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_bias(), 1.60, "KEY_MINUS decreases BIAS 1.65 -> 1.60")
    host.tap(KEY_PLUS)
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_bias(), 1.70, "KEY_PLUS increases BIAS to 1.70")
    c.eq(host.peek_row(11), param_row(S_LBL_BIAS, "1.70 V"), "BIAS row 1.70 V")
    host.lib.shim_set_bias(0.02)
    host.pump()
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_bias(), 0.0, "BIAS minus clamps at 0.00", 1e-5)
    host.lib.shim_set_bias(3.30)
    host.pump()
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_bias(), 3.30, "BIAS plus clamps at 3.30")

    # ---- HUM +-0.05 Vpp, clamp 0.00..3.30
    fresh(host)
    select_row(host, 4)
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_hum(), 0.0, "HUM minus stays at 0.00", 1e-6)
    host.tap(KEY_PLUS)
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_hum(), 0.10, "HUM plus twice -> 0.10")
    c.eq(host.peek_row(12), param_row(S_LBL_HUM, "0.10 Vpp"), "HUM row 0.10 Vpp")
    host.tap(KEY_MINUS)
    c.approx(host.lib.shim_get_hum(), 0.05, "HUM minus -> 0.05")
    host.lib.shim_set_hum(3.30)
    host.pump()
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_hum(), 3.30, "HUM plus clamps at 3.30")

    # ---- rhythm row cycles both ways
    fresh(host)
    host.tap(KEY_MINUS)
    c.eq(host.lib.shim_get_rhythm(), 7, "KEY_MINUS on rhythm row wraps normal -> rbbb(7)")
    host.tap(KEY_PLUS)
    c.eq(host.lib.shim_get_rhythm(), 0, "KEY_PLUS on rhythm row wraps rbbb -> normal")
    host.tap(KEY_PLUS)
    c.eq(host.lib.shim_get_rhythm(), 1, "KEY_PLUS on rhythm row -> bigeminy")
    host.tap(KEY_MINUS)
    c.eq(host.lib.shim_get_rhythm(), 0, "KEY_MINUS on rhythm row -> normal")

    # ---- while editing: cancel draft first, then step from engine value
    fresh(host)
    select_row(host, 1)
    host.tap(1)
    host.tap(2)
    c.eq(host.state()["editing"], 1, "HR draft active before plus")
    host.tap(KEY_PLUS)
    c.eq(host.state()["editing"], 0, "KEY_PLUS cancels HR draft")
    c.approx(host.lib.shim_get_hr(), 76.0, "KEY_PLUS steps engine HR 75 -> 76 (draft 12 discarded)")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "76 次/分"), "HR row 76 after cancel+step")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM), "hint idle after plus cancels draft")
    host.tap(8)                 # sel 2 AMP
    host.tap(1)
    host.tap(13)
    host.tap(6)                 # draft 1.5
    c.eq(host.state()["editing"], 1, "AMP draft active before minus")
    host.tap(KEY_MINUS)
    c.eq(host.state()["editing"], 0, "KEY_MINUS cancels AMP draft")
    c.approx(host.lib.shim_get_amp(), 2.95, "KEY_MINUS steps engine AMP 3.0 -> 2.95 (draft 1.5 discarded)")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "2.95 Vpp"), "AMP row 2.95 after cancel+step")
    c.eq(int(np.count_nonzero(host.canvas() == INPUT_BG)), 0, "no amber after draft cancel by minus")

    # ---- auto-repeat timing: 400 ms delay, then every 100 ms (HR plus)
    fresh(host)
    select_row(host, 1)
    host.set_time(0)
    host.inject_key(KEY_PLUS)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 76.0, "hold plus: action on press at t=0")
    bad = None
    for t in range(1, 400):
        host.set_time(t)
        host.ui_task()
        if abs(host.lib.shim_get_hr() - 76.0) > 1e-6:
            bad = (t, host.lib.shim_get_hr())
            break
    c.eq(bad, None, "no repeat before 400 ms (checked every ms 1..399)")
    host.set_time(400)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 77.0, "first repeat exactly at t=400 ms")
    bad = None
    for t in range(401, 800):
        host.set_time(t)
        host.ui_task()
        want = 77.0 if t < 500 else (78.0 if t < 600 else (79.0 if t < 700 else 80.0))
        if abs(host.lib.shim_get_hr() - want) > 1e-6:
            bad = (t, host.lib.shim_get_hr(), want)
            break
    c.eq(bad, None, "repeats only at 500, 600, 700 ms (+100 ms period)")
    host.set_time(799)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 80.0, "t=799 still 80")
    host.set_time(800)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 81.0, "t=800 repeat exactly 100 ms later")
    host.set_time(850)
    host.inject_release(KEY_PLUS)
    host.ui_task()
    for t in (900, 1000, 1500, 2500):
        host.set_time(t)
        host.ui_task()
    c.approx(host.lib.shim_get_hr(), 81.0, "release stops auto-repeat")
    host.set_time(3000)
    host.inject_key(KEY_PLUS)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 82.0, "new hold plus acts at once 81 -> 82")
    host.set_time(3399)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 82.0, "new hold: no repeat at +399 ms")
    host.set_time(3400)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 83.0, "new hold repeats at +400 ms")
    host.inject_release(KEY_PLUS)
    host.ui_task()
    host.set_time(5000)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 83.0, "release stops new hold repeat")
    host.inject_key(KEY_MINUS)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 82.0, "hold minus: press 83 -> 82")
    host.set_time(5400)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 81.0, "hold minus repeats at +400 ms -> 81")
    host.set_time(5500)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 80.0, "hold minus repeats at +500 ms -> 80")
    host.inject_release(KEY_MINUS)
    host.ui_task()

    # ---- auto-repeat on AMP too
    fresh(host)
    select_row(host, 2)
    host.set_time(0)
    host.inject_key(KEY_PLUS)
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.05, "AMP hold plus: press 3.00 -> 3.05")
    host.set_time(399)
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.05, "AMP hold: no repeat at 399 ms")
    host.set_time(400)
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.10, "AMP repeat at 400 ms")
    host.set_time(500)
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.15, "AMP repeat at 500 ms")
    host.inject_release(KEY_PLUS)
    host.ui_task()
    host.set_time(1000)
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.15, "AMP release stops repeat")
    host.inject_key(KEY_MINUS)
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.10, "AMP hold minus decreases to 3.10")
    host.set_time(1400)
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.05, "AMP minus repeat at +400 ms -> 3.05")
    host.inject_release(KEY_MINUS)
    host.ui_task()

    # ---- KEY4/KEY8 repeat on rows
    fresh(host)
    host.set_time(0)
    host.inject_key(8)
    host.ui_task()
    c.eq(host.state()["sel"], 1, "KEY8 held: press moves 0 -> 1")
    host.set_time(399)
    host.ui_task()
    c.eq(host.state()["sel"], 1, "KEY8 held: no repeat at 399 ms")
    for t, want in ((400, 2), (500, 3), (600, 4), (700, 0)):
        host.set_time(t)
        host.ui_task()
        c.eq(host.state()["sel"], want, f"KEY8 held: sel {want} at {t} ms")
    host.set_time(750)
    host.inject_release(8)
    host.ui_task()
    host.set_time(1200)
    host.ui_task()
    c.eq(host.state()["sel"], 0, "KEY8 release stops selection repeat")
    host.inject_key(4)
    host.ui_task()
    c.eq(host.state()["sel"], 4, "KEY4 held: press moves 0 -> 4")
    host.set_time(1600)
    host.ui_task()
    c.eq(host.state()["sel"], 3, "KEY4 repeat at +400 ms -> 3")
    host.set_time(1700)
    host.ui_task()
    c.eq(host.state()["sel"], 2, "KEY4 repeat at +500 ms -> 2")
    host.set_time(1750)
    host.inject_release(4)
    host.ui_task()

    # ---- non-repeatable keys: digits, 15, 12, 16
    fresh(host)
    select_row(host, 1)
    host.set_time(0)
    host.inject_key(1)          # digit '1'
    host.ui_task()
    c.eq(host.state()["editing"], 1, "digit held: starts editing once")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "1", S_UNIT_BPM), "digit held: draft 1")
    for t in (400, 500, 1000, 3000):
        host.set_time(t)
        host.ui_task()
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "1", S_UNIT_BPM), "digit held does not auto-repeat (draft stays 1)")
    c.eq(host.state()["editing"], 1, "digit held: still editing")
    host.inject_release(1)
    host.ui_task()

    fresh(host)
    select_row(host, 2)
    host.tap(2)                 # AMP draft '2'
    host.set_time(0)
    host.inject_key(15)
    host.ui_task()
    c.eq(host.state()["editing"], 0, "KEY15 held: confirms once")
    c.approx(host.lib.shim_get_amp(), 2.0, "KEY15 held: AMP becomes 2.0")
    for t in (400, 500, 1000, 3000):
        host.set_time(t)
        host.ui_task()
    c.approx(host.lib.shim_get_amp(), 2.0, "KEY15 held does not auto-repeat")
    host.inject_release(15)
    host.ui_task()

    fresh(host)
    host.set_time(0)
    host.inject_key(12)
    host.ui_task()
    c.eq(host.state()["page"], "help", "KEY12 held: opens help once")
    for t in (400, 500, 1000, 3000):
        host.set_time(t)
        host.ui_task()
        c.eq(host.state()["page"], "help", f"KEY12 held: still help at {t} ms (no repeat)")
    host.inject_release(12)
    host.pump()
    c.eq(host.state()["page"], "help", "KEY12 release does not exit help")
    host.inject_key(1)
    host.ui_task()
    c.eq(host.state()["page"], "main", "key 1 returns from help")
    host.inject_release(1)
    host.pump()

    fresh(host)
    host.set_time(0)
    host.inject_key(16)
    host.ui_task()
    c.eq(host.lib.shim_is_running(), 1, "KEY16 held: no toggle before release")
    for t in (100, 200, 399, 400, 500):
        host.set_time(t)
        host.ui_task()
        c.eq(host.lib.shim_is_running(), 1, f"KEY16 held: running unchanged at {t} ms")
    c.eq(host.peek_row(13), row13_text_for(S_HOLD_RESET + " [#   ]"),
         "KEY16 held: progress bar at 500 ms")
    host.set_time(600)
    host.inject_release(16)
    host.ui_task()
    c.eq(host.lib.shim_is_running(), 0, "KEY16 released at 600 ms toggles once")
    for t in (700, 1000, 3000, 5000):
        host.set_time(t)
        host.ui_task()
    c.eq(host.lib.shim_is_running(), 0, "KEY16 does not auto-repeat")
    return c.result("independent keys 17('-')/18('+'): HR +-1, volts +-0.05 with clamping, rhythm wrap, "
                    "cancel draft then step; auto-repeat exactly 400 ms then 100 ms for HR/AMP/rows; "
                    "release stops; 12/15/digits/16 do not auto-repeat")


# ===========================================================================
# 6. KEY16: short press toggles output; hold >= 2 s restores defaults
# ===========================================================================
def check_key16_output_longpress(host):
    c = Chk()

    # ---- short press: action only on release; progress text while held
    fresh(host)
    c.eq(host.lib.shim_is_running(), 1, "running at start")
    c.eq(host.peek_row(0), header_row(True, False), "header 输出:开 at start")
    host.set_time(0)
    host.inject_key(16)
    host.ui_task()
    c.eq(host.lib.shim_is_running(), 1, "KEY16 press alone does not toggle output")
    c.eq(host.state()["page"], "main", "still on main page while holding 16")
    c.eq(host.peek_row(13), row13_text_for(S_HOLD_RESET + " [    ]"), "hold progress [    ] at t=0")
    host.pump()                 # finish the chunked redraw of the progress row at t=0
    img = host.canvas()
    row13 = band(img, 13)
    c.ok(int(np.count_nonzero(row13 == AMBER)) > 50, "hold progress text drawn in amber")
    c.eq(colors_in(row13), {BG, AMBER}, "hold progress row 13 colors")
    host.set_time(1999)
    host.ui_task()
    c.eq(host.peek_row(13), row13_text_for(S_HOLD_RESET + " [### ]"), "hold progress [### ] at 1999 ms")
    c.eq(host.lib.shim_is_running(), 1, "no restore/toggle before 2000 ms")
    host.inject_release(16)
    host.ui_task()
    host.pump()
    c.eq(host.lib.shim_is_running(), 0, "release before 2 s toggles output off")
    c.eq(host.peek_row(0), header_row(False, False), "header 输出:关 after short press")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM), "row 13 back to idle hint after release")
    c.eq(host.seg_value(), SEG_BLANK, "7-seg blank when output off")
    c.eq(int(np.count_nonzero(band(host.canvas(), 13) == AMBER)), 0, "no amber in row 13 after release")
    host.set_time(3000)
    host.tap(16)
    c.eq(host.lib.shim_is_running(), 1, "tap toggles output back on")
    c.eq(host.peek_row(0), header_row(True, False), "header 输出:开 again")

    # ---- progress bar evolves every 500 ms while holding
    fresh(host)
    host.set_time(1000)
    host.inject_key(16)
    host.ui_task()
    c.eq(host.peek_row(13), row13_text_for(S_HOLD_RESET + " [    ]"), "hold starts at [    ]")
    steps = [(1499, "    "), (1500, "#   "), (1999, "#   "), (2000, "##  "),
             (2500, "### "), (2999, "### "), (3000, "####")]
    for t, bar in steps:
        host.set_time(t)
        host.pump()             # finish any chunked redraw at this timestamp
        c.eq(host.peek_row(13), row13_text_for(S_HOLD_RESET + f" [{bar}]"), f"hold progress [{bar}] at {t} ms")
        c.eq(colors_in(band(host.canvas(), 13)), {BG, AMBER}, f"hold progress amber at {t} ms")
    c.eq(host.lib.shim_is_running(), 1, "restore at 2000 ms keeps running 1")
    host.set_time(3500)
    host.inject_release(16)
    host.pump()
    c.eq(host.lib.shim_is_running(), 1, "release after long-press fire does not toggle output")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM), "row 13 idle after release")

    # ---- long press from non-default settings with open draft, output off
    host.configure(rhythm="rbbb", hr=133.0, amp=1.25, hum=0.45, ci=650.0,
                   bias=2.6, stream=0)
    host.lib.shim_set_running(0)
    host.ui_init()
    host.pump()
    c.eq(host.lib.shim_is_running(), 0, "non-default: output off")
    c.eq(host.lib.shim_is_streaming(), 0, "non-default: streaming off")
    c.approx(host.lib.shim_get_amp(), 1.25, "non-default: amp 1.25")
    c.eq(host.lib.shim_get_rhythm(), 7, "non-default: rhythm rbbb")
    c.eq(host.seg_value(), SEG_BLANK, "non-default: 7-seg blank while off")
    host.tap(8)
    host.tap(8)                 # sel 0 -> 1 -> 2 (AMP)
    host.tap(1)                 # draft "1"
    c.eq(host.state(), {"page": "main", "sel": 2, "editing": 1}, "AMP draft open before long press")
    c.eq(host.peek_row(10), edit_row(S_LBL_AMP, "1", "Vpp"), "AMP draft shown before hold")
    c.approx(host.lib.shim_get_amp(), 1.25, "draft does not change engine amp before hold")
    host.set_time(10000)
    host.inject_key(16)
    host.ui_task()
    c.eq(host.state()["editing"], 1, "long press starts while draft is open")
    c.eq(host.peek_row(13), row13_text_for(S_HOLD_RESET + " [    ]"), "progress overrides editing hint")
    host.set_time(11999)
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 1.25, "no reset before 2000 ms")
    c.eq(host.lib.shim_get_rhythm(), 7, "rhythm still rbbb at 1999 ms")
    c.eq(host.state()["editing"], 1, "draft still open at 1999 ms")
    c.eq(host.peek_row(13), row13_text_for(S_HOLD_RESET + " [### ]"), "progress [### ] at 1999 ms")
    host.set_time(12000)
    host.pump()
    c.eq(host.state(), {"page": "main", "sel": 2, "editing": 0}, "long press exits editing, sel unchanged")
    c.approx(host.lib.shim_get_amp(), 3.0, "restore amp 3.00")
    c.approx(host.lib.shim_get_bias(), 1.65, "restore bias 1.65")
    c.approx(host.lib.shim_get_hum(), 0.0, "restore hum 0.00", 1e-6)
    c.approx(host.lib.shim_get_hr(), 75.0, "restore HR 75")
    c.approx(host.lib.shim_get_ci(), 400.0, "restore CI 400")
    c.eq(host.lib.shim_get_rhythm(), 0, "restore rhythm normal")
    c.eq(host.lib.shim_is_running(), 1, "restore running 1 (on)")
    c.eq(host.lib.shim_is_streaming(), 1, "restore streaming 1")
    c.eq(host.seg_value(), 75, "restore 7-seg 75")
    c.eq(host.peek_row(0), header_row(True, False), "restore header 输出:开, no clip")
    c.eq(host.peek_row(8), rhythm_row(0), "restore rhythm row 1 正常窦性")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "3.00 Vpp"), "restore AMP row 3.00 Vpp")
    c.eq(host.peek_row(13), row13_text_for(S_HOLD_RESET + " [####]"), "progress full [####] while held after fire")
    host.set_time(15000)
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.0, "defaults remain while still held")
    host.inject_release(16)
    host.pump()
    c.eq(host.lib.shim_is_running(), 1, "release after fired long press does not toggle output")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM), "row 13 idle hint after release (sel 2)")

    # ---- protocol KEY 16 tap (press + release at 0 ms) toggles output
    fresh(host)
    host.proto_init()
    host.capture_reset()
    host.lib.shim_proto_pump()
    host.capture_reset()
    c.eq(host.command("KEY 16"), "OK key=16", "protocol KEY 16 accepted")
    host.pump()
    c.eq(host.lib.shim_is_running(), 0, "protocol KEY 16 tap toggles output off")
    c.eq(host.peek_row(0), header_row(False, False), "header 输出:关 after protocol KEY 16")
    c.eq(host.command("KEY 16"), "OK key=16", "protocol KEY 16 second tap")
    host.pump()
    c.eq(host.lib.shim_is_running(), 1, "protocol KEY 16 tap toggles output on again")
    host.lib.shim_set_amp(1.5)
    host.pump()
    c.eq(host.command("KEY 16"), "OK key=16", "protocol KEY 16 tap with non-default amp")
    host.pump()
    c.eq(host.lib.shim_is_running(), 0, "output off after tap")
    host.set_time(50000)
    host.pump()
    c.approx(host.lib.shim_get_amp(), 1.5, "protocol KEY 16 tap does not long-press reset")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "1.50 Vpp"), "AMP row still 1.50 after time advance")
    return c.result("KEY16 press does not toggle, short release toggles; hold >= 2000 ms shows amber "
                    "progress bar and restores all defaults (incl. stream/run, exits editing); "
                    "release after fire does not toggle; protocol KEY 16 tap toggles")


# ===========================================================================
# 7. Help page: paint, layout, any-key return, editing KEY12 backspace
# ===========================================================================
def check_help_page(host):
    c = Chk()
    budget = host.budget_bytes()
    max_call = host.max_call_bytes()

    fresh(host)
    host.set_time(1000)
    host.inject_key(12)
    host.inject_release(12)
    host.stats_reset()
    host.ui_task()
    c.eq(host.state(), {"page": "help", "sel": 0, "editing": 0}, "KEY12 opens help page, editing 0")
    c.ok(host.busy(), "help page still busy after first Task call")
    first = host.stats()
    c.eq(first["task_calls"], 1, "first help Task recorded")
    c.ok(first["op_calls"] > 0, "first help Task paints")
    c.ok(first["task_bytes"] <= budget, f"first help Task bytes {first['task_bytes']} <= budget {budget}")
    c.ok(first["max_op_bytes"] <= max_call, "first help op within max call")
    n = host.pump()
    c.ok(n >= 5, f"help painting spread over {n} Task calls")
    c.ok(not host.busy(), "help page finished after pump")
    st = host.stats()
    c.ok(st["task_calls_with_draw"] >= 10, f"help painted over {st['task_calls_with_draw']} Task calls")
    c.ok(st["max_task_bytes"] <= budget, f"help max Task bytes {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call, f"help max op bytes {st['max_op_bytes']} <= {max_call}")
    c.ok(st["max_op_px"] <= 960, f"help largest op {st['max_op_px']} px <= 60x16 chunk")
    c.eq(st["full_ops"], 0, "help: no full-area op")
    c.eq(st["op_px"], help_expected_px(), "help: every background chunk, border and glyph painted")
    c.eq(st["op_bytes"], 2 * help_expected_px(), "help: op bytes = full page")
    c.eq(st["task_bytes"], st["op_bytes"], "help: all paint bytes within Task calls")
    validate_help_canvas(c, host.canvas(), "help page")

    # ---- any key press returns to main immediately with no side effects
    for key in (1, 16, 18, 12):
        fresh(host)
        before = (host.lib.shim_is_running(), host.lib.shim_get_amp(), host.lib.shim_get_bias(),
                  host.lib.shim_get_hum(), host.lib.shim_get_hr(), host.lib.shim_get_ci(),
                  host.lib.shim_get_rhythm())
        host.set_time(2000)
        host.tap(12)
        c.eq(host.state()["page"], "help", f"help opened before key {key}")
        c.ok(not host.busy(), f"help fully drawn before key {key}")
        host.inject_key(key)
        host.ui_task()
        c.eq(host.state()["page"], "main", f"key {key} press returns to main in one Task")
        c.eq(host.state()["editing"], 0, f"key {key} on help leaves editing 0")
        host.inject_release(key)
        host.pump()
        c.eq(host.state()["page"], "main", f"key {key} release does not re-open help/change page")
        after = (host.lib.shim_is_running(), host.lib.shim_get_amp(), host.lib.shim_get_bias(),
                 host.lib.shim_get_hum(), host.lib.shim_get_hr(), host.lib.shim_get_ci(),
                 host.lib.shim_get_rhythm())
        c.eq(after, before, f"key {key} on help has no engine/output side effect")
        c.ok(not host.busy(), f"main page fully redrawn after key {key} closes help")

    # ---- waveform area reinitialised/redrawn after leaving help
    fresh(host)
    c.ok(int(np.count_nonzero(host.canvas()[16:128, 26:] == WAVE)) > 0, "static preview trace drawn before help")
    wave_before = host.canvas()[16:128, :].copy()
    host.tap(12)
    host.pump()
    c.eq(host.state()["page"], "help", "in help for wave reinit test")
    host.inject_key(1)
    host.ui_task()
    c.eq(host.state()["page"], "main", "main immediately after key on help")
    host.inject_release(1)
    host.pump()
    img = host.canvas()
    c.eq(colors_in(img[16:128, :26]), {BG, SCALE, AXIS}, "wave scale column redrawn after help")
    c.ok(int(np.count_nonzero(img[16:128, :26] == SCALE)) > 100, "scale labels present after help")
    c.eq(int(np.count_nonzero(img[16:128, :26] == AXIS)), 112, "axis x=25 present after help")
    c.ok(int(np.count_nonzero(img[16:128, 26:] == GRID)) > 800, "grid redrawn after help")
    c.ok(int(np.count_nonzero(img[16:128, 26:] == WAVE)) > 400,
         "complete static preview trace redrawn after help")
    c.ok(np.array_equal(img[16:128, :], wave_before),
         "waveform area identical to the pre-help static preview after return")
    c.eq(hb_pixel(img), ON, "heartbeat dot redrawn bright in header after help return")

    # ---- KEY12 while editing is backspace, does not open help
    fresh(host)
    select_row(host, 1)
    host.tap(1)
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 1}, "editing draft 1")
    host.tap(12)
    c.eq(host.state()["page"], "main", "KEY12 while editing does not open help")
    c.eq(host.state()["editing"], 0, "KEY12 backspaces the only digit and exits editing")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "75 次/分"), "HR row restored after KEY12 backspace")
    host.tap(1)
    host.tap(2)
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "12", S_UNIT_BPM), "draft 12")
    host.tap(12)
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 1}, "KEY12 backspaces one char, stays editing")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "1", S_UNIT_BPM), "draft 1 after KEY12 backspace")
    host.tap(8)
    c.eq(host.state(), {"page": "main", "sel": 2, "editing": 0}, "cleanup: KEY8 cancels draft")
    return c.result("help page 4x4 boxes 60x42, centered cyan K labels/white captions, lower lines and footer "
                    "painted within budget; any key press returns immediately with no side effects; "
                    "wave area reinitialised; KEY12 while editing is backspace")


# ===========================================================================
# 8. Clip marker, header, output, 7-seg and USB/protocol sync
# ===========================================================================
def check_clip_header_seg_usb(host):
    c = Chk()

    # ---- clip formula boundaries: |bias-1.65| + amp/2 + hum/2 > 1.65
    fresh(host, rhythm="normal", amp=3.3, hum=0.0, bias=1.65)
    c.eq(host.clipping(), 0, "amp 3.3 + 0 + bias 1.65 == 1.65 exactly -> clip 0")
    c.eq(host.peek_row(0), header_row(True, False), "no 削顶 at exact boundary")
    c.eq(host.peek_cells(0)[26:30], [32, 32, 32, 32], "clip cols blank at boundary")
    c.eq(int(np.count_nonzero(host.canvas() == CLIP_BG)), 0, "no amber clip chip pixels at boundary")

    host.lib.shim_set_hum(0.5)
    host.pump()
    c.eq(host.clipping(), 1, "amp 3.3 + hum 0.5 -> clip 1")
    c.eq(host.peek_row(0), header_row(True, True), "header shows 输出:开 + 削顶")
    cells0 = host.peek_cells(0)
    c.eq(cells0[26:30], [ord("削"), WIDE_CONT, ord("顶"), WIDE_CONT], "削顶 at cols 26..29")
    img = host.canvas()
    chip = img[0:16, 208:240]
    c.eq(chip.shape, (16, 32), "clip chip region is cols 26..29 (32x16 px)")
    c.eq(colors_in(chip), {CLIP_BG, CLIP_FG}, "clip chip bg COL_CLIP_BG, fg black")
    c.ok(int(np.count_nonzero(chip == CLIP_BG)) > 200, "clip chip amber background pixels")
    c.ok(int(np.count_nonzero(chip == CLIP_FG)) > 20, "clip chip black glyph ink pixels")
    c.eq(int(np.count_nonzero(img[0:16, 136:192] == CLIP_BG)), 0,
         "clip chip does not overlap 输出 cols 17..23")
    c.eq(colors_in(img[0:16, 136:192]), {HDR_BG, ON}, "output region colours intact with clip")
    c.eq(cells0[17:24], [ord("输"), WIDE_CONT, ord("出"), WIDE_CONT, ord(":"), ord("开"), WIDE_CONT],
         "输出:开 intact at cols 17..23 with clip")
    c.eq(cells0[24:26], [32, 32], "cols 24..25 blank between output and clip")
    c.eq(int(np.count_nonzero(img[0:16, 192:208] == HDR_BG)), 16 * 16,
         "gap cols 24..25 all COL_HDR_BG")
    # clip with output off too: chip stays clear of 输出:关
    host.tap(16)
    c.eq(host.lib.shim_is_running(), 0, "output off with clip")
    c.eq(host.peek_row(0), header_row(False, True), "header 输出:关 + 削顶")
    img = host.canvas()
    c.eq(colors_in(img[0:16, 136:192]), {HDR_BG, OFF}, "output-off region colours intact with clip")
    c.eq(colors_in(img[0:16, 208:240]), {CLIP_BG, CLIP_FG}, "clip chip intact with output off")
    host.tap(16)

    fresh(host, rhythm="normal", amp=3.0, hum=0.0, bias=3.2)
    c.eq(host.clipping(), 1, "bias 3.2 + amp 3.0 (|3.2-1.65| + 1.5 = 3.05 > 1.65) -> clip 1")
    c.eq(host.peek_row(0), header_row(True, True), "header 削顶 for bias 3.2, amp 3.0")
    c.eq(colors_in(band(host.canvas(), 0)),
         {HDR_BG, TEXT, ON, CLIP_BG, CLIP_FG}, "header colours with clip")

    # ---- header output ON/OFF colours
    fresh(host)
    img = host.canvas()
    hdr = band(img, 0)
    c.eq(host.peek_row(0), header_row(True, False), "header 输出:开 at defaults")
    c.eq(colors_in(hdr), {HDR_BG, TEXT, ON}, "header colours: bg, white title, green ON")
    c.ok(int(np.count_nonzero(hdr == HDR_BG)) > 3000, "header bg COL_HDR_BG pixels")
    c.ok(int(np.count_nonzero(hdr == ON)) > 20, "green 输出:开 ink pixels")
    c.eq(int(np.count_nonzero(hdr == OFF)), 0, "no red OFF pixels while output on")
    c.ok(int(np.count_nonzero(hdr == TEXT)) > 100, "white title ink pixels")
    host.lib.shim_set_running(0)
    host.pump()
    img = host.canvas()
    hdr = band(img, 0)
    c.eq(host.peek_row(0), header_row(False, False), "header 输出:关 after running 0")
    c.eq(colors_in(hdr), {HDR_BG, TEXT, OFF, HB_OFF}, "header colours: bg, white title, red OFF, dark-red heartbeat")
    c.ok(int(np.count_nonzero(hdr == OFF)) > 20, "red 输出:关 ink pixels")
    c.eq(int(np.count_nonzero(hdr == ON)), 0, "no green ON pixels while output off")
    c.eq(hb_pixel(img), HB_OFF, "heartbeat dot dark red when output off")
    host.lib.shim_set_running(1)
    host.pump()

    # ---- 7-segment: HR always shown, blank while off
    fresh(host)
    c.eq(host.seg_value(), 75, "7-seg default HR 75")
    select_row(host, 1)
    host.tap(KEY_PLUS)
    c.eq(host.seg_value(), 76, "7-seg follows HR 75 -> 76")
    for k in (1, 2, 14):
        host.tap(k)
    host.tap(15)
    c.eq(host.seg_value(), 120, "7-seg follows typed HR 120")
    host.lib.shim_set_running(0)
    host.pump()
    c.eq(host.seg_value(), SEG_BLANK, "7-seg blank while output off")
    host.lib.shim_set_hr(88.0)
    host.pump()
    c.eq(host.seg_value(), SEG_BLANK, "7-seg stays blank while off")
    host.lib.shim_set_running(1)
    host.pump()
    c.eq(host.seg_value(), 88, "7-seg returns to HR 88 when on")
    host.lib.shim_set_rhythm(7)
    host.pump()
    c.eq(host.seg_value(), 88, "7-seg shows HR 88 on rbbb rhythm")
    c.eq(host.peek_row(8), rhythm_row(7), "LCD rhythm row rbbb after external rhythm change")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "88 次/分"), "LCD HR row 88 after external rhythm/hr change")

    # ---- external shim_set_* changes update LCD rows and 7-seg
    fresh(host)
    L = host.lib
    L.shim_set_amp(1.5)
    L.shim_set_bias(2.0)
    L.shim_set_hum(0.1)
    L.shim_set_hr(90.0)
    L.shim_set_rhythm(6)        # lbbb
    host.pump()
    c.eq(host.peek_row(8), rhythm_row(6), "rhythm row follows external lbbb")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "90 次/分"), "HR row follows external 90")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "1.50 Vpp"), "AMP row follows external 1.50")
    c.eq(host.peek_row(11), param_row(S_LBL_BIAS, "2.00 V"), "BIAS row follows external 2.00")
    c.eq(host.peek_row(12), param_row(S_LBL_HUM, "0.10 Vpp"), "HUM row follows external 0.10")
    c.eq(host.seg_value(), 90, "7-seg follows external HR 90")
    c.eq(host.clipping(), 0, "external bias2.0 amp1.5 hum0.1: 0.35+0.75+0.05=1.15 -> no clip")
    c.eq(host.peek_row(0), header_row(True, False), "header no clip for external values")
    L.shim_set_bias(3.15)
    host.pump()
    c.eq(host.clipping(), 1, "external bias 3.15 amp 1.5 hum 0.1: 1.5+0.75+0.05=2.3 -> clip")
    c.eq(host.peek_row(0), header_row(True, True), "header 削顶 after external bias change")
    c.eq(host.peek_row(11), param_row(S_LBL_BIAS, "3.15 V"), "BIAS row 3.15 V")
    L.shim_set_running(0)
    host.pump()
    c.eq(host.peek_row(0), header_row(False, True), "header OUT OFF + clip after external running 0")
    c.eq(host.seg_value(), SEG_BLANK, "7-seg blank after external running 0")
    L.shim_set_running(1)
    host.pump()
    c.eq(host.peek_row(0), header_row(True, True), "header OUT ON after external running 1")
    c.eq(host.seg_value(), 90, "7-seg back to HR 90")

    # ---- UI edits go straight to engine getters
    fresh(host)
    select_row(host, 2)
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_amp(), 3.05, "UI AMP step reflected in engine getter")
    for k in (1, 13, 2, 6):
        host.tap(k)             # 1.25
    host.tap(15)
    c.approx(host.lib.shim_get_amp(), 1.25, "UI typed AMP 1.25 reflected in engine getter")
    select_row(host, 3)
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_bias(), 1.70, "UI BIAS step reflected in engine getter")
    select_row(host, 4)
    host.tap(KEY_PLUS)
    c.approx(host.lib.shim_get_hum(), 0.05, "UI HUM step reflected in engine getter")
    select_row(host, 1)
    for k in (1, 2, 14):
        host.tap(k)             # 120
    host.tap(15)
    c.approx(host.lib.shim_get_hr(), 120.0, "UI typed HR 120 reflected in engine getter")
    select_row(host, 0)
    host.tap(5)                 # digit 4 -> couplet idx 3
    c.eq(host.lib.shim_get_rhythm(), 3, "UI rhythm digit reflected in engine getter")
    host.tap(16)
    c.eq(host.lib.shim_is_running(), 0, "UI KEY16 tap reflected in engine getter running")

    # ---- USB protocol SET commands update LCD rows and 7-seg
    host.configure(rhythm="normal")
    host.proto_init()
    host.capture_reset()
    host.lib.shim_proto_pump()
    host.capture_reset()
    host.ui_init()
    host.pump()

    def usb(text):
        r = host.command(text)
        host.pump()
        return r

    c.ok(usb("SET AMP 1.5").startswith("OK "), "USB SET AMP 1.5 accepted")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "1.50 Vpp"), "LCD AMP row after USB SET AMP")
    c.ok(usb("SET HR 120").startswith("OK "), "USB SET HR 120 accepted")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "120 次/分"), "LCD HR row after USB SET HR")
    c.eq(host.seg_value(), 120, "7-seg 120 after USB SET HR")
    c.ok(usb("SET BIAS 2").startswith("OK "), "USB SET BIAS 2 accepted")
    c.eq(host.peek_row(11), param_row(S_LBL_BIAS, "2.00 V"), "LCD BIAS row after USB SET BIAS")
    c.ok(usb("SET HUM 0.1").startswith("OK "), "USB SET HUM 0.1 accepted")
    c.eq(host.peek_row(12), param_row(S_LBL_HUM, "0.10 Vpp"), "LCD HUM row after USB SET HUM")
    c.ok(usb("SET RHYTHM rbbb").startswith("OK "), "USB SET RHYTHM rbbb accepted")
    c.eq(host.peek_row(8), rhythm_row(7), "LCD rhythm row rbbb after USB SET")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "120 次/分"), "LCD HR row 120 under USB rbbb")
    c.eq(host.seg_value(), 120, "7-seg 120 under USB rbbb")
    c.ok(usb("SET RHYTHM normal").startswith("OK "), "USB SET RHYTHM normal accepted")
    c.eq(host.peek_row(8), rhythm_row(0), "LCD rhythm row normal after USB SET")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "120 次/分"), "LCD HR row 120 after USB rhythm normal")
    c.eq(host.seg_value(), 120, "7-seg HR 120 after USB rhythm normal")
    c.ok(usb("SET BIAS 1.65").startswith("OK "), "USB SET BIAS 1.65 accepted")
    c.ok(usb("SET AMP 3.3").startswith("OK "), "USB SET AMP 3.3 accepted")
    c.ok(usb("SET HUM 0.5").startswith("OK "), "USB SET HUM 0.5 accepted")
    c.eq(host.clipping(), 1, "USB amp3.3 + hum0.5 + bias1.65 -> clip 1")
    c.eq(host.peek_row(0), header_row(True, True), "LCD header clip after USB SET")
    c.ok(usb("SET RUN 0").startswith("OK "), "USB SET RUN 0 accepted")
    c.eq(host.peek_row(0), header_row(False, True), "LCD header OUT OFF + clip after USB SET RUN 0")
    c.eq(host.seg_value(), SEG_BLANK, "7-seg blank after USB SET RUN 0")
    c.ok(usb("SET RUN 1").startswith("OK "), "USB SET RUN 1 accepted")
    c.eq(host.peek_row(0), header_row(True, True), "LCD header OUT ON after USB SET RUN 1")
    c.eq(host.seg_value(), 120, "7-seg 120 after USB SET RUN 1")
    return c.result("clip boundary exact, amber 削顶 chip at cols 26..29 clear of 输出; header colours; "
                    "7-seg HR/blank; external shim and USB SETs redraw LCD+7-seg; UI edits hit getters")


# ===========================================================================
# 9. Protocol hooks KEY / UI
# ===========================================================================
def check_protocol(host):
    c = Chk()

    def setup():
        host.configure()
        host.proto_init()
        host.capture_reset()
        host.lib.shim_proto_pump()
        host.capture_reset()
        host.ui_init()
        host.pump()

    def cmd(text):
        return host.command(text)

    setup()
    c.eq(cmd("PING"), "OK PONG", "PING still works")
    init_ui = cmd("UI")
    c.eq(init_ui, "OK ui page=main sel=0 editing=0 run=1 clip=0",
         "UI initial state exact reply")
    c.ok(re.fullmatch(r"OK ui page=(main|help|arb) sel=[0-4] editing=[0-1] run=[0-1] clip=[0-1]",
                      init_ui) is not None, "UI reply format exact")

    # KEY taps: KEY2 at sel 0 selects rhythm bigeminy; KEY5 = digit 4 (couplet);
    # KEY8 next row; KEY4 previous row; KEY1 = rhythm normal
    c.eq(cmd("KEY 2"), "OK key=2", "KEY 2 reply")
    host.pump()
    c.eq(host.lib.shim_get_rhythm(), 1, "KEY2 at sel 0 selects rhythm bigeminy")
    c.eq(host.peek_row(8), rhythm_row(1), "LCD rhythm row bigeminy after KEY 2")
    c.eq(cmd("UI"), "OK ui page=main sel=0 editing=0 run=1 clip=0", "KEY2 leaves sel 0 editing 0")
    c.ok("rhythm=bigeminy" in cmd("GET"), "GET shows bigeminy after KEY 2")
    c.eq(cmd("KEY 5"), "OK key=5", "KEY 5 reply")
    host.pump()
    c.eq(host.lib.shim_get_rhythm(), 3, "KEY5 is digit 4 -> couplet")
    c.eq(host.peek_row(8), rhythm_row(3), "LCD rhythm row couplet after KEY 5")
    c.eq(cmd("KEY 8"), "OK key=8", "KEY 8 reply")
    host.pump()
    c.eq(host.state()["sel"], 1, "KEY8 selects next row sel 1")
    c.eq(cmd("UI"), "OK ui page=main sel=1 editing=0 run=1 clip=0", "UI sel=1 after KEY 8")
    c.eq(cmd("KEY 4"), "OK key=4", "KEY 4 reply")
    host.pump()
    c.eq(host.state()["sel"], 0, "KEY4 selects previous row sel 0")
    c.eq(cmd("KEY 1"), "OK key=1", "KEY 1 reply")
    host.pump()
    c.eq(host.lib.shim_get_rhythm(), 0, "KEY1 at sel 0 selects rhythm 1 normal")

    # KEY12 enters help, next KEY returns to main
    c.eq(cmd("KEY 12"), "OK key=12", "KEY 12 reply")
    host.pump()
    c.eq(host.state()["page"], "help", "KEY12 enters help page")
    c.ok(not host.busy(), "help page fully painted after protocol KEY12 + pump")
    c.eq(cmd("UI"), "OK ui page=help sel=0 editing=0 run=1 clip=0", "UI page=help")
    c.eq(cmd("KEY 1"), "OK key=1", "KEY on help page accepted")
    host.pump()
    c.eq(host.state()["page"], "main", "next KEY returns to main page")
    c.eq(host.lib.shim_get_rhythm(), 0, "KEY on help page has no rhythm side effect")
    c.eq(cmd("UI"), "OK ui page=main sel=0 editing=0 run=1 clip=0", "UI page=main again")

    # editing through protocol taps: digits, backspace via KEY12, confirm KEY15
    c.eq(cmd("KEY 8"), "OK key=8", "KEY 8 select HR row")
    host.pump()
    c.eq(cmd("KEY 6"), "OK key=6", "KEY 6 (digit 5)")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=1 editing=1 run=1 clip=0", "UI editing=1 after digit")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "5", S_UNIT_BPM), "LCD HR draft 5")
    c.eq(cmd("KEY 14"), "OK key=14", "KEY 14 (digit 0)")
    host.pump()
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "50", S_UNIT_BPM), "LCD HR draft 50")
    c.eq(cmd("KEY 12"), "OK key=12", "KEY 12 while editing")
    host.pump()
    c.eq(host.state()["page"], "main", "KEY12 while editing does not open help")
    c.eq(host.state()["editing"], 1, "KEY12 while editing backspaces, stays editing")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "5", S_UNIT_BPM), "LCD HR draft 5 after KEY12 backspace")
    c.eq(cmd("KEY 14"), "OK key=14", "KEY 14 again")
    host.pump()
    c.eq(cmd("KEY 15"), "OK key=15", "KEY 15 confirm")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=1 editing=0 run=1 clip=0", "UI editing=0 after KEY15")
    c.approx(host.lib.shim_get_hr(), 50.0, "KEY15 confirmed HR 50")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "50 次/分"), "LCD HR row 50 after protocol input")
    c.eq(host.seg_value(), 50, "7-seg 50 after protocol input")

    # KEY16 tap toggles output
    c.eq(cmd("KEY 16"), "OK key=16", "KEY 16 tap reply")
    host.pump()
    c.eq(host.lib.shim_is_running(), 0, "protocol KEY16 tap toggles output off")
    c.eq(cmd("UI"), "OK ui page=main sel=1 editing=0 run=0 clip=0", "UI run=0 after KEY16")
    c.eq(host.peek_row(0), header_row(False, False), "LCD header OUT OFF after protocol KEY16")
    c.eq(cmd("KEY 16"), "OK key=16", "KEY 16 second tap reply")
    host.pump()
    c.eq(host.lib.shim_is_running(), 1, "protocol KEY16 tap toggles output on")

    # KEY 1..16 all accepted
    setup()
    for n in range(1, 17):
        c.eq(cmd(f"KEY {n}"), f"OK key={n}", f"KEY {n} accepted")
        host.pump()

    # invalid keys: all ERR bad key, unchanged state
    setup()
    before_ui = cmd("UI")
    before_get = cmd("GET")
    for bad in ["KEY", "KEY 0", "KEY 17", "KEY 18", "KEY abc", "KEY -1", "KEY 5 6",
                "KEY 05x", "KEY 1.5", "KEY +5", "KEY 99999999999999999999", "KEY 0x10"]:
        c.eq(cmd(bad), "ERR bad key", f"{bad!r} rejected as ERR bad key")
    c.eq(cmd("UI"), before_ui, "invalid KEY commands leave UI state unchanged")
    c.eq(cmd("GET"), before_get, "invalid KEY commands leave engine unchanged")

    # lowercase key works
    setup()
    c.eq(cmd("key 2"), "OK key=2", "lowercase 'key 2' accepted")
    host.pump()
    c.eq(host.lib.shim_get_rhythm(), 1, "lowercase key 2 applied (bigeminy)")
    c.eq(cmd("UI"), "OK ui page=main sel=0 editing=0 run=1 clip=0", "UI after lowercase key")

    # HELP unchanged, no test hooks advertised
    setup()
    before = cmd("UI")
    hp = cmd("HELP")
    c.eq(hp, HELP_REPLY, "HELP unchanged byte-for-byte")
    c.ok("KEY" not in hp and "UI" not in hp, "HELP does not advertise KEY/UI test hooks")
    c.eq(cmd("UI"), before, "HELP leaves UI state unchanged")

    # exact reply_ui with clip=1
    setup()
    c.ok(cmd("SET AMP 3.3").startswith("OK "), "SET AMP 3.3")
    c.ok(cmd("SET HUM 0.5").startswith("OK "), "SET HUM 0.5")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=0 editing=0 run=1 clip=1", "UI clip=1 exact reply")

    # no auto-repeat / reset / long press from injected taps
    setup()
    c.eq(cmd("KEY 2"), "OK key=2", "tap test KEY 2")
    host.pump()
    c.eq(host.lib.shim_get_rhythm(), 1, "rhythm bigeminy after tap")
    host.set_time(50000)
    host.pump()
    c.eq(host.state()["sel"], 0, "no auto-repeat from KEY 2 tap")
    c.eq(host.lib.shim_get_rhythm(), 1, "rhythm still bigeminy after time advance")
    c.eq(cmd("KEY 8"), "OK key=8", "tap test KEY 8")
    host.pump()
    c.eq(host.state()["sel"], 1, "sel 1 after KEY 8 tap")
    host.set_time(51000)
    host.pump()
    c.eq(host.state()["sel"], 1, "no repeat from KEY 8 tap after time advance")
    c.ok(cmd("SET AMP 1.5").startswith("OK "), "SET AMP 1.5 for tap reset test")
    host.pump()
    c.eq(cmd("KEY 16"), "OK key=16", "KEY 16 tap with non-default amp")
    host.pump()
    c.eq(host.lib.shim_is_running(), 0, "KEY16 tap toggled output off")
    host.set_time(60000)
    host.pump()
    c.approx(host.lib.shim_get_amp(), 1.5, "KEY16 tap does not long-press reset")
    c.eq(cmd("UI"), "OK ui page=main sel=1 editing=0 run=0 clip=0",
         "UI unchanged by time advance after taps")
    return c.result("UI/KEY/HELP protocol hooks: exact UI reply, KEY taps (2=bigeminy, 5=couplet, "
                    "8/4 rows, 12 help round trip, editing/backspace/confirm, 16 run toggle), invalid keys rejected, "
                    "lowercase accepted, HELP untouched, no repeats/reset from injected taps")


# ===========================================================================
# 10. Draw budget, redraw discipline, no full-area ops
# ===========================================================================
def check_redraw_budget(host):
    c = Chk()
    budget = host.budget_bytes()
    max_call = host.max_call_bytes()
    c.eq(budget, 7200, "EcgUi_DrawBudgetBytes == 7200")
    c.eq(max_call, 2400, "EcgUi_MaxDrawCallBytes == 2400")

    # ---- initial full redraw: text + static preview, spread and budgeted
    fresh(host, rhythm="normal")
    st = host.stats()
    init_cells = [
        header_cells(True, False),
        row_cells((1, S_LBL_RHYTHM), (29 - wide_width(rhythm_value(0)), rhythm_value(0))),
        row_cells((1, S_LBL_HR), (29 - wide_width("75 次/分"), "75 次/分")),
        row_cells((1, S_LBL_AMP), (29 - wide_width("3.00 Vpp"), "3.00 Vpp")),
        row_cells((1, S_LBL_BIAS), (29 - wide_width("1.65 V"), "1.65 V")),
        row_cells((1, S_LBL_HUM), (29 - wide_width("0.00 Vpp"), "0.00 Vpp")),
        row13_cells_for(S_HINT_RHYTHM),
        row_cells((0, S_FOOTER)),
    ]
    expected_text = sum(1 for cells in init_cells for cp in cells if cp != WIDE_CONT) + 9
    c.eq(st["text_calls"], expected_text, f"initial text calls = {expected_text} text glyphs + 3 scale labels")
    c.ok(st["task_calls_with_draw"] >= 15,
         f"initial full redraw spread over {st['task_calls_with_draw']} Task calls")
    c.ok(st["task_bytes"] > 2 * 240 * 240,
         f"initial redraw painted the whole screen ({st['task_bytes']} bytes)")
    c.ok(st["max_task_bytes"] <= budget, f"initial max Task bytes {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call, f"initial max op bytes {st['max_op_bytes']} <= {max_call}")
    c.eq(st["full_ops"], 0, "initial: no full-area op")
    c.ok(st["max_op_px"] <= 256, f"initial max op {st['max_op_px']} px <= 256")
    c.eq(st["max_op_px"], 256, "initial largest op is a 16x16 wide glyph (256 px)")
    c.ok(not host.busy(), "initial static preview finished after pump")

    # ---- static preview painted: scale fixed, grid + trace present
    canvas0 = host.canvas()
    scale0 = canvas0[16:128, 0:26].copy()
    c.eq(int(np.count_nonzero(scale0 == WAVE)), 0, "scale area x<26 has no WAVE_COLOR")
    c.eq(int(np.count_nonzero(scale0 == GRID)), 0, "scale area x<26 has no grid color")
    c.ok(int(np.count_nonzero(scale0 == SCALE)) > 100, "scale labels drawn in COL_SCALE")
    c.eq(int(np.count_nonzero(scale0 == AXIS)), 112, "axis column x=25 drawn COL_AXIS (112 px)")
    trace_px = int(np.count_nonzero(canvas0[16:128, 26:] == WAVE))
    c.ok(trace_px > 300, f"initial static preview trace present ({trace_px} px)")
    c.eq(hb_pixel(canvas0), ON, "heartbeat bright at t=0")

    # ---- steady state: zero SPI while nothing changes (dim heartbeat phase)
    fresh(host)
    host.set_time(200)             # HR 75: period 800 ms, 200..299 ms is dim
    host.pump()
    base_canvas = host.canvas().copy()
    wave0 = base_canvas[16:128, :].copy()
    c.eq(hb_pixel(base_canvas), HB_DIM, "heartbeat dim at t=200 ms")
    host.stats_reset()
    for ms in range(100):
        host.set_time(200 + ms)
        host.ui_task()
    st = host.stats()
    c.eq(st["task_calls"], 100, "steady 100 ms: 100 Task calls")
    c.eq(st["text_calls"], 0, "steady 100 ms: zero text glyph redraws")
    c.eq(st["op_calls"], 0, "steady 100 ms: zero paint ops (static preview, no periodic SPI)")
    c.eq(st["op_bytes"], 0, "steady 100 ms: zero paint bytes")
    c.ok(np.array_equal(host.canvas(), base_canvas), "steady 100 ms: canvas byte-identical")

    # ---- across several heartbeat periods: only 6x6 heartbeat fills, wave frozen
    host.stats_reset()
    prev = hb_pixel(host.canvas())
    flips = 0
    for t in range(300, 2801, 5):
        host.set_time(t)
        host.ui_task()
        px = hb_pixel(host.canvas())
        if px != prev:
            flips += 1
            prev = px
    st = host.stats()
    c.ok(flips >= 5, f"heartbeat flips {flips} times over 2.5 s")
    c.eq(st["text_calls"], 0, "heartbeat flips: zero text redraws")
    c.eq(st["op_calls"], flips, f"only heartbeat flip ops ({st['op_calls']} vs {flips})")
    c.eq(st["op_px"], 36 * flips, "each heartbeat op is 6x6 = 36 px")
    c.eq(st["max_op_px"], 36, "heartbeat ops are the only paint ops")
    c.ok(np.array_equal(host.canvas()[16:128, :], wave0),
         "waveform area untouched across heartbeat periods")
    c.ok(np.array_equal(host.canvas()[16:128, 0:26], scale0),
         "scale area x=0..25 untouched across heartbeat periods")

    # ---- HR change: text row + 7-seg only; the one-cycle schematic stays put
    fresh(host)
    host.set_time(200)
    host.pump()
    wave_before = host.canvas()[16:128, :].copy()
    host.stats_reset()
    host.lib.shim_set_hr(100.0)
    host.ui_task()
    host.pump()
    st = host.stats()
    c.eq(st["rect_calls"], 0, f"HR change draws no rect/waveform ops ({st['rect_calls']})")
    c.ok(1 <= st["text_calls"] <= 12, f"HR change redraws only HR row text ({st['text_calls']} glyphs)")
    c.ok(np.array_equal(host.canvas()[16:128, :], wave_before),
         "HR change leaves waveform area byte-identical")
    c.ok(not host.busy(), "HR change settles immediately without waveform redraw")
    c.eq(host.seg_value(), 100, "HR change updates 7-seg to 100")

    # ---- AMP change triggers a full static preview repaint, then settles
    wave_before = host.canvas()[16:128, 26:].copy()
    host.stats_reset()
    host.lib.shim_set_amp(1.5)
    host.ui_task()
    c.ok(host.busy(), "AMP change: preview redraw still pending after one Task")
    first = host.stats()
    c.ok(first["op_bytes"] <= budget, f"AMP change first Task bytes {first['op_bytes']} <= {budget}")
    host.pump()
    st = host.stats()
    c.ok(st["op_bytes"] > 20000, f"AMP change repaints static preview ({st['op_bytes']} B)")
    c.ok(st["max_task_bytes"] <= budget, f"AMP change max Task bytes {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call, f"AMP change max op bytes {st['max_op_bytes']} <= {max_call}")
    c.eq(st["full_ops"], 0, "AMP change: no full-area op")
    c.ok(not np.array_equal(host.canvas()[16:128, 26:], wave_before),
         "preview content changed after AMP change")
    host.stats_reset()
    host.ui_task()
    c.eq(host.stats()["op_calls"], 0, "settled preview: no further SPI")
    c.ok(not host.busy(), "settled preview: not busy")

    # ---- row change sel 1 -> sel 2: only two parameter rows redrawn, chunked
    fresh(host)
    select_row(host, 1)
    host.set_time(4000)
    host.pump()
    host.stats_reset()
    host.inject_key(8)
    host.inject_release(8)
    host.ui_task()
    first = host.stats()
    c.eq(host.state()["sel"], 2, "row change: sel now 2")
    c.ok(host.busy(), "row change: still busy after first Task call")
    c.ok(first["op_bytes"] <= budget, f"row change first Task bytes {first['op_bytes']} <= {budget}")
    c.ok(first["max_op_bytes"] <= max_call, "row change first Task max op within limit")
    host.pump()
    st = host.stats()
    r9 = row_cells((1, S_LBL_HR), (29 - wide_width("75 次/分"), "75 次/分"))
    r10 = row_cells((1, S_LBL_AMP), (29 - wide_width("3.00 Vpp"), "3.00 Vpp"))
    n9 = sum(1 for cp in r9 if cp != WIDE_CONT)
    n10 = sum(1 for cp in r10 if cp != WIDE_CONT)
    c.eq(st["text_calls"], n9 + n10,
         f"row change redraws exactly two rows ({n9}+{n10} glyph draws)")

    def row_bytes(cells):
        return sum(512 if (cp != WIDE_CONT and cp >= 0x80) else (256 if cp != WIDE_CONT else 0)
                   for cp in cells)

    c.eq(st["op_bytes"], row_bytes(r9) + row_bytes(r10), "row change bytes = two rows of glyphs")
    c.ok(st["task_calls_with_draw"] >= 3,
         f"row change budget-chunked over {st['task_calls_with_draw']} Task calls")
    c.ok(st["max_task_bytes"] <= budget, f"row change max Task bytes {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call, f"row change max op bytes {st['max_op_bytes']} <= {max_call}")
    c.eq(st["full_ops"], 0, "row change: no full-area op")

    # ---- no hint rotation at 3 s / 6 s boundaries; wave area untouched
    fresh(host)
    base13 = host.peek_row(13)
    host.set_time(200)
    host.pump()
    wave0 = host.canvas()[16:128, :].copy()
    host.stats_reset()
    for t in (2999, 3000, 3001, 5999, 6000, 6001):
        host.set_time(t)
        host.ui_task()
        c.eq(host.peek_row(13), base13, f"row 13 unchanged at {t} ms")
    st = host.stats()
    c.eq(st["text_calls"], 0, "no text redraw at 3 s / 6 s hint boundaries")
    c.eq(st["op_px"], 36 * st["op_calls"], "only optional 6x6 heartbeat fills at time boundaries")
    c.ok(st["max_op_px"] <= 36, "no waveform repaint at 3 s / 6 s boundaries")
    c.ok(np.array_equal(host.canvas()[16:128, :], wave0), "wave area untouched at 3 s / 6 s boundaries")

    # ---- editing keystroke redraws locally
    fresh(host)
    select_row(host, 1)
    host.set_time(5000)
    host.pump()
    before = host.canvas()
    host.stats_reset()
    host.inject_key(1)
    host.inject_release(1)
    host.ui_task()
    c.ok(host.busy(), "editing keystroke: first Task chunked (busy)")
    host.pump()
    st = host.stats()
    c.ok(5 <= st["text_calls"] <= 40,
         f"editing keystroke redraws locally ({st['text_calls']} glyphs)")
    c.ok(st["max_task_bytes"] <= budget, "editing keystroke max Task bytes within budget")
    c.ok(st["max_op_bytes"] <= max_call, "editing keystroke max op bytes within limit")
    c.eq(st["full_ops"], 0, "editing keystroke: no full-area op")
    after1 = host.canvas()
    for r in range(15):
        same = np.array_equal(band(before, r), band(after1, r))
        if r in (9, 13):
            c.ok(not same, f"editing keystroke changes row {r}")
        else:
            c.ok(same, f"editing keystroke leaves row {r} untouched")
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 1}, "still editing after first keystroke")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "1", S_UNIT_BPM), "draft shows 1_")
    host.stats_reset()
    host.inject_key(2)
    host.inject_release(2)
    host.ui_task()
    st2 = host.stats()
    c.ok(1 <= st2["text_calls"] <= 8,
         f"second digit redraws only HR row cells ({st2['text_calls']} glyphs)")
    c.eq(st2["full_ops"], 0, "second digit: no full-area op")
    after2 = host.canvas()
    for r in range(15):
        same = np.array_equal(band(after1, r), band(after2, r))
        if r == 9:
            c.ok(not same, "second digit changes HR row")
        else:
            c.ok(same, f"second digit leaves row {r} untouched")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "12", S_UNIT_BPM), "draft shows 12_")
    c.approx(host.lib.shim_get_hr(), 75.0, "unconfirmed draft leaves engine HR value")

    # ---- help page paint within budget and full page painted
    fresh(host)
    host.inject_key(12)
    host.inject_release(12)
    host.stats_reset()
    host.ui_task()
    host.pump()
    st = host.stats()
    c.ok(st["task_calls_with_draw"] >= 10,
         f"help page painted over {st['task_calls_with_draw']} Task calls")
    c.ok(st["max_task_bytes"] <= budget, f"help page max Task bytes {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call, f"help page max op bytes {st['max_op_bytes']} <= {max_call}")
    c.eq(st["full_ops"], 0, "help page: no full-area op")
    c.eq(st["op_px"], help_expected_px(), "help page fully painted within budget")
    return c.result(f"budget {budget} B/Task call and {max_call} B/draw call respected: initial redraw chunked, "
                    "static preview paints once then zero steady SPI, only 6x6 heartbeat fills over time, "
                    f"parameter change repaints full preview, row change {n9 + n10} glyphs chunked, "
                    "no hint rotation, local keystroke redraw, help page within budget")


# ===========================================================================
# 11. Static schematic preview: one-cycle layout, real voltage, hum ripple
# ===========================================================================
SINGLE_SPAN_MS = 800.0 / 0.90               # template stretched over 90 % width
SINGLE_BEAT_MS = 0.05 * SINGLE_SPAN_MS      # 5 % flat left margin
TPL_PEAK_MS = {
    "normal": 115.0 / 360.0 * 1000.0,
    "pvc": 116.0 / 360.0 * 1000.0,
    "lbbb": 115.0 / 360.0 * 1000.0,
    "rbbb": 117.0 / 360.0 * 1000.0,
}
TPL_RANGE = {
    "normal": (-172, 1000),
    "pvc": (-1050, 2366),
    "lbbb": (-670, 1285),
    "rbbb": (-1017, 1106),
}
TAG_CELLS = None  # removed; row 13 shows only the clean contextual hint


def y_of_volts(v):
    """Mirror wave_y_of_volts()/wave_y_of_code() in App/Src/ui.c."""
    code = min(max(int(v * (4095.0 / 3.3) + 0.5), 0), 4095)
    dy = (code * 111 + 2047) // 4095
    return 16 + 111 - dy


def wave_cols(img):
    """(top_y, bottom_y) of WAVE pixels for each preview column rel=0..213."""
    wave = img[16:128, 26:240]
    out = []
    for rel in range(214):
        ys = np.nonzero(wave[:, rel] == WAVE)[0] + 16
        out.append((int(ys.min()), int(ys.max())) if len(ys) else None)
    return out


def baseline_y_for(mn, mx, amp, bias):
    """Screen y of template sample 0 (raw 0) at the p-p centre bias."""
    mid = 0.5 * (mn + mx)
    span = float(mx - mn)
    return y_of_volts(bias + (0.0 - mid) / span * amp)


def check_static_preview(host):
    c = Chk()

    # ---- row 13 shows clean contextual prompt only, never a time window
    for rhythm, hr in (("normal", 15.0), ("normal", 75.0), ("normal", 300.0),
                       ("vt", 75.0), ("lbbb", 75.0), ("rbbb", 75.0),
                       ("bigeminy", 75.0), ("trigeminy", 75.0), ("couplet", 75.0),
                       ("afib", 75.0), ("afib", 300.0)):
        fresh(host, rhythm=rhythm, hr=hr)
        c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM),
             f"row13 hint {rhythm}@{hr}")
        c.ok(not host.peek_row(13).rstrip().endswith("s"),
             f"row13 no time label {rhythm}@{hr}: {host.peek_row(13)!r}")

    # numeric idle prompt fits cleanly on row 13
    fresh(host)
    host.tap(8)
    c.eq(host.state()["sel"], 1, "HR row selected")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM), "HR idle hint")
    c.eq(wide_width(host.peek_row(13)), 30, "row13 visible text spans 30 cells without overlap")

    # ---- the one-cycle schematic is independent of HR for every rhythm
    for rhythm in ("normal", "vt", "lbbb", "rbbb", "bigeminy", "trigeminy",
                   "couplet", "afib"):
        fresh(host, rhythm=rhythm, hr=15.0)
        w15 = host.canvas()[16:128, :].copy()
        fresh(host, rhythm=rhythm, hr=75.0)
        w75 = host.canvas()[16:128, :].copy()
        fresh(host, rhythm=rhythm, hr=300.0)
        w300 = host.canvas()[16:128, :].copy()
        c.ok(np.array_equal(w15, w75) and np.array_equal(w75, w300),
             f"{rhythm}: schematic identical at HR 15/75/300 (decoupled from HR)")

    # ---- single-beat rhythms: one stretched template over 90 % of the width
    single = (("normal", "normal"), ("vt", "pvc"),
              ("lbbb", "lbbb"), ("rbbb", "rbbb"))
    single_width = {}
    for rhythm, tpl in single:
        fresh(host, rhythm=rhythm, hr=75.0, amp=3.0, hum=0.0, bias=1.65)
        img = host.canvas()
        trace_px = int(np.count_nonzero(img[16:128, 26:] == WAVE))
        c.ok(trace_px > 300, f"{rhythm}: trace drawn ({trace_px} px)")
        groups = peak_groups(img, 50)
        c.eq(len(groups), 1, f"{rhythm}: exactly one stretched beat: {groups}")
        if groups:
            ex = expected_peak_x(SINGLE_BEAT_MS, SINGLE_SPAN_MS, TPL_PEAK_MS[tpl])
            c.ok(abs(groups[0][3] - ex) <= 3.0,
                 f"{rhythm}: R peak near x={ex:.1f} (got {groups[0][3]})")
            single_width[rhythm] = groups[0][1] - groups[0][0] + 1
        mn, mx = TPL_RANGE[tpl]
        base_y = baseline_y_for(mn, mx, 3.0, 1.65)
        cs = wave_cols(img)
        c.ok(all(cs[rel] == (base_y, base_y) for rel in range(0, 9)),
             f"{rhythm}: flat 5% left baseline margin (y={base_y})")
        c.ok(all(cs[rel] == (base_y, base_y) for rel in range(205, 214)),
             f"{rhythm}: flat 5% right baseline margin (y={base_y})")
        nonbase = [rel for rel, col in enumerate(cs)
                   if col is not None and col != (base_y, base_y)]
        c.ok(bool(nonbase) and nonbase[0] <= 25 and nonbase[-1] >= 188,
             f"{rhythm}: waveform spans the width (cols {nonbase[0] if nonbase else None}"
             f"..{nonbase[-1] if nonbase else None})")
    c.ok(single_width.get("normal", 99) <= 5,
         f"normal QRS group narrow ({single_width.get('normal')} cols)")
    c.ok(single_width.get("vt", 0) >= 12,
         f"PVC/VT broad complex across stretched width ({single_width.get('vt')} cols)")

    # ---- AMP / BIAS scale and move the real voltage trace
    fresh(host, rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65)
    y_amp3 = min(wave_min_y_by_col(host.canvas()))
    c.ok(20 <= y_amp3 <= 23, f"normal 3.0 Vpp R peak ~3.15 V (top y={y_amp3})")
    w3 = host.canvas()[16:128, 26:].copy()
    host.lib.shim_set_amp(1.0)
    host.pump()
    w1 = host.canvas()[16:128, 26:].copy()
    c.ok(not np.array_equal(w1, w3), "AMP change repaints preview")
    c.ok(peak_groups_follow(host), "AMP 1.0 reduces peak height (peak y 45..75)")
    y_amp1 = min(wave_min_y_by_col(host.canvas()))
    c.ok(y_amp1 > y_amp3 + 20, f"lower AMP moves peak down ({y_amp3} -> {y_amp1})")
    host.lib.shim_set_bias(1.2)
    host.pump()
    c.ok(min(wave_min_y_by_col(host.canvas())) > y_amp1,
         "lower BIAS moves preview downward (larger y)")

    # ---- real rail clipping: flat top/bottom at 0 / 3.3 V, badge consistent
    fresh(host, rhythm="vt", hr=75.0, amp=3.0, hum=0.0, bias=2.5)
    img = host.canvas()
    top_px = int(np.count_nonzero(img[16, 26:240] == WAVE))
    c.ok(host.clipping() == 1, "VT bias 2.5 amp 3.0 clip flag set")
    c.ok(top_px >= 10, f"top rail clipped flat at 3.3 V ({top_px} px on y=16)")
    c.ok(int(np.count_nonzero(img[127, 26:240] == WAVE)) == 0,
         "no bottom clipping for high bias")
    c.eq(host.peek_row(0), header_row(True, True), "header 削顶 with top clipping")
    fresh(host, rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=0.8)
    img = host.canvas()
    bot_px = int(np.count_nonzero(img[127, 26:240] == WAVE))
    c.ok(host.clipping() == 1, "normal bias 0.8 amp 3.0 clip flag set")
    c.ok(bot_px >= 100, f"bottom rail clipped flat at 0 V ({bot_px} px on y=127)")
    c.ok(int(np.count_nonzero(img[16, 26:240] == WAVE)) == 0,
         "no top clipping for low bias")

    # ---- HUM > 0: fixed 18-cycle sine ripple, exact HUM Vpp, never a block
    fresh(host, rhythm="normal", hr=75.0, amp=0.1, hum=0.0, bias=1.65)
    px_no_hum = int(np.count_nonzero(host.canvas()[16:128, 26:] == WAVE))
    host.lib.shim_set_hum(2.0)
    host.pump()
    img = host.canvas()
    cs = wave_cols(img)
    centers = [0.5 * (a + b) for a, b in cs]
    base_y = baseline_y_for(*TPL_RANGE["normal"], 0.1, 1.65)
    crests = [i for i in range(2, 212)
              if centers[i] < centers[i - 1] and centers[i] <= centers[i + 1]
              and centers[i] < base_y - 5.0]
    c.eq(len(crests), 18, f"HUM 2.0 Vpp shows 18 ripple crests across the width: {len(crests)}")
    if len(crests) >= 2:
        gaps = np.diff(crests)
        c.ok(int(gaps.min()) >= 10 and int(gaps.max()) <= 14,
             f"ripple period ~12 px (gaps {gaps.tolist()[:6]}...)")
    hum_px_per_v = 111.0 / 3.3
    pp_px = max(centers) - min(centers)
    c.ok(abs(pp_px - 2.0 * hum_px_per_v) <= 3.0,
         f"HUM 2.0 Vpp ripple p-p {pp_px:.1f} px vs {2.0 * hum_px_per_v:.1f} px")
    px_hum = int(np.count_nonzero(img[16:128, 26:] == WAVE))
    c.ok(px_hum > px_no_hum and px_hum < 4000,
         f"HUM ripple is a visible wave, not a solid block ({px_no_hum} -> {px_hum} px)")

    fresh(host, rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65)
    px_plain = int(np.count_nonzero(host.canvas()[16:128, 26:] == WAVE))
    host.lib.shim_set_hum(0.5)
    host.pump()
    img = host.canvas()
    px_r = int(np.count_nonzero(img[16:128, 26:] == WAVE))
    c.ok(px_r > px_plain and px_r < 2500,
         f"normal 3.0 Vpp + HUM 0.5 Vpp stays a thin wavy trace ({px_plain} -> {px_r} px)")

    # HUM pushes a 3.0 Vpp beat over both rails: flat cap + 削顶 badge agree
    fresh(host, rhythm="bigeminy", hr=75.0, amp=3.0, hum=0.5, bias=1.65, ci=400.0)
    img = host.canvas()
    top_r = int(np.count_nonzero(img[16, 26:240] == WAVE))
    bot_r = int(np.count_nonzero(img[127, 26:240] == WAVE))
    px_b = int(np.count_nonzero(img[16:128, 26:] == WAVE))
    c.ok(host.clipping() == 1, "bigeminy 3.0 Vpp + HUM 0.5 Vpp clip flag set")
    c.eq(host.peek_row(0), header_row(True, True), "header 削顶 with HUM rail clipping")
    c.ok(top_r > 0 and bot_r > 0,
         f"bigeminy + HUM 0.5 Vpp clips top and bottom rails flat (top {top_r}, bottom {bot_r} px)")
    c.ok(px_b > 800 and px_b < 2500,
         f"bigeminy + HUM stays a wavy trace, not a solid block ({px_b} px)")

    # ---- fixed combination rhythms: one complete pattern cycle each
    # bigeminy: N@50 ms, V@550 ms, pause to 2000 ms
    fresh(host, rhythm="bigeminy", hr=75.0, amp=3.0, hum=0.0, bias=1.65, ci=400.0)
    img = host.canvas()
    groups = peak_groups(img, 75)
    c.eq(len(groups), 2, f"bigeminy one N + one V cycle: {groups}")
    if len(groups) == 2:
        exn = expected_peak_x(50.0, 2000.0, TPL_PEAK_MS["normal"])
        exv = expected_peak_x(550.0, 2000.0, TPL_PEAK_MS["pvc"])
        c.ok(abs(groups[0][3] - exn) <= 3.0,
             f"bigeminy N peak near x={exn:.1f} (got {groups[0][3]})")
        c.ok(abs(groups[1][3] - exv) <= 3.0,
             f"bigeminy V peak near x={exv:.1f} (got {groups[1][3]})")
        c.ok(groups[0][2] >= 45, f"bigeminy N peak moderate height (y={groups[0][2]})")
        c.ok(groups[1][2] < 30, f"bigeminy PVC tall (y={groups[1][2]})")
        c.ok(groups[1][1] - groups[1][0] + 1 >= 5, "bigeminy PVC broad")
    cs = wave_cols(img)
    base_y = baseline_y_for(-1050, 2366, 3.0, 1.65)
    c.ok(all(cs[rel] == (base_y, base_y) for rel in range(150, 214)),
         f"bigeminy compensatory pause flat to right edge (y={base_y})")
    big_ci400 = host.canvas()[16:128, 26:].copy()
    host.lib.shim_set_ci(200.0)
    host.pump()
    c.ok(np.array_equal(host.canvas()[16:128, 26:], big_ci400),
         "bigeminy schematic ignores CI (fixed one-cycle illustration)")

    # trigeminy: N@50, N@850, V@1350 ms, pause to 2600 ms
    fresh(host, rhythm="trigeminy", hr=75.0, amp=3.0, hum=0.0, bias=1.65, ci=400.0)
    img = host.canvas()
    groups = peak_groups(img, 75)
    c.eq(len(groups), 3, f"trigeminy one N,N,V cycle: {groups}")
    if len(groups) == 3:
        for g, beat, tpl in zip(groups, (50.0, 850.0, 1350.0),
                                ("normal", "normal", "pvc")):
            ex = expected_peak_x(beat, 2600.0, TPL_PEAK_MS[tpl])
            c.ok(abs(g[3] - ex) <= 3.0,
                 f"trigeminy beat @{beat} ms near x={ex:.1f} (got {g[3]})")
        c.ok(groups[0][2] >= 45 and groups[1][2] >= 45, "trigeminy two N peaks moderate")
        c.ok(groups[2][2] < 30, f"trigeminy V tall (y={groups[2][2]})")
    cs = wave_cols(img)
    base_y = baseline_y_for(-1050, 2366, 3.0, 1.65)
    c.ok(all(cs[rel] == (base_y, base_y) for rel in range(182, 214)),
         f"trigeminy pause after V flat to right edge (y={base_y})")

    # couplet: N@50, N@800, V@1250, V@1700 ms, pause to 3200 ms
    fresh(host, rhythm="couplet", hr=75.0, amp=3.0, hum=0.0, bias=1.65, ci=400.0)
    img = host.canvas()
    groups = peak_groups(img, 75)
    c.eq(len(groups), 4, f"couplet one N,N,V,V cycle: {groups}")
    if len(groups) == 4:
        for g, beat, tpl in zip(groups, (50.0, 800.0, 1250.0, 1700.0),
                                ("normal", "normal", "pvc", "pvc")):
            ex = expected_peak_x(beat, 3200.0, TPL_PEAK_MS[tpl])
            c.ok(abs(g[3] - ex) <= 3.0,
                 f"couplet beat @{beat} ms near x={ex:.1f} (got {g[3]})")
        c.ok(groups[0][2] >= 45 and groups[1][2] >= 45, "couplet two N peaks moderate")
        c.ok(groups[2][2] < 30 and groups[3][2] < 30, "couplet two V peaks tall")
    cs = wave_cols(img)
    base_y = baseline_y_for(-1050, 2366, 3.0, 1.65)
    c.ok(all(cs[rel] == (base_y, base_y) for rel in range(175, 214)),
         f"couplet pause after V,V flat to right edge (y={base_y})")

    # afib: three N beats at clearly uneven spacing in a 2.4 s illustration
    fresh(host, rhythm="afib", hr=75.0, amp=3.0, hum=0.0, bias=1.65)
    img = host.canvas()
    groups = peak_groups(img, 50)
    c.eq(len(groups), 3, f"afib schematic shows 3 beats: {groups}")
    if len(groups) == 3:
        for g, beat in zip(groups, (50.0, 550.0, 1450.0)):
            ex = expected_peak_x(beat, 2400.0, TPL_PEAK_MS["normal"])
            c.ok(abs(g[3] - ex) <= 3.0,
                 f"afib beat @{beat} ms near x={ex:.1f} (got {g[3]})")
        gaps = [groups[1][3] - groups[0][3], groups[2][3] - groups[1][3]]
        want_gaps = [500.0 / 2400.0 * 214.0, 900.0 / 2400.0 * 214.0]
        for i in range(2):
            c.ok(abs(gaps[i] - want_gaps[i]) <= 4.0,
                 f"afib R-R gap {i} ~{want_gaps[i]:.1f} cols (got {gaps[i]:.1f})")
        c.ok(max(gaps) - min(gaps) > 15.0,
             f"afib R-R visibly irregular (gaps {gaps})")

    # rhythm change normal -> bigeminy via UI digit key repaints
    fresh(host)
    normal_wave = host.canvas()[16:128, 26:].copy()
    host.tap(2)                    # rhythm 2 bigeminy
    c.eq(host.lib.shim_get_rhythm(), 1, "KEY2 selects bigeminy")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM), "bigeminy row13 tag")
    c.ok(not np.array_equal(host.canvas()[16:128, 26:], normal_wave), "rhythm change repaints preview")

    # ---- OUT OFF: flat horizontal line at current bias, hum/ecg ignored
    for bias, want_y in ((0.5, 110), (1.65, 72), (3.0, 26)):
        host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=1.0, bias=bias)
        host.lib.shim_set_running(0)
        host.ui_init()
        host.pump()
        img = host.canvas()
        wave = img[16:128, 26:240]
        ys = np.argwhere(wave == WAVE)
        c.eq(len(ys), 214, f"OUT OFF bias {bias}: 214-px flat line")
        rows_present = sorted(set(int(y) + 16 for y in ys[:, 0]))
        c.eq(len(rows_present), 1, f"OUT OFF bias {bias}: single horizontal row")
        c.ok(abs(rows_present[0] - want_y) <= 1,
             f"OUT OFF bias {bias}: line at y~{want_y} (got {rows_present})")
        all_cols = all(np.any(wave[:, rel] == WAVE) for rel in range(214))
        c.ok(all_cols, f"OUT OFF bias {bias}: line spans every column x=26..239")
        c.ok(int(np.count_nonzero(wave == GRID)) > 800, f"OUT OFF bias {bias}: grid still visible")
        c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM), f"OUT OFF bias {bias}: row13 示意")
        c.eq(hb_pixel(img), HB_OFF, f"OUT OFF bias {bias}: heartbeat dark red")
        c.eq(host.peek_row(0), header_row(False, True), f"OUT OFF bias {bias}: header 输出:关 + 削顶 (amp3+hum1)")
        c.eq(host.seg_value(), SEG_BLANK, f"OUT OFF bias {bias}: 7-seg blank")
    # turning output back on restores the ECG trace and repaints
    host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65)
    host.lib.shim_set_running(0)
    host.ui_init()
    host.pump()
    flat = host.canvas()[16:128, 26:].copy()
    host.lib.shim_set_running(1)
    host.pump()
    on_img = host.canvas()
    c.ok(not np.array_equal(on_img[16:128, 26:], flat), "RUN 0->1 repaints preview")
    c.ok(int(np.count_nonzero(on_img[16:128, 26:] == WAVE)) > 300, "RUN 1 restores ECG trace")
    c.eq(hb_pixel(on_img), ON, "RUN 1 heartbeat bright")

    # ---- heartbeat: 6x6 dot blinks at effective HR while running
    fresh(host)
    img = host.canvas()
    c.eq(hb_pixel(img), ON, "heartbeat bright in first 160 ms at t=0")
    c.eq(int(np.count_nonzero(img[HB_Y0:HB_Y0 + HB_SIZE, HB_X0:HB_X0 + HB_SIZE] == ON)),
         36, "heartbeat is a 6x6 solid block")
    c.eq(int(np.count_nonzero(img[HB_Y0 - 1:HB_Y0 + HB_SIZE + 1, HB_X0 - 1:HB_X0 + HB_SIZE + 1] == ON)),
         36, "nothing else ON-coloured in heartbeat neighbourhood")
    wave_hb0 = img[16:128, :].copy()
    for t, want in ((0, ON), (100, ON), (159, ON), (160, HB_DIM),
                    (500, HB_DIM), (799, HB_DIM), (800, ON), (960, HB_DIM), (1600, ON)):
        host.set_time(t)
        host.stats_reset()
        host.ui_task()
        c.eq(hb_pixel(host.canvas()), want, f"heartbeat 75 bpm at {t} ms")
        st = host.stats()
        c.ok(st["op_calls"] <= 1, f"heartbeat at {t} ms: at most one fill op")
        if st["op_calls"] == 1:
            c.eq(st["op_px"], 36, f"heartbeat flip at {t} ms is one 6x6 fill")
    c.ok(np.array_equal(host.canvas()[16:128, :], wave_hb0),
         "heartbeat blinking never touches waveform area")

    fresh(host, hr=120.0)
    for t, want in ((0, ON), (159, ON), (160, HB_DIM), (499, HB_DIM),
                    (500, ON), (659, ON), (660, HB_DIM)):
        host.set_time(t)
        host.ui_task()
        c.eq(hb_pixel(host.canvas()), want, f"heartbeat 120 bpm (period 500 ms) at {t} ms")

    fresh(host, rhythm="rbbb", hr=75.0)
    c.eq(host.seg_value(), 75, "rbbb HR 75 for heartbeat period")
    for t, want in ((0, ON), (159, ON), (160, HB_DIM), (799, HB_DIM), (800, ON)):
        host.set_time(t)
        host.ui_task()
        c.eq(hb_pixel(host.canvas()), want, f"heartbeat rbbb HR 75 (period 800 ms) at {t} ms")

    fresh(host)
    host.lib.shim_set_running(0)
    host.pump()
    c.eq(hb_pixel(host.canvas()), HB_OFF, "heartbeat dark red when output off")
    host.stats_reset()
    for t in (160, 500, 800, 1600):
        host.set_time(t)
        host.ui_task()
        c.eq(hb_pixel(host.canvas()), HB_OFF, f"heartbeat off stays dark red at {t} ms")
    c.eq(host.stats()["op_calls"], 0, "output-off heartbeat never redraws")
    host.lib.shim_set_running(1)
    host.pump()
    c.eq(hb_pixel(host.canvas()), ON, "heartbeat returns bright after output on at t=1600 ms (phase 0)")

    return c.result("one-cycle schematic decoupled from HR (identical at 15/75/300 bpm); row13 示意 tag; "
                    "single-beat templates stretched over 90 % width; bigeminy/trigeminy/couplet/afib fixed "
                    "cycles with pauses and irregular gaps; AMP/BIAS real voltage scaling, flat rail clipping "
                    "with 削顶 badge; HUM fixed 18-cycle ripple with exact Vpp; OUT OFF bias line; heartbeat blink")

def peak_groups_follow(host) -> bool:
    img = host.canvas()
    mins = wave_min_y_by_col(img)
    # amp 1.0 with bias 1.65 -> R peak around 1.65 + 0.5*1.0 = 2.15 V => y ~ 55
    return 45 <= min(mins) <= 75


# ===========================================================================
# 12. ARB playback page: black screen, dim centered lines, any-key exit
# ===========================================================================
def centered_row_cells(text: str):
    w = wide_width(text)
    col = (30 - w) // 2 if w < 30 else 0
    cells = [" "] * 30
    _place_cells(cells, col, text)
    return [WIDE_CONT if c is None else ord(c) for c in cells]


def centered_row_text(text: str) -> str:
    cells = centered_row_cells(text)
    return "".join(chr(cp) for cp in cells if cp != WIDE_CONT)


def arb_samples(n: int = 64):
    return [(i * 61 + 7) % 4096 for i in range(n)]


def fmt_fs(fs: float) -> str:
    t = int(fs * 10 + 0.5)
    return f"{t // 10}.{t % 10}"


def ui_proto_init(host):
    host.proto_init()
    host.capture_reset()
    host.lib.shim_proto_pump()
    host.capture_reset()


def load_arb_via_protocol(host, samples, fs: float = 2000.0):
    n = len(samples)
    r = host.command(f"ARB BEGIN {n} {fs:g}")
    want = f"OK arb begin len={n} fs={fmt_fs(fs)}"
    if r != want:
        raise RuntimeError(f"ARB BEGIN reply {r!r}, want {want!r}")
    written = 0
    for pos in range(0, n, 48):
        batch = samples[pos:pos + 48]
        hx = "".join(f"{v:03X}" for v in batch)
        r = host.command(f"ARB DATA {hx}")
        written += len(batch)
        want = f"OK arb rx={written}/{n}"
        if r != want:
            raise RuntimeError(f"ARB DATA reply {r!r}, want {want!r}")
    r = host.command("ARB END")
    want = f"OK arb active=1 len={n} fs={fmt_fs(fs)}"
    if r != want:
        raise RuntimeError(f"ARB END reply {r!r}, want {want!r}")
    return r


def validate_arb_canvas(c: Chk, img: np.ndarray, label: str):
    c.eq(img.shape, (240, 240), f"{label}: canvas 240x240")
    c.eq(colors_in(img), {BG, ARB_TEXT}, f"{label}: only black bg + dim grey text")
    for r in range(15):
        b = band(img, r)
        if r in (6, 8):
            c.ok(int(np.count_nonzero(b == ARB_TEXT)) > 100,
                 f"{label}: row {r} dim grey ink present")
            c.ok(int(np.count_nonzero(b == BG)) > 3000,
                 f"{label}: row {r} black background")
        else:
            c.eq(int(np.count_nonzero(b != BG)), 0, f"{label}: row {r} pure black")
    row6 = band(img, 6)
    row8 = band(img, 8)
    c.eq(int(np.count_nonzero(row6[:, :56] != BG)), 0,
         f"{label}: row 6 left 56 px margin black (8 wide glyphs centered)")
    c.eq(int(np.count_nonzero(row6[:, 184:] != BG)), 0,
         f"{label}: row 6 right 56 px margin black")
    c.eq(int(np.count_nonzero(row8[:, :72] != BG)), 0,
         f"{label}: row 8 left 72 px margin black (6 wide glyphs centered)")
    c.eq(int(np.count_nonzero(row8[:, 168:] != BG)), 0,
         f"{label}: row 8 right 72 px margin black")


def check_arb_page(host):
    c = Chk()
    budget = host.budget_bytes()
    max_call = host.max_call_bytes()
    samples = arb_samples(64)

    # ---- entering ARB via USB ARB END: auto page switch, black screen ----
    fresh(host)
    ui_proto_init(host)
    c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, "main before ARB")
    load_arb_via_protocol(host, samples, 2000.0)
    c.eq(host.arb_active(), 1, "engine ARB active after protocol END")
    host.stats_reset()
    host.pump()
    c.eq(host.state(), {"page": "arb", "sel": 0, "editing": 0},
         "ARB END auto-switches to page=arb")
    c.eq(host.command("UI"), "OK ui page=arb sel=0 editing=0 run=1 clip=0",
         "protocol UI reports page=arb")
    c.eq(host.command("GET"),
         "OK run=1 amp=3.00 hum=0.00 hr=75.0 rhythm=normal stream=0 "
         "amp_unit=Vpp bias=1.65 ci=400 arb=1",
         "GET has trailing arb=1 while playing")
    c.eq(host.seg_value(), SEG_BLANK, "7-seg blank in ARB mode")

    # every cell of all 15 rows painted (full 240x240), within budget
    st = host.stats()
    c.eq(st["op_px"], 240 * 240,
         f"ARB page painted full 240x240 ({st['op_px']} px)")
    c.eq(st["op_bytes"], 2 * 240 * 240, "ARB page op bytes = full screen")
    c.eq(st["full_ops"], 0, "ARB page no full-area op")
    c.ok(st["max_task_bytes"] <= budget,
         f"ARB page max Task bytes {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call,
         f"ARB page max op bytes {st['max_op_bytes']} <= {max_call}")
    c.ok(st["max_op_px"] <= 256, f"ARB page max op px {st['max_op_px']} <= 256")
    c.ok(st["task_calls_with_draw"] >= 10,
         f"ARB page chunked over {st['task_calls_with_draw']} Task calls")

    img = host.canvas()
    validate_arb_canvas(c, img, "arb page")
    c.eq(host.peek_cells(6), centered_row_cells(S_ARB_PLAYING),
         "row 6 centered 自定义波形播放中 cells")
    c.eq(host.peek_row(6), centered_row_text(S_ARB_PLAYING), "row 6 text")
    c.eq(host.peek_cells(8), centered_row_cells(S_ARB_RETURN),
         "row 8 centered 按任意键返回 cells")
    c.eq(host.peek_row(8), centered_row_text(S_ARB_RETURN), "row 8 text")
    c.eq(wide_width(S_ARB_PLAYING), 16, "自定义波形播放中 is 16 cells wide")
    c.eq(wide_width(S_ARB_RETURN), 12, "按任意键返回 is 12 cells wide")
    for r in range(15):
        if r not in (6, 8):
            c.eq(host.peek_cells(r), [32] * 30, f"row {r} all blank cells")
        check_wide_markers(c, r, host.peek_cells(r), f"arb row {r}")
    c.eq(host.peek_cells(6)[7], ord("自"), "row 6 starts at col 7 (centered)")
    c.eq(host.peek_cells(8)[9], ord("按"), "row 8 starts at col 9 (centered)")

    # steady state: zero SPI, no heartbeat, seg blank across heartbeat periods
    host.stats_reset()
    base = host.canvas().copy()
    seg_before = host.seg_value()
    for t in range(0, 2001, 13):
        host.set_time(t)
        host.ui_task()
    st = host.stats()
    c.eq(st["op_calls"], 0, "ARB steady: zero paint ops (no waveform/heartbeat SPI)")
    c.eq(st["text_calls"], 0, "ARB steady: zero text redraws")
    c.eq(st["op_bytes"], 0, "ARB steady: zero paint bytes")
    c.eq(host.seg_value(), SEG_BLANK, "7-seg stays blank through ARB playback")
    c.eq(host.seg_value(), seg_before, "7-seg value constant blank")
    c.ok(np.array_equal(host.canvas(), base), "ARB steady canvas byte-identical")
    c.eq(host.state()["page"], "arb", "stays on ARB page while playing")

    # ---- ARB entry cancels draft, long-press-16 timer and auto-repeat ----
    fresh(host)
    host.tap(8)                 # sel 1 HR
    host.tap(1)                 # draft "1"
    host.set_time(1000)
    host.inject_key(16)         # hold 16 while draft is open
    host.ui_task()
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 1},
         "draft open and 16 held on main before ARB")
    c.eq(host.peek_row(13), row13_text_for(S_HOLD_RESET + " [    ]"),
         "16 long-press progress shown before ARB")
    host.arb_load(samples, 2000.0)
    host.set_time(1500)
    host.pump()
    c.eq(host.state(), {"page": "arb", "sel": 1, "editing": 0},
         "ARB entry switches page and cancels numeric draft")
    c.eq(host.seg_value(), SEG_BLANK, "seg blank after ARB entry")
    host.set_time(9000)         # far beyond the 2 s long press
    host.ui_task()
    c.eq(host.lib.shim_is_running(), 1,
         "long-press 16 timer cancelled on ARB entry")
    c.approx(host.lib.shim_get_amp(), 3.0,
             "long press did not restore defaults while on ARB page")
    host.inject_release(16)
    host.ui_task()
    c.eq(host.lib.shim_is_running(), 1, "16 release on ARB page has no side effect")
    c.eq(host.state()["page"], "arb", "16 release keeps ARB page")

    fresh(host)
    select_row(host, 2)         # AMP
    host.set_time(0)
    host.inject_key(KEY_PLUS)   # step now, auto-repeat at 400 ms
    host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.05, "AMP plus press before ARB")
    host.arb_load(samples, 2000.0)
    host.set_time(1000)
    host.pump()
    c.eq(host.state()["page"], "arb", "ARB page entered while plus held")
    for t in (1000, 1500, 3000):
        host.set_time(t)
        host.ui_task()
    c.approx(host.lib.shim_get_amp(), 3.05, "auto-repeat cancelled by ARB entry")
    host.inject_release(KEY_PLUS)
    host.ui_task()

    # ---- any key press 1..18 on ARB page stops ARB and returns to main ----
    for key in range(1, 19):
        host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65,
                       ci=400.0, stream=0)
        host.ui_init()
        host.pump()
        host.tap(8)
        host.tap(8)             # sel 2 AMP
        c.eq(host.state(), {"page": "main", "sel": 2, "editing": 0},
             f"key {key}: main sel 2 setup")
        host.arb_load(samples, 2000.0)
        host.pump()
        c.eq(host.state()["page"], "arb", f"key {key}: ARB page before press")
        host.inject_key(key)
        host.ui_task()
        c.eq(host.state()["page"], "main", f"key {key}: press on ARB returns to main")
        c.eq(host.state()["sel"], 2, f"key {key}: sel preserved")
        c.eq(host.state()["editing"], 0, f"key {key}: key consumed, no editing")
        c.eq(host.arb_active(), 0, f"key {key}: EcgEngine_ArbStop called")
        c.eq(host.arb_len(), 0, f"key {key}: ARB state cleared")
        c.approx(host.lib.shim_get_amp(), 3.0, f"key {key}: AMP untouched")
        c.eq(host.lib.shim_get_rhythm(), 0, f"key {key}: rhythm untouched")
        c.eq(host.lib.shim_is_running(), 1, f"key {key}: run untouched")
        host.inject_release(key)
        host.pump()
        c.eq(host.state(), {"page": "main", "sel": 2, "editing": 0},
             f"key {key}: release after return has no side effect")
        c.eq(host.lib.shim_is_running(), 1, f"key {key}: run unchanged after release")
        c.approx(host.lib.shim_get_amp(), 3.0, f"key {key}: AMP unchanged after release")
        c.ok(not host.busy(), f"key {key}: main page fully redrawn")
        img = host.canvas()
        c.eq(hb_pixel(img), ON, f"key {key}: heartbeat restored bright on main")
        c.eq(host.seg_value(), 75, f"key {key}: 7-seg restored to HR 75")
        c.eq(int(np.count_nonzero(img == ARB_TEXT)), 0,
             f"key {key}: ARB text cleared from canvas")
        c.ok(int(np.count_nonzero(img[16:128, 26:] == WAVE)) > 300,
             f"key {key}: static waveform repainted")
        c.ok(int(np.count_nonzero(img[16:128, 0:26] == SCALE)) > 100,
             f"key {key}: scale labels repainted")
        c.eq(host.peek_row(0), header_row(True, False), f"key {key}: header restored")
        c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM),
             f"key {key}: row 13 hint restored for sel 2")
        c.eq(host.peek_row(14), line_row(S_FOOTER), f"key {key}: footer restored")

    # ---- external ARB STOP restores main page, waveform, 7-seg, heartbeat ----
    fresh(host)
    ui_proto_init(host)
    host.tap(8)                 # sel 1
    load_arb_via_protocol(host, samples, 2000.0)
    host.pump()
    c.eq(host.state()["page"], "arb", "ARB page before external STOP")
    c.eq(host.command("UI"), "OK ui page=arb sel=1 editing=0 run=1 clip=0",
         "protocol UI page=arb before STOP")
    c.eq(host.command("ARB STOP"), "OK arb active=0", "protocol ARB STOP reply")
    c.eq(host.arb_active(), 0, "engine ARB stopped by ARB STOP")
    host.stats_reset()
    host.pump()
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 0},
         "external ARB STOP auto returns to main page")
    c.eq(host.command("UI"), "OK ui page=main sel=1 editing=0 run=1 clip=0",
         "protocol UI page=main after STOP")
    c.eq(host.command("GET"),
         "OK run=1 amp=3.00 hum=0.00 hr=75.0 rhythm=normal stream=0 "
         "amp_unit=Vpp bias=1.65 ci=400 arb=0",
         "GET arb=0 after STOP")
    img = host.canvas()
    c.ok(not host.busy(), "main fully redrawn after external STOP")
    c.eq(hb_pixel(img), ON, "heartbeat restored after external STOP")
    c.eq(host.seg_value(), 75, "7-seg restored to 75 after external STOP")
    c.eq(int(np.count_nonzero(img == ARB_TEXT)), 0,
         "ARB dim text cleared after external STOP")
    c.ok(int(np.count_nonzero(img[16:128, 26:] == WAVE)) > 300,
         "waveform repainted after external STOP")
    c.ok(int(np.count_nonzero(img[16:128, 0:26] == SCALE)) > 100,
         "scale labels repainted after external STOP")
    c.eq(host.peek_row(0), header_row(True, False), "header restored after STOP")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_NUM), "row 13 hint restored after STOP")
    c.eq(host.peek_row(14), line_row(S_FOOTER), "footer restored after STOP")

    # ---- ARB END while the help page is open also switches to ARB page ----
    fresh(host)
    host.tap(12)
    host.pump()
    c.eq(host.state()["page"], "help", "help page open before ARB END")
    host.arb_load(samples, 2000.0)
    host.pump()
    c.eq(host.state()["page"], "arb", "ARB END switches from help to ARB page")
    validate_arb_canvas(c, host.canvas(), "arb page from help")

    return c.result("ARB page: USB ARB END auto-switches to page=arb, full 240x240 black screen "
                    "with only dim centered 自定义波形播放中 (row 6) / 按任意键返回 (row 8), "
                    "7-seg blank, zero steady SPI; draft/long-press/repeat cancelled on entry; "
                    "any key 1..18 calls EcgEngine_ArbStop and cleanly restores main; "
                    "external ARB STOP restores main; UI reports page=arb")


# ===========================================================================
# 13. Snapshots (7 PNGs) and their pixel content
# ===========================================================================
def _write_snapshot(host, path, canvas):
    hostlib.write_png(path, hostlib.rgb565_to_rgb888(canvas))


def render_main_normal(host, path):
    host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65)
    host.ui_init()
    host.pump()
    img = host.canvas()
    _write_snapshot(host, path, img)
    return img


def render_main_input_hr(host, path):
    host.configure()
    host.ui_init()
    host.pump()
    host.tap(8)                 # select HR row
    host.tap(1)
    host.tap(2)
    host.tap(14)                # "120", not confirmed
    img = host.canvas()
    _write_snapshot(host, path, img)
    return img


def render_main_clip_hum(host, path):
    host.configure(rhythm="bigeminy", hr=75.0, amp=3.0, hum=0.5, bias=1.65, ci=400.0)
    host.ui_init()
    host.pump()
    img = host.canvas()
    _write_snapshot(host, path, img)
    return img


def render_main_off(host, path):
    host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65)
    host.lib.shim_set_running(0)
    host.ui_init()
    host.pump()
    img = host.canvas()
    _write_snapshot(host, path, img)
    return img


def render_main_bigeminy(host, path):
    host.configure(rhythm="bigeminy", hr=75.0, amp=3.0, hum=0.0, bias=1.65, ci=400.0)
    host.ui_init()
    host.pump()
    img = host.canvas()
    _write_snapshot(host, path, img)
    return img


def render_help_keypad(host, path):
    host.configure()
    host.ui_init()
    host.pump()
    host.tap(12)
    host.pump()
    img = host.canvas()
    _write_snapshot(host, path, img)
    return img


def render_arb_playing(host, path):
    host.configure()
    host.ui_init()
    host.pump()
    host.arb_load(arb_samples(64), 2000.0)
    host.pump()
    img = host.canvas()
    _write_snapshot(host, path, img)
    return img


def check_snapshots(host):
    c = Chk()

    def main_common(img, name, sel_row, run=True, clip=False, sel_white_min=3000):
        c.eq(img.shape, (240, 240), f"{name}: canvas 240x240")
        c.ok(int(np.count_nonzero(img != 0)) > 5000,
             f"{name}: canvas painted ({int(np.count_nonzero(img != 0))} non-black px)")
        hdr = band(img, 0)
        foot = band(img, 14)
        hdr_min = 2500 if clip else 3000   # the clip chip covers cols 26..29
        c.ok(int(np.count_nonzero(hdr == HDR_BG)) > hdr_min, f"{name}: header bg COL_HDR_BG")
        c.ok(int(np.count_nonzero(foot == FOOT_BG)) > 3000, f"{name}: footer bg COL_FOOT_BG")
        c.ok(colors_in(foot) <= {FOOT_BG, FOOT_FG}, f"{name}: footer colours")
        sel_band = band(img, sel_row)
        c.ok(int(np.count_nonzero(sel_band == SEL_BG)) > sel_white_min,
             f"{name}: selected row {sel_row} white bg")
        c.ok(int(np.count_nonzero(sel_band == SEL_FG)) > 30,
             f"{name}: selected row {sel_row} black text")
        scale = img[16:128, 0:26]
        c.eq(int(np.count_nonzero(scale == WAVE)), 0, f"{name}: no WAVE_COLOR in scale area x<26")
        c.eq(int(np.count_nonzero(scale == GRID)), 0, f"{name}: no GRID in scale area x<26")
        c.ok(int(np.count_nonzero(scale == SCALE)) > 100, f"{name}: scale labels in x<26")
        c.eq(int(np.count_nonzero(scale == AXIS)), 112, f"{name}: axis x=25 in scale area")
        wave = img[16:128, 26:240]
        c.ok(int(np.count_nonzero(wave == GRID)) > 800, f"{name}: grid pixels in wave area")

    # ---- main_normal.png
    img = render_main_normal(host, SNAP_DIR / "main_normal.png")
    main_common(img, "main_normal", 8, run=True, clip=False)
    c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, "main_normal state sel 0")
    c.eq(host.peek_row(0), header_row(True, False), "main_normal header text")
    c.eq(host.peek_row(8), rhythm_row(0), "main_normal row8 心电节律")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "75 次/分"), "main_normal row9 HR")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "3.00 Vpp"), "main_normal row10 AMP")
    c.eq(host.peek_row(11), param_row(S_LBL_BIAS, "1.65 V"), "main_normal row11 BIAS")
    c.eq(host.peek_row(12), param_row(S_LBL_HUM, "0.00 Vpp"), "main_normal row12 HUM")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM), "main_normal row13 hint")
    c.eq(host.peek_row(14), line_row(S_FOOTER), "main_normal row14 footer")
    c.eq(host.seg_value(), 75, "main_normal 7-seg 75")
    c.eq(colors_in(band(img, 8)), {SEL_BG, SEL_FG}, "main_normal row8 white selected")
    c.eq(colors_in(band(img, 0)), {HDR_BG, TEXT, ON}, "main_normal header colours")
    c.eq(hb_pixel(img), ON, "main_normal heartbeat bright at t=0")
    c.eq(int(np.count_nonzero(img == CLIP_BG)), 0, "main_normal: no clip chip")
    normal_px = int(np.count_nonzero(img[16:128, 26:] == WAVE))
    c.ok(300 < normal_px < 1500, f"main_normal: thin green trace ({normal_px} px)")
    ngroups = peak_groups(img, 50)
    c.eq(len(ngroups), 1, f"main_normal: one stretched beat in the schematic: {ngroups}")
    if ngroups:
        ex = expected_peak_x(SINGLE_BEAT_MS, SINGLE_SPAN_MS, TPL_PEAK_MS["normal"])
        c.ok(abs(ngroups[0][3] - ex) <= 3.0,
             f"main_normal: R peak near x={ex:.1f} (got {ngroups[0][3]})")

    # ---- main_input_hr.png
    img = render_main_input_hr(host, SNAP_DIR / "main_input_hr.png")
    main_common(img, "main_input_hr", 9, run=True, clip=False, sel_white_min=1500)
    c.eq(host.state(), {"page": "main", "sel": 1, "editing": 1}, "main_input_hr state editing")
    c.eq(host.peek_row(9), edit_row(S_LBL_HR, "120", S_UNIT_BPM), "main_input_hr row9 120_ 次/分")
    c.eq(host.peek_row(13), row13_text_for(S_INPUT_HINT + " 15-300"), "main_input_hr editing hint")
    row9 = band(img, 9)
    c.ok(int(np.count_nonzero(row9 == INPUT_BG)) > 400, "main_input_hr: amber input box in HR row")
    c.ok(int(np.count_nonzero(row9 == INPUT_FG)) > 30, "main_input_hr: black text in amber box")
    c.eq(colors_in(row9), {SEL_BG, SEL_FG, INPUT_BG, INPUT_FG}, "main_input_hr: row9 colours")
    c.eq(colors_in(band(img, 0)), {HDR_BG, TEXT, ON}, "main_input_hr header colours")
    c.eq(colors_in(band(img, 8)), {BG, LABEL, TEXT}, "main_input_hr row8 unselected normal")
    c.ok(int(np.count_nonzero(img[16:128, 26:] == WAVE)) > 300, "main_input_hr: green trace")

    # ---- main_clip_hum.png (bigeminy N+V cycle + 3.00 Vpp + HUM 0.50 Vpp clip)
    img = render_main_clip_hum(host, SNAP_DIR / "main_clip_hum.png")
    main_common(img, "main_clip_hum", 8, run=True, clip=True)
    c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, "main_clip_hum state")
    c.eq(host.clipping(), 1, "main_clip_hum: clip flag set")
    c.eq(host.peek_row(0), header_row(True, True), "main_clip_hum header text")
    c.eq(host.peek_row(8), rhythm_row(1), "main_clip_hum row8 2 室早二联律")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "75 次/分"), "main_clip_hum row9 HR")
    c.eq(host.peek_row(10), param_row(S_LBL_AMP, "3.00 Vpp"), "main_clip_hum row10 AMP")
    c.eq(host.peek_row(11), param_row(S_LBL_BIAS, "1.65 V"), "main_clip_hum row11 BIAS")
    c.eq(host.peek_row(12), param_row(S_LBL_HUM, "0.50 Vpp"), "main_clip_hum row12 HUM")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM), "main_clip_hum row13 hint")
    c.eq(host.seg_value(), 75, "main_clip_hum 7-seg 75")
    chip = img[0:16, 208:240]
    c.eq(colors_in(chip), {CLIP_BG, CLIP_FG}, "main_clip_hum: clip chip colours")
    c.ok(int(np.count_nonzero(chip == CLIP_BG)) > 200, "main_clip_hum: amber 削顶 chip at x>=208")
    c.ok(int(np.count_nonzero(chip == CLIP_FG)) > 20, "main_clip_hum: black 削顶 glyph ink")
    c.eq(int(np.count_nonzero(img[0:16, 136:192] == CLIP_BG)), 0,
         "main_clip_hum: chip clear of 输出 cols 17..23")
    c.eq(colors_in(img[0:16, 136:192]), {HDR_BG, ON}, "main_clip_hum: output region intact")
    c.eq(colors_in(band(img, 8)), {SEL_BG, SEL_FG}, "main_clip_hum: row8 white selected")
    clip_px = int(np.count_nonzero(img[16:128, 26:] == WAVE))
    c.ok(800 < clip_px < 3000,
         f"main_clip_hum: HUM is a clear wavy ripple, not a solid block ({clip_px} px)")
    hgroups = peak_groups(img, 72)
    c.eq(len(hgroups), 2, f"main_clip_hum: one N + one V cycle visible: {hgroups}")
    if len(hgroups) == 2:
        c.eq(len([g for g in hgroups if g[2] == 16]), 1, "main_clip_hum: clipped PVC reaches top rail flat")
        c.ok(hgroups[0][2] >= 45, "main_clip_hum: normal peak moderate height")
    c.ok(int(np.count_nonzero(img[16, 26:240] == WAVE)) > 0 and
         int(np.count_nonzero(img[127, 26:240] == WAVE)) > 0,
         "main_clip_hum: flat caps on both rails agree with 削顶 badge")
    # Fixed 18-cycle HUM illustration: in the quiet pause after the PVC,
    # measure the ripple period and confirm it matches 214 px / 18 cycles.
    cs = wave_cols(img)
    centers = [None if c is None else 0.5 * (c[0] + c[1]) for c in cs]
    pause = [(rel, centers[rel]) for rel in range(174, 212)
             if centers[rel] is not None and 20 < cs[rel][0] and cs[rel][1] < 120]
    crests = []
    for i in range(1, len(pause) - 1):
        if pause[i][1] < pause[i - 1][1] and pause[i][1] <= pause[i + 1][1]:
            crests.append(pause[i][0])
    c.ok(len(crests) >= 2, f"main_clip_hum: baseline pause shows clear HUM ripples ({crests})")
    if len(crests) >= 2:
        period = (crests[-1] - crests[0]) / float(len(crests) - 1)
        c.ok(abs(period - 214.0 / 18.0) <= 1.2,
             f"main_clip_hum: ripple period ~{214.0 / 18.0:.2f} px (got {period:.2f}, 18 cycles across width)")

    # ---- main_off.png (flat bias line at 1.65 V, heartbeat dark red)
    img = render_main_off(host, SNAP_DIR / "main_off.png")
    main_common(img, "main_off", 8, run=False, clip=False)
    c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, "main_off state")
    c.eq(host.peek_row(0), header_row(False, False), "main_off header 输出:关")
    c.eq(host.peek_row(8), rhythm_row(0), "main_off row8 normal rhythm still shown")
    c.eq(host.peek_row(9), param_row(S_LBL_HR, "75 次/分"), "main_off row9 HR")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM), "main_off row13 hint")
    c.eq(host.seg_value(), SEG_BLANK, "main_off: 7-seg blank")
    c.eq(colors_in(band(img, 0)), {HDR_BG, TEXT, OFF, HB_OFF}, "main_off header colours incl. dark-red heartbeat")
    c.eq(hb_pixel(img), HB_OFF, "main_off: heartbeat dark red")
    c.ok(int(np.count_nonzero(band(img, 0) == OFF)) > 20, "main_off: red 输出:关 ink")
    wave = img[16:128, :]
    flat_px = int(np.count_nonzero(wave[:, 26:] == WAVE))
    rows = np.nonzero((wave[:, 26:] == WAVE).any(axis=1))[0] + 16
    c.eq(flat_px, 214, f"main_off: flat 1.65 V bias line across 214 columns ({flat_px} px)")
    c.eq(len(rows), 1, f"main_off: single horizontal row ({rows.tolist()})")
    c.ok(len(rows) == 1 and 64 <= int(rows[0]) <= 80,
         f"main_off: trace stays at mid-scale 1.65 V (rows {rows.tolist()})")
    c.eq(colors_in(band(img, 8)), {SEL_BG, SEL_FG}, "main_off: row8 white selected")

    # ---- main_bigeminy.png (complete N-V cycle: N@0, V@400, N@1600, V@2000 ms)
    img = render_main_bigeminy(host, SNAP_DIR / "main_bigeminy.png")
    main_common(img, "main_bigeminy", 8, run=True, clip=False)
    c.eq(host.state(), {"page": "main", "sel": 0, "editing": 0}, "main_bigeminy state")
    c.eq(host.peek_row(0), header_row(True, False), "main_bigeminy header text")
    c.eq(host.peek_row(8), rhythm_row(1), "main_bigeminy row8 2 室早二联律")
    c.eq(host.peek_row(13), row13_text_for(S_HINT_RHYTHM), "main_bigeminy row13 hint")
    c.eq(colors_in(band(img, 0)), {HDR_BG, TEXT, ON}, "main_bigeminy header colours")
    c.ok(int(np.count_nonzero(img[16:128, 26:] == WAVE)) > 300,
         f"main_bigeminy: green trace ({int(np.count_nonzero(img[16:128, 26:] == WAVE))} px)")
    bgroups = peak_groups(img, 75)
    c.eq(len(bgroups), 2, f"main_bigeminy: one N + one V peak for one cycle: {bgroups}")
    if len(bgroups) == 2:
        c.eq(len([g for g in bgroups if g[2] < 30]), 1, "main_bigeminy: one tall PVC peak")
        c.ok(abs(bgroups[0][3] - expected_peak_x(50.0, 2000.0, TPL_PEAK_MS["normal"])) <= 3.0,
             f"main_bigeminy: N peak near x=65.5 (got {bgroups[0][3]})")
        c.ok(abs(bgroups[1][3] - expected_peak_x(550.0, 2000.0, TPL_PEAK_MS["pvc"])) <= 3.0,
             f"main_bigeminy: V peak near x=119.3 (got {bgroups[1][3]})")
        c.ok(bgroups[1][1] - bgroups[1][0] + 1 >= 5, "main_bigeminy: PVC broad")

    # ---- help_keypad.png
    img = render_help_keypad(host, SNAP_DIR / "help_keypad.png")
    c.eq(host.state(), {"page": "help", "sel": 0, "editing": 0}, "help_keypad state page help")
    c.ok(not host.busy(), "help_keypad: help page fully painted")
    validate_help_canvas(c, img, "help_keypad")
    indep_band = img[192:208, :]
    xs = np.nonzero(indep_band == FOOT_FG)[1]
    c.ok(len(xs) > 0 and int(xs.min()) >= 4 and int(xs.max()) <= 235,
         f"help_keypad: independent-key line centered with balanced margins (ink x {int(xs.min())}..{int(xs.max())})")

    # ---- arb_playing.png (ARB black screen, dim centered two lines)
    img = render_arb_playing(host, SNAP_DIR / "arb_playing.png")
    c.eq(host.state(), {"page": "arb", "sel": 0, "editing": 0}, "arb_playing state page arb")
    c.ok(not host.busy(), "arb_playing: ARB page fully painted")
    c.eq(host.seg_value(), SEG_BLANK, "arb_playing: 7-seg blank")
    validate_arb_canvas(c, img, "arb_playing")
    c.eq(host.peek_cells(6), centered_row_cells(S_ARB_PLAYING), "arb_playing row 6 cells")
    c.eq(host.peek_cells(8), centered_row_cells(S_ARB_RETURN), "arb_playing row 8 cells")
    for r in range(15):
        if r not in (6, 8):
            c.eq(host.peek_cells(r), [32] * 30, f"arb_playing row {r} blank cells")
        check_wide_markers(c, r, host.peek_cells(r), f"arb_playing row {r}")
    c.ok(int(np.count_nonzero(band(img, 6) == ARB_TEXT)) > 100, "arb_playing row 6 ink")
    c.ok(int(np.count_nonzero(band(img, 8) == ARB_TEXT)) > 100, "arb_playing row 8 ink")

    names_expected = ["arb_playing.png", "help_keypad.png", "main_bigeminy.png",
                      "main_clip_hum.png", "main_input_hr.png", "main_normal.png",
                      "main_off.png"]
    names = sorted(p.name for p in SNAP_DIR.glob("*.png"))
    c.eq(names, names_expected, "snapshot directory contains exactly the 7 new PNGs")
    return c.result("PNGs written: " + ", ".join(names))


# ===========================================================================
# 13. Font / string hygiene
# ===========================================================================
_C_LIT_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _decode_c_literals(body: str) -> bytes:
    out = bytearray()
    for chunk in _C_LIT_RE.findall(body):
        i = 0
        n = len(chunk)
        while i < n:
            ch = chunk[i]
            if ch != "\\":
                out.extend(ch.encode("ascii"))
                i += 1
                continue
            esc = chunk[i + 1]
            if esc == "x":
                j = i + 2
                while j < n and chunk[j] in "0123456789abcdefABCDEF":
                    j += 1
                out.append(int(chunk[i + 2:j], 16))
                i = j
            elif esc in "01234567":
                j = i + 1
                while j < n and j < i + 4 and chunk[j] in "01234567":
                    j += 1
                out.append(int(chunk[i + 1:j], 8))
                i = j
            else:
                mapping = {"\\": 0x5C, '"': 0x22, "n": 0x0A, "r": 0x0D, "t": 0x09}
                out.append(mapping[esc])
                i += 2
    return bytes(out)


def check_font_hygiene(host):
    c = Chk()
    json_path = ROOT / "tools" / "ui_strings.json"
    hdr_path = ROOT / "App" / "Inc" / "ui_zh_font.h"
    src_path = ROOT / "App" / "Src" / "ui_zh_font.c"
    c.ok(json_path.is_file(), "tools/ui_strings.json exists")
    c.ok(hdr_path.is_file(), "App/Inc/ui_zh_font.h exists")
    c.ok(src_path.is_file(), "App/Src/ui_zh_font.c exists")
    if not (json_path.is_file() and hdr_path.is_file() and src_path.is_file()):
        return c.result("font/string hygiene (missing files)")
    strings = json.loads(json_path.read_text(encoding="utf-8"))
    c.ok(isinstance(strings, dict) and len(strings) >= 30,
         f"ui_strings.json is a JSON object with {len(strings)} strings")
    raw_h = hdr_path.read_bytes()
    raw_c = src_path.read_bytes()
    c.ok(all(b < 0x80 for b in raw_h), "ui_zh_font.h is pure ASCII")
    c.ok(all(b < 0x80 for b in raw_c), "ui_zh_font.c is pure ASCII")
    hdr_text = raw_h.decode("ascii")
    defines = {}
    for line in hdr_text.splitlines():
        if line.startswith("#define UI_STR_"):
            parts = line.split(None, 2)
            if len(parts) != 3:
                c.ok(False, f"malformed macro line: {line[:40]}")
                continue
            defines[parts[1]] = _decode_c_literals(parts[2])
    c.eq(sorted(defines.keys()), sorted(strings.keys()),
         "header defines exactly the UI_STR_* macros from ui_strings.json")
    for key, val in strings.items():
        if key not in defines:
            c.ok(False, f"{key} missing from ui_zh_font.h")
        else:
            c.eq(defines[key], val.encode("utf-8"),
                 f"{key} header bytes/escapes decode to JSON UTF-8")
    src_text = raw_c.decode("ascii")
    c.ok("UiZhFont_Find" in hdr_text and "UiZhFont_Find" in src_text,
         "UiZhFont_Find declared in header and defined in source")
    c.ok("UiZhFont_Count" in src_text, "UiZhFont_Count defined in source")
    ui_src = (ROOT / "App" / "Src" / "ui.c").read_bytes()
    c.ok(all(b < 0x80 for b in ui_src), "App/Src/ui.c is pure ASCII")
    return c.result("ui_strings.json present; generated header/source pure ASCII; every UI_STR_* macro "
                    "decodes byte-exactly to its JSON UTF-8 string; ui.c pure ASCII")


CHECKS = [
    ("1 main page layout and Chinese text", check_main_layout),
    ("2 row selection sel 0..4", check_selection),
    ("3 rhythm row direct digits and cycling", check_rhythm_row),
    ("4 numeric direct input and HR always editable", check_numeric_input),
    ("5 independent keys and auto-repeat", check_independent_keys),
    ("6 KEY16 output toggle and long-press restore", check_key16_output_longpress),
    ("7 help page and any-key return", check_help_page),
    ("8 clip/header/7-seg/USB sync", check_clip_header_seg_usb),
    ("9 protocol hooks KEY / UI", check_protocol),
    ("10 draw budget and redraw discipline", check_redraw_budget),
    ("11 static preview, one-cycle schematic, heartbeat", check_static_preview),
    ("12 ARB playback page", check_arb_page),
    ("13 snapshots", check_snapshots),
    ("14 font/string hygiene", check_font_hygiene),
]


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    force = "--rebuild" in argv
    t0 = time.time()
    try:
        rebuilt = hostlib.build(force=force)
        host = hostlib.Host()
    except Exception as exc:
        print("FAIL build: " + str(exc))
        return 2
    print(f"[build] tests/ui/build/uitest.dll {'rebuilt' if rebuilt else 'up to date'} ({time.time() - t0:.1f} s)")
    passed = 0
    failed = 0
    for name, fn in CHECKS:
        tc = time.time()
        try:
            ok, msg = fn(host)
        except Exception as exc:
            ok = False
            msg = f"exception {type(exc).__name__}: {exc}"
            traceback.print_exc()
        if ok:
            passed += 1
        else:
            failed += 1
        print(f"{'PASS' if ok else 'FAIL'} {name}: {msg}  [{time.time() - tc:.1f} s]", flush=True)
    print(f"SUMMARY: {passed} passed, {failed} failed, {passed + failed} checks, {time.time() - t0:.1f} s")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
