#!/usr/bin/env python3
"""Native (host PC) verification of the ECG-Gen on-board UI logic.

Run from the worktree root:

    python tests/ui/run_tests.py          (add --rebuild to force a rebuild)

Builds tests/ui/build/uitest.dll with MSVC if sources changed: the real
engine, protocol parser and App/Src/ui.c together with the PC board backend
tests/ui/pcboard.c (240x240 RGB565 canvas, simulated millisecond clock).
Feeds key sequences, checks engine state / UI state / draw statistics and
writes PNG snapshots to tests/ui/snapshots/.  No pytest, no new dependencies.
"""
from __future__ import annotations

import pathlib
import sys
import time
import traceback

import numpy as np

import hostlib

SNAP_DIR = pathlib.Path(__file__).resolve().parent / "snapshots"
SEG_BLANK = 0xFFFF
REPEAT_KEYS = (2, 4, 6, 8)

# RGB565 colours used by ui.c (see UI_RGB565 there)
WAVE_COLOR = 0x67F0        # RGB565(96, 255, 128)  green trace
GRID_COLOR = 0x3228        # RGB565(48, 68, 68)    grid
EDIT_SEL_BG = 0x1AF9       # RGB565(24, 92, 200)   editor selected slot row
EDIT_FLD_BG = 0xFE80       # RGB565(255, 208, 0)   editor highlighted field
CLIP_BG = 0xFE60           # RGB565(255, 204, 0)   CLIP chip in the header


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


def fresh(host, **cfg):
    """Engine at defaults (streaming off so protocol replies stand alone),
    canvas/clock/UI reset, main page fully drawn."""
    host.configure(**cfg)
    host.ui_init()
    host.pump()
    return host


def select_row(host, row):
    for _ in range(8):
        if host.state()["sel"] == row:
            return
        host.tap(2)
    raise AssertionError(f"cannot select row {row}: {host.state()}")


# ===========================================================================
# 1. Main page: row selection and rhythm cycling through all nine rhythms
# ===========================================================================
def check_selection_rhythm(host):
    c = Chk()
    fresh(host)
    st = host.state()
    c.eq((st["page"], st["sel"], st["slot"], st["field"]), ("main", 0, 0, "tpl"),
         "initial UI state")

    # 2 = down, wrapping 5 -> 0
    seen = [host.state()["sel"]]
    for _ in range(6):
        host.tap(2)
        seen.append(host.state()["sel"])
    c.eq(seen, [0, 1, 2, 3, 4, 5, 0], "key 2 selects rows down and wraps")
    seen = [host.state()["sel"]]
    for _ in range(6):
        host.tap(8)
        seen.append(host.state()["sel"])
    c.eq(seen, [0, 5, 4, 3, 2, 1, 0], "key 8 selects rows up and wraps")

    # RHYTHM row (sel 0): 6 cycles through all nine and wraps to normal
    order = []
    for _ in range(9):
        host.tap(6)
        order.append(host.lib.shim_get_rhythm())
    c.eq(order, [1, 2, 3, 4, 5, 6, 7, 8, 0],
         "key 6 cycles bigeminy,trigeminy,couplet,vt,afib,lbbb,rbbb,custom,normal")
    # 4 cycles the other way: normal -> custom -> rbbb -> ... -> bigeminy -> normal
    back = []
    for _ in range(9):
        host.tap(4)
        back.append(host.lib.shim_get_rhythm())
    c.eq(back, [8, 7, 6, 5, 4, 3, 2, 1, 0], "key 4 cycles rhythms in reverse")
    # every rhythm was shown on the LCD row
    names = ["NORMAL", "BIGEMINY", "TRIGEMINY", "COUPLET", "VT", "AFIB",
             "LBBB", "RBBB", "CUSTOM"]
    for i, name in enumerate(names):
        host.lib.shim_set_rhythm(i)
        host.pump()
        row = host.peek_row(8)
        c.eq(len(row), 30, f"rhythm row length for {name}")
        c.ok(row.startswith(" RHYTHM"), f"RHYTHM label at row 8: {row!r}")
        c.ok(row.rstrip().endswith(name), f"rhythm name {name} shown: {row!r}")
        c.ok(row.find(name) == 29 - len(name), f"{name} right aligned ending at col 28: {row!r}")
    return c.result("row selection wraps both ways; RHYTHM cycles all nine rhythms in both directions and is displayed")


