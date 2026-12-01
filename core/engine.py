# -*- coding: utf-8 -*-
"""Realtime engine: capture -> ring -> DSP -> playback.

Ducking: process loopback taps the stream *after* the per-session volume stage,
so muting the game would also mute what we capture. Instead we drop the game's
session volume to duck_level (default 3 %, i.e. -30 dB) and compensate with the
same amount of digital gain inside the chain - the residual original is inaudible
under the enhanced copy and the two do not fight each other.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time

import numpy as np
import sounddevice as sd

from . import wasapi as wa
from . import winproc
from .dsp import Processor

RECOVERY_FILE = os.path.join(os.path.expanduser("~"), ".footstepboost_duck.json")


def list_output_devices():
    """WASAPI render endpoints only: [(index, name)]. MME/DirectSound report 100 ms+ latency."""
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] >= 2 and "WASAPI" in sd.query_hostapis(d["hostapi"])["name"]:
            out.append((i, d["name"]))
    return out


def default_output_index():
    devices = list_output_devices()
    try:
        default_name = sd.query_devices(kind="output")["name"]
    except Exception:
        default_name = ""
    for i, name in devices:
        if name == default_name:
            return i
    return devices[0][0] if devices else None


class Ring:
    def __init__(self, frames, channels=2):
        self.cap = int(frames)
        self.buf = np.zeros((self.cap, channels), np.float32)
        self.w = 0
        self.count = 0
        self.lock = threading.Lock()
        self.under = 0
        self.over = 0
        self.last = np.zeros((channels,), np.float32)

    def write(self, x):
        n = len(x)
        if n == 0:
            return
        with self.lock:
            if n >= self.cap:
                x = x[-self.cap:]
                n = self.cap
            idx = (self.w + np.arange(n)) % self.cap
            self.buf[idx] = x
            self.w = (self.w + n) % self.cap
            if self.count + n > self.cap:
                self.over += 1
            self.count = min(self.cap, self.count + n)

    def read(self, n):
        out = np.empty((n, self.buf.shape[1]), np.float32)
        with self.lock:
            if self.count >= n:
                idx = (self.w - self.count + np.arange(n)) % self.cap
                out[:] = self.buf[idx]
                self.count -= n
                self.last = out[-1].copy()
            else:
                out[:] = self.last
                self.under += 1
        return out

    @property
    def ms(self):
        return self.count * 1000.0 / 48000.0


class Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.plock = threading.Lock()
        self.proc = Processor(48000)
        self.ring = Ring(48000 * 0.25)
        self.cfg = {}
        self.params = {}
        self.bypass = False
        self.running = False
        self.error = ""
        self.cap_sr = 48000
        self.stream = None
        self._cap = None
        self._thread = None
        self._duck_pids = []
        self._root_pid = 0
        self._orig_vol = {}
        self._duck_level = 0.03
        self._makeup_db = 0.0
        self._bypass_gain = 1.0
        self.meter_in = 0.0
        self.meter_out = 0.0
        self.cpu = 0.0
        self.stream_latency = 0.0
        self.test_gen = None
        self._stop_evt = threading.Event()
        self._target_ms = 30.0
        self._out_device_arg = None
        self._out_device_label = ""
        self._reopen_lock = threading.Lock()
        self._last_reopen = 0.0
        self.reopens = 0
        self._watch = None
        # capture side: the game can be restarted between rounds, which leaves
        # a process-loopback client attached to a pid that no longer exists
        self._cap_mode = "process"
        self._cap_pid = 0
        self._target_name = ""
        self._cap_lock = threading.RLock()
        self._cap_retry_at = 0.0
        self.capture_lost = False
        self.recaptures = 0

    # ------------------------------------------------------------------ start
    def start(self, cfg):
        self.stop(silent=True)
        with self.lock:
            self.cfg = dict(cfg)
            self.params = dict(cfg.get("params", {}))
            self.error = ""
            self._stop_evt.clear()
            self.ring = Ring(48000 * 0.25)
            mode = cfg.get("mode", "process")
            self._cap_mode = mode
            self._cap_pid = int(cfg.get("pid") or 0) if mode == "process" else 0
            self._target_name = (cfg.get("target_name") or "").strip()
            if mode == "process" and not self._target_name and self._cap_pid:
                self._target_name = winproc.process_name(self._cap_pid) or ""
            self.capture_lost = False
            self._cap_retry_at = 0.0
            self.recaptures = 0
            self._duck_pids = []
            self._orig_vol = {}
            self._makeup_db = 0.0
            self._target_ms = float(cfg.get("buffer_ms", 30.0))

            try:
                if mode == "test":
                    self.cap_sr = 48000
                else:
                    wa.co_init()
                    self._cap = wa.WasapiCapture(mode=("process" if mode == "process" else "device"),
                                                 pid=cfg.get("pid"), device_id=cfg.get("device_id"))
                    self._cap.open()
                    self.cap_sr = self._cap.samplerate

                if cfg.get("duck") and mode == "process" and cfg.get("pid"):
                    pids = winproc.process_tree(int(cfg["pid"]))
                    self._root_pid = int(cfg["pid"])
                    self._duck_level = float(cfg.get("duck_level", 0.03))
                    self._orig_vol = wa.get_session_volumes(pids)
                    for p, v in self._orig_vol.items():
                        self._orig_vol[p] = v if v > 0.001 else 1.0
                    self._apply_duck(pids)
                    self._makeup_db = -20.0 * math.log10(max(0.005, self._duck_level))
                    self._save_recovery()
                    self.params["input_trim_db"] = self._makeup_db
                    self._bypass_gain = float(10.0 ** (self._makeup_db / 20.0))

                self.proc = Processor(self.cap_sr, cfg.get("block", 512),
                                      lookahead_s=float(cfg.get("lookahead_ms", 21.3)) / 1000.0)
                self.params.setdefault("input_trim_db", 0.0)
                self.proc.configure(self.params)

                # output stream: same rate as the captured stream when possible
                self.stream = self._open_stream(self.cap_sr, cfg.get("out_device"))
                self.test_gen = _TestGen(self.cap_sr) if mode == "test" else None

                self.running = True
                self._thread = threading.Thread(target=self._capture_loop, daemon=True, name="capture")
                self._thread.start()

                # prefill so the first callback does not underrun
                prefill = int(self.cap_sr * cfg.get("prefill_ms", 30) / 1000.0)
                deadline = time.time() + 2.0
                while self.ring.count < prefill and time.time() < deadline and self.running:
                    time.sleep(0.01)
                self.stream.start()
                self._watch = threading.Thread(target=self._watch_loop, daemon=True, name="watchdog")
                self._watch.start()
                return True
            except Exception as e:
                self.error = str(e)
                self._cleanup()
                return False

    def _open_stream(self, sr, device):
        last = None
        if device is None:
            device = default_output_index()
        for kw in ({}, {"extra_settings": sd.WasapiSettings(auto_convert=True)}):
            try:
                st = sd.OutputStream(samplerate=sr, channels=2, dtype="float32", blocksize=512,
                                     device=device, callback=self._cb, latency="low", **kw)
                self.stream_latency = float(st.latency) * 1000.0
                self._out_device_arg = device
                try:
                    self._out_device_label = sd.query_devices(device)["name"]
                except Exception:
                    self._out_device_label = ""
                return st
            except Exception as e:
                last = e
        raise last

    # ------------------------------------------------------------- self-heal
    def _watch_loop(self):
        """A device that is unplugged, switched in Windows or taken exclusively
        by another app kills the output stream and the tool goes silent with
        the UI still saying "运行中". Reopen it instead."""
        while not self._stop_evt.is_set():
            time.sleep(0.6)
            if not self.running or self.stream is None or self._stop_evt.is_set():
                continue
            alive = True
            try:
                alive = bool(self.stream.active)
            except Exception:
                alive = False
            if alive:
                continue
            if time.time() - self._last_reopen < 1.0:
                continue
            self._last_reopen = time.time()
            self._reopen_stream()

    def _trim_ring(self, keep_ms=40.0):
        """After a stream reopen the ring holds everything that piled up while
        nothing was consuming it. Dropping the oldest blocks puts the latency
        back where it was instead of letting the 0.3 % drift control crawl back
        for a minute."""
        try:
            keep = int(self.cap_sr * keep_ms / 1000.0)
            with self.ring.lock:
                if self.ring.count > keep:
                    self.ring.count = keep
        except Exception:
            pass

    def _reopen_stream(self):
        if not self._reopen_lock.acquire(timeout=0.5):
            return False
        try:
            if not self.running or self._stop_evt.is_set():
                return False
            old, self.stream = self.stream, None
            if old is not None:
                try:
                    old.abort()
                except Exception:
                    pass
                try:
                    old.close()
                except Exception:
                    pass
            candidates = [self._out_device_arg]
            if self._out_device_arg is not None:
                candidates.append(None)
            for dev in candidates:
                try:
                    st = self._open_stream(self.cap_sr, dev)
                    st.start()
                    self.stream = st
                    self._trim_ring()
                    self.reopens += 1
                    self.error = ""
                    return True
                except Exception as e:
                    self.error = "输出设备重连失败：%s" % e
            return False
        finally:
            self._reopen_lock.release()

    def _apply_duck(self, pids):
        # remember the pre-duck level of any session we meet for the first time,
        # otherwise a game that only starts playing audio later would stay quiet
        missing = [p for p in pids if p not in self._orig_vol]
        if missing:
            for p, v in wa.get_session_volumes(missing).items():
                self._orig_vol[p] = v if v > 0.001 else 1.0
            self._save_recovery()
        wa.set_session_volumes(pids, self._duck_level)

    def _save_recovery(self):
        try:
            with open(RECOVERY_FILE, "w", encoding="utf-8") as f:
                json.dump({"pids": {str(p): v for p, v in self._orig_vol.items()}, "ts": time.time()}, f)
        except Exception:
            pass

    @staticmethod
    def restore_from_recovery():
        """If a previous run died while ducking, put the volumes back."""
        try:
            if not os.path.exists(RECOVERY_FILE):
                return 0
            with open(RECOVERY_FILE, encoding="utf-8") as f:
                data = json.load(f)
            pids = {int(p): float(v) for p, v in data.get("pids", {}).items()}
            live = [p for p in pids if winproc.process_name(p)]
            n = 0
            for p in live:
                n += wa.set_session_volumes([p], pids[p])
            os.remove(RECOVERY_FILE)
            return n
        except Exception:
            return 0

    # ------------------------------------------------------------------ audio
    def _capture_loop(self):
        wa.co_init()
        last_duck = 0.0
        last_live = 0.0
        try:
            while not self._stop_evt.is_set():
                if self.test_gen is not None:
                    block = self.test_gen.next_block(512)
                    self.ring.write(block)
                    continue
                cap = self._cap
                if cap is None:
                    # the target went away (or has not started rendering yet):
                    # keep looking for its exe instead of dying silently
                    self._try_recapture()
                    time.sleep(0.05)
                    continue
                try:
                    data = cap.read()
                except Exception as e:
                    self.error = "capture: %s" % e
                    self._drop_capture()
                    time.sleep(0.2)
                    continue
                if data is None or data.size == 0:
                    time.sleep(0.003)
                else:
                    self.ring.write(data.astype(np.float32, copy=False))
                # a restarted game leaves the loopback client attached to a dead
                # pid: read() keeps returning silence, no error is ever raised
                if self._cap_mode == "process" and time.time() - last_live > 1.0:
                    last_live = time.time()
                    if self._cap_pid and not winproc.process_name(self._cap_pid):
                        self.capture_lost = True
                        self._drop_capture()
                        continue
                # keep the game ducked even if it restarted its session / process
                if self._root_pid and time.time() - last_duck > 1.0:
                    last_duck = time.time()
                    if winproc.process_name(self._root_pid):
                        tree = winproc.process_tree(self._root_pid)
                        self._duck_pids = tree
                        self._apply_duck(tree)
        except Exception as e:
            self.error = "capture: %s" % e
            self.running = False
        finally:
            try:
                wa.co_uninit()
            except Exception:
                pass

    def _drop_capture(self):
        with self._cap_lock:
            cap, self._cap = self._cap, None
        if cap is not None:
            try:
                cap.close()
            except Exception:
                pass

    def _try_recapture(self):
        """Re-open the process loopback on whatever process now carries the
        remembered exe name (PUBG restarts between rounds, pids change)."""
        if self._cap_mode != "process" or self._stop_evt.is_set():
            return False
        now = time.time()
        if now < self._cap_retry_at:
            return False
        self._cap_retry_at = now + 1.0
        name = (self._target_name or "").strip()
        if not name and self._root_pid:
            name = winproc.process_name(self._root_pid)
        if not name:
            return False
        try:
            hits = winproc.find_by_name(name)
        except Exception:
            hits = []
        if not hits:
            self.capture_lost = True
            return False
        if self._reopen_capture(hits[0][0], hits[0][1]):
            return True
        self.capture_lost = True
        return False

    def _reopen_capture(self, pid, name=""):
        try:
            cap = wa.WasapiCapture(mode="process", pid=int(pid))
            cap.open()
        except Exception as e:
            self.error = "重挂目标失败：%s" % e
            return False
        with self._cap_lock:
            old, self._cap = self._cap, cap
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        self._cap_pid = int(pid)
        if name:
            self._target_name = name
        self._root_pid = int(pid)
        self._duck_pids = []
        # the old process is gone, so its volumes are gone with it: forget them
        # rather than restoring a level onto the new instance's fresh sessions
        self._orig_vol = {}
        try:
            if self.cfg.get("duck") and self._duck_level:
                tree = winproc.process_tree(self._root_pid)
                self._duck_pids = tree
                self._apply_duck(tree)
        except Exception:
            pass
        self.capture_lost = False
        self.recaptures += 1
        self.error = ""
        return True

    def _cb(self, outdata, frames, time_info, status):
        try:
            self._cb_inner(outdata, frames, time_info, status)
        except Exception as e:
            # an exception inside a PortAudio callback kills the stream; keep
            # the device alive with silence and report it through error instead
            self.error = "dsp: %s" % e
            try:
                outdata.fill(0)
            except Exception:
                pass

    def _cb_inner(self, outdata, frames, time_info, status):
        # gentle drift control: keep ~30 ms queued by nudging the consume rate
        # (+-0.3 % is ~5 cents of pitch, inaudible, and avoids slow starvation)
        buf_ms = self.ring.count * 1000.0 / max(1, self.cap_sr)
        err = (buf_ms - self._target_ms) / self._target_ms
        ratio = 1.0 + max(-0.003, min(0.003, err * 0.05))
        need = max(64, int(round(frames * ratio)))
        data = self.ring.read(need)
        if need != frames and len(data) >= 2:
            x_old = np.linspace(0.0, 1.0, need)
            x_new = np.linspace(0.0, 1.0, frames)
            data = np.stack([np.interp(x_new, x_old, data[:, c]) for c in range(data.shape[1])], axis=1).astype(np.float32)
        t0 = time.perf_counter()
        if self.bypass:
            # keep the duck compensation so A/B compares at the same loudness;
            # without it the bypass would just be near-silence in process mode
            out = data * self._bypass_gain
        else:
            with self.plock:
                try:
                    out = self.proc.process(data)
                except Exception:
                    out = data
        if out.shape[0] < frames:
            out = np.pad(out, ((0, frames - out.shape[0]), (0, 0)))
        outdata[:] = out[:frames]
        dt = time.perf_counter() - t0
        self.cpu = self.cpu * 0.9 + (dt / (frames / self.cap_sr)) * 0.1
        self.meter_in = self.meter_in * 0.85 + float(np.sqrt(np.mean(data * data))) * 0.15
        self.meter_out = self.meter_out * 0.85 + float(np.sqrt(np.mean(out * out))) * 0.15

    # ------------------------------------------------------------------ ctl
    def set_params(self, p):
        with self.lock:
            self.params.update(p)
            trim = float(self.params.get("input_trim_db", 0.0))
            self._bypass_gain = float(10.0 ** (trim / 20.0))
            with self.plock:
                self.proc.configure(self.params)

    def set_bypass(self, b):
        self.bypass = bool(b)

    def stats(self):
        return {
            "running": self.running,
            "error": self.error,
            "cpu": self.cpu,
            "in": self.meter_in,
            "out": self.meter_out,
            "under": self.ring.under,
            "over": self.ring.over,
            "buffer_ms": self.ring.count * 1000.0 / max(1, self.cap_sr),
            "latency_ms": (self.stream_latency + self.ring.count * 1000.0 / max(1, self.cap_sr)
                           + (self.proc.delay_ms if self.proc else 0.0)),
            "sr": self.cap_sr,
            "duck_db": self._makeup_db,
            "reopens": self.reopens,
            "cap_pid": self._cap_pid,
            "recaptures": self.recaptures,
            "capture_lost": self.capture_lost,
        }

    def has_signal(self):
        return self.meter_in > 0.02

    def stop(self, silent=False):
        with self.lock:
            was = self.running
            self.running = False
            self._stop_evt.set()
            if self.stream is not None:
                try:
                    self.stream.stop()
                    self.stream.close()
                except Exception:
                    pass
                self.stream = None
            if self._thread is not None and self._thread.is_alive():
                self._thread.join(timeout=1.0)
            self._thread = None
            if self._watch is not None and self._watch.is_alive():
                self._watch.join(timeout=1.0)
            self._watch = None
            self.reopens = 0
            self._cleanup()
            self._root_pid = 0
            if self._orig_vol:
                for p, v in self._orig_vol.items():
                    try:
                        wa.set_session_volumes([p], v)
                    except Exception:
                        pass
                self._orig_vol = {}
                try:
                    if was and os.path.exists(RECOVERY_FILE):
                        os.remove(RECOVERY_FILE)
                except Exception:
                    pass
            return was

    def _cleanup(self):
        with self._cap_lock:
            cap, self._cap = self._cap, None
        if cap is not None:
            try:
                cap.close()
            except Exception:
                pass

    def shutdown(self):
        self.stop(silent=True)
        try:
            if os.path.exists(RECOVERY_FILE):
                with open(RECOVERY_FILE, encoding="utf-8") as f:
                    data = json.load(f)
                for p, v in data.get("pids", {}).items():
                    wa.set_session_volumes([int(p)], float(v))
                os.remove(RECOVERY_FILE)
        except Exception:
            pass


class _TestGen:
    """Synthetic footsteps + occasional shot, so the chain can be auditioned without a game."""

    STEP_PERIOD = 0.36
    SHOT_PERIOD = 4.0

    def __init__(self, sr):
        self.sr = sr
        self.n = 0
        self.t = 0.0
        self.rng = np.random.default_rng(3)
        self._next = time.perf_counter()
        self.step = self._make_step()
        self.shot = self._make_shot()

    # -- one-shot samples, rendered once
    def _shaped_noise(self, length, shape):
        x = self.rng.normal(0, 1, length)
        F = np.fft.rfft(x)
        f = np.fft.rfftfreq(length, 1.0 / self.sr)
        F *= shape(f)
        y = np.fft.irfft(F, length)
        return y / (np.abs(y).max() + 1e-9)

    def _make_step(self):
        L = int(0.12 * self.sr)
        # broad band around 1.5 kHz: what a boot on gravel actually sounds like
        x = self._shaped_noise(L, lambda f: np.exp(-((np.log1p(f) - np.log(1500.0)) ** 2) / (2.0 * 0.50 ** 2)))
        env = np.exp(-np.arange(L) / (0.030 * self.sr))
        env[: int(0.002 * self.sr)] *= np.linspace(0, 1, int(0.002 * self.sr))
        s = x * env
        return 0.13 * s / (np.abs(s).max() + 1e-9)

    def _make_shot(self):
        L = int(0.30 * self.sr)
        body = self._shaped_noise(L, lambda f: 1.0 / (1.0 + (f / 240.0) ** 2.6))
        crack = self._shaped_noise(L, lambda f: (f / 2600.0) ** 0.7 / (1.0 + (f / 7000.0) ** 2))
        t = np.arange(L) / self.sr
        body *= np.exp(-t / 0.055)
        crack *= np.exp(-t / 0.010)
        s = body + 0.45 * crack
        return 0.85 * s / (np.abs(s).max() + 1e-9)

    def _add(self, out, sample, t0, gain=1.0, pan=0.5):
        start = int(round(t0 * self.sr))
        a = max(0, -start)
        b = min(len(sample), out.shape[0] - start)
        if b <= a:
            return
        seg = sample[a:b] * gain
        out[start + a:start + b, 0] += seg * (1.0 - pan)
        out[start + a:start + b, 1] += seg * pan

    def next_block(self, frames):
        self._next += frames / self.sr
        delay = self._next - time.perf_counter()
        if delay > 0:
            time.sleep(delay)
        elif delay < -0.25:
            self._next = time.perf_counter()
        out = self.rng.normal(0, 0.006, (frames, 2)).astype(np.float32)

        k0 = int(self.t / self.STEP_PERIOD) - 1
        for k in range(k0, k0 + 3):
            t0 = k * self.STEP_PERIOD - self.t
            pan = 0.5 + 0.16 * math.sin(k * 2.1)
            self._add(out, self.step, t0, 1.0, float(np.clip(pan, 0.15, 0.85)))

        m0 = int(self.t / self.SHOT_PERIOD) - 1
        for k in range(m0, m0 + 2):
            t0 = k * self.SHOT_PERIOD + 0.9 - self.t
            pan = 0.5 + 0.10 * math.sin(k * 1.3)
            self._add(out, self.shot, t0, 1.0, float(np.clip(pan, 0.2, 0.8)))

        self.t += frames / self.sr
        return np.clip(out, -1, 1)
