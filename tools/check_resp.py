"""Frequency response of the ducked tail: does the per-band duck leave
notches at the 300/1200 Hz crossovers, or a bright, harsh residue?"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from core.dsp import Processor
from tools.measure_dsp import make_shot, pink, FS, BLK

USER = {"footstep_db": 15.0, "low_cut_db": 6.0, "lift_db": 6.0,
        "protect_db": 12.0, "width": 1.35, "out_gain_db": 1.0, "limiter": True}


def run(x, **over):
    p = dict(USER)
    p.update(over)
    proc = Processor(FS, BLK)
    proc.configure(p)
    out = np.empty_like(x, dtype=np.float64)
    for i in range(0, len(x), BLK):
        out[i:i + BLK] = proc.process(x[i:i + BLK])
    return out


def resp(x, out, t0, t1, delay):
    i0, i1 = int(t0 * FS), int(t1 * FS)
    w = np.hanning(i1 - i0)
    a = x[i0:i1, 0] * w
    b = out[i0 + delay:i1 + delay, 0] * w
    A = np.fft.rfft(a)
    B = np.fft.rfft(b)
    f = np.fft.rfftfreq(len(a), 1 / FS)
    db = 20 * np.log10((np.abs(B) + 1e-12) / (np.abs(A) + 1e-12))
    return f, db


def main():
    rng = np.random.default_rng(9)
    n = int(2.6 * FS)
    shot = make_shot(n, int(1.0 * FS), rng, peak=0.95)
    x = shot + np.stack([0.0012 * pink(n, rng), 0.0012 * pink(n, rng)], axis=1).astype(np.float32)
    out = run(x)
    d = int(round(0.0213 * FS))
    for tag, a, b in (("blast 15-120", 1.015, 1.12), ("echo 200-650", 1.20, 1.65)):
        f, db = resp(x, out, a, b, d)
        print("\n%s   gain at:" % tag)
        for hz in (80, 150, 250, 300, 360, 450, 700, 1000, 1200, 1500, 2000, 3000, 5000, 8000):
            i = int(np.argmin(np.abs(f - hz)))
            print("   %5d Hz  %+6.1f dB" % (hz, db[i]))
        lo = f > 250
        band = lo & (f < 1600)
        print("   notch depth 250-1600 Hz: min %+.1f dB at %d Hz" % (
            db[band].min(), f[band][int(np.argmin(db[band]))]))
        # harshness: mean level above 5 kHz relative to 1-3 kHz
        m = (f > 5000)
        r = (f > 1000) & (f < 3000)
        print("   5k-9k vs 1k-3k: %+.1f dB" % (db[m & (f < 9000)].mean() - db[r].mean()))


if __name__ == "__main__":
    main()
