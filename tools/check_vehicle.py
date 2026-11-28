"""Vehicle noise through the chain: how much does the tool boost a car?

Builds an engine + road-noise bed with slow amplitude modulation (and a couple
of bumps), then reports the processed level per band against the dry signal.
Target: within +-1.5 dB, i.e. a car must pass through untouched.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from core.dsp import Processor
from tools.measure_dsp import shaped, pink, FS, BLK

USER = {"footstep_db": 15.0, "low_cut_db": 6.0, "lift_db": 6.0,
        "protect_db": 12.0, "width": 1.3, "out_gain_db": 1.0, "vehicle_db": 10.0, "limiter": True}


def band(x, lo, hi):
    w = x[:, 0]
    X = np.abs(np.fft.rfft(w))
    f = np.fft.rfftfreq(len(w), 1 / FS)
    return float(np.sqrt((X[(f >= lo) & (f < hi)] ** 2).sum()) / max(1, len(w) / 2))


def vehicle(n, rng, level=0.02):
    t = np.arange(n) / FS
    # engine: low rumble with the firing rate on it
    eng = shaped(n, lambda f: 1.0 / (1.0 + (f / 90.0) ** 2) + 0.25 / (1.0 + (f / 320.0) ** 2), rng)
    eng *= (0.55 + 0.45 * np.sin(2 * np.pi * 9.5 * t)) ** 2
    # road / tyre hiss
    road = shaped(n, lambda f: 1.0 / (1.0 + (f / 900.0) ** 3) + 0.35, rng)
    road *= 0.6 + 0.4 * np.sin(2 * np.pi * 2.4 * t + 1.1)
    # a couple of bumps
    x = eng * 0.55 + road * 0.45
    for t0 in (0.8, 1.9, 3.1):
        L = int(0.05 * FS)
        bump = shaped(L, lambda f: 1.0 / (1.0 + (f / 300.0) ** 2), rng) * np.exp(-np.arange(L) / FS / 0.018)
        x[int(t0 * FS):int(t0 * FS) + L] += bump * 0.5
    x *= level / (np.abs(x).max() + 1e-12)
    out = np.zeros((n, 2), np.float32)
    out[:, 0] = x
    out[:, 1] = x * 0.85
    return out


def run(x):
    p = dict(USER)
    proc = Processor(FS, BLK)
    proc.configure(p)
    out = np.empty_like(x, dtype=np.float64)
    for i in range(0, len(x), BLK):
        out[i:i + BLK] = proc.process(x[i:i + BLK])
    return out, proc


def mixed(n, rng, level=0.02, step_level=0.03):
    """Engine bed plus footsteps on top - the car-chase case."""
    x = vehicle(n, rng, level)
    for t0 in (1.0, 1.45, 1.9, 2.35, 2.8):
        L = int(0.09 * FS)
        step = shaped(L, lambda f: (f / 1800.0) ** 2 / (1.0 + (f / 1800.0) ** 4), rng)
        step *= np.exp(-np.arange(L) / FS / 0.02)
        step *= step_level / (np.abs(step).max() + 1e-12)
        i0 = int(t0 * FS)
        x[i0:i0 + L, 0] += step
        x[i0:i0 + L, 1] += step * 0.7
    return x


def appears(n, rng, level=0.20):
    """Quiet room, then a car drives in and stays - the case that matters."""
    x = np.zeros((n, 2), np.float32)
    room = shaped(n, lambda f: 1.0, rng) * 0.004
    x[:, 0] = room
    x[:, 1] = room * 0.9
    car = vehicle(n, rng, level)
    fade = int(0.5 * FS)
    i0 = int(1.0 * FS)
    win = np.ones(n)
    win[i0:i0 + fade] = np.linspace(0, 1, fade)
    win[:i0] = 0
    x[:, 0] += car[:, 0] * win
    x[:, 1] += car[:, 1] * win
    return x


def main():
    rng = np.random.default_rng(21)
    n = int(4.0 * FS)
    x = vehicle(n, rng)
    out, proc = run(x)
    d = proc._delay_n
    a = x[int(0.3 * FS):, 0]
    b = out[int(0.3 * FS) + d:, 0]
    num = np.sqrt(np.mean(b ** 2))
    den = np.sqrt(np.mean(a ** 2))
    print("overall %+.1f dB" % (20 * np.log10((num + 1e-12) / (den + 1e-12))))
    for lo, hi in ((40, 300), (300, 1200), (1200, 4000), (4000, 9000)):
        r = band(x[int(0.3 * FS):], lo, hi)
        q = band(out[int(0.3 * FS) + d:], lo, hi)
        print("  %5d-%-5d Hz  %+.1f dB" % (lo, hi, 20 * np.log10((q + 1e-12) / (r + 1e-12))))

    # a car driving into a quiet room and staying there
    rng = np.random.default_rng(31)
    y = appears(int(6.0 * FS), rng)
    yo, proc2 = run(y)
    d = proc2._delay_n
    t0, t1 = 3.2, 5.6
    r = band(y[int(t0 * FS):int(t1 * FS)], 40, 9000)
    q = band(yo[int(t0 * FS) + d:int(t1 * FS) + d], 40, 9000)
    print("  car driving in, settled: %+.1f dB" % (20 * np.log10((q + 1e-12) / (r + 1e-12))))

    # steps on top of the engine: how much does the step still stand out?
    rng = np.random.default_rng(7)
    m = mixed(n, rng)
    mo, _ = run(m)
    d = proc._delay_n
    step_r, bed_r, step_p, bed_p = [], [], [], []
    for t0 in (1.0, 1.45, 1.9, 2.35, 2.8):
        i = int(t0 * FS)
        step_r.append(np.sqrt(np.mean(m[i + int(0.01 * FS):i + int(0.05 * FS), 0] ** 2)))
        step_p.append(np.sqrt(np.mean(mo[i + int(0.01 * FS) + d:i + int(0.05 * FS) + d, 0] ** 2)))
        j = int((t0 + 0.25) * FS)
        bed_r.append(np.sqrt(np.mean(m[j:j + int(0.04 * FS), 0] ** 2)))
        bed_p.append(np.sqrt(np.mean(mo[j + d:j + int(0.04 * FS) + d, 0] ** 2)))
    sr = 20 * np.log10(np.mean(step_r) / np.mean(bed_r))
    sp = 20 * np.log10(np.mean(step_p) / np.mean(bed_p))
    print("step-over-engine SNR: dry %+.1f dB -> out %+.1f dB  (%+.1f)" % (sr, sp, sp - sr))
    print("  trans/quiet at end: g_hi=%.1f g_mid=%.1f g_low=%.1f" % (
        proc._g["high"], proc._g["mid"], proc._g["low"]))


if __name__ == "__main__":
    main()
