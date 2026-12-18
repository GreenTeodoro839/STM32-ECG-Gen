#!/usr/bin/env python3
"""Download ECG records from PhysioNet (MIT-BIH Arrhythmia Database).

The ECG-Gen firmware does NOT generate made-up waveform shapes: every beat
template embedded in the firmware is extracted from real, annotated ECG
recordings in the MIT-BIH Arrhythmia Database (PhysioNet, physionet.org).

This script only caches the raw records under data/mitdb/.  Run
tools/build_templates.py afterwards to regenerate App/Src/ecg_templates.c.

Source / citation / licence
---------------------------
MIT-BIH Arrhythmia Database v1.0.0
  https://physionet.org/content/mitdb/1.0.0/
  Moody GB, Mark RG. The impact of the MIT-BIH Arrhythmia Database.
  IEEE Eng in Med and Biol 20(3):45-50 (May-June 2001). DOI 10.1109/51.932724
  Licence: Open Data Commons Attribution Licence v1.0 (ODC-BY 1.0)

Requires: pip install wfdb   (tested with wfdb 6.1.0)
"""

from __future__ import annotations

import argparse
import os
import sys
import warnings

DEFAULT_RECORDS = [
    "100",  # normal sinus rhythm, symbol N  -> normal beat template
    "109",  # left bundle branch block, symbol L
    "118",  # right bundle branch block, symbol R
    "119",  # frequent premature ventricular contractions, symbol V
    "202",  # atrial fibrillation, annotations contain (AFIB rhythm changes
]

DEFAULT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "mitdb")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--records", nargs="+", default=DEFAULT_RECORDS, help="MIT-BIH record numbers")
    ap.add_argument("--dir", default=DEFAULT_DIR, help="download directory (default: data/mitdb)")
    ap.add_argument("--force", action="store_true", help="re-download files that already exist")
    args = ap.parse_args()

    try:
        import wfdb
    except ImportError:
        print("wfdb is not installed. Run:  pip install wfdb", file=sys.stderr)
        return 1

    os.makedirs(args.dir, exist_ok=True)
    print(f"Downloading MIT-BIH records {', '.join(args.records)} from PhysioNet into {args.dir}")
    print("Source: https://physionet.org/content/mitdb/1.0.0/  (ODC-BY 1.0)")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        try:
            wfdb.dl_database("mitdb", dl_dir=args.dir, records=args.records, overwrite=args.force)
        except Exception as exc:  # network mirror problems, disk, ...
            print(f"Download failed: {exc}", file=sys.stderr)
            return 1

    # Report what was downloaded so the user can see the annotation symbols.
    from collections import Counter

    for rec in args.records:
        path = os.path.join(args.dir, rec)
        ann = wfdb.rdann(path, "atr")
        counts = Counter(ann.symbol)
        interesting = {k: counts[k] for k in ("N", "V", "L", "R", "A") if counts[k]}
        print(f"  record {rec}: {len(ann.sample)} annotations {interesting}")
    print("Done. Next: python tools/build_templates.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