# ===========================================================================
# 2. Main page: adjustment of every row, steps and engine-limit clamping
# ===========================================================================
def check_adjustments(host):
    c = Chk()
    fresh(host)

    # ---- HR: +-1 bpm, 30..200 -------------------------------------------
    select_row(host, 1)
    c.eq(host.peek_row(9)[:2], " H", "sel 1 is the HR row")
    host.tap(6)
    c.approx(host.lib.shim_get_hr(), 76.0, "HR 6 -> 76", 1e-5)
    c.ok(host.peek_row(9).rstrip().endswith("76 bpm"), f"HR row shows 76 bpm: {host.peek_row(9)!r}")
    host.tap(4)
    host.tap(4)
    c.approx(host.lib.shim_get_hr(), 74.0, "HR 4,4 -> 74", 1e-5)
    for _ in range(60):
        host.tap(4, pump=False)
        host.ui_task()
    c.approx(host.lib.shim_get_hr(), 30.0, "HR clamped at 30", 1e-5)
    host.pump()
    c.ok(host.peek_row(9).rstrip().endswith("30 bpm"), "HR row shows 30 bpm")
    host.tap(4)
    c.approx(host.lib.shim_get_hr(), 30.0, "HR stays 30 on further 4", 1e-5)
    for _ in range(180):
        host.tap(6, pump=False)
        host.ui_task()
    c.approx(host.lib.shim_get_hr(), 200.0, "HR clamped at 200", 1e-5)
    host.pump()
    c.ok(host.peek_row(9).rstrip().endswith("200 bpm"), "HR row shows 200 bpm")
    host.tap(6)
    c.approx(host.lib.shim_get_hr(), 200.0, "HR stays 200 on further 6", 1e-5)
    host.lib.shim_set_hr(120.0)
    host.pump()

    # ---- AMP: +-0.05 Vpp, 0.10..3.30 ------------------------------------
    select_row(host, 2)
    c.ok(host.peek_row(10).startswith(" AMP"), "sel 2 is the AMP row")
    c.approx(host.lib.shim_get_amp(), 3.0, "AMP default 3.0")
    host.tap(6)
    c.approx(host.lib.shim_get_amp(), 3.05, "AMP 6 -> 3.05")
    host.tap(6)
    c.approx(host.lib.shim_get_amp(), 3.10, "AMP 6 -> 3.10")
    host.tap(4)
    c.approx(host.lib.shim_get_amp(), 3.05, "AMP 4 -> 3.05")
    c.eq(host.peek_row(10), mrow("AMP", "3.05 Vpp"), "AMP row text")
    for _ in range(70):
        host.tap(4, pump=False)
        host.ui_task()
    c.approx(host.lib.shim_get_amp(), 0.10, "AMP clamped at 0.10", 1e-5)
    host.pump()
    c.ok(host.peek_row(10).rstrip().endswith("0.10 Vpp"), "AMP row shows 0.10 Vpp")
    host.tap(4)
    c.approx(host.lib.shim_get_amp(), 0.10, "AMP stays 0.10 on further 4", 1e-5)
    host.tap(6)
    c.approx(host.lib.shim_get_amp(), 0.15, "AMP 0.15 after 6")
    host.lib.shim_set_amp(3.25)
    host.pump()
    host.tap(6)
    c.approx(host.lib.shim_get_amp(), 3.30, "AMP 3.25 + 0.05 -> 3.30")
    host.tap(6)
    c.approx(host.lib.shim_get_amp(), 3.30, "AMP stays 3.30 on further 6", 1e-5)
    for _ in range(100):
        host.tap(4, pump=False)
        host.ui_task()
    c.approx(host.lib.shim_get_amp(), 0.10, "AMP 3.30 down 100 steps stops at 0.10", 1e-5)
    host.pump()

    # ---- BIAS: +-0.05 V, 0.00..3.30 -------------------------------------
    select_row(host, 3)
    c.ok(host.peek_row(11).startswith(" BIAS"), "sel 3 is the BIAS row")
    c.approx(host.lib.shim_get_bias(), 1.65, "BIAS default 1.65")
    host.tap(6)
    c.approx(host.lib.shim_get_bias(), 1.70, "BIAS 6 -> 1.70")
    c.ok(host.peek_row(11).rstrip().endswith("1.70 V"), "BIAS row shows 1.70 V")
    host.tap(4)
    host.tap(4)
    c.approx(host.lib.shim_get_bias(), 1.60, "BIAS 4,4 -> 1.60")
    host.lib.shim_set_bias(0.02)
    host.pump()
    host.tap(4)
    c.approx(host.lib.shim_get_bias(), 0.0, "BIAS steps to 0.00 and clamps", 1e-6)
    host.tap(4)
    c.approx(host.lib.shim_get_bias(), 0.0, "BIAS stays 0.00", 1e-6)
    host.lib.shim_set_bias(3.28)
    host.pump()
    host.tap(6)
    c.approx(host.lib.shim_get_bias(), 3.30, "BIAS steps to 3.30 and clamps")
    host.tap(6)
    c.approx(host.lib.shim_get_bias(), 3.30, "BIAS stays 3.30")
    for _ in range(80):
        host.tap(4, pump=False)
        host.ui_task()
    c.approx(host.lib.shim_get_bias(), 0.0, "BIAS down 80 steps stops at 0.00", 1e-6)
    host.pump()
    c.ok(host.peek_row(11).rstrip().endswith("0.00 V"), "BIAS row shows 0.00 V")

    # ---- HUM: +-0.05 Vpp, 0.00..3.30 ------------------------------------
    select_row(host, 4)
    c.ok(host.peek_row(12).startswith(" HUM"), "sel 4 is the HUM row")
    c.approx(host.lib.shim_get_hum(), 0.0, "HUM default 0.0")
    host.tap(4)
    c.approx(host.lib.shim_get_hum(), 0.0, "HUM stays 0.00 on 4", 1e-6)
    host.tap(6)
    c.approx(host.lib.shim_get_hum(), 0.05, "HUM 6 -> 0.05")
    host.tap(6)
    c.approx(host.lib.shim_get_hum(), 0.10, "HUM 6 -> 0.10")
    host.tap(4)
    c.approx(host.lib.shim_get_hum(), 0.05, "HUM 4 -> 0.05")
    c.ok(host.peek_row(12).rstrip().endswith("0.05 Vpp"), "HUM row shows 0.05 Vpp")
    host.lib.shim_set_hum(3.28)
    host.pump()
    host.tap(6)
    c.approx(host.lib.shim_get_hum(), 3.30, "HUM 3.28 + 0.05 -> 3.30")
    host.tap(6)
    c.approx(host.lib.shim_get_hum(), 3.30, "HUM stays 3.30")
    for _ in range(80):
        host.tap(4, pump=False)
        host.ui_task()
    c.approx(host.lib.shim_get_hum(), 0.0, "HUM down stops at 0.00", 1e-6)
    host.pump()

    # ---- row 6: CI only for bigeminy/trigeminy/couplet ------------------
    select_row(host, 5)
    fresh(host)
    select_row(host, 5)
    c.ok(host.peek_row(13).strip() == "---", f"NORMAL row 6 shows ---: {host.peek_row(13)!r}")
    for r, key in [(0, "normal"), (4, "vt"), (5, "afib"), (6, "lbbb"), (7, "rbbb"), (8, "custom")]:
        host.lib.shim_set_rhythm(r)
        host.lib.shim_set_ci(400.0)
        host.pump()
        for k in (6, 4, 6, 6):
            host.tap(k, pump=False)
            host.ui_task()
        c.approx(host.lib.shim_get_ci(), 400.0, f"CI not adjustable for {key}", 1e-5)
        host.pump()
        if key == "custom":
            c.ok(host.peek_row(13).startswith(" SEQ") and host.peek_row(13).rstrip().endswith("EDIT >"),
                 f"custom row 6 shows SEQ EDIT >: {host.peek_row(13)!r}")
        else:
            c.ok(host.peek_row(13).strip() == "---", f"{key} row 6 shows ---: {host.peek_row(13)!r}")

    for r, key in [(1, "bigeminy"), (2, "trigeminy"), (3, "couplet")]:
        host.lib.shim_set_rhythm(r)
        host.lib.shim_set_ci(400.0)
        host.pump()
        row = host.peek_row(13)
        c.ok(row.startswith(" CI") and row.rstrip().endswith("400 ms"), f"{key} row 6 is CI 400 ms: {row!r}")
        host.tap(6)
        c.approx(host.lib.shim_get_ci(), 410.0, f"{key}: CI 6 -> 410", 1e-5)
        c.ok(host.peek_row(13).rstrip().endswith("410 ms"), f"{key} CI row shows 410 ms")
        host.tap(4)
        host.tap(4)
        c.approx(host.lib.shim_get_ci(), 390.0, f"{key}: CI 4,4 -> 390", 1e-5)
        for _ in range(30):
            host.tap(4, pump=False)
            host.ui_task()
        c.approx(host.lib.shim_get_ci(), 150.0, f"{key}: CI clamped at 150 ms", 1e-5)
        host.tap(4)
        c.approx(host.lib.shim_get_ci(), 150.0, f"{key}: CI stays 150", 1e-5)
        for _ in range(160):
            host.tap(6, pump=False)
            host.ui_task()
        c.approx(host.lib.shim_get_ci(), 1500.0, f"{key}: CI clamped at 1500 ms", 1e-5)
        host.tap(6)
        c.approx(host.lib.shim_get_ci(), 1500.0, f"{key}: CI stays 1500", 1e-5)
        host.lib.shim_set_ci(155.0)
        host.pump()
        host.tap(4)
        c.approx(host.lib.shim_get_ci(), 150.0, f"{key}: 155 - 10 clamps to 150", 1e-5)
        host.tap(6)
        c.approx(host.lib.shim_get_ci(), 160.0, f"{key}: 150 + 10 -> 160", 1e-5)
        host.tap(4)
        c.approx(host.lib.shim_get_ci(), 150.0, f"{key}: back to 150", 1e-5)
    host.pump()
    c.ok(host.peek_row(13).rstrip().endswith("150 ms"), "CI row shows clamped 150 ms")
    return c.result("HR +-1 (30..200), AMP/BIAS/HUM +-0.05 (0..3.3 / 0.1..3.3), CI +-10 ms (150..1500) only for bigeminy/trigeminy/couplet")


# ===========================================================================
# 3. Output toggle: key 5 and KEY1
# ===========================================================================
def check_output_toggle(host):
    c = Chk()
    fresh(host)
    c.eq(host.lib.shim_is_running(), 1, "running at start")
    c.ok("OUT ON" in host.peek_row(0), f"header shows OUT ON: {host.peek_row(0)!r}")
    c.ok("CLIP" not in host.peek_row(0), "no CLIP at defaults")
    host.tap(5)
    c.eq(host.lib.shim_is_running(), 0, "key 5 turns output off")
    c.ok("OUT OFF" in host.peek_row(0), f"header shows OUT OFF: {host.peek_row(0)!r}")
    c.ok("OUT ON" not in host.peek_row(0), "OUT ON gone")
    host.tap(5)
    c.eq(host.lib.shim_is_running(), 1, "key 5 turns output on again")
    c.ok("OUT ON" in host.peek_row(0), "header shows OUT ON again")

    host.key1()
    c.eq(host.lib.shim_is_running(), 0, "KEY1 toggles output off")
    c.ok("OUT OFF" in host.peek_row(0), "KEY1: header shows OUT OFF")
    host.key1()
    c.eq(host.lib.shim_is_running(), 1, "KEY1 toggles output on")
    c.ok("OUT ON" in host.peek_row(0), "KEY1: header shows OUT ON")

    # KEY1 works on the editor page too and changes the main header state
    host.tap(10)
    c.eq(host.state()["page"], "seq", "in editor")
    host.key1()
    c.eq(host.lib.shim_is_running(), 0, "KEY1 toggles output on editor page")
    host.tap(10)
    c.ok("OUT OFF" in host.peek_row(0), "header reflects KEY1 toggle after returning")
    host.tap(5)
    c.eq(host.lib.shim_is_running(), 1, "key 5 back on")
    return c.result("key 5 and KEY1 both toggle EcgEngine_IsRunning(); header follows")


