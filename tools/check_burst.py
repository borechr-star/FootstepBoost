"""Why does sustained fire sound crunchy?

Counts hard-clipped samples, per-shot peaks and the 4-8 kHz share during a
burst, for the current chain with the user's own settings.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from core.dsp import Processor
from tools.measure_dsp import make_shot, pink, FS, BLK

USER = {"footstep_db": 15.0, "low_cut_db": 6.0, "lift_db": 6.0,
        "protect_db": 12.0, "width": 1.35, "out_gain_db": 1.0, "limiter": True}


def run(x, limiter=True):
    p = dict(USER)
    p["limiter"] = limiter
    proc = Processor(FS, BLK)
    proc.configure(p)
    out = np.empty_like(x, dtype=np.float64)
    for i in range(0, len(x), BLK):
        out[i:i + BLK] = proc.process(x[i:i + BLK])
    return out, proc


def band_ratio(x, t0, t1, lo, hi):
    w = x[int(t0 * FS):int(t1 * FS), 0]
    if len(w) < 64:
        return -99.0
    X = np.abs(np.fft.rfft(w * np.hanning(len(w))))
    f = np.fft.rfftfreq(len(w), 1 / FS)
    e = (X[(f >= lo) & (f < hi)] ** 2).sum()
    tot = (X[f >= 20] ** 2).sum() + 1e-20
    return 10 * np.log10(e / tot + 1e-20)


def burst(interval_ms, count=8, peak=0.8, seed=5):
    rng = np.random.default_rng(seed)
    n = int((1.0 + (count - 1) * interval_ms / 1000.0 + 1.35 + 0.35) * FS)
    x = np.stack([0.0012 * pink(n, rng), 0.0012 * pink(n, rng)], axis=1).astype(np.float32)
    t0 = 1.0
    times = [t0 + i * interval_ms / 1000.0 for i in range(count)]
    for t in times:
        sh = make_shot(n, int(t * FS), rng, peak=peak)
        x[:, 0] += sh[:, 0]
        x[:, 1] += sh[:, 1]
    return x, times


def report(name, x, times):
    out, proc = run(x)
    out_nl, _ = run(x, limiter=False)
    clip = int((np.abs(out) >= 0.9399).sum())
    clip_nl = int((np.abs(out_nl) >= 0.9399).sum())
    print("%-22s clipped=%d (no-limiter %d)  peak in %.3f out %.3f/%.3f" % (
        name, clip, clip_nl, np.abs(x).max(), np.abs(out).max(), np.abs(out_nl).max()))
    for i, t in enumerate(times[:4]):
        w = slice(int(t * FS), int(t * FS) + int(0.02 * FS))
        print("   shot%d peak in %.3f out %.3f   HF share in %+.1f dB out %+.1f dB" % (
            i + 1, np.abs(x[w, 0]).max(), np.abs(out[w, 0]).max(),
            band_ratio(x, t, t + 0.02, 4000, 8000), band_ratio(out, t, t + 0.02, 4000, 8000)))
    # block-boundary gain steps: how often does the limiter jump per block
    print("   limiter gain now %.3f" % proc._lim_gain)


def main():
    for pk in (0.80, 1.00, 1.30):
        for ms in (100, 250):
            x, times = burst(ms, peak=pk)
            report("burst %d ms pk%.2f" % (ms, pk), x, times)


if __name__ == "__main__":
    main()
