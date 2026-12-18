"""Build and load the native UI test DLL (MSVC + ctypes).

The DLL contains the real engine (App/Src/ecg_engine.c through tests/shim.c),
the template tables, the protocol parser/hooks, App/Src/ui.c, the generated
Chinese string/glyph table App/Src/ui_zh_font.c and the PC board backend
tests/ui/pcboard.c, which implements board.h on a 240x240 RGB565 canvas using
the real LCD font table App/Drv/LCD/lcdfont.c plus 16x16 CJK glyphs.
Build output goes to tests/ui/build/ (git-ignored).

UI introspection notes:
  pc_get_state(page, sel, editing) fills Host.state(); ``editing`` is kept as
  an int 0/1 (the C flag) so assertions read like the protocol "UI" reply.
  pc_peek_row(row, out30) fills 30 Unicode codepoint cells: a wide (CJK)
  glyph's left cell holds its codepoint and the right cell holds
  UI_CP_WIDE_CONT (0xFFFFFFFF).  Host.peek_cells() returns the raw 30 cells;
  Host.peek_row() joins the visible characters (wide glyphs once).
  inject_key()/inject_release() pass key numbers 1..18 through unchanged:
  1..16 are the keypad matrix keys, 17 = BOARD_KEY_MINUS (left independent
  key, silkscreen KEY18, '-') and 18 = BOARD_KEY_PLUS (right independent key,
  silkscreen KEY17, '+').  Release 0 clears repeat/long-press tracking.
"""
from __future__ import annotations

import ctypes
import pathlib
import subprocess

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD_DIR = HERE / "build"
DLL_PATH = BUILD_DIR / "uitest.dll"
VCVARS = r"C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"

RHYTHM_KEYS = [
    "normal", "bigeminy", "trigeminy", "couplet",
    "vt", "afib", "lbbb", "rbbb",
]

W = 240
H = 240
WIDE_CONT = 0xFFFFFFFF

INPUTS = [
    ROOT / "tests" / "shim.c",
    ROOT / "tests" / "ui" / "pcboard.c",
    ROOT / "App" / "Src" / "ecg_engine.c",
    ROOT / "App" / "Src" / "ecg_templates.c",
    ROOT / "App" / "Src" / "ecg_proto.c",
    ROOT / "App" / "Src" / "ui.c",
    ROOT / "App" / "Src" / "ui_zh_font.c",
    ROOT / "App" / "Drv" / "LCD" / "lcdfont.c",
    ROOT / "App" / "Inc" / "ecg_engine.h",
    ROOT / "App" / "Inc" / "ecg_templates.h",
    ROOT / "App" / "Inc" / "ecg_proto.h",
    ROOT / "App" / "Inc" / "ui.h",
    ROOT / "App" / "Inc" / "ui_zh_font.h",
    ROOT / "App" / "Inc" / "board.h",
    ROOT / "App" / "Drv" / "LCD" / "lcdfont.h",
    ROOT / "tests" / "stubs" / "main.h",
    ROOT / "tests" / "stubs" / "dac.h",
    ROOT / "tests" / "stubs" / "tim.h",
    ROOT / "tests" / "stubs" / "usbd_def.h",
    ROOT / "tests" / "stubs" / "usbd_cdc_if.h",
]


def build(force: bool = False) -> bool:
    """Compile the DLL when it is missing or older than any input."""
    newest = max(p.stat().st_mtime for p in INPUTS)
    if not force and DLL_PATH.exists() and DLL_PATH.stat().st_mtime >= newest:
        return False
    if not pathlib.Path(VCVARS).exists():
        raise RuntimeError(f"vcvars64.bat not found: {VCVARS}")
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    cmd = (
        f'call "{VCVARS}" >nul 2>nul && '
        f'cl /nologo /LD /O2 /TC /W3 /D_CRT_SECURE_NO_WARNINGS '
        f'/I tests\\stubs /I App\\Inc /I App\\Drv\\LCD '
        f'/Fe:tests\\ui\\build\\uitest.dll /Fo:tests\\ui\\build\\ '
        f'tests\\shim.c App\\Src\\ecg_templates.c App\\Src\\ecg_proto.c '
        f'App\\Src\\ui.c App\\Src\\ui_zh_font.c App\\Drv\\LCD\\lcdfont.c '
        f'tests\\ui\\pcboard.c'
    )
    r = subprocess.run(cmd, shell=True, cwd=str(ROOT), capture_output=True,
                       text=True, encoding="mbcs", errors="replace")
    if r.returncode != 0 or not DLL_PATH.exists():
        raise RuntimeError("native UI build failed:\n" + r.stdout + "\n" + r.stderr)
    Host.last_build_output = r.stdout + r.stderr
    return True