# ===========================================================================
# 4. 7-segment display: heart rate, custom mean, blank while output off
# ===========================================================================
def check_seg(host):
    c = Chk()
    fresh(host)
    c.eq(host.seg_value(), 75, "7-seg shows HR 75 at start")
    select_row(host, 1)
    host.tap(6)
    c.eq(host.seg_value(), 76, "7-seg follows HR 75 -> 76")
    host.lib.shim_set_hr(120.0)
    host.pump()
    c.eq(host.seg_value(), 120, "7-seg follows HR set over USB to 120")
    host.lib.shim_set_hr(199.6)
    host.pump()
    c.eq(host.seg_value(), 200, "7-seg rounds HR to 200")
    host.lib.shim_set_hr(30.0)
    host.pump()
    c.eq(host.seg_value(), 30, "7-seg shows HR 30")

    # custom: mean rate 60000 * len / sum(intervals), rounded
    host.lib.shim_set_hr(75.0)
    host.lib.shim_set_rhythm(8)
    host.set_seq([("N", 800), ("V", 400)])
    host.pump()
    c.eq(host.seg_value(), 100, "custom N800,V400 -> mean 100 bpm")
    host.set_seq([("N", 800), ("N", 800), ("V", 400), ("N", 1250)])
    host.pump()
    c.eq(host.seg_value(), 74, "custom default sequence -> 240000/3250 = 73.85 -> 74")
    host.set_seq([("N", 700), ("N", 700), ("N", 700)])
    host.pump()
    c.eq(host.seg_value(), 86, "custom 3x700 -> 180000/2100 = 85.71 -> 86")
    host.set_seq([("N", 200)])
    host.pump()
    c.eq(host.seg_value(), 300, "custom single 200 ms slot -> 300 bpm")
    host.set_seq([("V", 3000), ("V", 3000), ("V", 3000)])
    host.pump()
    c.eq(host.seg_value(), 20, "custom 3x3000 -> 180000/9000 = 20 bpm")

    # blank while the output is off (key 5 and KEY1), back when on
    host.tap(5)
    c.eq(host.seg_value(), SEG_BLANK, "7-seg blank while output off (key 5)")
    host.lib.shim_set_hr(88.0)
    host.pump()
    c.eq(host.seg_value(), SEG_BLANK, "7-seg stays blank while off")
    host.key1()
    c.eq(host.lib.shim_is_running(), 1, "KEY1 on")
    c.eq(host.seg_value(), 20, "7-seg returns to current value when on")
    # non-custom rhythm again: HR is shown
    host.lib.shim_set_rhythm(0)
    host.pump()
    c.eq(host.seg_value(), 88, "7-seg shows HR 88 again on normal rhythm")
    host.lib.shim_set_running(0)
    host.pump()
    c.eq(host.seg_value(), SEG_BLANK, "7-seg blank when paused over USB")
    return c.result("HR right-aligned value, custom mean rate rounded, blank while output off")


# ===========================================================================
# 5. Sequence editor
# ===========================================================================
def check_editor(host):
    c = Chk()
    fresh(host)
    DEFAULT = [("normal", 800.0), ("normal", 800.0), ("pvc", 400.0), ("normal", 1250.0)]

    # ---- open: switches rhythm to custom, header, rows ------------------
    host.tap(10)
    st = host.state()
    c.eq((st["page"], st["slot"], st["field"]), ("seq", 0, "tpl"), "key 10 opens editor at slot 0, tpl")
    c.eq(host.lib.shim_get_rhythm(), 8, "opening the editor switches rhythm to custom")
    c.eq(host.peek_row(0).rstrip(), "CUSTOM SEQUENCE  4/16", "editor header")
    c.eq(host.peek_row(1).rstrip(), "  1  N   800ms", "slot 1 row")
    c.eq(host.peek_row(2).rstrip(), "  2  N   800ms", "slot 2 row")
    c.eq(host.peek_row(3).rstrip(), "  3  V   400ms", "slot 3 row")
    c.eq(host.peek_row(4).rstrip(), "  4  N  1250ms", "slot 4 row")
    c.eq(host.peek_row(5), " " * 30, "row beyond sequence is blank")
    c.ok(len(host.peek_row(1)) == 30 and len(host.peek_row(0)) == 30, "editor rows are 30 characters")
    c.ok(host.peek_row(14).strip() != "", "editor footer hint present")
    c.eq(host.get_seq(), DEFAULT, "engine sequence unchanged by opening")

    # ---- field switch 5 --------------------------------------------------
    host.tap(5)
    c.eq(host.state()["field"], "ms", "key 5 highlights the interval field")
    host.tap(5)
    c.eq(host.state()["field"], "tpl", "key 5 back to template field")

    # ---- template cycle 6 / 4 on slot 1 ----------------------------------
    seq = []
    for _ in range(4):
        host.tap(6)
        seq.append(host.get_seq()[0])
    c.eq(seq, [("pvc", 800.0), ("lbbb", 800.0), ("rbbb", 800.0), ("normal", 800.0)],
         "6 cycles slot template N->V->L->R->N, interval kept")
    host.tap(6)
    host.pump()
    c.ok(host.peek_row(1).rstrip() == "  1  V   800ms", f"row shows V after 6: {host.peek_row(1)!r}")
    back = []
    for _ in range(4):
        host.tap(4)
        back.append(host.get_seq()[0][0])
    c.eq(back, ["normal", "rbbb", "lbbb", "pvc"], "4 cycles templates in reverse")
    host.tap(4)
    c.eq(host.get_seq()[0], ("normal", 800.0), "slot 1 restored to N 800")
    c.eq(host.get_seq()[1:], DEFAULT[1:], "other slots untouched by template edits")

    # ---- interval step 6 / 4 on slot 1 -----------------------------------
    host.tap(5)
    host.tap(6)
    c.eq(host.get_seq()[0], ("normal", 810.0), "ms field: 6 adds 10 ms")
    c.ok(host.peek_row(1).rstrip() == "  1  N   810ms", f"row shows 810ms: {host.peek_row(1)!r}")
    host.tap(6)
    host.tap(4)
    host.tap(4)
    c.eq(host.get_seq()[0], ("normal", 800.0), "ms field: +10 +10 -10 -10")
    host.tap(4)
    c.eq(host.get_seq()[0], ("normal", 790.0), "ms field: 4 subtracts 10 ms")
    host.lib.shim_set_seq_slot(0, 0, 2950.0)
    host.pump()
    for _ in range(10):
        host.tap(6, pump=False)
        host.ui_task()
    c.eq(host.get_seq()[0], ("normal", 3000.0), "interval clamps at 3000 ms")
    host.pump()
    c.ok(host.peek_row(1).rstrip() == "  1  N  3000ms", f"row shows 3000ms: {host.peek_row(1)!r}")
    host.lib.shim_set_seq_slot(0, 0, 230.0)
    host.pump()
    for _ in range(10):
        host.tap(4, pump=False)
        host.ui_task()
    c.eq(host.get_seq()[0], ("normal", 200.0), "interval clamps at 200 ms")
    host.pump()
    c.ok(host.peek_row(1).rstrip() == "  1  N   200ms", f"row shows 200ms: {host.peek_row(1)!r}")
    host.tap(5)
    c.eq(host.state()["field"], "tpl", "back to template field")

    # ---- cursor movement 2 / 8, clamped at both ends ---------------------
    host.tap(8)
    c.eq(host.state()["slot"], 0, "key 8 at slot 0 stays")
    host.tap(2)
    c.eq(host.state()["slot"], 1, "key 2 moves to slot 1")
    host.tap(2)
    c.eq(host.state()["slot"], 2, "key 2 moves to slot 2")
    host.tap(2)
    c.eq(host.state()["slot"], 3, "key 2 moves to slot 3")
    host.tap(2)
    c.eq(host.state()["slot"], 3, "key 2 at last slot stays")
    host.tap(8)
    c.eq(host.state()["slot"], 2, "key 8 moves back to slot 2")

    # ---- back to main with 10 (rhythm stays custom) ----------------------
    host.tap(10)
    c.eq(host.state()["page"], "main", "key 10 returns to main page")
    c.eq(host.lib.shim_get_rhythm(), 8, "rhythm stays custom after leaving editor")
    c.ok(host.peek_row(13).startswith(" SEQ") and host.peek_row(13).rstrip().endswith("EDIT >"),
         f"main row 6 is SEQ EDIT >: {host.peek_row(13)!r}")
    c.eq(host.state()["page"], "main", "main page state")
    c.ok(host.peek_row(0).startswith("ECG-Gen 1.1"), f"main header back after editor: {host.peek_row(0)!r}")
    c.ok("OUT ON" in host.peek_row(0), "main header shows output state again")

    # ---- insert 3: copy of current slot after it, cursor on the copy -----
    fresh(host)
    host.tap(10)
    host.tap(3)
    c.eq(host.lib.shim_get_seq_len(), 5, "insert: length 4 -> 5")
    c.eq(host.state()["slot"], 1, "insert: cursor moves to the inserted copy")
    c.eq(host.get_seq(), [("normal", 800.0), ("normal", 800.0), ("normal", 800.0),
                          ("pvc", 400.0), ("normal", 1250.0)], "insert: copy of slot 1 after slot 1")
    c.eq(host.peek_row(0).rstrip(), "CUSTOM SEQUENCE  5/16", "header after insert")
    c.eq(host.peek_row(4).rstrip(), "  4  V   400ms", "old slot 3 shifted to row 4")
    c.eq(host.peek_row(5).rstrip(), "  5  N  1250ms", "old slot 4 shifted to row 5")

    # insert a copy of a non-default slot: default sequence, cursor slot 3 (V 400)
    fresh(host)
    host.tap(10)
    host.tap(2)
    host.tap(2)
    c.eq(host.state()["slot"], 2, "cursor at slot 3")
    host.tap(3)
    c.eq(host.get_seq(), [("normal", 800.0), ("normal", 800.0), ("pvc", 400.0),
                          ("pvc", 400.0), ("normal", 1250.0)], "insert copies V 400 after itself")
    c.eq(host.state()["slot"], 3, "cursor on the new V 400 copy")

    # ---- delete 9 --------------------------------------------------------
    fresh(host)
    host.tap(10)
    host.tap(9)
    c.eq(host.lib.shim_get_seq_len(), 3, "delete slot 1: length 4 -> 3")
    c.eq(host.get_seq(), [("normal", 800.0), ("pvc", 400.0), ("normal", 1250.0)],
         "delete slot 1 removes the first N 800")
    c.eq(host.state()["slot"], 0, "cursor stays at slot 0")
    fresh(host)
    host.tap(10)
    host.tap(2)
    host.tap(9)
    c.eq(host.get_seq(), [("normal", 800.0), ("pvc", 400.0), ("normal", 1250.0)],
         "delete middle slot 2")
    c.eq(host.state()["slot"], 1, "cursor stays at index 1 (now V 400)")
    c.ok(host.peek_row(2).rstrip() == "  2  V   400ms", "row 2 now shows V 400")
    host.tap(2)
    host.tap(2)
    c.eq(host.state()["slot"], 2, "cursor at last slot (3)")
    host.tap(9)
    c.eq(host.get_seq(), [("normal", 800.0), ("pvc", 400.0)], "delete last slot")
    c.eq(host.state()["slot"], 1, "cursor clamps to new last slot")
    host.tap(9)
    c.eq(host.get_seq(), [("normal", 800.0)], "delete again leaves one slot")
    host.tap(9)
    host.tap(9)
    c.eq(host.lib.shim_get_seq_len(), 1, "minimum 1 slot: delete ignored at length 1")
    c.eq(host.get_seq(), [("normal", 800.0)], "single slot unchanged")
    c.eq(host.state()["slot"], 0, "cursor stays 0")
    c.eq(host.peek_row(0).rstrip(), "CUSTOM SEQUENCE  1/16", "header shows 1/16")
    c.eq(host.peek_row(2), " " * 30, "row 2 blank with a single slot")

    # ---- maximum 16 slots ------------------------------------------------
    fresh(host)
    host.tap(10)
    for _ in range(20):
        host.tap(3)
    c.eq(host.lib.shim_get_seq_len(), 16, "insert stops at 16 slots")
    c.eq(host.state()["slot"], 12, "cursor followed the copies: 12 inserts from slot 1 -> slot 13")
    c.eq(host.peek_row(0).rstrip(), "CUSTOM SEQUENCE  16/16", "header shows 16/16")
    c.eq(host.peek_row(13).rstrip(), " 13  N   800ms", "unscrolled window shows slots 1..13")
    seq16 = host.get_seq()
    host.tap(3)
    c.eq(host.get_seq(), seq16, "insert at 16 slots changes nothing")
    c.eq(host.lib.shim_get_seq_len(), 16, "still 16 slots")
    host.tap(2)
    c.eq(host.state()["slot"], 13, "cursor moves on to slot 14")
    host.tap(2)
    host.tap(2)
    c.eq(host.state()["slot"], 15, "cursor moves to slot 16")
    c.eq(host.peek_row(1).rstrip(), "  4  N   800ms", "window scrolled: top row is now slot 4")
    c.eq(host.peek_row(13).rstrip(), " 16  N  1250ms", "slot 16 (old slot 4) visible at the bottom of the window")

    # ---- round trip from the brief: 10, 3, 6, 10 against SEQ -------------
    fresh(host)
    host.tap(10)
    host.tap(3)
    host.tap(6)
    host.tap(10)
    c.eq(host.state()["page"], "main", "round trip ends on main page")
    c.eq(host.lib.shim_get_rhythm(), 8, "round trip leaves rhythm custom")
    c.eq(host.get_seq(), [("normal", 800.0), ("pvc", 800.0), ("normal", 800.0),
                          ("pvc", 400.0), ("normal", 1250.0)],
         "round trip: insert copy of slot 1, then 6 turns its template N->V")
    return c.result("open/field switch/template and interval edits/cursor/back/insert copy/delete/min 1/max 16/round trip")


