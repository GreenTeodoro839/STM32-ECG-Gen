"""Build and load the native ECG-Gen test DLL (MSVC + ctypes).

The DLL contains App/Src/ecg_engine.c (through tests/shim.c, which exposes
the internal engine_fill()), App/Src/ecg_templates.c and
App/Src/ecg_proto.c, compiled against the stub headers in tests/stubs/.
Build output goes to tests/engine/build/ (git-ignored).
"""
from __future__ import annotations

import ctypes
import os
import pathlib
import subprocess
import time

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD_DIR = HERE / "build"
DLL_PATH = BUILD_DIR / "ecgtest.dll"
VCVARS = r"C:\Program Files\Microsoft Visual Studio\2022\Professional\VC\Auxiliary\Build\vcvars64.bat"

RHYTHM_KEYS = [
    "normal", "bigeminy", "trigeminy", "couplet",
    "vt", "afib", "lbbb", "rbbb", "custom",
]
TPL_IDS = {"N": 0, "V": 1, "L": 2, "R": 3}
TPL_NAMES = ["normal", "pvc", "lbbb", "rbbb"]

INPUTS = [
    ROOT / "tests" / "shim.c",
    ROOT / "App" / "Src" / "ecg_engine.c",
    ROOT / "App" / "Src" / "ecg_templates.c",
    ROOT / "App" / "Src" / "ecg_proto.c",
    # The protocol test hooks KEY / UI call into the UI module; the engine
    # suite links it with the PC board backend (drawing is never exercised
    # here, the UI tests do that).
    ROOT / "App" / "Src" / "ui.c",
    ROOT / "App" / "Src" / "ui_zh_font.c",
    ROOT / "App" / "Drv" / "LCD" / "lcdfont.c",
    ROOT / "tests" / "ui" / "pcboard.c",
    ROOT / "App" / "Inc" / "ecg_engine.h",
    ROOT / "App" / "Inc" / "ecg_templates.h",
    ROOT / "App" / "Inc" / "ecg_proto.h",
    ROOT / "App" / "Inc" / "ui.h",
    ROOT / "App" / "Inc" / "ui_zh_font.h",
    ROOT / "App" / "Inc" / "board.h",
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
        f'/Fe:tests\\engine\\build\\ecgtest.dll /Fo:tests\\engine\\build\\ '
        f'tests\\shim.c App\\Src\\ecg_templates.c App\\Src\\ecg_proto.c '
        f'App\\Src\\ui.c App\\Src\\ui_zh_font.c App\\Drv\\LCD\\lcdfont.c '
        f'tests\\ui\\pcboard.c'
    )
    r = subprocess.run(cmd, shell=True, cwd=str(ROOT), capture_output=True,
                       text=True, encoding="mbcs", errors="replace")
    if r.returncode != 0 or not DLL_PATH.exists():
        raise RuntimeError("native build failed:\n" + r.stdout + "\n" + r.stderr)
    return True


