#!/usr/bin/env python3
"""Native (host PC) verification of the ECG-Gen engine and protocol.

Run from the worktree root:

    python tests/engine/run_tests.py

Builds tests/engine/build/ecgtest.dll with MSVC if sources changed, renders
waveforms straight from the firmware's engine_fill() through the DLL and checks
the behaviour required for ECG-Gen 1.1.  Prints one PASS/FAIL line per check
and exits non-zero if any check fails.
"""
from __future__ import annotations

import ctypes
import math
import random
import sys
import time
import traceback

import numpy as np

import dsp
import hostlib

FS = 2000.0
CODES_PER_V = 4095.0 / 3.3
ALPHA = 0.002                 # amp/bias/hum one-pole coefficient in engine

BUILTIN = ["normal", "bigeminy", "trigeminy", "couplet",
           "vt", "afib", "lbbb", "rbbb"]
ALL_RHYTHMS = BUILTIN + ["custom"]

# rhythm -> (repeating template order in short dsp names, pattern length,
#            matched-filter templates needed)
PATTERN = {
    "normal":    (["normal"], 1, ["tpl_normal"]),
    "bigeminy":  (["normal", "pvc"], 2, ["tpl_normal", "tpl_pvc"]),
    "trigeminy": (["normal", "normal", "pvc"], 3, ["tpl_normal", "tpl_pvc"]),
    "couplet":   (["normal", "normal", "pvc", "pvc"], 4, ["tpl_normal", "tpl_pvc"]),
    "vt":        (["pvc"], 1, ["tpl_pvc"]),
    "afib":      (["normal"], 1, ["tpl_normal"]),
    "lbbb":      (["lbbb"], 1, ["tpl_lbbb"]),
    "rbbb":      (["rbbb"], 1, ["tpl_rbbb"]),
}

TPL_SHORT_FROM_LETTER = {"N": "normal", "V": "pvc", "L": "lbbb", "R": "rbbb"}
LETTER_FROM_TPL_SHORT = {v: k for k, v in TPL_SHORT_FROM_LETTER.items()}


def expected_types(cycle, count):
    if count <= 0:
        return []
    reps = count // len(cycle) + 2
    return (cycle * reps)[:count]


def clipped(codes):
    return int(np.sum(codes == 0) + np.sum(codes == 4095))


# ===========================================================================
# 1. Heart-rate accuracy
# ===========================================================================
def check_hr_accuracy(host):
    hr_grid = [15, 20, 30, 45, 60, 75, 100, 120, 150, 180, 200, 240, 300]
    failures = []
    worst = {}
    measured = {}
    cases = 0
    for rhythm in BUILTIN:
        cycle, plen, names = PATTERN[rhythm]
        worst_abs = 0.0
        measured[rhythm] = {}
        for hr in hr_grid:
            host.configure(rhythm=rhythm, hr=hr, amp=3.0, hum=0.0, ci=400.0)
            # 60 s at 2 kSa/s (15 beats at 15 bpm).  AFib replays the recorded
            # 32-beat RR sequence, so at low rates a 60 s window only covers
            # part of that sequence and its partial mean is not the nominal
            # rate; render enough beats to average over several full RR cycles.
            n_samples = 120000
            if rhythm == "afib":
                n_samples = max(n_samples,
                                int(60000.0 / hr * 2.0 * 70.0))  # ~70 beats
            codes = host.render(n_samples)
            starts, types, rhos = dsp.detect_beats(codes, names)
            want = expected_types(cycle, len(types))
            tol = 5.0 if rhythm == "afib" else 3.0
            cases += 1
            if types != want or len(starts) < 2:
                failures.append(f"{rhythm}@{hr}: beat types {types[:10]} != {want[:10]} (n={len(starts)})")
                continue
            mhr = dsp.mean_hr_bpm(starts, plen)
            dev = 100.0 * (mhr - hr) / hr
            measured[rhythm][hr] = mhr
            worst_abs = max(worst_abs, abs(dev))
            if abs(dev) > tol:
                failures.append(f"{rhythm}@{hr}: measured {mhr:.2f} bpm dev {dev:+.2f}% tol {tol}%")
        worst[rhythm] = worst_abs
    ok = not failures and cases == 104
    worst_txt = " ".join(f"{r}:{worst[r]:.2f}%" for r in BUILTIN)
    examples = (f"normal 75->{measured.get('normal', {}).get(75, float('nan')):.2f}, "
                f"normal 15->{measured.get('normal', {}).get(15, float('nan')):.2f}, "
                f"normal 300->{measured.get('normal', {}).get(300, float('nan')):.2f}, "
                f"bigeminy 60->{measured.get('bigeminy', {}).get(60, float('nan')):.2f}, "
                f"couplet 30->{measured.get('couplet', {}).get(30, float('nan')):.2f}, "
                f"vt 120->{measured.get('vt', {}).get(120, float('nan')):.2f}, "
                f"afib 45->{measured.get('afib', {}).get(45, float('nan')):.2f}, "
                f"afib 300->{measured.get('afib', {}).get(300, float('nan')):.2f}, "
                f"rbbb 180->{measured.get('rbbb', {}).get(180, float('nan')):.2f} bpm")
    msg = (f"{cases - len(failures)}/{cases} rhythm x HR cases within tolerance "
           f"(afib +-5%, others +-3%); max |error| {worst_txt}; measured {examples}")
    if failures:
        msg += "; failures: " + " | ".join(failures[:8])
    return ok, msg


# ===========================================================================
# 2. PVC coupling timing
# ===========================================================================
def check_pvc_timing(host):
    hr_grid = [45, 60, 90, 120]
    ci_grid = [150, 300, 400, 600, 1500]
    failures = []
    max_ci_err = 0.0
    max_hr_dev = 0.0
    n_intervals = 0
    samples = {}
    for rhythm in ["bigeminy", "trigeminy", "couplet"]:
        cycle, plen, names = PATTERN[rhythm]
        for hr in hr_grid:
            rr_nom = 60000.0 / hr
            for ci in ci_grid:
                eff = min(max(float(ci), 150.0), 0.8 * rr_nom)
                host.configure(rhythm=rhythm, hr=hr, amp=3.0, hum=0.0, ci=float(ci))
                codes = host.render(120000)
                starts, types, rhos = dsp.detect_beats(codes, names)
                tag = f"{rhythm} HR{hr} CI{ci}"
                if types != expected_types(cycle, len(types)) or len(starts) < plen * 2:
                    failures.append(f"{tag}: beat pattern mismatch ({types[:12]}, n={len(starts)})")
                    continue
                ivs = []
                for k in range(1, len(starts)):
                    if types[k] == "pvc":
                        ivs.append((starts[k] - starts[k - 1]) / 2.0)   # samples -> ms
                if not ivs:
                    failures.append(f"{tag}: no PVC intervals detected")
                    continue
                errs = [x - eff for x in ivs]
                worst = max(abs(e) for e in errs)
                max_ci_err = max(max_ci_err, worst)
                n_intervals += len(ivs)
                mhr = dsp.mean_hr_bpm(starts, plen)
                hdev = abs(100.0 * (mhr - hr) / hr)
                max_hr_dev = max(max_hr_dev, hdev)
                if worst > 1.0:
                    failures.append(f"{tag}: eff CI {eff:.2f} ms, measured {min(ivs):.1f}..{max(ivs):.1f} ms (worst {worst:.2f})")
                if hdev > 3.0:
                    failures.append(f"{tag}: mean HR {mhr:.2f} vs {hr} ({hdev:.2f}%)")
                if (rhythm, hr, ci) in (("bigeminy", 60, 400), ("trigeminy", 45, 1500),
                                        ("couplet", 120, 300), ("bigeminy", 90, 600)):
                    samples[(rhythm, hr, ci)] = (eff, float(np.mean(ivs)), float(min(ivs)), float(max(ivs)), mhr)
    ok = not failures and n_intervals > 0
    ex = "; ".join(f"{r} HR{h} CI{c}: eff {eff:.2f} -> measured mean {mean:.2f} [{lo:.1f}..{hi:.1f}] ms, HR {m:.2f}"
                   for (r, h, c), (eff, mean, lo, hi, m) in samples.items())
    msg = (f"60 cases, {n_intervals} intervals ending on a V peak: worst |CI error| {max_ci_err:.2f} ms (limit 1 ms), "
           f"worst |HR error| {max_hr_dev:.3f}% (limit 3%); {ex}")
    if failures:
        msg += "; failures: " + " | ".join(failures[:8])
    return ok, msg