# ===========================================================================
# 6. Long press 16: restore defaults
# ===========================================================================
def check_longpress(host):
    c = Chk()
    fresh(host)
    DEFAULT_SEQ = [("normal", 800.0), ("normal", 800.0), ("pvc", 400.0), ("normal", 1250.0)]

    def make_nondefault():
        host.configure(rhythm="lbbb", hr=133.0, amp=1.25, hum=0.45, ci=650.0, bias=2.6, stream=1)
        host.set_seq([("R", 500), ("L", 610), ("V", 720)])
        host.lib.shim_set_rhythm(8)
        host.lib.shim_set_running(0)
        host.ui_init()
        host.pump()
        # make the UI dirty too: move the selection and open/close the editor
        host.tap(2)

    # ---- short press: nothing -------------------------------------------
    make_nondefault()
    host.set_time(5000)
    host.inject_key(16)
    host.inject_release(16)
    host.pump()
    host.set_time(9000)
    host.pump()
    c.eq(host.lib.shim_get_amp(), 1.25, "short press of 16 does not reset")
    c.eq(host.lib.shim_get_rhythm(), 8, "short press of 16 keeps rhythm")

    # ---- released before 2 s: nothing -----------------------------------
    make_nondefault()
    host.set_time(1000)
    host.inject_key(16)
    host.ui_task()
    host.set_time(2900)
    host.ui_task()
    host.inject_release(16)
    host.ui_task()
    host.set_time(5000)
    host.pump()
    c.eq(host.lib.shim_get_amp(), 1.25, "release at 1.9 s cancels the reset")

    # ---- held >= 2 s: everything back to engine defaults -----------------
    make_nondefault()
    c.ok(host.lib.shim_is_running() == 0 and host.lib.shim_get_amp() == 1.25, "precondition non-default")
    host.set_time(10000)
    host.inject_key(16)
    host.ui_task()
    host.set_time(11999)
    host.pump()
    c.eq(host.lib.shim_get_amp(), 1.25, "no reset before 2000 ms")
    c.eq(host.lib.shim_get_rhythm(), 8, "rhythm still custom at 1999 ms")
    host.set_time(12000)
    host.pump()
    c.approx(host.lib.shim_get_amp(), 3.0, "reset: amp 3.00 Vpp", 1e-6)
    c.approx(host.lib.shim_get_bias(), 1.65, "reset: bias 1.65 V", 1e-6)
    c.approx(host.lib.shim_get_hum(), 0.0, "reset: hum 0.00 Vpp", 1e-6)
    c.approx(host.lib.shim_get_hr(), 75.0, "reset: HR 75 bpm", 1e-6)
    c.approx(host.lib.shim_get_ci(), 400.0, "reset: CI 400 ms", 1e-6)
    c.eq(host.lib.shim_get_rhythm(), 0, "reset: rhythm normal")
    c.eq(host.lib.shim_is_running(), 1, "reset: output on")
    c.eq(host.lib.shim_is_streaming(), 1, "reset: streaming on")
    c.eq(host.get_seq(), DEFAULT_SEQ, "reset: default custom sequence")
    c.eq(host.lib.shim_get_seq_len(), 4, "reset: sequence length 4")
    c.eq(host.seg_value(), 75, "reset: 7-seg shows 75 bpm")
    c.ok("OUT ON" in host.peek_row(0), "reset: header shows OUT ON")
    c.eq(host.peek_row(13).strip(), "---", "reset: row 6 back to ---")
    c.ok(host.peek_row(8).rstrip().endswith("NORMAL"), "reset: rhythm row shows NORMAL")
    host.set_time(15000)
    host.pump()
    c.approx(host.lib.shim_get_amp(), 3.0, "reset fires once, nothing else changes")
    host.inject_release(16)
    host.pump()

    # ---- long press ignored while in the editor --------------------------
    fresh(host)
    host.tap(10)
    host.set_time(1000)
    host.inject_key(16)
    host.ui_task()
    host.set_time(4000)
    host.pump()
    c.eq(host.lib.shim_get_rhythm(), 8, "long press 16 is ignored in the editor")
    c.eq(host.state()["page"], "seq", "still in editor")
    host.inject_release(16)
    host.pump()
    return c.result("16 held >= 2000 ms restores amp/bias/hum/HR/CI/rhythm/run/stream/sequence defaults; short and released presses do nothing")