class Host:
    """Thin ctypes wrapper around the test DLL."""

    def __init__(self) -> None:
        self.lib = ctypes.CDLL(str(DLL_PATH))
        L = self.lib
        p16 = ctypes.POINTER(ctypes.c_uint16)
        p8 = ctypes.POINTER(ctypes.c_uint8)
        f = ctypes.c_float
        u8 = ctypes.c_uint8
        ci = ctypes.c_int
        L.shim_fill.argtypes = [p16, ctypes.c_uint32]
        L.shim_init.argtypes = []
        for name in ("shim_set_amp", "shim_set_bias", "shim_set_hum",
                     "shim_set_hr", "shim_set_ci"):
            getattr(L, name).argtypes = [f]
        L.shim_set_rhythm.argtypes = [ci]
        L.shim_set_running.argtypes = [u8]
        L.shim_set_streaming.argtypes = [u8]
        L.shim_set_seq_slot.argtypes = [u8, ci, f]
        L.shim_set_seq_len.argtypes = [u8]
        L.shim_get_seq_len.restype = u8
        L.shim_get_seq_slot.argtypes = [u8, ctypes.POINTER(ci), ctypes.POINTER(f)]
        L.shim_get_seq_slot.restype = None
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
        L.shim_proto_init.argtypes = []
        L.shim_proto_rx.argtypes = [p8, ctypes.c_uint32]
        L.shim_proto_pump.argtypes = []
        L.shim_capture.restype = p8
        L.shim_capture_len.restype = ctypes.c_uint32
        L.shim_capture_reset.argtypes = []

    # ---- engine -------------------------------------------------------
    def init(self) -> None:
        self.lib.shim_init()

    def configure(self, rhythm: str = "normal", hr: float = 75.0,
                  amp: float = 3.0, hum: float = 0.0, ci: float = 400.0,
                  bias: float = 1.65) -> None:
        """Reset the engine, then apply a complete parameter set."""
        L = self.lib
        L.shim_init()
        L.shim_set_streaming(0)
        L.shim_set_amp(amp)
        L.shim_set_bias(bias)
        L.shim_set_hum(hum)
        L.shim_set_hr(hr)
        L.shim_set_ci(ci)
        r = L.shim_rhythm_from_key(rhythm.encode("ascii"))
        if r < 0:
            raise ValueError(rhythm)
        L.shim_set_rhythm(r)

    def set_seq(self, seq) -> None:
        """seq: iterable of (letter in N/V/L/R, interval_ms)."""
        L = self.lib
        items = list(seq)
        for i, (letter, ms) in enumerate(items):
            L.shim_set_seq_slot(i, TPL_IDS[letter.upper()], float(ms))
        L.shim_set_seq_len(len(items))

    def get_seq(self):
        out = []
        for i in range(self.lib.shim_get_seq_len()):
            t = ctypes.c_int(-1)
            rr = ctypes.c_float(-1.0)
            self.lib.shim_get_seq_slot(i, ctypes.byref(t), ctypes.byref(rr))
            out.append((TPL_NAMES[t.value], rr.value))
        return out

    def prepare_seq(self, seq, amp: float = 3.0, hum: float = 0.0,
                    bias: float = 1.65) -> None:
        self.configure(rhythm="normal", amp=amp, hum=hum, bias=bias)
        self.set_seq(seq)
        self.lib.shim_set_rhythm(RHYTHM_KEYS.index("custom"))

    def render(self, n: int, chunk: int = 0) -> np.ndarray:
        """Render n DAC codes straight from engine_fill()."""
        buf = np.zeros(int(n), dtype=np.uint16)
        fill = self.lib.shim_fill
        p = buf.ctypes.data_as(ctypes.POINTER(ctypes.c_uint16))
        if chunk <= 0 or chunk >= n:
            if n > 0:
                fill(p, int(n))
            return buf
        pos = 0
        while pos < n:
            m = min(chunk, n - pos)
            sub = buf[pos:pos + m]
            fill(sub.ctypes.data_as(ctypes.POINTER(ctypes.c_uint16)), int(m))
            pos += m
        return buf

    def drain_display(self, limit: int = 4096):
        """Pop every sample currently in the LCD display-tap ring."""
        out = []
        v = ctypes.c_uint16(0)
        pop = self.lib.shim_pop_display_sample
        for _ in range(limit):
            if not pop(ctypes.byref(v)):
                break
            out.append(int(v.value))
        return out

    # ---- protocol -----------------------------------------------------
    def proto_init(self) -> None:
        self.lib.shim_proto_init()

    def proto_rx(self, data: bytes) -> None:
        n = len(data)
        if n == 0:
            return
        arr = (ctypes.c_uint8 * n).from_buffer_copy(data)
        self.lib.shim_proto_rx(arr, n)

    def proto_pump(self) -> bytes:
        """Run EcgProto_Task until idle and return newly captured bytes."""
        self.lib.shim_proto_pump()
        return self.capture()

    def capture(self) -> bytes:
        n = int(self.lib.shim_capture_len())
        if n == 0:
            return b""
        return ctypes.string_at(self.lib.shim_capture(), n)

    def capture_reset(self) -> None:
        self.lib.shim_capture_reset()

    def command(self, text: str, lines: int = 1, timeout: int = 8) -> str:
        """Send one command line, pump, and return the first reply line."""
        self.capture_reset()
        self.proto_rx((text + "\r\n").encode("ascii"))
        raw = self.proto_pump()
        text_out = raw.decode("ascii", errors="replace")
        parts = text_out.split("\r\n")
        if len(parts) < lines or not text_out.endswith("\r\n"):
            raise RuntimeError(f"protocol reply incomplete: {text_out!r}")
        return "\r\n".join(parts[:lines])


def load(force_build: bool = False) -> tuple[Host, bool]:
    rebuilt = build(force=force_build)
    return Host(), rebuilt
