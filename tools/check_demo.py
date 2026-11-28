# -*- coding: utf-8 -*-
"""Render the built-in demo sample through the chain and report levels."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from core.engine import _TestGen
from core.dsp import Processor, PRESETS

FS = 48000
gen = _TestGen(FS)
proc = Processor(FS)
proc.configure(dict(PRESETS["arena"], limiter=True))

raw, out = [], []
for _ in range(int(8.0 * FS / 512)):
    b = gen.next_block(512)
    raw.append(b.copy())
    out.append(proc.process(b))
raw = np.concatenate(raw)
out = np.concatenate(out)

print("raw  peak %.3f rms %.4f" % (np.abs(raw).max(), np.sqrt(np.mean(raw ** 2))))
print("proc peak %.3f rms %.4f  nan=%s" % (np.abs(out).max(), np.sqrt(np.mean(out ** 2)), np.isnan(out).any()))

# step vs shot: compare local peak around each event
step_peaks, shot_peaks = [], []
for k in range(int(8.0 / _TestGen.STEP_PERIOD)):
    t0 = int(k * _TestGen.STEP_PERIOD * FS)
    if t0 + int(0.10 * FS) < len(raw):
        step_peaks.append((np.abs(raw[t0:t0 + int(0.10 * FS)]).max(),
                           np.abs(out[t0:t0 + int(0.10 * FS)]).max()))
for k in range(int(8.0 / _TestGen.SHOT_PERIOD)):
    t0 = int((k * _TestGen.SHOT_PERIOD + 0.9) * FS)
    if t0 + int(0.15 * FS) < len(raw):
        shot_peaks.append((np.abs(raw[t0:t0 + int(0.15 * FS)]).max(),
                           np.abs(out[t0:t0 + int(0.15 * FS)]).max()))
sp = np.mean([a for a, _ in step_peaks]), np.mean([b for _, b in step_peaks])
shp = np.mean([a for a, _ in shot_peaks]), np.mean([b for _, b in shot_peaks])
print("step peak raw %.3f -> %.3f (%+.1f dB)" % (sp[0], sp[1], 20 * np.log10(sp[1] / sp[0])))
print("shot peak raw %.3f -> %.3f (%+.1f dB)" % (shp[0], shp[1], 20 * np.log10(shp[1] / shp[0])))
print("step/shot ratio  raw %+.1f dB -> proc %+.1f dB" % (
    20 * np.log10(sp[0] / shp[0]), 20 * np.log10(sp[1] / shp[1])))
