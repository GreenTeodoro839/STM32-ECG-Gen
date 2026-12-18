"""Signal analysis helpers for the native engine tests (numpy only).

R-peak detection: the output is a linear sum of the MIT-BIH templates in
ecg_templates.c.  A plain amplitude-argmax detector is not a reliable timing
fiducial for this data: the template maxima sit at slightly different sample
indices per morphology (normal 115, PVC 116, RBBB 117 in template samples) and
a broad PVC peak is pulled sideways when a neighbouring template overlaps it.
Instead each template gets a zero-phase matched filter built from its own
first derivative around the QRS.  Correlating the signal derivative with that
kernel peaks exactly at the sample where the beat's voice started (verified
on the pure rhythms: offsets are 0 samples for every template).  Normalising
to a correlation coefficient rho makes the response independent of the
rhythm's amplitude scaling; a matching beat gives rho ~= 1 (>= 0.96 even when
heavily overlapped), other templates and secondary lobes stay below ~0.9.
"""
from __future__ import annotations

import pathlib
import re

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[2]
TEMPLATES_C = ROOT / "App" / "Src" / "ecg_templates.c"

TPL_LEN = 288
FS_OUT = 2000.0
TPL_FS = 360.0
TPL_STEP = TPL_FS / FS_OUT
VOICE_SAMPLES = 1600              # 0.8 s template at 2 kSa/s

# Names follow ecg_tpl_id_t: 0 normal, 1 pvc, 2 lbbb, 3 rbbb.
TPL_KEYS = ["tpl_normal", "tpl_pvc", "tpl_lbbb", "tpl_rbbb"]
TPL_SHORT = ["normal", "pvc", "lbbb", "rbbb"]

# Derivative matched-filter windows, in output-sample ages of the template
# (age = template_index / 0.18).  Each covers the QRS up- and down-strokes.
KERNEL_WINDOWS = {
    "tpl_normal": (560, 720),
    "tpl_pvc": (560, 820),
    "tpl_lbbb": (500, 780),
    "tpl_rbbb": (580, 740),
}


def parse_templates(path: pathlib.Path = TEMPLATES_C) -> dict[str, np.ndarray]:
    text = path.read_text(encoding="ascii")
    out = {}
    for name in TPL_KEYS:
        m = re.search(name + r"\[288\]\s*=\s*\{(.*?)\};", text, re.S)
        if not m:
            raise RuntimeError(f"template {name} not found in {path}")
        vals = np.array([int(x) for x in re.findall(r"-?\d+", m.group(1))],
                        dtype=np.float64)
        if len(vals) != TPL_LEN:
            raise RuntimeError(f"template {name}: {len(vals)} samples")
        out[name] = vals
    return out


def _interp_at_output_rate(samples: np.ndarray) -> np.ndarray:
    """Template as the engine plays it: linear interpolation, ages 0..1599."""
    phase = np.arange(VOICE_SAMPLES) * TPL_STEP
    idx = phase.astype(np.int64)          # phase < 288 for ages < 1600
    frac = phase - idx
    a = samples[idx]
    b = samples[np.minimum(idx + 1, TPL_LEN - 1)]
    return a + (b - a) * frac


_TP = parse_templates()
TPL_VALUES = {k: _interp_at_output_rate(v) for k, v in _TP.items()}
TPL_DERIV = {k: np.diff(v) for k, v in TPL_VALUES.items()}


def template_ranges() -> dict[str, tuple[int, int]]:
    return {k: (int(v.min()), int(v.max())) for k, v in _TP.items()}


def correlation_coefficients(sig: np.ndarray, names=None):
    """Normalised derivative matched-filter output rho_m[i] for each template.

    rho_m[i] = <d[i:i+L], K_m> / (||K_m|| ||d[i:i+L]||), with d = diff(sig)
    and K_m the template's own derivative over its QRS window starting at
    template age a0_m.  An isolated beat of template m starting at output
    sample t gives rho_m[t + a0_m] = 1.
    """
    x = np.asarray(sig, dtype=np.float64)
    d = np.diff(x)
    d2 = d * d
    cs = np.concatenate(([0.0], np.cumsum(d2)))
    out = {}
    for tk in (TPL_KEYS if names is None else names):
        a0, a1 = KERNEL_WINDOWS[tk]
        k = TPL_DERIV[tk][a0:a1]
        L = len(k)
        c = np.correlate(d, k, "valid")
        energy = np.maximum(cs[L:] - cs[:-L], 1e-12)
        rho = c / np.sqrt(float(k @ k) * energy)
        out[tk] = (rho, a0)
    return out