# ===========================================================================
# 7. Auto-repeat timing on the simulated clock
# ===========================================================================
def check_autorepeat(host):
    c = Chk()
    fresh(host)
    select_row(host, 1)             # HR row, HR = 75
    host.set_time(0)

    # ---- 6 held: one event on press, none before 400 ms, then every 100 ms
    host.inject_key(6)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 76.0, "t=0: press acts at once (75 -> 76)", 1e-5)
    bad = []
    for t in range(1, 400):
        host.set_time(t)
        host.ui_task()
        if host.lib.shim_get_hr() != 76.0:
            bad.append((t, host.lib.shim_get_hr()))
            break
    c.eq(bad, [], "no repeat before 400 ms (checked every ms 1..399)")
    host.set_time(400)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 77.0, "t=400: first repeat", 1e-5)
    for t in list(range(401, 500)) + list(range(501, 600)) + list(range(601, 700)):
        host.set_time(t)
        host.ui_task()
        want = 77.0 if t < 500 else (78.0 if t < 600 else 79.0)
        if host.lib.shim_get_hr() != want:
            bad.append((t, host.lib.shim_get_hr()))
            break
    c.eq(bad, [], "repeats only at 400, 500, 600")
    host.set_time(700)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 80.0, "t=700: fourth repeat", 1e-5)
    host.set_time(799)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 80.0, "t=799: still 80", 1e-5)
    host.set_time(800)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 81.0, "t=800: next repeat exactly 100 ms later", 1e-5)

    # release stops the repeat
    host.inject_release(6)
    host.ui_task()
    for t in (900, 1000, 1500, 2500):
        host.set_time(t)
        host.pump()
    c.approx(host.lib.shim_get_hr(), 81.0, "release stops auto-repeat", 1e-5)

    # a new press restarts the 400 ms delay
    host.set_time(3000)
    host.inject_key(6)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 82.0, "new press acts at once", 1e-5)
    host.set_time(3399)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 82.0, "new hold: nothing at +399 ms", 1e-5)
    host.set_time(3400)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 83.0, "new hold repeats at +400 ms", 1e-5)
    host.inject_release(6)
    host.ui_task()

    # ---- 4 held repeats downward ------------------------------------------
    host.set_time(5000)
    host.inject_key(4)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 82.0, "4 press: 83 -> 82", 1e-5)
    host.set_time(5400)
    host.ui_task()
    host.set_time(5500)
    host.ui_task()
    c.approx(host.lib.shim_get_hr(), 80.0, "4 repeats at 400 and 500 ms", 1e-5)
    host.inject_release(4)
    host.ui_task()

    # ---- 2 held moves the selection ----------------------------------------
    fresh(host)
    host.set_time(0)
    host.inject_key(2)
    host.ui_task()
    c.eq(host.state()["sel"], 1, "2 press: sel 0 -> 1")
    host.set_time(399)
    host.ui_task()
    c.eq(host.state()["sel"], 1, "2 held: still 1 at 399 ms")
    for t, want in ((400, 2), (500, 3), (600, 4), (700, 5), (800, 0), (900, 1)):
        host.set_time(t)
        host.ui_task()
        c.eq(host.state()["sel"], want, f"2 held: sel at {t} ms")
    host.inject_release(2)
    host.ui_task()
    host.set_time(1300)
    host.pump()
    c.eq(host.state()["sel"], 1, "2 release stops selection repeat")

    # ---- 8 held moves the selection up -------------------------------------
    host.set_time(2000)
    host.inject_key(8)
    host.ui_task()
    c.eq(host.state()["sel"], 0, "8 press: sel 1 -> 0")
    host.set_time(2400)
    host.ui_task()
    c.eq(host.state()["sel"], 5, "8 repeat at +400 ms wraps to 5")
    host.inject_release(8)
    host.ui_task()

    # ---- non-repeatable keys act once even if no release arrives ----------
    fresh(host)
    host.set_time(0)
    host.inject_key(5)
    host.ui_task()
    c.eq(host.lib.shim_is_running(), 0, "5 held: toggles once")
    for t in (100, 399, 400, 500, 1000, 3000):
        host.set_time(t)
        host.ui_task()
    c.eq(host.lib.shim_is_running(), 0, "5 does not auto-repeat (no release injected)")
    host.inject_release(5)
    host.ui_task()
    # 10 held enters the editor once and stays
    host.inject_key(10)
    host.ui_task()
    c.eq(host.state()["page"], "seq", "10 held: opens editor once")
    host.set_time(4000)
    host.ui_task()
    c.eq(host.state()["page"], "seq", "10 does not auto-repeat")
    host.inject_release(10)
    host.ui_task()
    # 3 held inserts exactly one copy
    host.inject_key(3)
    host.ui_task()
    c.eq(host.lib.shim_get_seq_len(), 5, "3 held: one insert on press")
    host.set_time(5000)
    host.ui_task()
    c.eq(host.lib.shim_get_seq_len(), 5, "3 does not auto-repeat")
    host.inject_release(3)
    host.ui_task()
    # 5 held in the editor does not toggle the field repeatedly
    host.inject_key(5)
    host.ui_task()
    c.eq(host.state()["field"], "ms", "5 held: field tpl -> ms once")
    host.set_time(6000)
    host.ui_task()
    c.eq(host.state()["field"], "ms", "5 does not auto-repeat in the editor")
    host.inject_release(5)
    host.ui_task()

    # ---- auto-repeat works in the editor as well ---------------------------
    fresh(host)
    host.set_seq([("N", 800)] * 16)
    host.pump()
    host.tap(10)
    host.set_time(0)
    host.inject_key(2)
    host.ui_task()
    c.eq(host.state()["slot"], 1, "editor: 2 press slot 0 -> 1")
    host.set_time(400)
    host.ui_task()
    c.eq(host.state()["slot"], 2, "editor: 2 repeat at +400 ms -> slot 2")
    host.set_time(500)
    host.ui_task()
    c.eq(host.state()["slot"], 3, "editor: 2 repeat at +500 ms -> slot 3")
    host.inject_release(2)
    host.ui_task()
    # hold 6 on the interval field: +10 ms per repeat
    host.tap(5)                      # field ms
    host.set_time(1000)
    host.inject_key(6)
    host.ui_task()
    c.eq(host.get_seq()[3], ("normal", 810.0), "editor: 6 press 800 -> 810")
    host.set_time(1400)
    host.ui_task()
    host.set_time(1500)
    host.ui_task()
    c.eq(host.get_seq()[3], ("normal", 830.0), "editor: 6 repeats 810 -> 820 -> 830")
    host.inject_release(6)
    host.ui_task()
    return c.result("keys 2/4/6/8 repeat 400 ms after press then every 100 ms on both pages; release stops; other keys never repeat")


