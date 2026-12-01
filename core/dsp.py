# -*- coding: utf-8 -*-
"""Footstep-oriented DSP chain (v3, band-split dynamics + look-ahead).

Why v3 (v2 kept the timbre but let the first shot and its reverb tail through):

* A block is 10.7 ms. In v2 the detector measured the *same* block it was
  about to play, so the first 10-20 ms of a muzzle blast always escaped at
  full level - you cannot cut something you have not heard yet. v3 runs the
  detector on the *undelayed* input and applies the gain to audio delayed by
  ~21 ms, so the cut is already fully in place when the transient arrives.
* v2 held the "shot" gate for 350 ms, but a gunshot's room tail lasts much
  longer and, unlike the blast, it does not carry a low-frequency body - the
  low-band detector released in the middle of the echo. v3 tracks the tail
  separately: it is armed by the blast and then stays on while the mid/high
  bands are still above the resting level, capped at 1.5 s.

Chain:

    x -> trim -> static EQ -> [ low | mid | high ] -> per-band dynamic gain
      -> sum -> width -> output trim -> block limiter

    detector (undelayed)  ---> gain curve ---> applied to the 21 ms delayed bands

    low  < 300 Hz      : fixed low cut, extra duck on a shot's body
    mid  300-1200 Hz   : duck on the shot and harder on its echo
    high > 1200 Hz     : upward lift when quiet + transient emphasis, duck on
                         the muzzle crack and its tail

Steady material passes at 0 dB, so the timbre stays put and the contrast comes
from band dynamics instead of global compression.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import sosfilt

# ---------------------------------------------------------------- biquads


def _norm(b0, b1, b2, a0, a1, a2):
    return np.array([b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0], dtype=np.float64)


def peaking(fs, f0, gain_db, q):
    a = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * np.pi * f0 / fs
    alpha = np.sin(w0) / (2.0 * q)
    c = np.cos(w0)
    return _norm(1 + alpha * a, -2 * c, 1 - alpha * a,
                 1 + alpha / a, -2 * c, 1 - alpha / a)


def highpass(fs, f0, q=0.7071):
    w0 = 2.0 * np.pi * f0 / fs
    alpha = np.sin(w0) / (2.0 * q)
    c = np.cos(w0)
    return _norm((1 + c) / 2, -(1 + c), (1 + c) / 2,
                 1 + alpha, -2 * c, 1 - alpha)


def lowpass(fs, f0, q=0.7071):
    w0 = 2.0 * np.pi * f0 / fs
    alpha = np.sin(w0) / (2.0 * q)
    c = np.cos(w0)
    return _norm((1 - c) / 2, 1 - c, (1 - c) / 2,
                 1 + alpha, -2 * c, 1 - alpha)


def db_to_lin(db):
    return 10.0 ** (db / 20.0)


# ---------------------------------------------------------------- presets
PRESETS = {
    "arena": dict(footstep_db=9.0, low_cut_db=5.0, lift_db=7.0, protect_db=10.0, width=1.30, out_gain_db=2.0, vehicle_db=10.0),
    "cqb": dict(footstep_db=10.0, low_cut_db=6.0, lift_db=6.0, protect_db=11.0, width=1.25, out_gain_db=1.5, vehicle_db=10.0),
    "long": dict(footstep_db=11.0, low_cut_db=4.0, lift_db=10.0, protect_db=9.0, width=1.40, out_gain_db=3.0, vehicle_db=12.0),
}

# band edges
FC_LOW = 300.0
FC_HIGH = 1200.0

# look-ahead: two blocks at 48 kHz = 21.3 ms. The detector needs roughly one
# block (integration) plus a few ms of smoothing, so this is enough to have the
# gain fully down before the blast reaches the output.
LOOKAHEAD_S = 0.0213


class Processor:
    """Block processor. configure() when params change, process() per block."""

    def __init__(self, fs=48000, block=512, lookahead_s=None):
        self.fs = fs
        self.block = block
        self.params = None
        self._sos_static = None
        self._zi_static = None
        self._sos_low = self._sos_mid = self._sos_high = self._split_hp = None
        self._zi_low = self._zi_mid = self._zi_high = self._zi_hp = None
        self._zi_u_low = self._zi_u_mid = self._zi_u_high = self._zi_u_hp = None
        self._g = {"low": 0.0, "mid": 0.0, "high": 0.0}
        self._fast_hi = None
        self._floor = None
        self._shot_hold = 0.0
        self._echo = 0.0
        self._echo_t = 0.0
        self._shot_lvl = None
        self._prev_rel_low = None
        self._prev_hi_u = None
        self._step_boost = 0.0
        self._step_env = 0.0
        self._duty = 0.0
        self._eng = 0.0
        self._lt_low = None
        self._prev_rise_u = 0.0
        self._prev_lu_mid = None
        self._ref = {"low": None, "mid": None, "high": None}
        self._ref_u = {"low": None, "mid": None}
        self._nblk = 0
        self._lu_s = None
        self._lim_gain = 1.0
        self._prev_lim = 1.0
        self._need_hist = [1.0, 1.0]
        self._need_now = 1.0
        self._delay_n = max(64, int(round((LOOKAHEAD_S if lookahead_s is None else lookahead_s) * fs)))
        self._dl = None

    # -- configuration
    def configure(self, p):
        """Rebuild the coefficients without dropping the running state.

        A slider drag calls this dozens of times; resetting the filters (and
        now the delay line) on every step would put a hole in the audio exactly
        while the user is judging the sound."""
        self.params = dict(p)
        fs = self.fs
        foot = float(np.clip(p.get("footstep_db", 0.0), -2.0, 15.0))
        rows = [highpass(fs, 28.0, 0.7071)]
        if abs(foot) > 0.01:
            # was foot*0.10 / foot*0.25: at 15 dB that put a permanent
            # +3.8 dB bump at 2.4 kHz on *everything*, cars included
            rows.append(peaking(fs, 1250.0, foot * 0.03, 1.8))
            rows.append(peaking(fs, 2400.0, foot * 0.06, 1.6))
        sos_new = np.array(rows, dtype=np.float64)
        if self._sos_static is None or len(sos_new) != len(self._sos_static):
            self._zi_static = np.zeros((len(sos_new), 2, 2))
        self._sos_static = sos_new

        if self._sos_low is None:
            self._sos_low = np.array([lowpass(fs, FC_LOW), lowpass(fs, FC_LOW)])
            self._split_hp = np.array([highpass(fs, FC_LOW), highpass(fs, FC_LOW)])
            self._sos_mid = np.array([lowpass(fs, FC_HIGH), lowpass(fs, FC_HIGH)])
            self._sos_high = np.array([highpass(fs, FC_HIGH), highpass(fs, FC_HIGH)])
            self._zi_low = np.zeros((2, 2, 2))
            self._zi_hp = np.zeros((2, 2, 2))
            self._zi_mid = np.zeros((2, 2, 2))
            self._zi_high = np.zeros((2, 2, 2))
            self._zi_u_low = np.zeros((2, 2, 2))
            self._zi_u_hp = np.zeros((2, 2, 2))
            self._zi_u_mid = np.zeros((2, 2, 2))
            self._zi_u_high = np.zeros((2, 2, 2))

    def reset(self):
        if self._sos_static is None:
            self.configure(self.params)   # first use: build + init, then clear
        self._zi_static = np.zeros((len(self._sos_static), 2, 2))
        self._zi_low = np.zeros((2, 2, 2))
        self._zi_hp = np.zeros((2, 2, 2))
        self._zi_mid = np.zeros((2, 2, 2))
        self._zi_high = np.zeros((2, 2, 2))
        self._zi_u_low = np.zeros((2, 2, 2))
        self._zi_u_hp = np.zeros((2, 2, 2))
        self._zi_u_mid = np.zeros((2, 2, 2))
        self._zi_u_high = np.zeros((2, 2, 2))
        self._g = {"low": 0.0, "mid": 0.0, "high": 0.0}
        self._fast_hi = None
        self._floor = None
        self._shot_hold = 0.0
        self._echo = 0.0
        self._echo_t = 0.0
        self._shot_lvl = None
        self._prev_rel_low = None
        self._prev_hi_u = None
        self._step_boost = 0.0
        self._step_env = 0.0
        self._duty = 0.0
        self._eng = 0.0
        self._lt_low = None
        self._prev_rise_u = 0.0
        self._prev_lu_mid = None
        self._ref = {"low": None, "mid": None, "high": None}
        self._ref_u = {"low": None, "mid": None}
        self._nblk = 0
        self._lu_s = None
        self._lim_gain = 1.0
        self._prev_lim = 1.0
        self._need_hist = [1.0, 1.0]
        self._need_now = 1.0
        self._dl = None

    @property
    def delay_ms(self):
        return self._delay_n * 1000.0 / self.fs

    def set_lookahead(self, seconds):
        """Re-arm the look-ahead. Only sane between runs: changing the delay
        while audio is flowing drops or repeats that many samples."""
        d = max(32, int(round(float(seconds) * self.fs)))
        if d != self._delay_n:
            self._delay_n = d
            self._dl = None

    # -- helpers
    @staticmethod
    def _rms_db(x):
        if x.size == 0:
            return -90.0
        return max(-90.0, 20.0 * np.log10(float(np.sqrt(np.mean(x * x))) + 1e-9))

    @staticmethod
    def _track(ref, lv):
        """One resting-level tracker for one band. It latches on the first block
        after warm-up - not on a level threshold, or a game that is momentarily
        silent would latch onto its own first gunshot. It follows slowly up /
        quickly down, chases hard when it is far below the band (the audio just
        resumed), and re-latches after the band has been quiet for a while."""
        if ref is None:
            return max(lv, -70.0)
        if lv < ref - 25.0:
            return max(lv, -70.0)
        d = lv - ref
        if d > 12.0:
            # a hit must not raise the reference and blind the next one
            coef = 0.0036
        elif d < -12.0:
            # the band dropped: follow it quickly
            coef = 0.090
        else:
            # small fluctuation - up and down at the same rate, otherwise the
            # tracker settles on the minimum of the noise and reads as a hit
            coef = 0.0089
        if d > 18.0:
            # the audio just came back after a silence stretch; without this the
            # reference would need seconds to catch up and everything reads as a shot
            coef = 0.045
        return max(-70.0, ref + d * coef)

    def _smooth(self, key, target_db, n, fast_ms, slow_ms, duck_ms=13.0, open_now=False):
        """Fast when the gain moves away from unity (a step shows up, a shot
        lands), slow when it returns to unity - that keeps the attack crisp and
        the tail soft instead of smearing both.

        A big *downward* move gets its own, slower time constant: slamming the
        low band by -20 dB in 4 ms puts a sharp corner on a 100 Hz waveform,
        and on auto fire that corner repeats ten times a second as a crunchy
        click. The look-ahead delay pays for it - 13 ms still lands before the
        transient reaches the output."""
        cur = self._g[key]
        if target_db < -4.0 and target_db < cur:
            tau = duck_ms
        elif open_now and target_db > cur:
            # a step landing inside a ducked tail must open at attack speed -
            # "towards unity means slow" read the duck->lift jump as a release
            # and the footstep arrived before the gain had climbed
            tau = fast_ms
        else:
            moving_out = abs(target_db) > abs(cur)
            tau = fast_ms if moving_out else slow_ms
        coef = float(np.exp(-(n / self.fs) / (tau / 1000.0)))
        new = coef * cur + (1.0 - coef) * target_db
        self._g[key] = new
        return np.linspace(cur, new, n, dtype=np.float64)

    def _delay(self, x):
        """Push x through a fixed delay line; returns the audio to be played."""
        d = self._delay_n
        if d <= 0:
            return x
        ch = x.shape[1]
        if self._dl is None or self._dl.shape != (d, ch):
            self._dl = np.zeros((d, ch), dtype=np.float64)
        full = np.concatenate([self._dl, x], axis=0)
        out = full[:x.shape[0]]
        self._dl = full[x.shape[0]:]
        return out

    # -- processing
    def process(self, x: np.ndarray) -> np.ndarray:
        if self.params is None or self._sos_static is None or x.size == 0:
            return x
        p = self.params
        n = x.shape[0]
        self._nblk += 1
        y = np.ascontiguousarray(x, dtype=np.float64)

        trim = float(p.get("input_trim_db", 0.0))
        if abs(trim) > 0.01:
            y *= db_to_lin(trim)

        # 1) minimal static EQ (timbre stays close to the original)
        y, self._zi_static = sosfilt(self._sos_static, y, axis=0, zi=self._zi_static)

        # limiter planning: this block is what will be played 21 ms from now,
        # so decide the gain reduction for it here and apply it early
        if p.get("limiter", True):
            ceil0 = float(p.get("ceiling", 0.94))
            lin0 = db_to_lin(float(p.get("out_gain_db", 0.0)))
            pk = float(np.max(np.abs(y))) if y.size else 0.0
            want = pk * lin0 * 1.06
            self._need_now = 1.0 if want <= ceil0 or want <= 1e-9 else ceil0 / want

        # 2) band split, twice: the audio path is delayed, the detector path is
        #    not - that look-ahead is what makes the first shot get cut too.
        yd = self._delay(y)
        low, self._zi_low = sosfilt(self._sos_low, yd, axis=0, zi=self._zi_low)
        h1, self._zi_hp = sosfilt(self._split_hp, yd, axis=0, zi=self._zi_hp)
        mid, self._zi_mid = sosfilt(self._sos_mid, h1, axis=0, zi=self._zi_mid)
        high, self._zi_high = sosfilt(self._sos_high, h1, axis=0, zi=self._zi_high)

        ulow, self._zi_u_low = sosfilt(self._sos_low, y, axis=0, zi=self._zi_u_low)
        uh1, self._zi_u_hp = sosfilt(self._split_hp, y, axis=0, zi=self._zi_u_hp)
        umid, self._zi_u_mid = sosfilt(self._sos_mid, uh1, axis=0, zi=self._zi_u_mid)
        uhigh, self._zi_u_high = sosfilt(self._sos_high, uh1, axis=0, zi=self._zi_u_high)

        # 3) levels + resting references
        # clamped here on purpose: a negative "protect" used to *invert* into a
        # shot boost (+19 dB on the crack), which sounds exactly like the tool
        # tearing itself apart on full auto. Nothing below zero is meaningful.
        foot = float(np.clip(p.get("footstep_db", 0.0), -2.0, 15.0))
        lift = float(np.clip(p.get("lift_db", 0.0), 0.0, 12.0))
        protect = float(np.clip(p.get("protect_db", 0.0), 0.0, 18.0))
        low_cut = float(np.clip(p.get("low_cut_db", 0.0), 0.0, 14.0))
        dt = n / self.fs

        lv = {"low": self._rms_db(low), "mid": self._rms_db(mid), "high": self._rms_db(high)}
        lu_raw = {"low": self._rms_db(ulow), "mid": self._rms_db(umid)}
        # one-pole smoothing in dB: a single 10.7 ms block of a narrow band is
        # noisy enough to cross a fixed threshold on its own
        if self._lu_s is None:
            self._lu_s = dict(lu_raw)
        else:
            for k in lu_raw:
                self._lu_s[k] += (lu_raw[k] - self._lu_s[k]) * 0.5
        lu = self._lu_s

        # Per-band reference = the recent resting level. It rises slowly (3 s)
        # and falls quickly, so one hit cannot raise it and blind the next one.
        # The look-ahead line starts with silence, so nothing is latched before
        # the warm-up blocks have passed; latching on the shot itself would
        # simply make the shot its own reference.
        warm = self._nblk >= 3
        refv = {}
        for k in ("low", "mid", "high"):
            r = self._ref[k]
            if warm:
                r = self._track(r, lv[k])
                self._ref[k] = r
            refv[k] = r if r is not None else -70.0
        rel = {k: lv[k] - refv[k] for k in lv}

        # the detector's own references run on the undelayed bands
        refu = {}
        for k in ("low", "mid"):
            r = self._ref_u[k]
            if warm:
                r = self._track(r, lu[k])
                self._ref_u[k] = r
            refu[k] = r if r is not None else -70.0
        rel_u = {k: lu[k] - refu[k] for k in lu}

        # High band: footsteps are transients. Compare a lightly smoothed
        # short-term level against a *noise-floor* tracker (drops instantly,
        # rises 12 dB/s). A floor tracker re-arms between two steps, which a
        # plain slow envelope does not - that is why a walking sequence used to
        # fade out after the first step.
        hi = lv["high"]
        if self._nblk < 3:
            self._fast_hi = hi
            self._floor = hi
        else:
            self._fast_hi = self._fast_hi + (hi - self._fast_hi) * 0.42
            if self._fast_hi < self._floor:
                self._floor = self._fast_hi
            else:
                # rise fast when the floor is far below the envelope (a stale
                # latch after silence), crawling 12 dB/s only close to it -
                # otherwise a bad latch pins the lift at +14 dB for seconds
                gap = self._fast_hi - self._floor
                self._floor = min(self._fast_hi, self._floor + max(25.0, gap * 8.0) * dt)
            self._floor = max(self._floor, self._fast_hi - 32.0)
        # A footstep has to be a *sharp* onset, not just "louder than the
        # floor". An engine drone or tyre hiss wanders 2-3 dB per block and
        # used to sit permanently inside the lift - a passing car came out
        # +8.6 dB brighter, which is exactly what "车声好吵" is. So watch the
        # undelayed high band for a real jump (>4 dB inside 10.7 ms) and let
        # the lift fade out over the step that follows it.
        hi_u = self._rms_db(uhigh)
        rise_u = 0.0 if self._prev_hi_u is None else (hi_u - self._prev_hi_u)
        self._prev_rise_u = rise_u
        self._prev_hi_u = hi_u
        if rise_u > 2.4:
            self._step_env = 1.0
            self._step_boost = 1.0
        else:
            self._step_env = max(0.0, self._step_env - dt / 0.085)
            self._step_boost = max(0.0, self._step_boost - dt / 0.045)

        trans = 0.0
        if self._fast_hi is not None and self._floor is not None:
            # 3 dB deadband: a 10.7 ms block of a narrow band jitters by a
            # couple of dB on its own, and without it that jitter becomes a
            # permanent few-dB bright lift on the high band
            gate = float(np.clip((self._fast_hi - self._floor - 3.0) / 6.0, 0.0, 2.0))
            # the onset shape carries the decision and the level gate sets the
            # amount; the 1.7 gives a footstep the full lift back after the
            # shaping, while a drone (env ~ 0) still gets nothing
            trans = min(2.0, gate * min(1.0, self._step_env) * 1.7)
            # a car's road bump is a transient too, but it always arrives with
            # a raised low band. Boots carry almost nothing below 300 Hz, so an
            # elevated low band means engine/tyre - keep a floor so steps next
            # to a car are still helped a little, not silenced
            low_veto = float(np.clip((8.0 - rel_u["low"]) / 8.0, 0.0, 1.0))
            trans *= 0.12 + 0.88 * low_veto
        # Footsteps are *sparse*; a vehicle rattling over gravel keeps the lift
        # on half the time. Watch the fraction of the last second the lift is
        # actually active and fade it out once it looks continuous - this also
        # protects music and sustained ambience, not just cars.
        on = 1.0 if trans > 0.35 else 0.0
        self._duty = self._duty + (on - self._duty) * (n / self.fs) / 1.0
        duty_guard = float(np.clip((0.62 - self._duty) / 0.22, 0.0, 1.0))
        trans *= duty_guard

        # --- shot: identified by its low-band body standing far above the
        # resting level. Footsteps carry almost nothing below 300 Hz, so this
        # tells a shot from a step. The mid hint is only allowed to sharpen a
        # hit that already showed its low body - otherwise a loud footstep,
        # a reload or a slamming door (all broadband mid transients) would arm
        # the whole echo duck and swallow the next second of sound.
        low_term = float(np.clip((rel_u["low"] - 9.0) / 8.0, 0.0, 1.0))
        mid_term = float(np.clip((rel_u["mid"] - 16.0) / 10.0, 0.0, 1.0))
        mid_rise = 0.0 if self._prev_lu_mid is None else (lu["mid"] - self._prev_lu_mid)
        self._prev_lu_mid = lu["mid"]
        low_rise = 0.0 if self._prev_rel_low is None else (rel_u["low"] - self._prev_rel_low)
        self._prev_rel_low = rel_u["low"]
        shot_now = 0.0
        # a shot is the *attack*, not the ringing that follows it: a decaying
        # tail also sits far above the resting level, and treating it as a new
        # shot kept blast pinned at 1 for the whole tail - which swallowed
        # every footstep in that second
        if warm and low_term > 0.15 and (low_rise >= 3.0 or self._shot_hold < 0.05
                                            or (self._echo_t > 0.0 and mid_rise >= 5.0)):
            shot_now = min(1.0, max(low_term, 0.45 * mid_term))
            # ... and a real crack spikes the high band at the same instant.
            # A diesel engine's firing pulse lifts the low band exactly the
            # same way (9.5 Hz, +6-9 dB per block) but leaves the high band
            # untouched - without this test a car in first gear read as
            # continuous full auto and the whole mix got ducked.
            if (self._echo_t <= 0.0 and max(rise_u, self._prev_rise_u) < 4.0
                    and low_rise < 12.0):
                shot_now = 0.0
        if shot_now > self._shot_hold:
            self._shot_hold = shot_now
        else:
            self._shot_hold = max(0.0, self._shot_hold - dt / 0.35)
        blast = max(shot_now, self._shot_hold)

        # --- echo: the room tail. Armed by the blast, then held on only while
        # the tail is still measurably above the *resting* level of the room.
        # (v3.0 held it on an absolute "within 30 dB of the blast" test, which
        # in a quiet room kept latching onto the noise bed after a distant
        # shot and swallowed the footsteps for a full second.)
        tail = 0.0
        if shot_now > 0.25:
            self._echo = 1.0
            self._echo_t = 2.2
        else:
            self._echo_t = max(0.0, self._echo_t - dt)
            if self._echo_t > 0.0 and rel["low"] >= 3.0:
                # a room tail is mostly rumble: without low-band evidence this
                # is a footstep or a door, not a tail
                best = 0.0
                for k, w in (("low", 0.70), ("mid", 1.00), ("high", 0.85)):
                    if lv[k] < refv[k] + 2.5:
                        continue
                    best = max(best, w * (rel[k] - 2.5) / 6.0)
                tail = float(np.clip(best, 0.0, 1.0))
            # release is always an exponential: no step back to unity gain
            # when the hold expires
            self._echo = max(self._echo * float(np.exp(-dt / 0.32)), tail)

        echo = self._echo

        # --- engine / vehicle bed. A car is *loud, steady and low-heavy*: it
        # never jumps, so the step lift already ignores it, but at the level
        # PUBG mixes vehicles it simply bulldozes the mix. Track the low band
        # against a deliberately slow floor (0.15 dB/s - a minute of driving
        # still stays detected) and, as a second opinion, against an absolute
        # level, then pull the bed down.
        lo_u = lu["low"]
        if self._lt_low is None or self._nblk < 3:
            self._lt_low = lo_u
        else:
            self._lt_low = min(lo_u, self._lt_low + 0.15 * dt)
            self._lt_low = max(lo_u - 18.0, self._lt_low - 6.0 * dt)
        sust = float(np.clip((lo_u - self._lt_low - 5.0) / 8.0, 0.0, 1.0))
        # an engine is also *low-dominant*: its 40-300 Hz band sits above the
        # mid band, while music/noise/wind never do (white noise reads 5 dB
        # the other way, because the mid band is 3.5x wider). This is what
        # keeps the ducker off loud steady beds that are not vehicles.
        low_dom = float(np.clip((lo_u - lu["mid"] - 3.0) / 5.0, 0.0, 1.0))
        absd = float(np.clip((lo_u + 44.0) / 10.0, 0.0, 1.0))
        # an impact is not a bed: keep sharp onsets (and their tails) out of
        # the detector, otherwise every gunshot would add a second duck on top
        steady = float(np.clip(1.0 - abs(rise_u) / 6.0, 0.0, 1.0))
        # a shot`s tail is a loud, low-heavy *and decaying* bed - it must never
        # feed this detector, or the footsteps a second after the shot get
        # pulled down with it. The whole 2.2 s echo window is held off.
        quiet_ok = 0.0 if self._echo_t > 0.0 else 1.0
        quiet_ok *= 1.0 - min(1.0, max(blast, echo))
        eng_raw = max(sust, absd) * low_dom * steady * quiet_ok
        tau = 0.30 if eng_raw > self._eng else 1.30
        self._eng += (eng_raw - self._eng) * (1.0 - float(np.exp(-dt / tau)))
        self.dbg = {"lv": dict(lv), "rel": dict(rel), "rel_u": dict(rel_u),
                    "trans": trans, "blast": blast, "echo": echo,
                    "ref": dict(self._ref), "ref_u": dict(self._ref_u),
                    "shot_now": shot_now, "echo_t": self._echo_t, "tail": tail,
                    "hi_u": hi_u, "rise_u": rise_u, "boost": self._step_boost, "lu": dict(lu), "duty": self._duty, "eng": self._eng}

        # the transient lift must not fire on a muzzle crack (or its tail),
        # otherwise the shot gets *brighter* instead of quieter
        g_trans = foot * 0.80 * trans * (1.0 - min(1.0, blast * 1.25))
        g_quiet = (lift * 0.30 + foot * 0.05) * float(np.clip((-rel["high"] - 8.0) / 12.0, 0.0, 1.0))
        # the echo share of the high/mid duck is kept modest on purpose: the
        # room tail is mostly rumble, and cutting the whole spectrum for a
        # second would also swallow the footsteps that follow the shot
        g_down_hi = -protect * (1.35 * blast + 1.10 * echo)
        # ... but a transient that arrives during the tail gets its lift
        # punched back through the echo duck, so shooting does not make you
        # deaf to the guy running up behind you. The shot's own crack cannot
        # profit from this: blast is 1 in that block and zeroes the term.
        echo_phase = min(1.0, echo) * (1.0 - min(1.0, blast * 1.25))
        step_boost = self._step_boost * echo_phase
        g_step_echo = foot * 1.00 * step_boost
        tgt_hi = g_trans + g_quiet + g_down_hi + g_step_echo

        tgt_mid = -protect * (0.75 * blast + 1.05 * echo) + foot * 0.45 * step_boost

        # Low band: half the low cut is permanent, the rest opens on a shot;
        # a shot's low body and the room rumble sit down here, so the echo
        # share is heavy - this is what makes the "boom ... boom" stop
        low_amt = max(float(np.clip((rel_u["low"] - 9.0) / 8.0, 0.0, 1.0)), blast, 0.95 * echo)
        tgt_low = -low_cut * 0.5 - (low_cut * 0.4 + protect * 1.15) * low_amt

        # the vehicle bed is pulled down as a whole, but the low band hardest
        # and the high band least - that keeps the footstep range alive while
        # the rumble that masks it goes away
        veh = float(np.clip(p.get("vehicle_db", 8.0), 0.0, 14.0))
        g_eng = -veh * self._eng
        tgt_low += g_eng
        tgt_mid += g_eng * 0.90
        tgt_hi += g_eng * 0.75

        g_hi = self._smooth("high", tgt_hi, n, 4.0, 150.0,
                             open_now=(trans > 0.25 or self._step_boost > 0.2))
        g_mid = self._smooth("mid", tgt_mid, n, 4.0, 110.0)
        g_low = self._smooth("low", tgt_low, n, 4.0, 130.0)

        y = (low * db_to_lin(g_low)[:, None]
             + mid * db_to_lin(g_mid)[:, None]
             + high * db_to_lin(g_hi)[:, None])

        # 4) stereo width (mid/side)
        width = float(np.clip(p.get("width", 1.0), 0.5, 2.5))
        if abs(width - 1.0) > 0.001 and y.shape[1] == 2:
            m = (y[:, 0] + y[:, 1]) * 0.5
            s = (y[:, 0] - y[:, 1]) * 0.5 * width
            y[:, 0] = m + s
            y[:, 1] = m - s

        # 5) output trim, then look-ahead limiter. The peak that decides the
        #    gain is read from the *undelayed* input, which runs 21 ms ahead of
        #    what is being played, so the gain is already down when the loud
        #    part arrives. Without that head start the ramp used to start at
        #    1.0 inside the same block as the peak and the sample got hard
        #    clipped at the ceiling - that is the crunch you hear on auto fire.
        out_db = float(p.get("out_gain_db", 0.0))
        out_lin = db_to_lin(out_db)
        if abs(out_db) > 0.01:
            y *= out_lin
        ceiling = float(p.get("ceiling", 0.94))
        if p.get("limiter", True):
            need_y = 1.0
            peak_y = float(np.max(np.abs(y))) if y.size else 0.0
            if peak_y > ceiling:
                need_y = ceiling / peak_y
            need_la = min(self._need_hist[0], self._need_hist[1], self._need_now)
            self._need_hist[0], self._need_hist[1] = self._need_hist[1], self._need_now
            target = min(need_y, need_la)
            if target < self._lim_gain:
                self._lim_gain = target
            else:
                self._lim_gain += (1.0 - self._lim_gain) * 0.09
            ramp = np.linspace(self._prev_lim, self._lim_gain, n, dtype=np.float64)
            self._prev_lim = self._lim_gain
            y = y * ramp[:, None]
            if np.max(np.abs(y)) > ceiling:
                y = np.clip(y, -ceiling, ceiling)   # last resort, should not fire
        return y.astype(np.float32)
