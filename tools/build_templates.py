#!/usr/bin/env python3
"""Build the firmware's ECG beat-template tables from MIT-BIH recordings.

Run tools/fetch_mitdb.py first.  This script extracts one representative
(median) beat for each morphology, normalises the amplitudes, extracts a real
atrial-fibrillation R-R sequence, and writes:

    App/Inc/ecg_templates.h
    App/Src/ecg_templates.c

Every waveform sample written into the firmware therefore comes from the
MIT-BIH Arrhythmia Database (PhysioNet), not from a synthetic model.

Source / citation / licence
---------------------------
MIT-BIH Arrhythmia Database v1.0.0, https://physionet.org/content/mitdb/1.0.0/
Moody GB, Mark RG. The impact of the MIT-BIH Arrhythmia Database.
IEEE Eng in Med and Biol 20(3):45-50 (May-June 2001). DOI 10.1109/51.932724
Licence: Open Data Commons Attribution Licence v1.0 (ODC-BY 1.0)

Usage:
    python tools/fetch_mitdb.py
    python tools/build_templates.py [--plot]
"""

from __future__ import annotations

import argparse
import os
import sys
import warnings

import numpy as np
from scipy import signal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data", "mitdb")
OUT_C = os.path.join(ROOT, "App", "Src", "ecg_templates.c")
OUT_H = os.path.join(ROOT, "App", "Inc", "ecg_templates.h")

FS_NATIVE = 360          # MIT-BIH sampling rate, Hz
PRE = 115                # samples before the annotated R peak  (~0.32 s)
POST = 172               # samples after the annotated R peak   (~0.48 s)
LEN = PRE + POST + 1     # 288 samples, ~0.80 s
R_IDX = PRE
EDGE_TAPER = 20          # cosine taper at both template ends, samples

# (template key, record, annotation symbol, description)
TEMPLATES = [
    ("normal", "100", "N", "normal sinus beat"),
    ("pvc",    "119", "V", "premature ventricular contraction"),
    ("lbbb",   "109", "L", "left bundle branch block beat"),
    ("rbbb",   "118", "R", "right bundle branch block beat"),
]

AFIB_RR_COUNT = 32


def read_lead(record: str):
    """Read MLII (or first channel), band-limit it, return (signal_mV, fs)."""
    import wfdb

    rec = wfdb.rdrecord(os.path.join(DATA_DIR, record))
    ch = 0
    if "MLII" in rec.sig_name:
        ch = rec.sig_name.index("MLII")
    x = np.asarray(rec.p_signal[:, ch], dtype=float)
    fs = float(rec.fs)

    # Remove baseline wander and high-frequency noise; zero-phase filters keep
    # the morphology aligned with the annotations.
    b, a = signal.butter(2, 0.5 / (fs / 2.0), btype="high")
    x = signal.filtfilt(b, a, x)
    b, a = signal.butter(4, 45.0 / (fs / 2.0), btype="low")
    x = signal.filtfilt(b, a, x)
    return x, fs


def extract_template(record: str, symbol: str, max_beats: int = 60):
    """Median beat around annotations of the requested symbol."""
    import wfdb

    x, fs = read_lead(record)
    ann = wfdb.rdann(os.path.join(DATA_DIR, record), "atr")
    if abs(fs - FS_NATIVE) > 1e-6:
        raise RuntimeError(f"record {record} has fs={fs}, expected {FS_NATIVE}")
    idx = np.flatnonzero(np.asarray(ann.symbol) == symbol)
    if len(idx) == 0:
        raise RuntimeError(f"record {record} has no '{symbol}' annotations")
    # Spread the selected beats over the whole record instead of taking a
    # single local segment; the median then rejects occasional artefacts.
    picks = idx[np.linspace(0, len(idx) - 1, min(max_beats, len(idx))).astype(int)]
    beats = []
    for i in picks:
        r = int(ann.sample[i])
        if r - PRE < 0 or r + POST + 1 > len(x):
            continue
        w = x[r - PRE : r + POST + 1].copy()
        w -= float(np.mean(np.r_[w[:10], w[-10:]]))
        beats.append(w)
    if len(beats) < 5:
        raise RuntimeError(f"record {record}: only {len(beats)} usable beats")
    med = np.median(np.vstack(beats), axis=0)

    # Cosine taper so beats can overlap when heart rate is high.
    w = np.ones(LEN)
    t = np.arange(EDGE_TAPER) / EDGE_TAPER
    ramp = 0.5 - 0.5 * np.cos(np.pi * t)
    w[:EDGE_TAPER] = ramp
    w[-EDGE_TAPER:] = ramp[::-1]
    return med * w, len(beats)