# ===========================================================================
# 8. Redraw discipline, draw-call sizes and per-call / per-20 ms budget
# ===========================================================================
def check_redraw(host):
    c = Chk()
    budget = host.budget_bytes()
    max_call = host.max_call_bytes()
    c.eq(budget, 7200, "C budget per EcgUi_Task call")
    c.eq(max_call, 2400, "C max bytes per single draw call")

    # ---- initial full redraw: budget-limited per call, no huge op ---------
    fresh(host, rhythm="normal")
    st = host.stats()
    c.ok(st["text_calls"] >= 240, f"initial redraw drew the text rows ({st['text_calls']} glyph calls)")
    c.ok(st["task_calls_with_draw"] >= 10, f"initial redraw spread over {st['task_calls_with_draw']} Task calls")
    c.ok(st["task_bytes"] > 60000, f"initial redraw really painted the whole screen ({st['task_bytes']} bytes)")
    c.ok(st["max_task_bytes"] <= budget, f"initial: max bytes per Task call {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call, f"initial: max bytes per draw call {st['max_op_bytes']} <= {max_call}")
    c.eq(st["full_ops"], 0, "initial: no single full-area op")
    c.ok(st["max_op_px"] <= 128, f"initial: largest op is one 8x16 glyph ({st['max_op_px']} px)")

    # ---- steady state main page with the sweep running ---------------------
    host.set_time(1000)             # hint index 0, same as at init
    host.stats_reset()
    for ms in range(20):
        host.set_time(1000 + ms)
        if ms % 10 == 0:
            host.render(20)         # 4 display samples -> one 10 ms column
        host.ui_task()
    st = host.stats()
    c.ok(st["task_calls"] == 20, f"steady: 20 Task calls ({st['task_calls']})")
    c.ok(st["text_calls"] == 0, f"steady 20 ms: no text cell redrawn ({st['text_calls']})")
    c.ok(st["op_calls"] > 0, "steady 20 ms: sweep drew its two columns")
    c.ok(st["op_calls"] <= 24, f"steady 20 ms: draw-call count {st['op_calls']} <= 24")
    c.ok(st["op_bytes"] <= budget, f"steady 20 ms: total bytes {st['op_bytes']} <= budget {budget}")
    c.ok(st["task_bytes"] == st["op_bytes"], "steady: all drawing accounted to Task calls")
    c.ok(st["max_task_bytes"] <= budget, f"steady: max Task call {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call, f"steady: max draw call {st['max_op_bytes']} <= {max_call}")
    c.eq(st["full_ops"], 0, "steady: no full-area redraw op")
    c.ok(st["rect_calls"] == st["op_calls"], "steady: only rectangle draws (erase bar, grid, trace)")
    # expected: 2 ticks x (background + 5 grid pixels or vline + trace) <= 14 ops
    c.ok(st["op_calls"] >= 4, "steady: sweep ops present")
    st_20 = (st["op_calls"], st["op_bytes"], st["max_task_bytes"], st["max_op_bytes"])
    # trace pixels: the 2 columns drawn must be present on the canvas
    canvas = host.canvas()
    wave = canvas[16:128, :]
    trace_px = int(np.count_nonzero(wave == WAVE_COLOR))
    c.ok(trace_px >= 2, f"steady: two trace columns drawn ({trace_px} px)")

    # ---- longer run: 100 ms, still far inside budget per call ---------------
    host.stats_reset()
    for ms in range(100):
        host.set_time(2000 + ms)
        if ms % 10 == 0:
            host.render(20)
        host.ui_task()
    st = host.stats()
    c.ok(st["text_calls"] == 0, f"100 ms steady: zero text redraws ({st['text_calls']})")
    c.ok(st["max_task_bytes"] <= budget, f"100 ms steady: max Task call {st['max_task_bytes']} <= {budget}")
    c.ok(st["op_bytes"] <= 5 * budget, f"100 ms steady: total bytes {st['op_bytes']} <= 5 budgets ({5 * budget})")
    c.ok(st["max_op_bytes"] <= max_call and st["full_ops"] == 0, "100 ms steady: per-op limits held")
    c.ok(st["op_calls"] <= 100, f"100 ms steady: {st['op_calls']} draw calls <= 100")
    steady_msg = (f"steady 20 ms window: {st_20[0]} draw calls / {st_20[1]} bytes, "
                  f"max Task call {st_20[2]} B, max draw call {st_20[3]} B")

    # ---- changing the selected row: 60 cells, chunked within the budget ----
    fresh(host)
    host.set_time(4000)
    host.pump()
    host.stats_reset()
    host.inject_key(2)
    host.inject_release(2)
    host.ui_task()
    first = host.stats()
    c.ok(first["op_bytes"] <= budget, f"row change first Task call {first['op_bytes']} bytes <= {budget}")
    c.ok(host.busy(), "row change still pending after one Task call")
    host.pump()
    st = host.stats()
    c.eq(st["text_calls"], 60, f"row change redraws exactly two rows (60 glyphs); got {st}")
    c.eq(st["op_bytes"], 60 * 256, "row change bytes = 60 glyphs x 256")
    c.ok(st["task_calls_with_draw"] >= 3, f"row change spread over {st['task_calls_with_draw']} Task calls")
    c.ok(st["max_task_bytes"] <= budget, f"row change max Task call {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call, f"row change max draw call {st['max_op_bytes']} <= {max_call}")
    c.eq(st["full_ops"], 0, "row change: no full-area op")

    # ---- hint rotation at 3 s: footer only, still within budget -------------
    host.set_time(2990)
    host.pump()
    host.stats_reset()
    for t in (3000, 3010, 3020):
        host.set_time(t)
        host.ui_task()
    host.pump()
    st = host.stats()
    c.eq(st["text_calls"], 27, f"footer rotation redraws only the 27 cells that differ between the two hints; got {st}")
    c.ok(st["max_task_bytes"] <= budget, f"footer rotation max Task call {st['max_task_bytes']} <= {budget}")
    c.ok("HOLD 16: RESET DEFAULTS"[:10] in host.peek_row(14), f"second hint visible: {host.peek_row(14)!r}")
    c.eq(st["full_ops"], 0, "footer rotation: no full-area op")

    # ---- row edit while the sweep runs: both fit, budget still holds --------
    host.set_time(3990)
    host.pump()
    host.stats_reset()
    host.inject_key(6)
    host.inject_release(6)
    for ms in range(20):
        host.set_time(4000 + ms)
        if ms % 10 == 0:
            host.render(20)
        host.ui_task()
    host.pump()
    st = host.stats()
    c.ok(st["text_calls"] >= 1, "edit + sweep: edited value glyph redrawn")
    c.ok(st["op_bytes"] > 0 and st["max_task_bytes"] <= budget, f"edit + sweep: max Task call {st['max_task_bytes']} <= {budget}")
    c.ok(st["max_op_bytes"] <= max_call and st["full_ops"] == 0, "edit + sweep: per-op limits held")
    c.approx(host.lib.shim_get_hr(), 76.0, "edit + sweep: key 6 edited HR (row 1 selected)", 1e-5)
    return c.result(f"budget {budget} B/Task call, {max_call} B/draw call; {steady_msg}; "
                    "row change 60 glyphs over 3 calls; no full-area redraw in steady state")


# ===========================================================================
# 9. Protocol test hooks KEY / UI
# ===========================================================================
def check_protocol(host):
    c = Chk()
    host.configure()                # defaults, streaming off
    host.proto_init()
    host.capture_reset()
    host.lib.shim_proto_pump()      # port configured
    host.capture_reset()
    host.ui_init()
    host.pump()

    def cmd(text):
        return host.command(text)

    c.eq(cmd("PING"), "OK PONG", "PING still works")
    c.eq(cmd("UI"), "OK ui page=main sel=0 run=1 clip=0 slot=0 field=tpl seqlen=4", "UI initial state")
    c.eq(cmd("KEY 2"), "OK key=2", "KEY 2 reply")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=1 run=1 clip=0 slot=0 field=tpl seqlen=4", "KEY 2 moved selection")
    c.eq(cmd("KEY 8"), "OK key=8", "KEY 8 reply")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=0 run=1 clip=0 slot=0 field=tpl seqlen=4", "KEY 8 moved selection back")
    c.eq(cmd("KEY 5"), "OK key=5", "KEY 5 reply")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=0 run=0 clip=0 slot=0 field=tpl seqlen=4", "KEY 5 toggled run off")
    c.eq(cmd("GET").split(" rhythm")[0], "OK run=0 amp=3.00 hum=0.00 hr=75.0", "GET agrees run=0")
    c.eq(cmd("KEY 5"), "OK key=5", "KEY 5 again")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=0 run=1 clip=0 slot=0 field=tpl seqlen=4", "KEY 5 toggled run on")

    # editor round trip from the brief: 10, 3, 6, 10
    c.eq(cmd("SEQ"), "OK seq=N,800,N,800,V,400,N,1250", "SEQ before editor round trip")
    c.eq(cmd("KEY 10"), "OK key=10", "KEY 10 reply")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=seq sel=0 run=1 clip=0 slot=0 field=tpl seqlen=4", "KEY 10 opened the editor")
    c.ok("rhythm=custom" in cmd("GET"), "GET: opening editor switched rhythm to custom")
    c.eq(cmd("KEY 3"), "OK key=3", "KEY 3 insert reply")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=seq sel=0 run=1 clip=0 slot=1 field=tpl seqlen=5", "KEY 3 inserted a copy (len 5)")
    c.eq(cmd("SEQ"), "OK seq=N,800,N,800,N,800,V,400,N,1250", "SEQ after insert")
    c.eq(cmd("KEY 6"), "OK key=6", "KEY 6 reply")
    host.pump()
    c.eq(cmd("SEQ"), "OK seq=N,800,V,800,N,800,V,400,N,1250", "SEQ after KEY 6 changed slot 2 template to V")
    c.eq(cmd("UI"), "OK ui page=seq sel=0 run=1 clip=0 slot=1 field=tpl seqlen=5", "UI in editor after edit")
    c.eq(cmd("KEY 5"), "OK key=5", "KEY 5 in editor")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=seq sel=0 run=1 clip=0 slot=1 field=ms seqlen=5", "KEY 5 switched highlighted field to ms")
    c.eq(cmd("KEY 6"), "OK key=6", "KEY 6 on ms field")
    host.pump()
    c.eq(cmd("SEQ"), "OK seq=N,800,V,810,N,800,V,400,N,1250", "KEY 6 on ms field +10 ms")
    c.eq(cmd("KEY 5"), "OK key=5", "KEY 5 back to tpl")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=seq sel=0 run=1 clip=0 slot=1 field=tpl seqlen=5", "field back to tpl")
    c.eq(cmd("KEY 10"), "OK key=10", "KEY 10 back")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=0 run=1 clip=0 slot=1 field=tpl seqlen=5", "KEY 10 back on main page")
    c.ok("rhythm=custom" in cmd("GET"), "GET: rhythm stays custom after editor")
    c.eq(cmd("SEQ"), "OK seq=N,800,V,810,N,800,V,400,N,1250", "SEQ final after round trip")

    # clip flag
    c.eq(cmd("SET AMP 3.3"), "OK run=1 amp=3.30 hum=0.00 hr=75.0 rhythm=custom stream=0 amp_unit=Vpp bias=1.65 ci=400 seqlen=5", "SET AMP 3.3 reply")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=0 run=1 clip=0 slot=1 field=tpl seqlen=5", "AMP 3.3 at mid bias touches the rails exactly: clip=0")
    c.ok("OK " in cmd("SET HUM 0.5"), "SET HUM 0.5")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=0 run=1 clip=1 slot=1 field=tpl seqlen=5", "AMP 3.3 + HUM 0.5: clip=1")
    c.ok("CLIP" in host.peek_row(0), "LCD header shows CLIP marker")
    cmd("SET AMP 3.0")
    cmd("SET HUM 0")
    c.ok("OK " in cmd("SET BIAS 3.2"), "SET BIAS 3.2")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=0 run=1 clip=1 slot=1 field=tpl seqlen=5", "bias 3.2 + amp 3.0: clip=1")
    c.ok("OK " in cmd("SET BIAS 1.65"), "SET BIAS back")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=0 run=1 clip=0 slot=1 field=tpl seqlen=5", "clip=0 again")

    # invalid keys
    before = cmd("UI")
    for bad in ["KEY", "KEY 0", "KEY 17", "KEY abc", "KEY -1", "KEY 5 6", "KEY 05x",
                "KEY 1.5", "KEY +5", "KEY 99999999999999999999", "KEY 0x10"]:
        c.eq(cmd(bad), "ERR bad key", f"{bad!r} rejected")
    c.eq(cmd("UI"), before, "invalid KEY commands leave UI state unchanged")
    c.eq(cmd("KEY 1"), "OK key=1", "KEY 1 accepted (unassigned key)")
    c.eq(cmd("KEY 16"), "OK key=16", "KEY 16 accepted (tap does not trigger long press)")
    host.set_time(10000)
    host.pump()
    c.eq(cmd("UI"), before, "KEY 1/16 do not change UI state; no repeat or reset from injected taps")
    c.ok("rhythm=custom" in cmd("GET"), "KEY 16 tap did not reset settings")
    c.eq(cmd("key 2"), "OK key=2", "KEY is case-insensitive")
    host.pump()
    c.eq(cmd("UI"), "OK ui page=main sel=1 run=1 clip=0 slot=1 field=tpl seqlen=5", "lowercase key 2 applied")
    # help text unchanged
    c.ok(cmd("HELP").startswith("OK commands: PING INFO GET LIST HELP SEQ | SET AMP"), "HELP unchanged")
    c.ok("KEY" not in cmd("HELP"), "test hooks not advertised in HELP")
    return c.result("KEY n injects a tap (press+release) into the UI queue, invalid keys rejected; UI reports page/sel/run/clip/slot/field/seqlen")


# ===========================================================================
# 10. UI never caches settings: changes made over USB show up on the LCD
# ===========================================================================
def check_external_changes(host):
    c = Chk()
    fresh(host)
    L = host.lib
    L.shim_set_amp(1.5)
    L.shim_set_bias(2.0)
    L.shim_set_hum(0.1)
    L.shim_set_hr(90.0)
    L.shim_set_rhythm(6)            # lbbb
    host.pump()
    c.eq(host.peek_row(8).rstrip().endswith("LBBB"), True, "rhythm row follows USB rhythm lbbb")
    c.ok(host.peek_row(9).rstrip().endswith("90 bpm"), f"HR row follows USB 90 bpm: {host.peek_row(9)!r}")
    c.ok(host.peek_row(10).rstrip().endswith("1.50 Vpp"), f"AMP row follows USB: {host.peek_row(10)!r}")
    c.ok(host.peek_row(11).rstrip().endswith("2.00 V"), f"BIAS row follows USB: {host.peek_row(11)!r}")
    c.ok(host.peek_row(12).rstrip().endswith("0.10 Vpp"), f"HUM row follows USB: {host.peek_row(12)!r}")
    c.eq(host.peek_row(13).strip(), "---", "LBBB row 6 is ---")
    c.eq(host.clipping(), 0, "bias 2.0 amp 1.5 hum 0.1: |0.35|+0.75+0.05 = 1.15 <= 1.65 no clip")
    c.ok("CLIP" not in host.peek_row(0), "no CLIP marker")
    L.shim_set_bias(3.15)
    host.pump()
    c.eq(host.clipping(), 1, "bias 3.15 amp 1.5 hum 0.1: 1.5+0.75+0.05=2.3 > 1.65 clip")
    c.ok("CLIP" in host.peek_row(0), "CLIP marker shown after USB change")
    c.ok(host.peek_row(11).rstrip().endswith("3.15 V"), "BIAS row updated to 3.15 V")
    L.shim_set_running(0)
    host.pump()
    c.ok("OUT OFF" in host.peek_row(0), "header OUT OFF after USB RUN 0")
    c.eq(host.seg_value(), SEG_BLANK, "7-seg blank after USB RUN 0")
    L.shim_set_running(1)
    host.pump()
    c.ok("OUT ON" in host.peek_row(0), "header OUT ON after USB RUN 1")
    c.eq(host.seg_value(), 90, "7-seg back to HR 90")

    # the UI's own edits go straight to the engine getters
    select_row(host, 2)
    host.tap(6)
    c.approx(L.shim_get_amp(), 1.55, "UI edit visible in engine getter immediately")
    # selection follows rhythm switching over USB: row 6 shows CI
    L.shim_set_rhythm(1)
    host.pump()
    c.ok(host.peek_row(13).startswith(" CI") and host.peek_row(13).rstrip().endswith("400 ms"),
         f"row 6 became CI after USB rhythm change: {host.peek_row(13)!r}")
    select_row(host, 5)
    host.tap(6)
    c.approx(L.shim_get_ci(), 410.0, "CI adjustable after USB switched to bigeminy", 1e-5)

    # editor follows SET SEQ made over USB while the editor is open
    host.tap(10)
    host.set_seq([("L", 600), ("R", 700), ("V", 500)])
    host.pump()
    c.eq(host.peek_row(0).rstrip(), "CUSTOM SEQUENCE  3/16", "editor header follows USB sequence length")
    c.eq(host.peek_row(1).rstrip(), "  1  L   600ms", "slot 1 follows USB")
    c.eq(host.peek_row(2).rstrip(), "  2  R   700ms", "slot 2 follows USB")
    c.eq(host.peek_row(3).rstrip(), "  3  V   500ms", "slot 3 follows USB")
    c.eq(host.peek_row(4), " " * 30, "old slot 4 cleared")
    # narrow the sequence over USB while the cursor sits on slot 3 (index 2)
    host.tap(2)
    host.tap(2)
    c.eq(host.state()["slot"], 2, "cursor on slot 3")
    host.set_seq([("L", 600)])
    host.pump()
    c.eq(host.state()["slot"], 0, "cursor clamped after USB shrank the sequence")
    c.eq(host.seg_value(), 100, "7-seg mean rate of the USB-edited sequence (60000/600=100)")
    return c.result("USB changes to settings and sequence redraw the LCD and 7-seg; UI edits hit engine getters at once")


# ===========================================================================
# 11. Renders / PNG snapshots
# ===========================================================================
def render_main_normal(host, path):
    host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65)
    host.ui_init()
    host.pump()
    for _ in range(240):
        host.render(20)             # 4 display samples = one 10 ms column
        host.ui_task()
    host.pump()
    rgb = hostlib.rgb565_to_rgb888(host.canvas())
    hostlib.write_png(path, rgb)
    return host.canvas()


def render_main_custom_clip(host, path):
    host.configure(rhythm="custom", hr=75.0, amp=3.0, hum=0.5, bias=1.65)
    host.ui_init()
    host.pump()
    for _ in range(240):
        host.render(20)
        host.ui_task()
    host.pump()
    rgb = hostlib.rgb565_to_rgb888(host.canvas())
    hostlib.write_png(path, rgb)
    return host.canvas()


def render_main_off(host, path):
    host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65)
    host.lib.shim_set_running(0)
    host.ui_init()
    host.pump()
    host.render(4000)               # let the output fade to the bias level
    host.drain_display()
    for _ in range(240):
        host.render(20)
        host.ui_task()
    host.pump()
    rgb = hostlib.rgb565_to_rgb888(host.canvas())
    hostlib.write_png(path, rgb)
    return host.canvas()


def render_editor(host, path, field="tpl"):
    host.configure()
    host.ui_init()
    host.pump()
    host.tap(10)
    if field == "ms":
        host.tap(5)
    host.pump()
    rgb = hostlib.rgb565_to_rgb888(host.canvas())
    hostlib.write_png(path, rgb)
    return host.canvas()


def render_editor_slot16(host, path):
    seq = [("N", 800), ("N", 760), ("V", 420), ("N", 1100), ("N", 800), ("L", 900),
           ("N", 820), ("V", 400), ("N", 1150), ("R", 880), ("N", 780), ("N", 800),
           ("V", 380), ("N", 1200), ("L", 850), ("N", 900)]
    host.configure()
    host.set_seq(seq)
    host.ui_init()
    host.pump()
    host.tap(10)
    for _ in range(15):
        host.tap(2)
    host.pump()
    rgb = hostlib.rgb565_to_rgb888(host.canvas())
    hostlib.write_png(path, rgb)
    return host.canvas()


def mrow(label, value=""):
    """Expected main-page parameter row: label at col 1, value right aligned
    ending at col 28, 30 characters total."""
    if value:
        return (" " + label).ljust(29 - len(value)) + value + " "
    return (" " + label).ljust(30)


def hdr_main(run=True, clip=False):
    s = ("ECG-Gen 1.1").ljust(19 if run else 18)
    s += "OUT ON" if run else "OUT OFF"
    s += (" " + "CLIP") if clip else " " * 5
    return s


def check_snapshots(host):
    c = Chk()
    names_expected = ["editor_ms.png", "editor_slot16.png", "editor_tpl.png",
                      "main_custom_clip.png", "main_normal.png", "main_off.png"]

    img = render_main_normal(host, SNAP_DIR / "main_normal.png")
    c.eq(img.shape, (240, 240), "main_normal canvas 240x240")
    c.ok(int((img != 0).sum()) > 5000, f"main_normal: canvas painted ({int((img != 0).sum())} non-black px)")
    wave = img[16:128, :]
    trace_px = int(np.count_nonzero(wave == WAVE_COLOR))
    grid_px = int(np.count_nonzero(wave == GRID_COLOR))
    c.ok(trace_px > 500, f"main_normal: green ECG trace in waveform area ({trace_px} px)")
    c.ok(grid_px > 1000, f"main_normal: grid drawn ({grid_px} px)")
    c.eq(int(np.count_nonzero(img == CLIP_BG)), 0, "main_normal: no CLIP marker")
    c.ok(int(np.count_nonzero(img[0:16, :] == 0xF7DF)) > 40, f"main_normal: header title drawn in COL_TEXT ({int(np.count_nonzero(img[0:16, :] == 0xF7DF))} px)")
    c.ok(int(np.count_nonzero(img[0:16, :] == 0x67F0)) > 20, "main_normal: green OUT ON text drawn")
    c.eq(host.peek_row(0), hdr_main(True, False), "main_normal header text")
    c.eq(host.peek_row(8), mrow("RHYTHM", "NORMAL"), "main_normal row RHYTHM")
    c.eq(host.peek_row(9), mrow("HR", "75 bpm"), "main_normal row HR")
    c.eq(host.peek_row(10), mrow("AMP", "3.00 Vpp"), "main_normal row AMP")
    c.eq(host.peek_row(11), mrow("BIAS", "1.65 V"), "main_normal row BIAS")
    c.eq(host.peek_row(12), mrow("HUM", "0.00 Vpp"), "main_normal row HUM")
    c.eq(host.peek_row(13), mrow("---"), "main_normal row 6 ---")
    c.eq(host.peek_row(14).rstrip(), "2/8 SEL 4/6 ADJ 5 RUN 10 SEQ", "main_normal footer hint")
    c.eq(host.state()["sel"], 0, "main_normal row 0 selected")

    img = render_main_custom_clip(host, SNAP_DIR / "main_custom_clip.png")
    c.ok(int(np.count_nonzero(img[0:16, 208:240] == CLIP_BG)) > 100,
         "main_custom_clip: amber CLIP chip painted at cols 26..29")
    c.eq(host.peek_row(0), hdr_main(True, True), "main_custom_clip header text")
    c.eq(host.peek_row(8), mrow("RHYTHM", "CUSTOM"), "main_custom_clip rhythm row")
    c.eq(host.peek_row(13), mrow("SEQ", "EDIT >"), "main_custom_clip row 6 SEQ EDIT >")
    c.eq(host.clipping(), 1, "main_custom_clip: clip flag set")
    c.eq(int(np.count_nonzero(img[16:128, :] == WAVE_COLOR)) > 500, True,
         "main_custom_clip: waveform trace drawn")

    img = render_main_off(host, SNAP_DIR / "main_off.png")
    c.eq(host.peek_row(0), hdr_main(False, False), "main_off header text")
    c.eq(host.seg_value(), SEG_BLANK, "main_off: 7-seg blank")
    wave = img[16:128, :]
    flat_px = int(np.count_nonzero(wave == WAVE_COLOR))
    rows = np.nonzero((wave == WAVE_COLOR).any(axis=1))[0] + 16
    c.ok(200 <= flat_px <= 1200, f"main_off: flat bias line across the sweep ({flat_px} px)")
    c.ok(len(rows) > 0 and all(64 <= int(r) <= 80 for r in rows),
         f"main_off: trace stays at mid-scale 1.65 V (rows {rows.tolist()})")
    c.eq(host.peek_row(8), mrow("RHYTHM", "NORMAL"), "main_off rhythm row still shown")

    img_tpl = render_editor(host, SNAP_DIR / "editor_tpl.png", "tpl")
    c.eq(host.state(), {"page": "seq", "sel": 0, "slot": 0, "field": "tpl"}, "editor_tpl state")
    blue_tpl = int(np.count_nonzero(img_tpl == EDIT_SEL_BG))
    yellow_tpl = int(np.count_nonzero(img_tpl == EDIT_FLD_BG))
    c.ok(blue_tpl > 1000, f"editor_tpl: blue selected row background ({blue_tpl} px)")
    c.ok(30 < yellow_tpl < 128, f"editor_tpl: one template cell highlighted yellow ({yellow_tpl} px)")
    c.eq(host.peek_row(0).rstrip(), "CUSTOM SEQUENCE  4/16", "editor_tpl header text")
    c.eq(host.peek_row(1).rstrip(), "  1  N   800ms", "editor_tpl row 1")
    c.eq(host.peek_row(2).rstrip(), "  2  N   800ms", "editor_tpl row 2")
    c.eq(host.peek_row(3).rstrip(), "  3  V   400ms", "editor_tpl row 3")
    c.eq(host.peek_row(4).rstrip(), "  4  N  1250ms", "editor_tpl row 4")
    c.eq(host.peek_row(5), " " * 30, "editor_tpl row 5 blank")
    c.eq(host.peek_row(14).rstrip(), "2/8 SEL 4/6 EDIT 5 FLD 10 BACK", "editor_tpl footer hint")

    img_ms = render_editor(host, SNAP_DIR / "editor_ms.png", "ms")
    c.eq(host.state(), {"page": "seq", "sel": 0, "slot": 0, "field": "ms"}, "editor_ms state")
    blue_ms = int(np.count_nonzero(img_ms == EDIT_SEL_BG))
    yellow_ms = int(np.count_nonzero(img_ms == EDIT_FLD_BG))
    c.ok(blue_ms > 1000, f"editor_ms: blue selected row background ({blue_ms} px)")
    c.ok(yellow_ms > 3 * yellow_tpl, f"editor_ms: four-cell interval field highlighted yellow ({yellow_ms} px)")
    c.ok(yellow_ms < 4 * 128, "editor_ms: highlight limited to the interval field")
    c.eq(host.peek_row(1).rstrip(), "  1  N   800ms", "editor_ms row 1 text unchanged")

    img16 = render_editor_slot16(host, SNAP_DIR / "editor_slot16.png")
    c.eq(host.state(), {"page": "seq", "sel": 0, "slot": 15, "field": "tpl"}, "editor_slot16 state")
    c.eq(host.peek_row(0).rstrip(), "CUSTOM SEQUENCE  16/16", "editor_slot16 header text")
    c.eq(host.peek_row(1).rstrip(), "  4  N  1100ms", "editor_slot16 top visible row is slot 4")
    c.eq(host.peek_row(2).rstrip(), "  5  N   800ms", "editor_slot16 row 2 is slot 5")
    c.eq(host.peek_row(13).rstrip(), " 16  N   900ms", "editor_slot16 bottom visible row is slot 16")
    c.ok(int(np.count_nonzero(img16 == EDIT_SEL_BG)) > 1000, "editor_slot16: selected slot 16 row painted blue")
    c.eq(int(np.count_nonzero(img16[16:128, :] == GRID_COLOR)) + int(np.count_nonzero(img16[16:128, :] == WAVE_COLOR)), 0,
         "editor_slot16: no waveform grid/trace left in the slot rows area")

    names = sorted(p.name for p in SNAP_DIR.glob("*.png"))
    c.eq(names, names_expected, "snapshot files in tests/ui/snapshots")
    return c.result("PNGs written: " + ", ".join(names))


CHECKS = [
    ("1 selection and rhythm cycling", check_selection_rhythm),
    ("2 adjustment steps and clamping", check_adjustments),
    ("3 output toggle (key 5, KEY1)", check_output_toggle),
    ("4 7-segment display", check_seg),
    ("5 sequence editor", check_editor),
    ("6 long press 16 resets defaults", check_longpress),
    ("7 auto-repeat timing", check_autorepeat),
    ("8 redraw discipline and draw budget", check_redraw),
    ("9 protocol hooks KEY / UI", check_protocol),
    ("10 USB edits shown on LCD", check_external_changes),
    ("11 snapshots", check_snapshots),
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