# ===========================================================================
# 3. Clipping in normal use / statistics above 100 bpm
# ===========================================================================
def check_clipping(host):
    failures = []
    low_cases = 0
    low_clipped = 0
    high_total_samples = 0
    high_total_clipped = 0
    high_events = []
    high_cases = 0
    per_rhythm = {}
    for rhythm in BUILTIN:
        high_clip_samples = 0
        high_case_clipped = 0
        worst_frac = 0.0
        worst_hr = 0
        for hr in range(15, 301):
            host.configure(rhythm=rhythm, hr=float(hr), amp=3.0, hum=0.0, ci=400.0)
            codes = host.render(120000)
            c0 = int(np.sum(codes == 0))
            c1 = int(np.sum(codes == 4095))
            if hr <= 100:
                low_cases += 1
                low_clipped += c0 + c1
                if c0 or c1:
                    failures.append(f"{rhythm}@{hr}: code0={c0} code4095={c1}")
            else:
                high_cases += 1
                high_total_samples += len(codes)
                high_total_clipped += c0 + c1
                high_clip_samples += c0 + c1
                if c0 or c1:
                    high_case_clipped += 1
                    frac = (c0 + c1) / len(codes)
                    if frac > worst_frac:
                        worst_frac, worst_hr = frac, hr
                    high_events.append(f"{rhythm}@{hr}:{c0}low/{c1}high")
        per_rhythm[rhythm] = (high_case_clipped, high_clip_samples, worst_hr, worst_frac)
    ok = not failures and low_clipped == 0
    per_high = high_cases // len(BUILTIN) if BUILTIN else 0
    detail = "; ".join(f"{r}: {n}/{per_high} settings, {s} samples, worst {hr} bpm {f * 100:.2f}%"
                       for r, (n, s, hr, f) in per_rhythm.items() if n)
    if not detail:
        detail = "none"
    msg = (f"HR 15..100 (all {low_cases} rhythm x rate cases, 60 s each): {low_clipped} clipped samples "
           f"(require 0); above 100 bpm: {len(high_events)}/{high_cases} settings clip, "
           f"{high_total_clipped}/{high_total_samples} samples = {100.0 * high_total_clipped / high_total_samples:.4f}%; "
           f"{detail}")
    if failures:
        msg += "; failures: " + " | ".join(failures[:8])
    return ok, msg


# ===========================================================================
# 4. Rhythm-switch continuity and per-voice scaling
# ===========================================================================
def check_switch_continuity(host):
    rng = random.Random(20261218)
    failures = []
    worst_ratio = 0.0
    worst_info = None
    total_clip = 0
    trials = 0
    n_instants = 200
    n_samples = 20000             # 10 s
    hours = [60.0, 75.0, 100.0]
    baseline_summary = {}
    for hr in hours:
        natural = {}
        for rhythm in ALL_RHYTHMS:
            host.configure(rhythm=rhythm, hr=hr, amp=3.0, hum=0.0, ci=400.0)
            pure = host.render(n_samples)
            natural[rhythm] = int(np.abs(np.diff(pure.astype(np.int16))).max())
        baseline_summary[hr] = natural
        for a in ALL_RHYTHMS:
            for b in ALL_RHYTHMS:
                limit = max(natural[a], natural[b])
                for _ in range(n_instants):
                    t = rng.randrange(1, n_samples)      # switch boundary sample
                    host.configure(rhythm=a, hr=hr, amp=3.0, hum=0.0, ci=400.0)
                    first = host.render(t)
                    host.lib.shim_set_rhythm(ALL_RHYTHMS.index(b))
                    second = host.render(n_samples - t)
                    step = abs(int(second[0]) - int(first[-1]))
                    ratio = step / float(limit)
                    trials += 1
                    if ratio > worst_ratio:
                        worst_ratio = ratio
                        worst_info = (a, b, hr, t, step, limit)
                    if step > limit:
                        failures.append(f"{a}->{b}@{hr} t={t}: step {step} > no-switch max {limit}")
                    if hr <= 100.0:
                        c = clipped(first) + clipped(second)
                        total_clip += c
                        if c:
                            failures.append(f"{a}->{b}@{hr} t={t}: {c} clipped samples")
    # Targeted regression for bug 2: a PVC sounding when vt -> normal is
    # requested must finish with its own (vt) scaling, not be rescaled.
    host.configure(rhythm="vt", hr=75.0, amp=3.0, hum=0.0, ci=400.0)
    pure_vt = host.render(20000)
    host.configure(rhythm="vt", hr=75.0, amp=3.0, hum=0.0, ci=400.0)
    before = host.render(1000)
    host.lib.shim_set_rhythm(ALL_RHYTHMS.index("normal"))
    after = host.render(19000)
    # The voice started at sample 0 keeps sounding (sample 1600 is its
    # last); the new rhythm's first voice starts once it has ended.
    old_tail = after[:601]
    tail_diff = int(np.max(np.abs(old_tail.astype(np.int32) - pure_vt[1000:1601].astype(np.int32))))
    switched = np.concatenate([before, after])
    vt_clip = clipped(switched)
    new_starts, new_types, _ = dsp.detect_beats(after, ["tpl_normal"])
    first_normal = int(new_starts[0]) if len(new_starts) else -1
    if tail_diff != 0:
        failures.append(f"vt->normal sounding PVC changed by up to {tail_diff} codes")
    if vt_clip:
        failures.append(f"vt->normal clipped {vt_clip} samples")
    if first_normal != 601 or not new_types or new_types[0] != "normal":
        failures.append(f"vt->normal new rhythm first beat at {first_normal} (want 601 = sample 1601 overall)")
    ok = not failures and total_clip == 0
    msg = (f"{trials} renders ({len(ALL_RHYTHMS)}x{len(ALL_RHYTHMS)} ordered pairs x {n_instants} random instants in 10 s, "
           f"HR {hours}): max step at switch / largest no-switch step = {worst_ratio:.4f} "
           f"(worst {worst_info[0]}->{worst_info[1]} HR{worst_info[2]:g} t={worst_info[3]}: {worst_info[4]} vs {worst_info[5]} codes); "
           f"clipped samples after switching at HR<=100: {total_clip}; vt->normal tail deviation {tail_diff} codes, "
           f"first new normal beat at restart sample {first_normal}")
    if failures:
        msg += "; failures: " + " | ".join(failures[:6])
    return ok, msg