def extract_afib_rr():
    """R-R intervals (ms) measured on real beats inside AFIB episodes."""
    import wfdb

    rec = wfdb.rdrecord(os.path.join(DATA_DIR, "202"))
    fs = float(rec.fs)
    ann = wfdb.rdann(os.path.join(DATA_DIR, "202"), "atr")

    # Rhythm-change annotations start with '('; the following rhythm annotation
    # closes the episode.  aux_note is empty for normal beat annotations, so
    # only rhythm-change notes become episode boundaries.
    notes = [(int(s), str(n).rstrip("\x00"))
             for s, n in zip(ann.sample, ann.aux_note) if str(n).startswith("(")]
    episodes = []
    for i, (s, n) in enumerate(notes):
        if n.startswith("(AFIB"):
            end = notes[i + 1][0] if i + 1 < len(notes) else int(ann.sample[-1])
            episodes.append((s, end))
    if not episodes:
        raise RuntimeError("record 202: no (AFIB rhythm annotations found")

    rr = []
    symbols = list(ann.symbol)
    samples = np.asarray(ann.sample)
    for i in range(1, len(samples)):
        if symbols[i] == "N" and symbols[i - 1] == "N":
            if not any(a <= samples[i] < b for a, b in episodes):
                continue
            ms = (samples[i] - samples[i - 1]) / fs * 1000.0
            if 300.0 <= ms <= 1500.0:
                rr.append(ms)
    if len(rr) < AFIB_RR_COUNT // 2:
        raise RuntimeError("record 202: not enough AFIB R-R intervals found")
    # Spread the selected intervals across the recording.
    sel = np.linspace(0, len(rr) - 1, AFIB_RR_COUNT).astype(int)
    out = np.round(np.asarray(rr)[sel]).astype(int)
    return out


