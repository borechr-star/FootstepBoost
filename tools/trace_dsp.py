# -*- coding: utf-8 -*-
"""Per-block gain statistics on steady material (no dynamics should be active)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from core.dsp import Processor, PRESETS

FS = 48000
BLK = 512
rng = np.random.default_rng(11)


def pink(n):
    w = rng.normal(0, 1, n)
    X = np.fft.rfft(w)
    f = np.fft.rfftfreq(n, 1 / FS)
    X[1:] /= np.sqrt(f[1:])
    X[0] = 0
    y = np.fft.irfft(X, n)
    return y / np.abs(y).max()


def third(x):
    X = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / FS)
    c = [125, 250, 500, 1000, 2000, 3000, 4000, 6000, 8000]
    return [20 * np.log10(np.sqrt(np.mean(X[(f >= k * 0.89) & (f <= k * 1.12)] ** 2)) + 1e-12) for k in c]


def stats(v):
    a = np.array(v)
    return "mean %+6.2f  p10 %+6.2f  p90 %+6.2f" % (a.mean(), np.percentile(a, 10), np.percentile(a, 90))


n = int(FS * 2.0)
noise = pink(n) * 0.126
steady = np.stack([noise, noise * 0.97 + 0.03 * pink(n)], axis=1).astype(np.float32)

p = dict(PRESETS["arena"])
p["limiter"] = True
proc = Processor(FS, BLK)
proc.configure(p)

rec = {k: [] for k in ("low", "mid", "high", "lim")}
rec2 = {k: [] for k in ("trans", "fast", "floor", "blast", "echo", "lvhi", "relhi", "reluL", "reluM", "reluH")}
out = np.empty_like(steady)
for i in range(0, len(steady), BLK):
    out[i:i + BLK] = proc.process(steady[i:i + BLK])
    for k in ("low", "mid", "high"):
        rec[k].append(proc._g[k])
    rec["lim"].append(20 * np.log10(max(1e-6, proc._lim_gain)))
    rec2["fast"].append(proc._fast_hi if proc._fast_hi is not None else -99)
    rec2["floor"].append(proc._floor if proc._floor is not None else -99)
    rec2["trans"].append(9.0 * 0.8 * max(0.0, min(2.0, ((proc._fast_hi or -99) - (proc._floor or -99)) / 6.0)))
    rec2["blast"].append(proc._shot_hold)
    rec2["echo"].append(proc._echo)
    rec2["lvhi"].append(proc.dbg["lv"]["high"])
    rec2["relhi"].append(proc.dbg["rel"]["high"])
    rec2["reluL"].append(proc.dbg["rel_u"]["low"])
    rec2["reluM"].append(proc.dbg["rel_u"]["mid"])
    rec2["reluH"].append(proc.dbg["lv"]["high"])

print("gains over the run (dB):")
for k in ("low", "mid", "high", "lim"):
    print("  %-5s %s" % (k, stats(rec[k])))
print("internals:")
for k in ("lvhi", "relhi", "reluL", "reluM", "fast", "floor", "trans", "blast", "echo"):
    print("  %-6s %s" % (k, stats(rec2[k])))

half = FS // 2
r_out = np.sqrt(np.mean(out[half:] ** 2))
r_in = np.sqrt(np.mean(steady[half:] ** 2))
print("out rms %.4f  in rms %.4f  (%.2f dB)" % (r_out, r_in, 20 * np.log10(r_out / r_in)))

d = proc._delay_n
s = (half, half + FS)
a = third(steady[s[0]:s[1], 0])
b = third(out[s[0] + d:s[1] + d, 0])
print("in :", " ".join("%6.1f" % v for v in a))
print("out:", " ".join("%6.1f" % v for v in b))
print("dif:", " ".join("%6.1f" % (yy - xx) for xx, yy in zip(a, b)))