# ===========================================================================
# 5. Custom sequence rhythm
# ===========================================================================
def check_custom_sequence(host):
    failures = []
    notes = []

    # -- defaults at init ---------------------------------------------------
    host.init()
    defaults = host.get_seq()
    want_defaults = [("normal", 800.0), ("normal", 800.0), ("pvc", 400.0), ("normal", 1250.0)]
    if defaults != want_defaults:
        failures.append(f"default sequence {defaults} != {want_defaults}")

    # -- API clamping / invalid indices --------------------------------------
    host.init()
    L = host.lib
    L.shim_set_seq_slot(0, 0, 100.0)          # below 200 -> 200
    L.shim_set_seq_slot(1, 1, 5000.0)         # above 3000 -> 3000
    L.shim_set_seq_slot(2, 2, -20.0)          # below 200 -> 200
    L.shim_set_seq_slot(3, 3, 1234.5)         # fractional float kept
    got = host.get_seq()
    want = [("normal", 200.0), ("pvc", 3000.0), ("lbbb", 200.0), ("rbbb", 1234.5)]
    if got != want:
        failures.append(f"slot clamping {got} != {want}")
    snap = host.get_seq()
    for idx, tpl, ms in [(16, 1, 500.0), (255, 2, 600.0), (0, 99, 500.0),
                         (0, -1, 500.0), (0, 1, float("nan"))]:
        L.shim_set_seq_slot(idx, tpl, ms)
        if host.get_seq() != snap:
            failures.append(f"SetSeqSlot({idx},{tpl},{ms}) changed state")
    t_sent = ctypes.c_int(77)
    r_sent = ctypes.c_float(123.0)
    for bad_idx in (16, 255):
        L.shim_get_seq_slot(bad_idx, ctypes.byref(t_sent), ctypes.byref(r_sent))
        if t_sent.value != 77 or r_sent.value != 123.0:
            failures.append(f"GetSeqSlot({bad_idx}) touched outputs")
    L.shim_get_seq_slot(0, None, None)        # NULL outputs are ignored
    L.shim_set_seq_slot(4, 0, float("inf"))   # +Inf clamps to max
    L.shim_set_seq_slot(5, 1, float("-inf"))  # -Inf clamps to min

    def raw_slot(idx):
        t = ctypes.c_int(-1)
        rr = ctypes.c_float(-1.0)
        L.shim_get_seq_slot(idx, ctypes.byref(t), ctypes.byref(rr))
        return int(t.value), float(rr.value)

    if raw_slot(4) != (0, 3000.0) or raw_slot(5) != (1, 200.0):
        failures.append(f"infinite interval did not clamp: slot4 {raw_slot(4)}, slot5 {raw_slot(5)}")
    L.shim_set_seq_len(0)
    n0 = int(L.shim_get_seq_len())
    L.shim_set_seq_len(17)
    n17 = int(L.shim_get_seq_len())
    L.shim_set_seq_len(16)
    n16 = int(L.shim_get_seq_len())
    if (n0, n17, n16) != (1, 16, 16):
        failures.append(f"SetSeqLen clamp 0->{n0}, 17->{n17}, 16->{n16}")
    notes.append(f"slot clamp->{want[0][1]:g}/{want[1][1]:g} ms, len clamp 0->{n0}/17->{n17}")

    # -- programmed sequences: timing and template order ---------------------
    sequences = [
        [("N", 800), ("N", 800), ("V", 400), ("N", 1250)],   # default
        [("N", 800), ("V", 400)],
        [("V", 300), ("N", 900), ("L", 500), ("R", 1100)],
        [("N", 200), ("V", 200), ("L", 200), ("R", 200)],    # 200 ms floor, all templates
        [("V", 300), ("V", 300), ("V", 300), ("N", 1000)],
        [("R", 250), ("R", 250), ("L", 250), ("L", 250)],
        [("L", 400), ("V", 400), ("R", 400), ("N", 400)],
        [("N", 2000), ("V", 1500), ("L", 900), ("R", 700)],
        [("R", 200), ("N", 200), ("L", 200), ("V", 200), ("N", 600)],
        [("N", 500)],                                         # length 1
    ]
    worst_err = 0.0
    min_rho = 1.0
    n_iv = 0
    for seq in sequences:
        host.prepare_seq(seq)
        total_ms = sum(ms for _, ms in seq)
        n = int(total_ms * 2.0 * 2.0) + 4000       # two cycles + margin
        codes = host.render(n)
        starts, types, rhos = dsp.detect_beats(codes)
        cycle = [TPL_SHORT_FROM_LETTER[k] for k, _ in seq]
        want_types = expected_types(cycle, len(types))
        if types != want_types or len(starts) < 2 * len(seq):
            failures.append(f"seq {seq}: types {types[:12]} want {want_types[:12]} n={len(starts)}")
            continue
        min_rho = min(min_rho, float(rhos.min()))
        for k in range(len(starts) - 1):
            err = abs((starts[k + 1] - starts[k]) / 2.0 - seq[k % len(seq)][1])
            worst_err = max(worst_err, err)
            n_iv += 1
            if err > 1.0:
                failures.append(f"seq {seq}: interval from beat {k} {seq[k % len(seq)]} measured "
                                f"{(starts[k + 1] - starts[k]) / 2.0:.1f} ms")
                break
        # Note: very short custom intervals deliberately overlap templates and
        # may clip at 3.0 Vpp, exactly like the pre-existing >100 bpm overlap.
        # Timing is still measured; clipping is not a failure for custom.

    # -- every length 1..16 --------------------------------------------------
    letters = "NVLR"
    len_worst = 0.0
    for length in range(1, 17):
        seq = [(letters[(i * 3 + i // 4) % 4], 230 + (i * 149) % 850) for i in range(length)]
        host.prepare_seq(seq)
        total_ms = sum(ms for _, ms in seq)
        n = int(total_ms * 2.0 * 2.0) + 4000
        starts, types, rhos = dsp.detect_beats(host.render(n))
        cycle = [TPL_SHORT_FROM_LETTER[k] for k, _ in seq]
        if types != expected_types(cycle, len(types)) or len(starts) < 2 * length + 1:
            failures.append(f"length {length}: detected {len(types)} beats {types[:8]}...")
            continue
        for k in range(len(starts) - 1):
            err = abs((starts[k + 1] - starts[k]) / 2.0 - seq[k % length][1])
            len_worst = max(len_worst, err)
            if err > 1.0:
                failures.append(f"length {length}: interval error {err:.2f} ms at beat {k}")
                break
        min_rho = min(min_rho, float(rhos.min()))
    notes.append(f"{len(sequences)} sequences/{n_iv} intervals worst error {worst_err:.2f} ms; "
                 f"lengths 1..16 worst error {len_worst:.2f} ms; min matched-filter rho {min_rho:.3f}")

    # -- changing the sequence while playing restarts cleanly ----------------
    host.prepare_seq([("N", 800), ("N", 800), ("V", 400), ("N", 1250)])
    pre = host.render(3000)
    T = 3000
    host.set_seq([("V", 600), ("N", 900)])
    post = host.render(20000)
    edited = np.concatenate([pre, post])
    starts, types, rhos = dsp.detect_beats(edited, ["tpl_normal", "tpl_pvc"])
    after_ev = [(int(s), t) for s, t in zip(starts, types) if s >= T]
    exp_cycle = ["pvc", "normal"]
    looks_ok = len(after_ev) >= 5 and [t for _, t in after_ev] == expected_types(exp_cycle, len(after_ev))
    edit_err = 0.0
    if looks_ok and after_ev[0][0] == T:
        new_ms = [600, 900]
        for k in range(len(after_ev) - 1):
            edit_err = max(edit_err, abs((after_ev[k + 1][0] - after_ev[k][0]) / 2.0 - new_ms[k % 2]))
        if edit_err > 1.0:
            looks_ok = False
    else:
        looks_ok = False
    edit_clip = clipped(edited)
    if not looks_ok:
        failures.append(f"live edit: events after switch {after_ev[:8]} (first should be pvc at {T}), edit error {edit_err:.2f}")
    if edit_clip:
        failures.append(f"live edit: {edit_clip} clipped samples")
    notes.append(f"live edit at sample {T}: restarted pvc at {after_ev[0][0] if after_ev else None}, "
                 f"max interval error {edit_err:.2f} ms, clipped {edit_clip}")

    # -- custom amplitude range is the union of sequence templates -----------
    host.prepare_seq([("L", 700), ("R", 900)])
    volts = dsp.code_to_volts(host.render(24000)[4000:])
    pp = float(volts.max() - volts.min())
    centre = float((volts.max() + volts.min()) / 2.0)
    if abs(pp - 3.0) > 0.02 or abs(centre - 1.65) > 0.02:
        failures.append(f"custom union range: p-p {pp:.4f} V centre {centre:.4f} V")
    notes.append(f"union-range seq L/R at 3.0 Vpp: p-p {pp:.4f} V, centre {centre:.4f} V")

    msg = "; ".join(notes)
    if failures:
        msg += "; failures: " + " | ".join(failures[:8])
    return not failures, msg


# ===========================================================================
# 6. Parameter ramps and RUN fade/restart
# ===========================================================================
def ramp_direction(host, setter_name, kind, start, end, t_list, base_kw, factor):
    """Change one parameter mid-stream at several instants; compare with baselines."""
    setter = getattr(host.lib, setter_name)
    total = max(t_list) + 6000
    max_total = max(t_list) + 6000
    kw = dict(base_kw)
    # baselines at the fixed start and fixed end settings
    kw[kind] = start
    host.configure(**kw)
    base_a = int(np.abs(np.diff(host.render(max_total).astype(np.int16))).max())
    kw[kind] = end
    host.configure(**kw)
    base_b = int(np.abs(np.diff(host.render(max_total).astype(np.int16))).max())
    natural = max(base_a, base_b)
    # one-pole slew can add at most alpha*|delta|*factor volts per sample
    allow = int(math.ceil(ALPHA * abs(end - start) * factor * CODES_PER_V)) + 1
    worst_max = 0
    worst_step_at_change = 0
    worst_clip = 0
    for t in t_list:
        kw[kind] = start
        host.configure(**kw)
        first = host.render(t)
        setter(float(end))
        second = host.render(total - t)
        out = np.concatenate([first, second])
        changed_max = int(np.abs(np.diff(out.astype(np.int16))).max())
        step_at_change = abs(int(second[0]) - int(first[-1]))
        worst_max = max(worst_max, changed_max)
        worst_step_at_change = max(worst_step_at_change, step_at_change)
        worst_clip += clipped(out)
    ok = worst_max <= natural + allow and worst_clip == 0
    return ok, worst_max, natural, allow, worst_step_at_change, worst_clip


def check_ramps_run(host):
    failures = []
    t_list = [3001, 4567, 6000, 8123]
    ramp_notes = []
    scenarios = [
        ("amp", "shim_set_amp", 1.0, 3.0, dict(rhythm="normal", hr=75.0, hum=0.0, bias=1.65), 0.5),
        ("amp", "shim_set_amp", 3.0, 1.0, dict(rhythm="normal", hr=75.0, hum=0.0, bias=1.65), 0.5),
        ("hum", "shim_set_hum", 0.0, 1.0, dict(rhythm="normal", hr=75.0, amp=1.0, bias=1.65), 0.5),
        ("hum", "shim_set_hum", 1.0, 0.0, dict(rhythm="normal", hr=75.0, amp=1.0, bias=1.65), 0.5),
    ]
    for kind, setter, a, b, base_kw, factor in scenarios:
        ok, cmax, nat, allow, stepc, clipn = ramp_direction(host, setter, kind, a, b, t_list, base_kw, factor)
        ramp_notes.append(f"{kind} {a:g}->{b:g}: max step {cmax} codes vs no-switch max {nat} (+{allow} slew allowance)")
        if not ok:
            failures.append(f"{kind} {a:g}->{b:g}: max step {cmax}, natural {nat}, allow {allow}, clip {clipn}")
    # AMP/HUM getters and values must reflect the change (checked through the setters above);
    # now RUN 0 / RUN 1 with default bias 1.65 V.
    host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65)
    on = host.render(4000)
    host.lib.shim_set_running(0)
    off = host.render(10000)
    exp_code = 1.65 * CODES_PER_V               # 2047.5
    tail = off[-4000:]
    tail2 = off[-2000:]
    if np.max(np.abs(tail.astype(float) - exp_code)) > 1.0 or int(tail.max() - tail.min()) != 0:
        failures.append(f"RUN 0 tail range [{tail.min()},{tail.max()}] expected {exp_code:.2f} +-1 and constant")
    if int(tail2.min()) != int(tail2.max()):
        failures.append("RUN 0 tail is not stationary")
    off_code = int(off[-1])
    host.lib.shim_set_running(1)
    restart = host.render(8000)
    jump = abs(int(restart[0]) - off_code)
    r_clip = clipped(restart)
    r_starts, r_types, _ = dsp.detect_beats(restart, ["tpl_normal"])
    first = int(r_starts[0]) if len(r_starts) else -1
    if jump > 4:       # restart resumes the amplitude ramp from ~0: a few codes, no step
        failures.append(f"RUN 1 first sample jumps {jump} codes from paused level")
    if r_clip:
        failures.append(f"RUN 1 restart clipped {r_clip} samples")
    if first != 100 or not r_types or r_types[0] != "normal":
        failures.append(f"RUN 1 first clean beat at {first} (want 100)")
    if int(restart.max()) < 3800 or int(restart.min()) > 220:
        failures.append(f"RUN 1 did not recover amplitude: range [{restart.min()},{restart.max()}]")
    msg = ("; ".join(ramp_notes) +
           f"; RUN 0 settles to code {off_code} (expect {exp_code:.1f} +-1) and stays; "
           f"RUN 1 jump {jump} code, first R fiducial at sample {first}, recovered range [{restart.min()},{restart.max()}], clip {r_clip}")
    if failures:
        msg += "; failures: " + " | ".join(failures[:8])
    return not failures, msg


# ===========================================================================
# 7. Hum generator while running, and RUN 0 silences hum as well as ECG
# ===========================================================================
def check_hum(host):
    failures = []
    # ---- hum measured on the running output ------------------------------
    # RUN 1, HUM 1.0 Vpp, ECG at its minimum 0.1 Vpp, normal rhythm.
    # 20 s (40000 samples = 1000 exact 50 Hz cycles) after a 4 s warm-up so
    # the hum/amplitude one-pole slew has settled.
    n_warm = 8000
    n_meas = 40000
    host.configure(rhythm="normal", hr=75.0, amp=0.1, hum=1.0, bias=1.65)
    run_codes = host.render(n_warm + n_meas)
    if clipped(run_codes):
        failures.append(f"RUN 1 hum render clipped {clipped(run_codes)} samples")
    tone = dsp.measure_tone(run_codes[n_warm:], f_exact=50.0, fs=FS, search_hz=0.1)
    freq = tone["freq_peak_hz"]
    amp = tone["vpp_at_exact_hz"]
    amp_peakbin = tone["vpp_peakbin"]
    if abs(freq - 50.0) > 0.05:
        failures.append(f"hum peak frequency {freq:.6f} Hz outside 50.00+-0.05")
    if abs(amp - 1.0) > 0.02:
        failures.append(f"hum 50 Hz amplitude {amp:.4f} Vpp outside 1.0+-2%")
    # ---- RUN 0 with HUM still set: entire output fades to bias and stays --
    paused_notes = []
    for bias in [1.65, 0.84]:
        host.configure(rhythm="normal", hr=75.0, amp=0.1, hum=1.0, bias=bias)
        host.render(4000)                    # running: hum and ECG are live
        host.lib.shim_set_running(0)
        off = host.render(12000)             # pause: hum fades out with the ECG
        expected = bias * CODES_PER_V
        tail = off[-4000:]
        tail8 = off[-8000:]
        stationary = int(tail.max() - tail.min()) == 0
        within = (float(np.max(np.abs(tail.astype(np.float64) - expected))) <= 1.0 and
                  float(np.max(np.abs(tail8.astype(np.float64) - expected))) <= 1.0)
        if not (stationary and within):
            failures.append(f"RUN 0 HUM 1.0 bias {bias}: tail [{tail.min()},{tail.max()}] "
                            f"expected {expected:.2f} stationary={stationary}")
        paused_notes.append(f"bias {bias:g} -> code {int(tail[-1])} (bias code {expected:.2f}, "
                            f"stationary {stationary})")
    ok = not failures
    msg = (f"RUN 1/HUM 1.000 Vpp/amp 0.1 Vpp normal HR75, 20 s window: peak {freq:.6f} Hz "
           f"(limit 50.00+-0.05), 50 Hz component {amp:.5f} Vpp = {100.0 * (amp - 1.0):+.3f}% vs setting "
           f"(limit +-2%; peak-bin {amp_peakbin:.5f} Vpp, fine bin {tone['df_hz']:.4f} Hz, codes "
           f"[{run_codes.min()},{run_codes.max()}]); RUN 0 with HUM 1.0 Vpp silent at bias: "
           + "; ".join(paused_notes))
    if failures:
        msg += "; failures: " + " | ".join(failures[:6])
    return ok, msg


# ===========================================================================
# 8. Protocol parser
# ===========================================================================
def status_reply(run="1", amp="3.00", hum="0.00", hr="75.0", rhythm="normal",
                 stream="1", bias="1.65", ci="400", seqlen="4"):
    return (f"OK run={run} amp={amp} hum={hum} hr={hr} rhythm={rhythm} stream={stream} "
            f"amp_unit=Vpp bias={bias} ci={ci} seqlen={seqlen}")


INFO_REPLY = ("OK ECG-Gen 1.1 data=MIT-BIH fs=2000 telemetry=400 amp_unit=Vpp hum=50Hz "
              "rhythms=normal,bigeminy,trigeminy,couplet,vt,afib,lbbb,rbbb,custom proto=2")
LIST_REPLY = "OK normal,bigeminy,trigeminy,couplet,vt,afib,lbbb,rbbb,custom"
HELP_REPLY = ("OK commands: PING INFO GET LIST HELP SEQ | SET AMP <0.1..3.3 Vpp> | "
              "SET BIAS <0..3.3 V> | SET HUM <0..3.3 Vpp> | SET HR <bpm> | "
              "SET CI <150..1500 ms> | SET RHYTHM <key> | SET SEQ <T>,<ms>[,...] | "
              "SET RUN <0|1> | SET STREAM <0|1>")


def check_protocol(host):
    failures = []
    n_ok = [0]

    def eq(actual, expected, label):
        if actual == expected:
            n_ok[0] += 1
        else:
            failures.append(f"{label}: got {actual!r}, want {expected!r}")

    def ok(cond, label):
        if cond:
            n_ok[0] += 1
        else:
            failures.append(label)

    def fresh():
        # Protocol tests only: engine at documented defaults, streaming on,
        # USB "configured".  Telemetry ring is empty until a render is asked.
        host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=1.65, ci=400.0)
        host.lib.shim_set_streaming(1)
        host.proto_init()
        host.capture_reset()
        host.lib.shim_proto_pump()      # first task marks the port configured
        host.capture_reset()

    def cmd(text):
        return host.command(text)

    def raw(data: bytes) -> str:
        host.capture_reset()
        host.proto_rx(data)
        return host.proto_pump().decode("ascii", errors="replace")

    # ---- existing commands, byte-compatible core ---------------------------
    fresh()
    eq(cmd("PING"), "OK PONG", "PING")
    eq(cmd("ping"), "OK PONG", "ping lowercase")
    eq(cmd("GET"), status_reply(), "GET default")
    eq(cmd("INFO"), INFO_REPLY, "INFO")
    eq(cmd("LIST"), LIST_REPLY, "LIST")
    eq(cmd("HELP"), HELP_REPLY, "HELP")
    ok(cmd("GET").startswith("OK run=1 amp=3.00 hum=0.00 hr=75.0 rhythm=normal stream=1 amp_unit=Vpp"),
       "GET must keep the old token order/prefix")
    ok("bias=" in cmd("GET") and "ci=" in cmd("GET") and "seqlen=" in cmd("GET"), "GET new keys present")

    eq(cmd("SET AMP 1.5"), status_reply(amp="1.50"), "SET AMP 1.5")
    eq(cmd("SET AMP 0.05"), status_reply(amp="0.10"), "SET AMP low clamp")
    eq(cmd("SET AMP abc"), "ERR bad number", "SET AMP bad")
    eq(cmd("GET"), status_reply(amp="0.10"), "GET after bad AMP")
    eq(cmd("SET HUM 0.25"), status_reply(amp="0.10", hum="0.25"), "SET HUM")
    eq(cmd("SET HR 90"), status_reply(amp="0.10", hum="0.25", hr="90.0"), "SET HR")
    eq(cmd("SET RHYTHM vt"), status_reply(amp="0.10", hum="0.25", hr="90.0", rhythm="vt"), "SET RHYTHM vt")
    eq(cmd("SET RHYTHM bogus"), "ERR unknown rhythm", "SET RHYTHM bad")
    eq(cmd("GET"), status_reply(amp="0.10", hum="0.25", hr="90.0", rhythm="vt"), "GET after bad rhythm")
    eq(cmd("SET RUN 0"), status_reply(run="0", amp="0.10", hum="0.25", hr="90.0", rhythm="vt"), "SET RUN 0")
    eq(cmd("SET RUN ON"), status_reply(amp="0.10", hum="0.25", hr="90.0", rhythm="vt"), "SET RUN ON")
    eq(cmd("SET RUN 2"), "ERR expected 0/1", "SET RUN bad")
    eq(cmd("SET STREAM 0"), status_reply(amp="0.10", hum="0.25", hr="90.0", rhythm="vt", stream="0"), "SET STREAM 0")
    eq(cmd("SET STREAM 1"), status_reply(amp="0.10", hum="0.25", hr="90.0", rhythm="vt"), "SET STREAM 1")
    eq(cmd("NOPE"), "ERR unknown command", "unknown command")
    eq(cmd("SET FOO 1"), "ERR unknown setting", "unknown setting")
    eq(cmd("SET AMP"), "ERR usage: SET <key> <value>", "SET missing value")
    eq(cmd("SET RHYTHM custom"), status_reply(amp="0.10", hum="0.25", hr="90.0", rhythm="custom"), "SET RHYTHM custom")
    eq(cmd("GET"), status_reply(amp="0.10", hum="0.25", hr="90.0", rhythm="custom"), "GET custom")
    ok(int(host.lib.shim_rhythm_from_key(b"custom")) == 8, "custom rhythm id 8")
    eq(host.lib.shim_rhythm_key(8).decode(), "custom", "RhythmKey custom")
    ok(int(host.lib.shim_rhythm_from_key(b"bogus")) == -1, "unknown rhythm key -1")

    # ---- SET BIAS -----------------------------------------------------------
    fresh()
    eq(cmd("GET"), status_reply(), "GET before BIAS")
    eq(cmd("SET BIAS 2.5"), status_reply(bias="2.50"), "SET BIAS 2.5")
    ok(abs(host.lib.shim_get_bias() - 2.5) < 1e-5, "bias getter 2.5")
    eq(cmd("SET BIAS 0.84"), status_reply(bias="0.84"), "SET BIAS 0.84")
    ok(abs(host.lib.shim_get_bias() - 0.84) < 1e-5, "bias getter 0.84")
    eq(cmd("SET BIAS 0"), status_reply(bias="0.00"), "SET BIAS 0")
    eq(cmd("SET BIAS 3.3"), status_reply(bias="3.30"), "SET BIAS 3.3")
    eq(cmd("SET BIAS -1"), status_reply(bias="0.00"), "SET BIAS low clamp")
    ok(host.lib.shim_get_bias() == 0.0, "bias clamped low")
    eq(cmd("SET BIAS 9"), status_reply(bias="3.30"), "SET BIAS high clamp")
    ok(abs(host.lib.shim_get_bias() - 3.3) < 1e-5, "bias clamped high")
    eq(cmd("SET BIAS 1.65"), status_reply(), "SET BIAS restore")
    for bad in ["xyz", "nan", "inf", "-inf", "1.2.3", "1,5"]:
        r = cmd("SET BIAS " + bad)
        ok(r.startswith("ERR"), f"SET BIAS {bad} should ERR, got {r!r}")
        eq(cmd("GET"), status_reply(), f"GET unchanged after SET BIAS {bad}")
    ok(cmd("SET BIAS").startswith("ERR"), "SET BIAS without value ERR")
    eq(cmd("SET BIAS 1.0 extra"), status_reply(bias="1.00"), "SET BIAS ignores trailing word (old tokenizer style)")
    eq(cmd("SET BIAS 1.65"), status_reply(), "SET BIAS back")

    # ---- SET HR: 15..300 bpm clamping ---------------------------------------
    fresh()
    eq(cmd("SET HR 10"), status_reply(hr="15.0"), "SET HR 10 clamps to 15.0")
    ok(abs(host.lib.shim_get_hr() - 15.0) < 1e-5, "hr getter 15.0 after SET HR 10")
    eq(cmd("SET HR 0"), status_reply(hr="15.0"), "SET HR 0 clamps to 15.0")
    eq(cmd("SET HR -5"), status_reply(hr="15.0"), "SET HR -5 clamps to 15.0")
    eq(cmd("SET HR 350"), status_reply(hr="300.0"), "SET HR 350 clamps to 300.0")
    ok(abs(host.lib.shim_get_hr() - 300.0) < 1e-5, "hr getter 300.0 after SET HR 350")
    eq(cmd("SET HR 15"), status_reply(hr="15.0"), "SET HR 15 lower boundary")
    eq(cmd("SET HR 300"), status_reply(hr="300.0"), "SET HR 300 upper boundary")
    eq(cmd("SET HR 75"), status_reply(hr="75.0"), "SET HR restore 75")
    eq(cmd("SET HR abc"), "ERR bad number", "SET HR bad number")
    eq(cmd("GET"), status_reply(), "GET unchanged after bad HR")

    # ---- SET CI -------------------------------------------------------------
    fresh()
    eq(cmd("GET"), status_reply(ci="400"), "GET initial ci")
    for val in [150, 300, 400, 600, 1500]:
        eq(cmd(f"SET CI {val}"), status_reply(ci=str(val)), f"SET CI {val}")
        eq(cmd("GET"), status_reply(ci=str(val)), f"GET ci {val}")
        ok(abs(host.lib.shim_get_ci() - val) < 1e-5, f"ci getter {val}")
    eq(cmd("SET CI 700"), status_reply(ci="700"), "SET CI 700")
    # Numeric values are parsed like AMP/HR (float) and clamped, never
    # "ERR out of range"; GET still prints an integer ms value.
    numeric_cases = [
        ("149", 150, 150.0), ("1501", 1500, 1500.0), ("0", 150, 150.0),
        ("-5", 150, 150.0), ("999999", 1500, 1500.0), ("149.9", 150, 150.0),
        ("1500.9", 1500, 1500.0), ("+400", 400, 400.0), ("1e3", 1000, 1000.0),
        ("533.33", 533, 533.33), ("400.5", 401, 400.5), ("150.0", 150, 150.0),
    ]
    for text, want_ci, want_float in numeric_cases:
        r = cmd("SET CI " + text)
        ok(r.startswith("OK "), f"SET CI {text} should be accepted/clamped, got {r!r}")
        eq(r, status_reply(ci=str(want_ci)), f"SET CI {text} reply (integer ms)")
        eq(cmd("GET"), status_reply(ci=str(want_ci)), f"GET after SET CI {text}")
        ok(abs(host.lib.shim_get_ci() - want_float) < 1e-3,
           f"ci getter after SET CI {text}: {host.lib.shim_get_ci()} want {want_float}")
    eq(cmd("SET CI 700"), status_reply(ci="700"), "SET CI 700 restore")
    for bad in ["abc", "400.0x", "1.2.3", "nan", "inf", "-inf", "1,5", "1e20", "99999999999999999999"]:
        r = cmd("SET CI " + bad)
        eq(r, "ERR bad number", f"SET CI {bad!r} non-numeric")
        eq(cmd("GET"), status_reply(ci="700"), f"GET unchanged after SET CI {bad!r}")
        ok(abs(host.lib.shim_get_ci() - 700.0) < 1e-5, f"CI state unchanged after {bad!r}")
    ok(cmd("SET CI").startswith("ERR"), "SET CI without value ERR")
    eq(cmd("SET CI 0700"), status_reply(ci="700"), "SET CI leading zeros")
    eq(cmd("set ci 320"), status_reply(ci="320"), "set ci lowercase")
    eq(cmd("SET CI 1500"), status_reply(ci="1500"), "SET CI 1500 upper boundary")

    # ---- SET SEQ / SEQ ------------------------------------------------------
    fresh()
    eq(cmd("SEQ"), "OK seq=N,800,N,800,V,400,N,1250", "SEQ default")
    eq(cmd("GET"), status_reply(seqlen="4"), "GET default seqlen")
    eq(cmd("SET SEQ N,800,V,400,N,1200"), "OK seq=N,800,V,400,N,1200", "SET SEQ 3 slots")
    eq(cmd("GET"), status_reply(seqlen="3"), "GET after SET SEQ (rhythm unchanged)")
    eq(host.lib.shim_get_rhythm(), 0, "SET SEQ did not switch rhythm")
    eq(host.get_seq(), [("normal", 800.0), ("pvc", 400.0), ("normal", 1200.0)], "engine sequence after SET SEQ")
    eq(cmd("SEQ"), "OK seq=N,800,V,400,N,1200", "SEQ query after SET SEQ")
    eq(cmd("SET SEQ n,150,v,5000,L,0500,r,999"), "OK seq=N,200,V,3000,L,500,R,999", "SET SEQ case/clamp")
    eq(host.get_seq(), [("normal", 200.0), ("pvc", 3000.0), ("lbbb", 500.0), ("rbbb", 999.0)],
       "engine sequence after clamping")
    eq(cmd("SET SEQ R,2000"), "OK seq=R,2000", "SET SEQ single R")
    eq(cmd("GET"), status_reply(seqlen="1"), "GET seqlen 1")
    eq(cmd("SEQ"), "OK seq=R,2000", "SEQ after single")
    eq(cmd("SET SEQ n,99999999999999999999"), "OK seq=N,3000", "SET SEQ huge ms saturates/clamps")
    eq(cmd("SET SEQ v,0000000000000000000000000000000000000000003000"), "OK seq=V,3000",
       "SET SEQ many leading zeros")
    # known-good state for malformed tests
    eq(cmd("SET SEQ L,700,R,900,V,400,N,1250"), "OK seq=L,700,R,900,V,400,N,1250", "SET SEQ baseline")
    good_seq = cmd("SEQ")
    good_slots = host.get_seq()
    bad_seqs = [
        "SET SEQ", "SET SEQ ", "SET SEQ N,800,V", "SET SEQ N,,V,400",
        "SET SEQ N,800,", "SET SEQ ,800", "SET SEQ X,800", "SET SEQ N,800;V,400",
        "SET SEQ N,800 V,400", "SET SEQ N,800.5", "SET SEQ N,-5", "SET SEQ N,+800",
        "SET SEQ N,800,V,400,", "SET SEQ NN,800", "SET SEQ N,800,V,400 junk",
        "SET SEQ " + ",".join(["N,800"] * 17),
        "SET SEQ " + ",".join(["V,250"] * 17),
    ]
    for bad in bad_seqs:
        eq(cmd(bad), "ERR bad sequence", f"malformed {bad[:40]!r}")
        eq(cmd("SEQ"), good_seq, f"SEQ unchanged after {bad[:30]!r}")
        eq(host.get_seq(), good_slots, f"engine slots unchanged after {bad[:30]!r}")
    # full 16-slot line (the RX line buffer must hold it)
    slots16 = [("N", 200), ("V", 300), ("L", 400), ("R", 500)] * 4
    line16 = "SET SEQ " + ",".join(f"{k},{m}" for k, m in slots16)
    reply16 = "OK seq=" + ",".join(f"{k},{m}" for k, m in slots16)
    ok(len(line16) > 96, f"16-slot line is {len(line16)} chars (> old 96-byte buffer)")
    eq(cmd(line16), reply16, "SET SEQ 16 slots")
    eq(cmd("GET"), status_reply(seqlen="16"), "GET seqlen 16")
    eq(cmd("SEQ"), reply16, "SEQ 16 slots")
    eq(len(host.get_seq()), 16, "engine len 16")
    eq(host.get_seq()[15], ("rbbb", 500.0), "engine slot 15")
    host.capture_reset()
    host.lib.shim_proto_pump()
    ok(len(host.capture()) == 0, "no stray output when the reply queue is empty")

    # ---- over-long, garbage and overflow input -------------------------------
    fresh()
    before_get = cmd("GET")
    before_seq = cmd("SEQ")
    before_state = (host.lib.shim_get_amp(), host.lib.shim_get_hum(), host.lib.shim_get_hr(),
                    host.lib.shim_get_ci(), host.lib.shim_get_bias(), host.lib.shim_get_rhythm(),
                    host.get_seq())
    r = raw(b"SET AMP 1.0 " + b"A" * 300 + b"\r\n")
    eq(r, "ERR line too long\r\n", "over-long line reply")
    eq(cmd("GET"), before_get, "over-long line leaves state unchanged")
    r = raw(b"X" * 250 + b"SET AMP 0.5\r\n")       # valid-looking tail must be discarded
    eq(r, "ERR line too long\r\n", "over-long prefix with valid tail")
    eq(cmd("GET"), before_get, "tail after overflow not executed")
    r = raw(b"\x00\xff\xfe garbage\r\n")
    ok(r == "" or r.startswith("ERR"), f"binary garbage reply {r!r}")
    eq(cmd("GET"), before_get, "binary garbage leaves state unchanged")
    eq(raw(b"###garbage\r\n"), "ERR unknown command\r\n", "text garbage")
    eq(raw(b"\x01" * 600), "ERR line too long\r\n", "RX ring overflow / no newline")
    eq(raw(b"\r\n"), "", "newline clears dropped-line state")
    eq(cmd("GET"), before_get, "RX overflow leaves state unchanged")
    eq(cmd("SEQ"), before_seq, "sequence unchanged by garbage")
    after_state = (host.lib.shim_get_amp(), host.lib.shim_get_hum(), host.lib.shim_get_hr(),
                   host.lib.shim_get_ci(), host.lib.shim_get_bias(), host.lib.shim_get_rhythm(),
                   host.get_seq())
    eq(after_state, before_state, "engine state identical after garbage")
    # still alive and parsing a normal command afterwards
    eq(cmd("SET AMP 2.0"), status_reply(amp="2.00"), "valid command after garbage")

    # ---- telemetry format unchanged ------------------------------------------
    fresh()
    host.render(128)                 # fills telemetry ring at 400 Sa/s (25 samples)
    r = raw(b"GET\r\n")
    lines = r.split("\r\n")
    ok(len(lines) >= 3 and lines[-1] == "", f"telemetry lines present ({len(lines)})")
    eq(lines[0], status_reply(), "reply before telemetry")
    w_lines = [ln for ln in lines[1:] if ln]
    ok(len(w_lines) >= 1 and all(ln.startswith("W,") for ln in w_lines), "telemetry lines start W,")
    vals = []
    fmt_ok = True
    for ln in w_lines:
        for tok in ln.split(",")[1:]:
            if not tok.isdigit():
                fmt_ok = False
            else:
                vals.append(int(tok))
    ok(fmt_ok and len(vals) == 25 and all(0 <= x <= 4095 for x in vals),
       f"telemetry format/count: {len(vals)} decimal samples in {len(w_lines)} line(s)")

    msg = f"{n_ok[0]} protocol assertions passed: PING/INFO/GET/LIST/HELP, old SETs, SET BIAS accept/clamp/reject, SET CI, SET SEQ/SEQ (incl. 16 slots, {len(line16)}-char line), malformed/over-long/garbage isolation, telemetry W format"
    if failures:
        msg += f"; {len(failures)} failures: " + " | ".join(failures[:10])
    return not failures, msg


# ===========================================================================
# 9. Adjustable bias: RUN 0 settles at bias * 4095 / 3.3
# ===========================================================================
def check_bias_paused(host):
    failures = []
    worst_err = 0.0
    vals = []
    for bias in [0.0, 0.5, 0.84, 1.0, 1.65, 2.5, 3.3]:
        host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0, bias=bias)
        host.lib.shim_set_running(0)
        codes = host.render(9000)
        tail = codes[-2000:]
        expected = bias * CODES_PER_V
        err = float(np.max(np.abs(tail.astype(np.float64) - expected)))
        worst_err = max(worst_err, err)
        tail4000 = codes[-4000:]
        stable = (int(tail.max() - tail.min()) == 0 and
                  float(np.max(np.abs(tail4000.astype(np.float64) - expected))) <= 1.0)
        if err > 1.0 or not stable:
            failures.append(f"bias {bias}: tail [{tail.min()},{tail.max()}] expected {expected:.2f} err {err:.2f} stable {stable}")
        vals.append(f"{bias:g}->{int(tail[-1])}({expected:.1f})")
    ok = not failures
    msg = (f"RUN 0 settled code vs bias*4095/3.3 for 7 bias values: {', '.join(vals)}; "
           f"worst |error| {worst_err:.2f} code (limit 1); all stationary")
    if failures:
        msg += "; failures: " + " | ".join(failures[:6])
    return ok, msg


# ===========================================================================
# 10. Adjustable bias: waveform peak-to-peak centre equals bias
# ===========================================================================
def check_bias_centre(host):
    failures = []
    worst = 0.0
    notes = []
    for bias in [0.6, 1.0, 1.65, 2.2, 2.7]:
        host.configure(rhythm="normal", hr=60.0, amp=1.0, hum=0.0, bias=bias)
        codes = host.render(20000)[4000:]          # discard amplitude fade-in
        volts = dsp.code_to_volts(codes)
        lo, hi = float(volts.min()), float(volts.max())
        centre = 0.5 * (lo + hi)
        pp = hi - lo
        err = abs(centre - bias)
        worst = max(worst, err)
        if err > 0.02 or clipped(codes):
            failures.append(f"bias {bias}: centre {centre:.4f} V p-p {pp:.4f} V codes [{codes.min()},{codes.max()}]")
        notes.append(f"{bias:g}->{centre:.4f} V (p-p {pp:.4f} V)")
    ok = not failures
    msg = (f"normal sinus HR60 1.0 Vpp, measured (R peak - trough) swing centre: {', '.join(notes)}; "
           f"worst |centre - bias| {worst:.4f} V (limit 0.02 V)")
    if failures:
        msg += "; failures: " + " | ".join(failures[:6])
    return ok, msg


# ===========================================================================
# 11. Adjustable bias: mid-stream BIAS change is smoothed
# ===========================================================================
def check_bias_ramp(host):
    failures = []
    notes = []
    t_list = [3001, 4567, 6000, 8123]
    for a, b in [(0.8, 2.5), (2.5, 0.8), (0.6, 2.7), (2.7, 0.6)]:
        ok, cmax, nat, allow, stepc, clipn = ramp_direction(
            host, "shim_set_bias", "bias", a, b, t_list,
            dict(rhythm="normal", hr=75.0, amp=1.0, hum=0.0), 1.0)
        notes.append(f"{a:g}->{b:g} V: max step {cmax} codes vs no-switch waveform max {nat}, "
                     f"slew allowance {allow}, max step at change {stepc}")
        if not ok:
            failures.append(f"bias {a:g}->{b:g}: max step {cmax}, natural {nat}, allow {allow}, clip {clipn}")
    msg = ("normal HR75 1.0 Vpp, 4 change instants each: " + "; ".join(notes))
    if failures:
        msg += "; failures: " + " | ".join(failures[:6])
    return not failures, msg


# ===========================================================================
# 12. Custom sequence range-changing edits ring out like rhythm switches
# ===========================================================================
def check_custom_range_edit(host):
    failures = []
    seq_n = [("N", 800), ("N", 1000), ("N", 850), ("N", 1200)]   # N only
    seq_npvc = [("N", 800), ("N", 800), ("V", 400), ("N", 1250)]  # N + PVC
    natural = {}
    for name, seq in [("n_only", seq_n), ("n_pvc", seq_npvc)]:
        host.prepare_seq(seq, amp=3.0, hum=0.0, bias=1.65)
        pure = host.render(20000)
        natural[name] = int(np.abs(np.diff(pure.astype(np.int16))).max())
        if clipped(pure):
            failures.append(f"{name} sequence alone clips {clipped(pure)} samples at 3.0 Vpp")
    limit = max(natural.values())
    rng = random.Random(20261219)
    trials = 0
    total_clip = 0
    worst = {}
    for forward in (True, False):
        a, b = (seq_n, seq_npvc) if forward else (seq_npvc, seq_n)
        key = "N-only->N+PVC" if forward else "N+PVC->N-only"
        worst[key] = (0, None)
        for _ in range(200):
            t = rng.randrange(1, 20000)
            host.prepare_seq(a, amp=3.0, hum=0.0, bias=1.65)
            first = host.render(t)
            host.set_seq(b)
            second = host.render(20000 - t)
            step = abs(int(second[0]) - int(first[-1]))
            trials += 1
            if step > worst[key][0]:
                worst[key] = (step, t)
            if step > limit:
                failures.append(f"{key} t={t}: edit-step {step} > largest no-edit step {limit}")
            c = clipped(first) + clipped(second)
            total_clip += c
            if c:
                failures.append(f"{key} t={t}: {c} clipped samples")
    # Deterministic restart check: edit at sample 1000 while a voice sounds.
    # The old voice(s) ring out; the first new beat is slot 0 of the edited
    # sequence and the following intervals are the edited ones.
    T = 1000
    host.prepare_seq(seq_n, amp=3.0, hum=0.0, bias=1.65)
    pre = host.render(T)
    host.set_seq(seq_npvc)
    post = host.render(8000)
    out = np.concatenate([pre, post])
    starts, types, rhos = dsp.detect_beats(out, ["tpl_normal", "tpl_pvc"])
    after = [(int(s), ty) for s, ty in zip(starts, types) if s > T]
    # Old N-only voice started at 100 lasts through 1700; new pattern at 1701.
    want_after = [(1701, "normal"), (3301, "normal"), (4901, "pvc"), (5701, "normal")]
    if after[:4] != want_after:
        failures.append(f"restart N-only->N+PVC: beats after edit {after[:4]} != {want_after}")
    # Reverse direction: old N+PVC voice started at 0 lasts through 1600;
    # new N-only pattern restarts at 1601 with intervals 800,1000,850 ms.
    host.prepare_seq(seq_npvc, amp=3.0, hum=0.0, bias=1.65)
    pre = host.render(T)
    host.set_seq(seq_n)
    post = host.render(8000)
    out2 = np.concatenate([pre, post])
    starts2, types2, _ = dsp.detect_beats(out2, ["tpl_normal", "tpl_pvc"])
    all2 = [(int(s), ty) for s, ty in zip(starts2, types2)]
    want_all = [(0, "normal"), (1601, "normal"), (3201, "normal"), (5201, "normal"), (6901, "normal")]
    if all2[:5] != want_all:
        failures.append(f"restart N+PVC->N-only: beats {all2[:5]} != {want_all}")
    det_clip = clipped(np.concatenate([pre, post]))
    if det_clip:
        failures.append(f"deterministic edit clipped {det_clip} samples")
    ok = not failures and total_clip == 0
    msg = (f"{trials} edits at random instants (3.0 Vpp, 10 s renders, slot intervals >=400 ms; "
           f"N-only [800,1000,850,1200], N+PVC [800,800,400,1250]): no-edit max step "
           f"N-only {natural['n_only']} / N+PVC {natural['n_pvc']} codes; worst edit-instant step "
           f"N-only->N+PVC {worst['N-only->N+PVC'][0]} codes at t={worst['N-only->N+PVC'][1]}, "
           f"N+PVC->N-only {worst['N+PVC->N-only'][0]} codes at t={worst['N+PVC->N-only'][1]} "
           f"(limit {limit}); clipped samples {total_clip}; edit at t={T}: N-only->N+PVC restarts "
           f"slot 0 N at 1701 then N@3301, PVC@4901, N@5701 (800/800/400 ms); "
           f"N+PVC->N-only restarts at 1601 then 3201, 5201, 6901 (800/1000/850 ms)")
    if failures:
        msg += "; failures: " + " | ".join(failures[:8])
    return ok, msg


# ===========================================================================
# 13. LCD display tap: 400 Sa/s, fed even with streaming (SET STREAM 0) off
# ===========================================================================
def check_display_tap(host):
    failures = []
    lib = host.lib
    v = ctypes.c_uint16(0)

    def pop_ring(fn, limit=4096):
        out = []
        for _ in range(limit):
            if not fn(ctypes.byref(v)):
                break
            out.append(int(v.value))
        return out

    # Reference: deterministic 1 s render at 2 kSa/s, no ring drained.
    host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0)
    lib.shim_set_streaming(0)
    ref_codes = host.render(2000)
    expected = [int(x) for x in ref_codes[4::5]]
    got_ref = host.drain_display()
    if len(expected) != 400:
        failures.append(f"reference decimation gave {len(expected)} samples, want 400")
    if got_ref != expected[:127] or len(got_ref) != 127:
        failures.append(f"overflow: ring kept {len(got_ref)} samples, want oldest 127 of the tap")

    # Streaming explicitly switched off over the protocol.
    host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0)
    host.proto_init()
    lib.shim_proto_pump()
    host.capture_reset()
    reply = host.command("SET STREAM 0")
    if "stream=0" not in reply:
        failures.append(f"SET STREAM 0 reply {reply!r}")
    if int(lib.shim_is_streaming()) != 0:
        failures.append("streaming still on after SET STREAM 0")

    got = []
    pos = 0
    while pos < 2000:
        host.render(250)
        pos += 250
        got.extend(host.drain_display())
        tel = pop_ring(lib.shim_pop_telemetry)
        if tel:
            failures.append(f"telemetry ring fed while streaming off ({len(tel)} samples)")
            break
    if len(got) != 400:
        failures.append(f"display tap delivered {len(got)} samples in 1 s with STREAM 0, want 400")
    elif got != expected:
        failures.append("display samples with STREAM 0 differ from every 5th DAC code")

    # Streaming on: both taps run at 400 Sa/s and carry the same values.
    host.configure(rhythm="normal", hr=75.0, amp=3.0, hum=0.0)
    lib.shim_set_streaming(1)
    got_d, got_t = [], []
    pos = 0
    while pos < 2000:
        host.render(250)
        pos += 250
        got_d.extend(host.drain_display())
        got_t.extend(pop_ring(lib.shim_pop_telemetry))
    if len(got_d) != 400 or got_d != expected:
        failures.append(f"streaming on: display tap {len(got_d)} samples / values mismatch")
    if len(got_t) != 400 or got_t != got_d:
        failures.append(f"streaming on: telemetry {len(got_t)} samples, differ from display tap")

    # Streaming toggled off again mid-run: the tap must not stall or slip.
    host.configure(rhythm="normal", hr=75.0, amp=1.0, hum=0.0)
    lib.shim_set_streaming(1)
    host.render(500)
    host.drain_display()
    lib.shim_set_streaming(0)
    got2 = []
    for _ in range(8):
        host.render(250)
        got2.extend(host.drain_display())
    if len(got2) != 400:
        failures.append(f"after streaming off mid-run: {len(got2)} samples in 1 s, want 400")

    ok = not failures
    msg = ("display tap: 400 samples per 1000 ms render with SET STREAM 0 "
           "(telemetry ring stays empty), values equal every 5th DAC code; "
           "streaming on: display tap and telemetry both 400 and equal; "
           "overflow keeps the oldest 127 samples (drop-newest); "
           "streaming off mid-run keeps 400 Sa/s")
    if failures:
        msg += "; failures: " + " | ".join(failures[:6])
    return ok, msg


CHECKS = [
    ("1 HR accuracy", check_hr_accuracy),
    ("2 PVC timing", check_pvc_timing),
    ("3 clipping", check_clipping),
    ("4 switch continuity", check_switch_continuity),
    ("5 custom sequence", check_custom_sequence),
    ("6 parameter ramps/RUN", check_ramps_run),
    ("7 hum", check_hum),
    ("8 protocol parser", check_protocol),
    ("9 bias paused level", check_bias_paused),
    ("10 bias swing centre", check_bias_centre),
    ("11 bias ramp", check_bias_ramp),
    ("12 custom range-edit ring-out", check_custom_range_edit),
    ("13 display tap", check_display_tap),
]


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    force = "--rebuild" in argv
    t0 = time.time()
    try:
        rebuilt = hostlib.build(force=force)
        host = hostlib.Host()
    except Exception as exc:  # build/load failure is fatal
        print("FAIL build: " + str(exc))
        return 2
    print(f"[build] tests/engine/build/ecgtest.dll {'rebuilt' if rebuilt else 'up to date'} ({time.time() - t0:.1f} s)")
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