def fmt_array(name: str, values, ctype: str, per_line: int = 12) -> str:
    lines = [f"const {ctype} {name}[{len(values)}] = {{"]
    for i in range(0, len(values), per_line):
        chunk = ", ".join(str(int(v)) for v in values[i : i + per_line])
        lines.append(f"    {chunk},")
    lines.append("};")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--plot", action="store_true", help="also write docs/templates.png")
    args = ap.parse_args()

    if not os.path.isdir(DATA_DIR) or not os.path.exists(os.path.join(DATA_DIR, "100.hea")):
        print("MIT-BIH data not found. Run: python tools/fetch_mitdb.py", file=sys.stderr)
        return 1

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        raw = []
        for key, record, symbol, desc in TEMPLATES:
            sig, nbeats = extract_template(record, symbol)
            raw.append((key, record, symbol, desc, sig, nbeats))
            print(f"{key:7s} <- record {record} '{symbol}'  "
                  f"{nbeats:3d} beats median  R={sig[R_IDX]:+.3f} mV  "
                  f"range {sig.min():+.2f}..{sig.max():+.2f} mV")
        afib_rr = extract_afib_rr()
    print(f"afib RR: {len(afib_rr)} intervals, mean {afib_rr.mean():.0f} ms")

    # Normalise so the normal beat's R peak is 1000 Q-units; the other
    # templates keep their true relative amplitudes (a PVC is much larger).
    normal = raw[0][4]
    scale = 1000.0 / abs(float(normal[R_IDX]))
    arrays = []
    for key, record, symbol, desc, sig, nbeats in raw:
        q = np.clip(np.rint(sig * scale), -32767, 32767).astype(np.int16)
        min_q, max_q = int(q.min()), int(q.max())
        arrays.append((key, record, symbol, desc, q, nbeats, min_q, max_q))
        print(f"  {key:7s} scale={scale:.2f}  R={q[R_IDX]:5d}  "
              f"min={min_q:6d} max={max_q:6d} span={max_q-min_q:5d}")

    os.makedirs(os.path.dirname(OUT_H), exist_ok=True)
    os.makedirs(os.path.dirname(OUT_C), exist_ok=True)

    hdr = f"""/* Auto-generated by tools/build_templates.py - do not edit by hand.
 *
 * Beat templates derived from the MIT-BIH Arrhythmia Database v1.0.0
 * (PhysioNet, https://physionet.org/content/mitdb/1.0.0/), ODC-BY 1.0.
 * Moody GB, Mark RG. IEEE Eng in Med and Biol 20(3):45-50 (2001).
 *
 * Sampling rate {FS_NATIVE} Hz, R peak at index {R_IDX}, length {LEN}.
 * Values are Q0.001: the normal beat's R peak is 1000, other morphologies
 * keep their relative amplitude.  Baseline is centred on zero.
 */
#ifndef ECG_TEMPLATES_H
#define ECG_TEMPLATES_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {{
#endif

#define ECG_TPL_LEN   {LEN}
#define ECG_TPL_R_IDX {R_IDX}

typedef enum {{
    ECG_TPL_NORMAL = 0,
    ECG_TPL_PVC,
    ECG_TPL_LBBB,
    ECG_TPL_RBBB,
    ECG_TPL_COUNT
}} ecg_tpl_id_t;

typedef struct {{
    const char    *key;      /* ASCII key used by the control protocol */
    const char    *source;   /* originating MIT-BIH record + annotation */
    const int16_t *samples;  /* ECG_TPL_LEN samples, Q0.001 */
    int16_t        min_q;    /* most negative sample (for peak-to-peak scaling) */
    int16_t        max_q;    /* most positive sample                        */
}} ecg_tpl_t;

extern const ecg_tpl_t ecg_templates[ECG_TPL_COUNT];

#define ECG_AFIB_RR_COUNT {len(afib_rr)}
extern const uint16_t ecg_afib_rr_ms[ECG_AFIB_RR_COUNT];
extern const uint16_t ecg_afib_rr_mean_ms;

#ifdef __cplusplus
}}
#endif

#endif /* ECG_TEMPLATES_H */
"""
    with open(OUT_H, "w", encoding="utf-8", newline="\n") as f:
        f.write(hdr)

    cparts = [
        "/* Auto-generated by tools/build_templates.py - do not edit by hand.",
        " * Source: MIT-BIH Arrhythmia Database v1.0.0 (PhysioNet), ODC-BY 1.0.",
        " * See App/Inc/ecg_templates.h and README.md for citation details. */",
        '#include "ecg_templates.h"',
        "",
    ]
    for key, record, symbol, desc, q, nbeats, min_q, max_q in arrays:
        cparts.append(f"/* {desc}; record {record}, symbol '{symbol}', {nbeats} beats */")
        cparts.append(fmt_array(f"tpl_{key}", q, "int16_t", 12))
        cparts.append("")
    cparts.append("const ecg_tpl_t ecg_templates[ECG_TPL_COUNT] = {")
    for key, record, symbol, desc, q, nbeats, min_q, max_q in arrays:
        cparts.append(f'    [ECG_TPL_{key.upper()}] = {{ "{key}", "MIT-BIH {record} ({symbol})", tpl_{key}, {min_q}, {max_q} }},')
    cparts.append("};")
    cparts.append("")
    cparts.append("/* R-R intervals measured on real normal beats inside AFIB episodes")
    cparts.append(" * of MIT-BIH record 202.  The firmware scales them to the mean")
    cparts.append(" * interval selected by the heart-rate control. */")
    cparts.append(fmt_array("ecg_afib_rr_ms", afib_rr, "uint16_t", 12))
    cparts.append(f"const uint16_t ecg_afib_rr_mean_ms = {int(round(afib_rr.mean()))};")
    cparts.append("")
    with open(OUT_C, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(cparts))

    print(f"wrote {OUT_H}")
    print(f"wrote {OUT_C}")

    if args.plot:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ImportError:
            print("matplotlib not installed, skipping plot (pip install matplotlib)", file=sys.stderr)
        else:
            docs = os.path.join(ROOT, "docs")
            os.makedirs(docs, exist_ok=True)
            fig, ax = plt.subplots(len(arrays), 1, figsize=(8, 2.0 * len(arrays)), sharex=True)
            t = (np.arange(LEN) - R_IDX) / FS_NATIVE * 1000.0
            for axi, (key, record, symbol, desc, q, nbeats, min_q, max_q) in zip(np.atleast_1d(ax), arrays):
                axi.plot(t, q / 1000.0, color="#b00020", lw=1.4)
                axi.set_ylabel("mV")
                axi.set_title(f"{key}  (MIT-BIH {record}, '{symbol}', {nbeats} beats)", fontsize=9, loc="left")
                axi.grid(True, color="#f0c0c0", lw=0.5)
                axi.axhline(0, color="#888", lw=0.5)
            np.atleast_1d(ax)[-1].set_xlabel("time around R peak (ms)")
            fig.tight_layout()
            out_png = os.path.join(docs, "templates.png")
            fig.savefig(out_png, dpi=130)
            print(f"wrote {out_png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
