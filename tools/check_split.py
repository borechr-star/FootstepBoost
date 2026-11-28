# -*- coding: utf-8 -*-
"""Check the LR4 split tree on its own (no dynamics), then through the chain."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from scipy.signal import sosfilt, welch

from core.dsp import Processor, PRESETS, highpass, lowpass

FS = 48000
rng = np.random.default_rng(5)
N = int(FS * 4)

x = rng.normal(0, 1, N)
x /= np.abs(x).max()

# --- linear split, straight from the same coefficients the chain uses
pr = Processor(FS, 512)
pr.configure(dict(PRESETS["arena"], protect_db=0.0, low_cut_db=0.0, footstep_db=0.0, lift_db=0.0, out_gain_db=0.0))
eq = sosfilt(pr._sos_static, x)
low = sosfilt(pr._sos_low, eq)
h1 = sosfilt(pr._split_hp, eq)
mid = sosfilt(pr._sos_mid, h1)
high = sosfilt(pr._sos_high, h1)
tot = low + mid + high


def amp1_3(sig, f0):
    X = np.abs(np.fft.rfft(sig * np.hanning(len(sig))))
    f = np.fft.rfftfreq(len(sig), 1 / FS)
    m = (f >= f0 * 0.89) & (f <= f0 * 1.12)
    return 20 * np.log10(np.sqrt(np.mean(X[m] ** 2)) + 1e-12)


print("%-8s %8s %8s %8s %8s %8s" % ("band", "eq", "low", "mid", "high", "sum"))
for f0 in (125, 250, 300, 500, 1000, 1200, 2000, 4000, 8000):
    print("%-8d %8.2f %8.2f %8.2f %8.2f %8.2f" % (
        f0, amp1_3(eq, f0), amp1_3(low, f0), amp1_3(mid, f0), amp1_3(high, f0), amp1_3(tot, f0)))

# --- through the chain with all dynamics neutralised
pro = Processor(FS, 512)
p = dict(PRESETS["arena"], protect_db=0.0, low_cut_db=0.0, footstep_db=0.0, lift_db=0.0, out_gain_db=0.0)
p["limiter"] = False
pro.configure(p)
out = np.empty_like(x)
for i in range(0, N, 512):
    out[i:i + 512] = pro.process(x[i:i + 512])[:, 0]
d = pro._delay_n
print("\nneutral chain  in %.4f out %.4f" % (np.sqrt(np.mean(x[2000:] ** 2)), np.sqrt(np.mean(out[2000 + d:] ** 2))))
print("%-8s %8s" % ("f", "diff dB"))
for f0 in (125, 250, 500, 1000, 2000, 4000, 8000):
    print("%-8d %+8.2f" % (f0, amp1_3(out[d:], f0) - amp1_3(x, f0)))

