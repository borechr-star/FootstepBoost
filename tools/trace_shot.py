# -*- coding: utf-8 -*-
"""Per-block table around a shot and a following footstep."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from scipy.signal import fftconvolve

from core.dsp import Processor, PRESETS
from tools.measure_dsp import make_shot, make_steps

FS = 48000
BLK = 512

rng = np.random.default_rng(11)
n = int(FS * 2.4)
t0 = 1.10 * FS
shot = make_shot(n, int(t0), rng)
steps = make_steps(n, [int(1.10 * FS) + int(0.45 * FS), int(1.10 * FS) + int(0.95 * FS)], rng)
mix = shot.copy()
mix[:, 0] += steps
mix[:, 1] += steps * 0.9

p = dict(PRESETS["arena"])
p.update({"footstep_db": 15.0, "low_cut_db": 6.0, "lift_db": 6.0, "protect_db": 12.0,
          "width": 1.35, "out_gain_db": 1.0})
p["limiter"] = True
proc = Processor(FS, BLK)
proc.configure(p)

print("  t(rel)   g_low  g_mid  g_high  blast  echo  now  echoT tail  relH   lvMid  lvLow   hiU  riseU boost")
for i in range(0, len(mix), BLK):
    proc.process(mix[i:i + BLK])
    t = (i - int(t0)) / FS
    if -0.05 <= t <= 0.30:
        d = proc.dbg
        fl = proc._floor if proc._floor is not None else -99.0
        fh = proc._fast_hi if proc._fast_hi is not None else -99.0
        print("  %+6.3f  %+6.2f %+6.2f %+6.2f  %5.2f %5.2f %4.2f %5.2f %4.2f %+6.1f %6.1f %6.1f %6.1f %+5.1f %4.2f" % (
            t, proc._g["low"], proc._g["mid"], proc._g["high"], d["blast"], d["echo"],
            d["shot_now"], d["echo_t"], d["tail"], d["rel"]["high"], d["lv"]["mid"], d["lv"]["low"],
            d["hi_u"], d["rise_u"], d["boost"]))