def detect_beats(sig: np.ndarray, names=None, threshold: float = 0.95,
                 cluster: int = 140):
    """Locate R fiducials as voice-start samples, with their template type.

    Returns (starts, types, rhos): starts int samples, types short template
    names, rhos the correlation coefficient at each detection.  A beat is a
    local maximum of rho above `threshold`; peaks closer than `cluster`
    samples are one beat (the strongest rho wins).
    """
    cands = []
    for tk, (rho, a0) in correlation_coefficients(sig, names).items():
        if len(rho) < 3:
            continue
        lm = np.where((rho[1:-1] > rho[:-2]) & (rho[1:-1] >= rho[2:]) &
                      (rho[1:-1] > threshold))[0] + 1
        short = TPL_SHORT[TPL_KEYS.index(tk)]
        for i in lm:
            cands.append((int(i) - a0, short, float(rho[i])))
    cands.sort(key=lambda c: -c[2])
    chosen = []
    for st, short, r in cands:
        if all(abs(st - c[0]) > cluster for c in chosen):
            chosen.append((st, short, r))
    chosen.sort()
    return (np.array([c[0] for c in chosen], dtype=np.int64),
            [c[1] for c in chosen],
            np.array([c[2] for c in chosen], dtype=np.float64))


def mean_hr_bpm(starts_samples, pattern_len: int, fs: float = FS_OUT) -> float:
    """Mean rate from R fiducials, counting only whole pattern cycles.

    For a pattern of P beats the time from beat k to beat k+P spans exactly
    one full pattern period (all P intervals, including any long pause), so
    boundary effects from a partially rendered cycle do not bias the rate.
    """
    t = np.asarray(starts_samples, dtype=np.float64)
    if pattern_len == 1:
        if len(t) < 2:
            return float("nan")
        mean_interval_s = float(np.mean(np.diff(t))) / fs
    else:
        if len(t) <= pattern_len:
            return float("nan")
        mean_cycle_s = float(np.mean(t[pattern_len:] - t[:-pattern_len])) / fs
        mean_interval_s = mean_cycle_s / pattern_len
    return 60.0 / mean_interval_s


def code_to_volts(codes) -> np.ndarray:
    """Inverse of the engine's 12-bit conversion (before clamping)."""
    return np.asarray(codes, dtype=np.float64) * (3.3 / 4095.0)


def count_clipped(codes: np.ndarray) -> tuple[int, int]:
    c = np.asarray(codes)
    return int(np.sum(c == 0)), int(np.sum(c == 4095))


def measure_tone(codes: np.ndarray, f_exact: float = 50.0, fs: float = FS_OUT,
                 search_hz: float = 0.1, nfft: int = 1 << 20):
    """Spectral measurement of a sinusoidal tone in DAC codes.

    1. Window with a Hann window, zero-pad to `nfft` (about 0.0019 Hz bins)
       and find the magnitude peak within f_exact +- search_hz; refine it by
       parabolic interpolation of the log magnitudes for the reported peak
       frequency.
    2. Measure the f_exact component with a coherent windowed DFT projection
       |sum(w*x*exp(-j2*pi*f_exact*n/fs))|.  For a real sine of peak amplitude
       A this magnitude is A/2 * sum(w), so Vpp = 4*|X|/sum(w) in volts.
    The window is normalised by its coherent gain sum(w), and the mean (DC
    bias) is removed first.
    """
    c = np.asarray(codes, dtype=np.float64)
    n = len(c)
    if n < 16:
        raise ValueError("signal too short")
    v = code_to_volts(c)
    v = v - np.mean(v)
    w = np.hanning(n)
    sw = float(np.sum(w))
    xw = v * w
    # Coherent component at the nominal bin-exact frequency.
    idx = np.arange(n, dtype=np.float64)
    proj = np.exp((-2j * np.pi * f_exact / fs) * idx)
    x_exact = complex(np.sum(xw * proj))
    vpp_exact = 4.0 * abs(x_exact) / sw
    # Fine zero-padded spectrum for peak frequency / peak-bin amplitude.
    spec = np.abs(np.fft.rfft(xw, nfft))
    freqs = np.fft.rfftfreq(nfft, 1.0 / fs)
    sel = np.where((freqs >= f_exact - search_hz) & (freqs <= f_exact + search_hz))[0]
    k = int(sel[np.argmax(spec[sel])])
    df = float(freqs[1] - freqs[0])
    if 0 < k < len(spec) - 1:
        a, b, cc = np.log(spec[k - 1]), np.log(spec[k]), np.log(spec[k + 1])
        denom = a - 2.0 * b + cc
        delta = 0.5 * (a - cc) / denom if denom != 0.0 else 0.0
    else:
        delta = 0.0
    f_peak = float(freqs[k] + delta * df)
    vpp_peakbin = 4.0 * float(spec[k]) / sw
    return {
        "freq_peak_hz": f_peak,
        "df_hz": df,
        "vpp_at_exact_hz": float(vpp_exact),
        "vpp_peakbin": vpp_peakbin,
        "phase_rad": float(np.angle(x_exact)),
    }
