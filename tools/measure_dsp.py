# -*- coding: utf-8 -*-
"""Offline measurement for the DSP chain (v3).

Reports the things that decide whether it is usable:
  A. timbre drift on steady material        (want ~0 dB)
  B. how much quiet footsteps gain          (want clearly positive)
  C. a loud shot with a room tail:
       C1 the first 12 ms   - the first shot, the old weak spot
       C2 15-120 ms         - the blast body
       C3 200-650 ms        - the echo tail
  D. a footstep 0.45 s and 0.95 s after the shot (must not be buried)
  E. combined sanity + per-block cost

Everything is compared on the *output* timeline, i.e. shifted back by the
look-ahead delay, otherwise the 21 ms offset smears every window.
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from scipy.signal import fftconvolve

from core.dsp import Processor, PRESETS

FS = 48000
BLK = 512


def pink(n, rng):
    w = rng.normal(0, 1, n)
    X = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1 / FS)
    X[1:] /= np.sqrt(f[1:])
    X[0] = 0
    y = np.fft.irfft(X, n)
    return y / (np.abs(y).max() + 1e-12)


def shaped(length, shape, rng):
    x = rng.normal(0, 1, length)
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(length, 1.0 / FS)
    X *= shape(f)
    y = np.fft.irfft(X, length)
    return y / (np.abs(y).max() + 1e-12)


def run_chain(x, preset="arena", **over):
    p = dict(PRESETS.get(preset, PRESETS["arena"]))
    p.update(over)
    p["limiter"] = True
    proc = Processor(FS, BLK)
    proc.configure(p)
    out = np.empty_like(x)
    cpu = 0.0
    for i in range(0, len(x), BLK):
        t = time.perf_counter()
        out[i:i + BLK] = proc.process(x[i:i + BLK])
        cpu += time.perf_counter() - t
    return out, proc._delay_n, cpu


def band_db(x, f1, f2):
    if len(x) < 8:
        return -90.0
    X = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / FS)
    m = (f >= f1) & (f <= f2)
    if not m.any():
        return -90.0
    return 20 * np.log10(np.sqrt(np.mean(X[m] ** 2)) + 1e-12)


def third_octave_db(x):
    centers = [125, 250, 500, 1000, 2000, 3000, 4000, 6000, 8000]
    return [band_db(x, c * 0.89, c * 1.12) for c in centers]


def delta(inp, outp, d, t0, t1, f1=100, f2=8000):
    """Level change of the window [t0,t1], on the output timeline."""
    a = band_db(inp[int(t0 * FS):int(t1 * FS), 0], f1, f2)
    b = band_db(outp[int(t0 * FS) + d:int(t1 * FS) + d, 0], f1, f2)
    return b - a


def make_shot(n, t0, rng, peak=0.85):
    """body + crack + early reflections + ~1 s of low rumble - a shot fired
    in a built-up area. The bench needs the long tail, otherwise the "echo"
    window measures the noise bed instead of the reverb."""
    L = int(0.30 * FS)
    t = np.arange(L) / FS
    body = shaped(L, lambda f: 1.0 / (1.0 + (f / 240.0) ** 2.6), rng) * np.exp(-t / 0.055)
    crack = shaped(L, lambda f: (f / 2600.0) ** 0.7 / (1.0 + (f / 7000.0) ** 2), rng) * np.exp(-t / 0.010)
    dry = body + 0.45 * crack
    dry *= peak / (np.abs(dry).max() + 1e-12)

    total = int(1.30 * FS)
    sig = np.zeros(total)
    sig[:L] += dry
    for dly, g in ((0.013, 0.26), (0.022, 0.19), (0.036, 0.13), (0.058, 0.085)):
        d = int(dly * FS)
        sig[d:d + L] += g * dry[:min(L, total - d)]

    rumble = shaped(total, lambda f: 1.0 / (1.0 + (f / 320.0) ** 2), rng)
    rumble *= np.exp(-np.arange(total) / FS / 0.30)
    rumble *= (0.30 * peak) / (np.abs(rumble).max() + 1e-12)
    sig += rumble
    sig *= peak / (np.abs(sig).max() + 1e-12)
    out = np.zeros((n, 2), np.float32)
    out[t0:t0 + len(sig), 0] += sig
    out[t0:t0 + len(sig), 1] += sig * 0.96
    return out


def make_steps(n, times, rng, amp=0.008):
    out = np.zeros(n)
    for t0 in times:
        L = int(0.09 * FS)
        x = shaped(L, lambda f: 1.0 * ((f > 700) & (f < 3600)) + 0.12, rng)
        out[t0:t0 + L] += amp * x
    return out


def main():
    rng = np.random.default_rng(11)
    n = int(FS * 3.0)

    # --- A. timbre on steady material -------------------------------------
    noise = pink(n, rng) * 0.126
    steady = np.stack([noise, noise * 0.97 + 0.03 * pink(n, rng)], axis=1).astype(np.float32)
    outA, dA, _ = run_chain(steady)
    seg = (FS // 4, FS // 4 + FS)
    a_in = third_octave_db(steady[seg[0]:seg[1], 0])
    a_out = third_octave_db(outA[seg[0] + dA:seg[1] + dA, 0])
    diffs = [o - i for i, o in zip(a_in, a_out)]
    print("A timbre drift  max %.2f dB   mean %.2f dB" % (
        max(abs(d) for d in diffs), float(np.mean([abs(d) for d in diffs]))))

    # --- B. quiet footsteps -------------------------------------------------
    step_times = [int((0.35 + k * 0.55) * FS) for k in range(int(3.0 / 0.55))]
    steps = make_steps(n, step_times, rng)
    steps2 = np.stack([steps + 0.001 * pink(n, rng), steps * 0.9], axis=1).astype(np.float32)
    outB, dB, _ = run_chain(steps2)
    acc_in = [np.sqrt(np.mean(steps2[t:t + int(0.08 * FS), 0] ** 2)) for t in step_times]
    acc_out = [np.sqrt(np.mean(outB[t + dB:t + int(0.08 * FS) + dB, 0] ** 2)) for t in step_times]
    print("B quiet steps: +%.1f dB" % (20 * np.log10((np.mean(acc_out) + 1e-12) / (np.mean(acc_in) + 1e-12))))

    # --- C. loud shot with a room tail --------------------------------------
    t0 = 1.10
    shot = make_shot(n, int(t0 * FS), rng)
    shot2 = np.stack([shot[:, 0] + 0.0006 * pink(n, rng), shot[:, 1]], axis=1).astype(np.float32)
    cpuC, dC = shot_report("C", shot2, t0, rng, n)

    # --- E. combined sanity --------------------------------------------------
    mixE = np.clip(0.3 * shot2 + 0.6 * steps2, -1, 1).astype(np.float32)
    outE, _, cpuE = run_chain(mixE)
    print("E combined peak in %.3f out %.3f nan=%s   cpu %.2f%% (look-ahead %.1f ms)" % (
        np.abs(mixE).max(), np.abs(outE).max(), np.isnan(outE).any(),
        100.0 * cpuE / (len(mixE) / FS), dC * 1000.0 / FS))

    # --- F. the same shot with the user's own saved sliders -----------------
    cfg = os.path.join(os.environ.get("APPDATA", ""), "FootstepBoost", "config.json")
    if os.path.exists(cfg):
        try:
            import json
            with open(cfg, encoding="utf-8") as f:
                params = json.load(f).get("params", {})
            keys = ("footstep_db", "low_cut_db", "lift_db", "protect_db", "width", "out_gain_db")
            over = {k: params[k] for k in keys if k in params}
            if over:
                print("F saved config  " + " ".join("%s=%.1f" % (k.replace("_db", ""), v)
                                                  for k, v in over.items() if k != "width"))
                shot_report("F", shot2, t0, rng, n, **over)

        except Exception as e:
            print("F skipped: %s" % e)


def shot_report(tag, shot2, t0, rng, n, **over):
    """Shot / echo / trailing-footstep report for one set of parameters."""
    outC, dC, cpuC = run_chain(shot2, **over)
    peak_in = float(np.abs(shot2[int(t0 * FS):int(t0 * FS) + int(0.3 * FS), 0]).max())
    peak_out = float(np.abs(outC[int(t0 * FS) + dC:int(t0 * FS) + int(0.3 * FS) + dC, 0]).max())
    print("%s0 peak          (%.1f dB)  in %.3f out %.3f" % (tag, 20 * np.log10(peak_out / peak_in), peak_in, peak_out))
    print("%s1 first 12 ms   60-300 Hz %+.1f dB   300-8k %+.1f dB" % (tag,
        delta(shot2, outC, dC, t0, t0 + 0.012, 60, 300),
        delta(shot2, outC, dC, t0, t0 + 0.012, 300, 8000)))
    print("%s2 blast 15-120  60-300 Hz %+.1f dB   300-8k %+.1f dB" % (tag,
        delta(shot2, outC, dC, t0 + 0.015, t0 + 0.120, 60, 300),
        delta(shot2, outC, dC, t0 + 0.015, t0 + 0.120, 300, 8000)))
    print("%s3 echo 200-650  60-300 Hz %+.1f dB   300-8k %+.1f dB" % (tag,
        delta(shot2, outC, dC, t0 + 0.200, t0 + 0.650, 60, 300),
        delta(shot2, outC, dC, t0 + 0.200, t0 + 0.650, 300, 8000)))
    print("%s4 late 650-1100               300-8k %+.1f dB" % (tag,
        delta(shot2, outC, dC, t0 + 0.650, t0 + 1.100, 300, 8000)))

    after_t = [int((t0 + 0.45) * FS), int((t0 + 0.95) * FS)]
    mix = shot2.copy()
    for t in after_t:
        st = make_steps(n, [t], rng, amp=0.008)
        for c in range(2):
            mix[:, c] += st * (1.0 if c == 0 else 0.9)
    outMix, dM, _ = run_chain(mix, **over)
    outShot, _, _ = run_chain(shot2, **over)
    for t in after_t:
        w = slice(t + dM, t + int(0.08 * FS) + dM)
        have = np.sqrt(np.mean((outMix[w, 0] - outShot[w, 0]) ** 2))
        # reference = the step itself, not the mix: while the room tail is
        # still ringing it is 20 dB louder than the step and would otherwise
        # be counted as "the step got killed"
        want = np.sqrt(np.mean((mix[t:t + int(0.08 * FS), 0] - shot2[t:t + int(0.08 * FS), 0]) ** 2))
        print("%s step +%.2fs after shot: %+.1f dB vs unprocessed" % (
            tag, t / FS - t0, 20 * np.log10((have + 1e-12) / (want + 1e-12))))
    return cpuC, dC


if __name__ == "__main__":
    main()