class Host:
    """ctypes wrapper: engine, protocol and UI/PC backend."""

    last_build_output = ""

    def __init__(self) -> None:
        self.lib = ctypes.CDLL(str(DLL_PATH))
        L = self.lib
        p16 = ctypes.POINTER(ctypes.c_uint16)
        p8 = ctypes.POINTER(ctypes.c_uint8)
        p32 = ctypes.POINTER(ctypes.c_uint32)
        f = ctypes.c_float
        u8 = ctypes.c_uint8
        u16 = ctypes.c_uint16
        u32 = ctypes.c_uint32
        ci = ctypes.c_int

        # ---- engine / protocol shim (tests/shim.c) ----
        L.shim_fill.argtypes = [p16, u32]
        L.shim_init.argtypes = []
        for name in ("shim_set_amp", "shim_set_bias", "shim_set_hum",
                     "shim_set_hr", "shim_set_ci"):
            getattr(L, name).argtypes = [f]
        L.shim_set_rhythm.argtypes = [ci]
        L.shim_set_running.argtypes = [u8]
        L.shim_set_streaming.argtypes = [u8]
        for name in ("shim_get_amp", "shim_get_bias", "shim_get_hum",
                     "shim_get_hr", "shim_get_ci"):
            getattr(L, name).restype = f
        L.shim_get_rhythm.restype = ci
        L.shim_is_running.restype = u8
        L.shim_is_streaming.restype = u8
        L.shim_rhythm_from_key.argtypes = [ctypes.c_char_p]
        L.shim_rhythm_from_key.restype = ci
        L.shim_rhythm_key.argtypes = [ci]
        L.shim_rhythm_key.restype = ctypes.c_char_p
        L.shim_pop_telemetry.argtypes = [p16]
        L.shim_pop_telemetry.restype = u8
        L.shim_pop_display_sample.argtypes = [p16]
        L.shim_pop_display_sample.restype = u8
        L.shim_arb_begin.argtypes = [u32, f]
        L.shim_arb_begin.restype = u8
        L.shim_arb_append.argtypes = [p16, u32]
        L.shim_arb_append.restype = u8
        L.shim_arb_end.argtypes = []
        L.shim_arb_end.restype = u8
        L.shim_arb_stop.argtypes = []
        L.shim_arb_active.restype = u8
        L.shim_arb_len.restype = u32
        L.shim_arb_fs.restype = f
        L.shim_arb_written.restype = u32
        L.shim_arb_loading.restype = u8
        L.shim_arb_target_len.restype = u32
        L.shim_proto_init.argtypes = []
        L.shim_proto_rx.argtypes = [p8, u32]
        L.shim_proto_pump.argtypes = []
        L.shim_capture.restype = p8
        L.shim_capture_len.restype = u32
        L.shim_capture_reset.argtypes = []

        # ---- PC board backend (tests/ui/pcboard.c) ----
        L.pc_ui_init.argtypes = []
        L.pc_ui_task.argtypes = []
        L.pc_inject_key.argtypes = [u8]
        L.pc_inject_release.argtypes = [u8]
        L.pc_get_state.argtypes = [p8, p8, p8]
        L.pc_busy.restype = u8
        L.pc_clipping.restype = u8
        L.pc_budget_bytes.restype = u32
        L.pc_max_call_bytes.restype = u32
        L.pc_peek_row.argtypes = [u8, p32]
        L.pc_peek_row.restype = u8
        L.pc_set_time.argtypes = [u32]
        L.pc_get_time.restype = u32
        L.pc_seg_value.restype = u16
        L.pc_seg_updates.restype = u32
        L.pc_canvas.restype = p16
        L.pc_canvas_pixels.restype = u32
        L.pc_stats_reset.argtypes = []
        for name in ("pc_stat_op_calls", "pc_stat_op_px", "pc_stat_op_bytes",
                     "pc_stat_text_calls", "pc_stat_rect_calls",
                     "pc_stat_max_op_px", "pc_stat_max_op_bytes",
                     "pc_stat_full_ops", "pc_stat_task_calls",
                     "pc_stat_task_bytes", "pc_stat_max_task_bytes",
                     "pc_stat_max_task_ops", "pc_stat_task_calls_with_draw"):
            getattr(L, name).restype = u32

    # ---- engine (same API as the engine suite) --------------------------
    def init(self) -> None:
        self.lib.shim_init()

    def configure(self, rhythm: str = "normal", hr: float = 75.0,
                  amp: float = 3.0, hum: float = 0.0, ci: float = 400.0,
                  bias: float = 1.65, stream: int = 0) -> None:
        """Reset the engine, then apply a complete parameter set."""
        L = self.lib
        L.shim_init()
        L.shim_set_streaming(stream)
        L.shim_set_amp(amp)
        L.shim_set_bias(bias)
        L.shim_set_hum(hum)
        L.shim_set_hr(hr)
        L.shim_set_ci(ci)
        r = L.shim_rhythm_from_key(rhythm.encode("ascii"))
        if r < 0:
            raise ValueError(rhythm)
        L.shim_set_rhythm(r)

    def render(self, n: int, chunk: int = 0) -> np.ndarray:
        buf = np.zeros(int(n), dtype=np.uint16)
        fill = self.lib.shim_fill
        p = buf.ctypes.data_as(ctypes.POINTER(ctypes.c_uint16))
        if n > 0:
            fill(p, int(n))
        return buf

    def drain_display(self, limit: int = 4096):
        out = []
        v = ctypes.c_uint16(0)
        pop = self.lib.shim_pop_display_sample
        for _ in range(limit):
            if not pop(ctypes.byref(v)):
                break
            out.append(int(v.value))
        return out

    # ---- ARB ------------------------------------------------------------
    def arb_begin(self, count: int, fs: float) -> int:
        return int(self.lib.shim_arb_begin(int(count), float(fs)))

    def arb_append(self, samples) -> int:
        arr = np.asarray(samples, dtype=np.uint16)
        n = int(arr.size)
        if n == 0:
            dummy = (ctypes.c_uint16 * 1)()
            return int(self.lib.shim_arb_append(dummy, 0))
        p = arr.ctypes.data_as(ctypes.POINTER(ctypes.c_uint16))
        return int(self.lib.shim_arb_append(p, n))

    def arb_end(self) -> int:
        return int(self.lib.shim_arb_end())

    def arb_stop(self) -> None:
        self.lib.shim_arb_stop()

    def arb_active(self) -> int:
        return int(self.lib.shim_arb_active())

    def arb_len(self) -> int:
        return int(self.lib.shim_arb_len())

    def arb_fs(self) -> float:
        return float(self.lib.shim_arb_fs())

    def arb_written(self) -> int:
        return int(self.lib.shim_arb_written())

    def arb_loading(self) -> int:
        return int(self.lib.shim_arb_loading())

    def arb_target_len(self) -> int:
        return int(self.lib.shim_arb_target_len())

    def arb_load(self, samples, fs: float = 2000.0) -> None:
        """Begin/append/end in one call; raises when the engine rejects."""
        samples = [int(x) for x in samples]
        if not self.arb_begin(len(samples), fs):
            raise RuntimeError("arb_begin rejected")
        if not self.arb_append(samples):
            raise RuntimeError("arb_append rejected")
        if not self.arb_end():
            raise RuntimeError("arb_end rejected")

    # ---- protocol -------------------------------------------------------
    def proto_init(self) -> None:
        self.lib.shim_proto_init()

    def proto_rx(self, data: bytes) -> None:
        n = len(data)
        if n:
            arr = (ctypes.c_uint8 * n).from_buffer_copy(data)
            self.lib.shim_proto_rx(arr, n)

    def proto_pump(self) -> bytes:
        self.lib.shim_proto_pump()
        return self.capture()

    def capture(self) -> bytes:
        n = int(self.lib.shim_capture_len())
        return b"" if n == 0 else ctypes.string_at(self.lib.shim_capture(), n)

    def capture_reset(self) -> None:
        self.lib.shim_capture_reset()

    def command(self, text: str) -> str:
        """Send one command line, pump the protocol only, return first line."""
        self.capture_reset()
        self.proto_rx((text + "\r\n").encode("ascii"))
        raw = self.proto_pump().decode("ascii", errors="replace")
        if not raw.endswith("\r\n"):
            raise RuntimeError(f"protocol reply incomplete: {raw!r}")
        return raw.split("\r\n")[0]

    # ---- UI / PC backend ------------------------------------------------
    def ui_init(self) -> None:
        """Reset canvas, statistics, simulated clock and the UI state."""
        self.lib.pc_ui_init()

    def ui_task(self) -> None:
        self.lib.pc_ui_task()

    def pump(self, max_calls: int = 400) -> int:
        """Run EcgUi_Task until the redraw is caught up (clock frozen).
        Always runs at least one task so pending events, timers and hint
        changes are picked up before busy is tested."""
        n = 0
        self.lib.pc_ui_task()
        n += 1
        while self.lib.pc_busy() and n < max_calls:
            self.lib.pc_ui_task()
            n += 1
        return n

    def inject_key(self, key: int) -> None:
        """Queue a key press: 1..16 matrix keys, 17='-' (MINUS), 18='+' (PLUS)."""
        self.lib.pc_inject_key(int(key))

    def inject_release(self, key: int) -> None:
        """Queue a key release: 1..18, or 0 to clear repeat/long-press state."""
        self.lib.pc_inject_release(int(key))

    def tap(self, key: int, pump: bool = True) -> None:
        """Complete press+release without advancing the simulated clock."""
        self.lib.pc_inject_key(int(key))
        self.lib.pc_inject_release(int(key))
        if pump:
            self.pump()

    def set_time(self, ms: int) -> None:
        self.lib.pc_set_time(int(ms) & 0xFFFFFFFF)

    def state(self) -> dict:
        """UI state; 'editing' is the C flag as int 0/1."""
        page, sel, editing = ctypes.c_uint8(), ctypes.c_uint8(), ctypes.c_uint8()
        self.lib.pc_get_state(ctypes.byref(page), ctypes.byref(sel),
                              ctypes.byref(editing))
        page_names = {0: "main", 1: "help", 2: "arb"}
        return {
            "page": page_names.get(page.value, f"unknown({page.value})"),
            "sel": sel.value,
            "editing": int(editing.value),
        }

    def busy(self) -> bool:
        return bool(self.lib.pc_busy())

    def clipping(self) -> int:
        return int(self.lib.pc_clipping())

    def budget_bytes(self) -> int:
        return int(self.lib.pc_budget_bytes())

    def max_call_bytes(self) -> int:
        return int(self.lib.pc_max_call_bytes())

    def peek_cells(self, row: int) -> list[int]:
        """Raw 30 codepoint cells of main-page row 0..14 (WIDE_CONT for the
        right half of a 16x16 CJK glyph)."""
        arr = (ctypes.c_uint32 * 30)()
        ok = self.lib.pc_peek_row(int(row), arr)
        if not ok:
            raise ValueError(row)
        return [int(v) for v in arr]

    def peek_row(self, row: int) -> str:
        """Visible text of main-page row 0..14: 30 cells decoded to a string,
        skipping wide continuation cells so every CJK character appears once."""
        return "".join(chr(cp) for cp in self.peek_cells(row)
                       if cp != WIDE_CONT)

    def seg_value(self) -> int:
        return int(self.lib.pc_seg_value())

    def seg_updates(self) -> int:
        return int(self.lib.pc_seg_updates())

    def canvas(self) -> np.ndarray:
        ptr = self.lib.pc_canvas()
        arr = np.ctypeslib.as_array(ptr, shape=(W * H,))
        return arr.reshape(H, W).copy()

    def stats(self) -> dict:
        L = self.lib
        return {
            "op_calls": int(L.pc_stat_op_calls()),
            "op_px": int(L.pc_stat_op_px()),
            "op_bytes": int(L.pc_stat_op_bytes()),
            "text_calls": int(L.pc_stat_text_calls()),
            "rect_calls": int(L.pc_stat_rect_calls()),
            "max_op_px": int(L.pc_stat_max_op_px()),
            "max_op_bytes": int(L.pc_stat_max_op_bytes()),
            "full_ops": int(L.pc_stat_full_ops()),
            "task_calls": int(L.pc_stat_task_calls()),
            "task_bytes": int(L.pc_stat_task_bytes()),
            "max_task_bytes": int(L.pc_stat_max_task_bytes()),
            "max_task_ops": int(L.pc_stat_max_task_ops()),
            "task_calls_with_draw": int(L.pc_stat_task_calls_with_draw()),
        }

    def stats_reset(self) -> None:
        self.lib.pc_stats_reset()


def load(force_build: bool = False) -> tuple[Host, bool]:
    rebuilt = build(force=force_build)
    return Host(), rebuilt


def rgb565_to_rgb888(img: np.ndarray) -> np.ndarray:
    """uint16 RGB565 canvas -> HxWx3 uint8."""
    c = img.astype(np.uint16)
    r = ((c >> 11) & 0x1F).astype(np.uint8)
    g = ((c >> 5) & 0x3F).astype(np.uint8)
    b = (c & 0x1F).astype(np.uint8)
    r = (r << 3) | (r >> 2)
    g = (g << 2) | (g >> 4)
    b = (b << 3) | (b >> 2)
    return np.stack([r, g, b], axis=-1)


def write_png(path: pathlib.Path, rgb: np.ndarray) -> None:
    """Minimal PNG writer (RGB8, filter 0) using only stdlib zlib/struct."""
    import struct
    import zlib

    h, w, ch = rgb.shape
    assert ch == 3 and rgb.dtype == np.uint8
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        raw.extend(rgb[y].tobytes())

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", ihdr)
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
