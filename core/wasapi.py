# -*- coding: utf-8 -*-
"""WASAPI capture via ctypes.

Two capture modes:
  * process loopback  -> grabs only the audio of a target process tree
                        (VAD\\Process_Loopback, Win10 1903+)
  * device  loopback  -> grabs the whole endpoint mix (monitor use only)

Process loopback is what lets FootstepBoost render the processed signal back
to the very same headphones the game is playing on, without a feedback loop.
"""
from __future__ import annotations

import ctypes
import threading
import time
import numpy as np
from ctypes import POINTER, byref, c_void_p, c_ulong, c_int, c_int64, c_uint32, c_uint64, c_ushort, c_ubyte

ole32 = ctypes.WinDLL("ole32")
mmdev = ctypes.WinDLL("Mmdevapi")

HRESULT = ctypes.c_long
S_OK = 0

# ---- constants -------------------------------------------------------------
CLSCTX_ALL = 23
eRender = 0
DEVICE_STATE_ACTIVE = 0x1
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
VT_LPWSTR = 31
VT_BLOB = 65
AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0

VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"

# ---- GUID ------------------------------------------------------------------
class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", c_ubyte * 8)]

    def __repr__(self):
        d4 = "".join("%02X" % b for b in self.Data4)
        return "{%08X-%04X-%04X-%s-%s}" % (self.Data1, self.Data2, self.Data3, d4[:4], d4[4:])


def _guid(s: str) -> GUID:
    s = s.strip("{}")
    a, b, c, d, e = s.split("-")
    g = GUID()
    g.Data1 = int(a, 16)
    g.Data2 = int(b, 16)
    g.Data3 = int(c, 16)
    for i in range(8):
        g.Data4[i] = int((d + e)[2 * i:2 * i + 2], 16)
    return g


def _guid_key(g: GUID):
    return (g.Data1, g.Data2, g.Data3, bytes(g.Data4))


CLSID_MMDeviceEnumerator = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
IID_IMMDeviceEnumerator = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
IID_IAudioClient = _guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
IID_IAudioCaptureClient = _guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
IID_IAudioSessionManager2 = _guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
IID_ISimpleAudioVolume = _guid("87CE5498-68D6-44E5-9215-6DA47EF883D8")
IID_IActivateAudioInterfaceAsyncOperation = _guid("72A22D78-CDE4-431D-B8CC-843A71199B6D")
IID_IActivateAudioInterfaceCompletionHandler = _guid("41D949AB-9862-444A-80F6-C261334DA5EB")


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", ctypes.c_ulong)]


class BLOB(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("pBlobData", c_void_p)]


class _PVUnion(ctypes.Union):
    _fields_ = [("pwszVal", ctypes.c_wchar_p), ("blob", BLOB), ("uhVal", c_uint64)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort), ("u", _PVUnion)]


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", c_ushort), ("nChannels", c_ushort), ("nSamplesPerSec", c_ulong),
                ("nAvgBytesPerSec", c_ulong), ("nBlockAlign", c_ushort), ("wBitsPerSample", c_ushort),
                ("cbSize", c_ushort)]


class WAVEFORMATEXTENSIBLE(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("Format", WAVEFORMATEX), ("Samples", c_ushort), ("dwChannelMask", c_ulong), ("SubFormat", GUID)]


SUBTYPE_PCM = "00000001-0000-0010-8000-00AA00389B71"
SUBTYPE_FLOAT = "00000003-0000-0010-8000-00AA00389B71"


def make_extensible(rate=48000, ch=2, bits=32, is_float=True) -> WAVEFORMATEXTENSIBLE:
    wf = WAVEFORMATEXTENSIBLE()
    wf.Format.wFormatTag = 0xFFFE
    wf.Format.nChannels = ch
    wf.Format.nSamplesPerSec = rate
    wf.Format.wBitsPerSample = bits
    wf.Format.nBlockAlign = ch * bits // 8
    wf.Format.nAvgBytesPerSec = rate * wf.Format.nBlockAlign
    wf.Format.cbSize = 22
    wf.Samples = bits
    wf.dwChannelMask = 3
    wf.SubFormat = _guid(SUBTYPE_FLOAT if is_float else SUBTYPE_PCM)
    return wf


class AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(ctypes.Structure):
    _fields_ = [("TargetProcessId", c_uint32), ("ProcessLoopbackMode", c_int)]


class AUDIOCLIENT_ACTIVATION_PARAMS(ctypes.Structure):
    _fields_ = [("ActivationType", c_int), ("ProcessLoopbackParams", AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS)]


# ---- vtable helper ---------------------------------------------------------
def _vt(ptr, index, restype, *argtypes):
    vtbl = ctypes.cast(ptr, POINTER(POINTER(c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(vtbl[index])


def _chk(hr, what):
    if hr < 0:
        raise OSError("0x%08X %s" % (hr & 0xFFFFFFFF, what))
    return hr


def _release(ptr):
    if ptr is None or not getattr(ptr, "value", 0):
        return
    try:
        _vt(ptr, 2, c_ulong)(ptr)
    except Exception:
        pass


# ---- device enumeration ----------------------------------------------------
PKEY_Device_FriendlyName = PROPERTYKEY(_guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)


def _device_enumerator():
    p = c_void_p()
    _chk(ole32.CoCreateInstance(byref(CLSID_MMDeviceEnumerator), None, CLSCTX_ALL,
                                byref(IID_IMMDeviceEnumerator), byref(p)), "CoCreateInstance")
    return p


def list_render_devices():
    """-> [(device_id, friendly_name)] for active render endpoints."""
    out = []
    enum = _device_enumerator()
    coll = c_void_p()
    try:
        _chk(_vt(enum, 3, HRESULT, c_int, c_ulong, POINTER(c_void_p))(enum, eRender, DEVICE_STATE_ACTIVE, byref(coll)), "EnumAudioEndpoints")
        count = c_uint32()
        _chk(_vt(coll, 3, HRESULT, POINTER(c_uint32))(coll, byref(count)), "GetCount")
        for i in range(count.value):
            dev = c_void_p()
            if _vt(coll, 4, HRESULT, c_uint32, POINTER(c_void_p))(coll, i, byref(dev)) < 0:
                continue
            try:
                name = _friendly_name(dev)
                did = _device_id(dev)
                out.append((did, name))
            finally:
                _release(dev)
    finally:
        _release(coll)
        _release(enum)
    return out


def default_render_device_id():
    enum = _device_enumerator()
    dev = c_void_p()
    try:
        _chk(_vt(enum, 4, HRESULT, c_int, c_int, POINTER(c_void_p))(enum, eRender, 0, byref(dev)), "GetDefaultAudioEndpoint")
        return _device_id(dev)
    finally:
        _release(dev)
        _release(enum)


def _device_id(dev):
    pstr = ctypes.c_wchar_p()
    _chk(_vt(dev, 5, HRESULT, POINTER(ctypes.c_wchar_p))(dev, byref(pstr)), "GetId")
    val = pstr.value
    ole32.CoTaskMemFree(pstr)
    return val


def _friendly_name(dev):
    store = c_void_p()
    _vt(dev, 4, HRESULT, c_ulong, POINTER(c_void_p))(dev, 0, byref(store))
    if not store:
        return "?"
    try:
        pv = PROPVARIANT()
        hr = _vt(store, 5, HRESULT, POINTER(PROPERTYKEY), POINTER(PROPVARIANT))(store, byref(PKEY_Device_FriendlyName), byref(pv))
        if hr >= 0 and pv.vt == VT_LPWSTR and pv.u.pwszVal:
            name = pv.u.pwszVal
            ole32.PropVariantClear(byref(pv))
            return name
        return "?"
    finally:
        _release(store)


# ---- audio sessions (for the process picker) -------------------------------
def _with_session(mgr, fn):
    """Walk every session on the manager, calling fn(IAudioSessionControl2 ptr, pid)."""
    sessions = c_void_p()
    if _vt(mgr, 5, HRESULT, POINTER(c_void_p))(mgr, byref(sessions)) < 0 or not sessions.value:
        return
    try:
        cnt = c_int()
        if _vt(sessions, 3, HRESULT, POINTER(c_int))(sessions, byref(cnt)) < 0:
            return
        for i in range(cnt.value):
            ctl = c_void_p()
            if _vt(sessions, 4, HRESULT, c_int, POINTER(c_void_p))(sessions, i, byref(ctl)) < 0 or not ctl.value:
                continue
            try:
                pid = c_uint32()
                if _vt(ctl, 14, HRESULT, POINTER(c_uint32))(ctl, byref(pid)) < 0:
                    continue
                fn(ctl, int(pid.value))
            finally:
                _release(ctl)
    finally:
        _release(sessions)


def _session_manager():
    enum = _device_enumerator()
    dev = c_void_p()
    mgr = c_void_p()
    _vt(enum, 4, HRESULT, c_int, c_int, POINTER(c_void_p))(enum, eRender, 0, byref(dev))
    if dev.value:
        _vt(dev, 3, HRESULT, POINTER(GUID), c_ulong, c_void_p, POINTER(c_void_p))(dev, byref(IID_IAudioSessionManager2), CLSCTX_ALL, None, byref(mgr))
    _release(dev)
    _release(enum)
    return mgr


def _each_endpoint_session(callback):
    """Run callback(IAudioSessionControl2, pid) over every session of every render endpoint."""
    enum = _device_enumerator()
    coll = c_void_p()
    try:
        if _vt(enum, 3, HRESULT, c_int, c_ulong, POINTER(c_void_p))(enum, eRender, DEVICE_STATE_ACTIVE, byref(coll)) < 0 or not coll.value:
            return
        count = c_uint32()
        _vt(coll, 3, HRESULT, POINTER(c_uint32))(coll, byref(count))
        for i in range(count.value):
            dev = c_void_p()
            mgr = c_void_p()
            if _vt(coll, 4, HRESULT, c_uint32, POINTER(c_void_p))(coll, i, byref(dev)) < 0 or not dev.value:
                continue
            try:
                hr = _vt(dev, 3, HRESULT, POINTER(GUID), c_ulong, c_void_p, POINTER(c_void_p))(dev, byref(IID_IAudioSessionManager2), CLSCTX_ALL, None, byref(mgr))
                if hr >= 0 and mgr.value:
                    try:
                        _with_session(mgr, callback)
                    finally:
                        _release(mgr)
            finally:
                _release(dev)
    finally:
        _release(coll)
        _release(enum)


def _session_volume(ctl):
    vol = c_void_p()
    hr = _vt(ctl, 0, HRESULT, POINTER(GUID), POINTER(c_void_p))(ctl, byref(IID_ISimpleAudioVolume), byref(vol))
    if hr < 0 or not vol.value:
        return None
    try:
        return vol
    except Exception:
        _release(vol)
        return None


def get_session_volumes(pids) -> dict:
    """-> {pid: master volume} for the given pids (first session wins)."""
    pids = set(int(p) for p in pids)
    found = {}

    def act(ctl, pid):
        if pid not in pids or pid in found:
            return
        vol = _session_volume(ctl)
        if not vol:
            return
        try:
            lvl = ctypes.c_float()
            if _vt(vol, 4, HRESULT, POINTER(ctypes.c_float))(vol, byref(lvl)) >= 0:
                found[pid] = float(lvl.value)
        finally:
            _release(vol)

    _each_endpoint_session(act)
    return found


def set_session_volumes(pids, level: float) -> int:
    """Set master volume for every session owned by the given pids (all endpoints)."""
    pids = set(int(p) for p in pids)
    count = [0]

    def act(ctl, pid):
        if pid not in pids:
            return
        vol = _session_volume(ctl)
        if not vol:
            return
        try:
            if _vt(vol, 3, HRESULT, ctypes.c_float, c_void_p)(vol, ctypes.c_float(float(level)), None) >= 0:
                count[0] += 1
        finally:
            _release(vol)

    _each_endpoint_session(act)
    return count[0]


def set_session_mute(pid: int, mute: bool) -> int:
    """Mute/unmute every render session owned by pid. Returns sessions touched."""
    touched = 0
    mgr = _session_manager()
    if not mgr.value:
        return 0

    def act(ctl, spid):
        nonlocal touched
        if spid != int(pid):
            return
        vol = c_void_p()
        hr = _vt(ctl, 0, HRESULT, POINTER(GUID), POINTER(c_void_p))(ctl, byref(IID_ISimpleAudioVolume), byref(vol))
        if hr < 0 or not vol.value:
            return
        try:
            _vt(vol, 5, HRESULT, c_int, c_void_p)(vol, 1 if mute else 0, None)
            touched += 1
        finally:
            _release(vol)

    try:
        _with_session(mgr, act)
    finally:
        _release(mgr)
    return touched


def list_audio_sessions_all():
    """-> [(pid, display_name)] over *every* active render endpoint.

    The per-endpoint version below only sees whatever is routed to the default
    device; games that output to a second monitor / headset / cable endpoint
    would be invisible there, which is exactly the "detects nothing" report.
    """
    items = []
    seen = set()

    def act(ctl, pid):
        if not pid or pid in seen:
            return
        seen.add(pid)
        pname = ctypes.c_wchar_p()
        disp = ""
        try:
            if _vt(ctl, 4, HRESULT, POINTER(ctypes.c_wchar_p))(ctl, byref(pname)) >= 0:
                disp = pname.value or ""
        finally:
            if pname:
                ole32.CoTaskMemFree(pname)
        items.append((int(pid), disp))

    try:
        _each_endpoint_session(act)
    except Exception:
        pass
    return items


def list_audio_sessions():
    """-> [(pid, display_name)] active sessions on the default render endpoint."""
    items = []
    enum = _device_enumerator()
    dev = c_void_p()
    mgr = c_void_p()
    sessions = c_void_p()
    try:
        _vt(enum, 4, HRESULT, c_int, c_int, POINTER(c_void_p))(enum, eRender, 0, byref(dev))
        if not dev.value:
            return items
        hr = _vt(dev, 3, HRESULT, POINTER(GUID), c_ulong, c_void_p, POINTER(c_void_p))(dev, byref(IID_IAudioSessionManager2), CLSCTX_ALL, None, byref(mgr))
        if hr < 0 or not mgr.value:
            return items
        # IAudioSessionManager2 vtable: 3/4 from IAudioSessionManager, 5 = GetSessionEnumerator
        if _vt(mgr, 5, HRESULT, POINTER(c_void_p))(mgr, byref(sessions)) < 0 or not sessions.value:
            return items
        cnt = c_int()
        if _vt(sessions, 3, HRESULT, POINTER(c_int))(sessions, byref(cnt)) < 0:
            return items
        for i in range(cnt.value):
            ctl = c_void_p()
            if _vt(sessions, 4, HRESULT, c_int, POINTER(c_void_p))(sessions, i, byref(ctl)) < 0 or not ctl:
                continue
            try:
                pid = c_uint32()
                if _vt(ctl, 14, HRESULT, POINTER(c_uint32))(ctl, byref(pid)) < 0:
                    continue
                pname = ctypes.c_wchar_p()
                _vt(ctl, 4, HRESULT, POINTER(ctypes.c_wchar_p))(ctl, byref(pname))
                disp = pname.value or ""
                if pname:
                    ole32.CoTaskMemFree(pname)
                items.append((int(pid.value), disp))
            finally:
                _release(ctl)
    finally:
        _release(sessions)
        _release(mgr)
        _release(dev)
        _release(enum)
    return items


# ---- completion handler (COM object written by hand) -----------------------
class _CompletionHandlerObj(ctypes.Structure):
    _fields_ = [("lpVtbl", c_void_p)]


_QI_T = ctypes.WINFUNCTYPE(HRESULT, c_void_p, POINTER(GUID), POINTER(c_void_p))
_AR_T = ctypes.WINFUNCTYPE(c_ulong, c_void_p)
_RC_T = ctypes.WINFUNCTYPE(c_ulong, c_void_p)
_COMPL_T = ctypes.WINFUNCTYPE(HRESULT, c_void_p, c_void_p)


class _CompletionHandler:
    def __init__(self):
        self.event = threading.Event()
        self._vtbl = (c_void_p * 4)()
        self._keep = []
        self._qi = _QI_T(self._query_interface)
        self._ar = _AR_T(self._add_ref)
        self._rc = _RC_T(self._release)
        self._cp = _COMPL_T(self._completed)
        self._vtbl[0] = ctypes.cast(self._qi, c_void_p)
        self._vtbl[1] = ctypes.cast(self._ar, c_void_p)
        self._vtbl[2] = ctypes.cast(self._rc, c_void_p)
        self._vtbl[3] = ctypes.cast(self._cp, c_void_p)
        self._obj = _CompletionHandlerObj(ctypes.cast(self._vtbl, c_void_p))
        self.ptr = ctypes.cast(byref(self._obj), c_void_p)

    # any IID is accepted: the caller only ever asks for its own interface
    def _query_interface(self, this, riid, ppv):
        if ppv:
            ppv[0] = self.ptr
            self._obj_refs = getattr(self, "_obj_refs", 0) + 1
            return S_OK
        return -2147467262  # E_NOINTERFACE

    def _add_ref(self, this):
        return 2

    def _release(self, this):
        return 1

    def _completed(self, this, operation):
        self.event.set()
        return S_OK


# ---- capture ---------------------------------------------------------------
class WasapiCapture:
    """Blocking pull-based capture. read() returns float32 frames (n, ch)."""

    def __init__(self, mode="process", pid=None, device_id=None):
        self.mode = mode
        self.pid = pid
        self.device_id = device_id
        self.samplerate = 48000
        self.channels = 2
        self._client = c_void_p()
        self._capture = c_void_p()
        self._format = None
        self._bytes_per_sample = 4
        self._is_float = True
        self._running = False
        self._coinitialized = False

    # -- setup
    def open(self):
        if self.mode == "process":
            self._open_process(self.pid)
        else:
            self._open_device(self.device_id)
        self._read_format()
        _chk(_vt(self._client, 14, HRESULT, POINTER(GUID), POINTER(c_void_p))(self._client, byref(IID_IAudioCaptureClient), byref(self._capture)), "GetService")
        _chk(_vt(self._client, 10, HRESULT)(self._client), "Start")
        self._running = True

    def _open_device(self, device_id):
        enum = _device_enumerator()
        dev = c_void_p()
        try:
            if device_id:
                _chk(_vt(enum, 5, HRESULT, ctypes.c_wchar_p, POINTER(c_void_p))(enum, device_id, byref(dev)), "GetDevice")
            else:
                _chk(_vt(enum, 4, HRESULT, c_int, c_int, POINTER(c_void_p))(enum, eRender, 0, byref(dev)), "GetDefaultAudioEndpoint")
            _chk(_vt(dev, 3, HRESULT, POINTER(GUID), c_ulong, c_void_p, POINTER(c_void_p))(dev, byref(IID_IAudioClient), CLSCTX_ALL, None, byref(self._client)), "Activate IAudioClient")
        finally:
            _release(dev)
            _release(enum)
        self._initialize_client()

    def _open_process(self, pid):
        handler = _CompletionHandler()
        params = AUDIOCLIENT_ACTIVATION_PARAMS()
        params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
        params.ProcessLoopbackParams.TargetProcessId = int(pid)
        params.ProcessLoopbackParams.ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE

        pv = PROPVARIANT()
        pv.vt = VT_BLOB
        pv.u.blob.cbSize = ctypes.sizeof(params)
        pv.u.blob.pBlobData = ctypes.cast(byref(params), c_void_p)

        op = c_void_p()
        fn = mmdev.ActivateAudioInterfaceAsync
        fn.argtypes = [ctypes.c_wchar_p, POINTER(GUID), POINTER(PROPVARIANT), c_void_p, POINTER(c_void_p)]
        fn.restype = HRESULT
        hr = fn(VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK, byref(IID_IAudioClient), byref(pv), handler.ptr, byref(op))
        _chk(hr, "ActivateAudioInterfaceAsync")
        if not handler.event.wait(3.0):
            raise OSError("ActivateAudioInterfaceAsync timed out")
        if not op:
            raise OSError("ActivateAudioInterfaceAsync returned null operation")
        try:
            act_hr = HRESULT()
            unk = c_void_p()
            _chk(_vt(op, 3, HRESULT, POINTER(HRESULT), POINTER(c_void_p))(op, byref(act_hr), byref(unk)), "GetActivateResult")
            _chk(act_hr.value, "process activation")
            if not unk:
                raise OSError("no audio client returned")
            _chk(_vt(unk, 0, HRESULT, POINTER(GUID), POINTER(c_void_p))(unk, byref(IID_IAudioClient), byref(self._client)), "QueryInterface IAudioClient")
            _release(unk)
        finally:
            _release(op)
        self._initialize_client()

    def _initialize_client(self):
        if self.mode == "process":
            # process loopback has no mix format of its own: IAudioClient::GetMixFormat
            # returns E_NOTIMPL, so we hand it a standard format and let the engine convert.
            last = 0
            self._selfmt = None
            for (rate, bits, isf) in ((48000, 32, True), (48000, 16, False), (44100, 32, True)):
                fmt_obj = make_extensible(rate=rate, ch=2, bits=bits, is_float=isf)
                for flags in (AUDCLNT_STREAMFLAGS_LOOPBACK,
                              AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY):
                    for dur in (1_000_000, 0, 10_000_000):
                        hr = _vt(self._client, 3, HRESULT, c_int, c_ulong, c_int64, c_int64, c_void_p, c_void_p)(
                            self._client, AUDCLNT_SHAREMODE_SHARED, flags, dur, 0, byref(fmt_obj), None)
                        if hr >= 0:
                            self._selfmt = fmt_obj
                            self._format = ctypes.cast(byref(fmt_obj), c_void_p)
                            return
                        last = hr
            raise OSError("0x%08X Initialize(process loopback)" % (last & 0xFFFFFFFF))

        fmt = c_void_p()
        _chk(_vt(self._client, 8, HRESULT, POINTER(c_void_p))(self._client, byref(fmt)), "GetMixFormat")
        self._format = fmt
        flags = AUDCLNT_STREAMFLAGS_LOOPBACK
        last = 0
        for dur in (0, 1_000_000, 10_000_000):
            hr = _vt(self._client, 3, HRESULT, c_int, c_ulong, c_int64, c_int64, c_void_p, c_void_p)(
                self._client, AUDCLNT_SHAREMODE_SHARED, flags, dur, 0, fmt, None)
            if hr >= 0:
                return
            last = hr
        raise OSError("0x%08X Initialize" % (last & 0xFFFFFFFF))

    def _read_format(self):
        wf = ctypes.cast(self._format, POINTER(WAVEFORMATEX)).contents
        self.samplerate = int(wf.nSamplesPerSec)
        self.channels = int(wf.nChannels)
        self._block_align = int(wf.nBlockAlign)
        bits = int(wf.wBitsPerSample)
        tag = int(wf.wFormatTag)
        if tag == 0xFFFE:  # WAVEFORMATEXTENSIBLE -> read sub format
            raw = ctypes.string_at(self._format, 40)
            sub = GUID.from_buffer_copy(raw[24:40])
            self._is_float = _guid_key(sub) == _guid_key(_guid("00000003-0000-0010-8000-00AA00389B71"))
        else:
            self._is_float = tag == 3
        self._bytes_per_sample = bits // 8
        self._is_float = self._is_float and bits == 32

    # -- data
    def read(self):
        """Pull all pending packets. Returns float32 ndarray (frames, ch) or empty."""
        if not self._running:
            return np.zeros((0, self.channels), np.float32)
        parts = []
        pending = c_uint32()
        data = POINTER(c_ubyte)()
        frames = c_uint32()
        flags = c_uint32()
        qpc = c_uint64()
        devpos = c_uint64()
        while True:
            if _vt(self._capture, 5, HRESULT, POINTER(c_uint32))(self._capture, byref(pending)) < 0:
                break
            if pending.value == 0:
                break
            hr = _vt(self._capture, 3, HRESULT, POINTER(POINTER(c_ubyte)), POINTER(c_uint32), POINTER(c_uint32),
                     POINTER(c_uint64), POINTER(c_uint64))(self._capture, byref(data), byref(frames), byref(flags), byref(devpos), byref(qpc))
            if hr < 0:
                break
            n = frames.value
            if n == 0:
                break
            if flags.value & AUDCLNT_BUFFERFLAGS_SILENT:
                parts.append(np.zeros((n, self.channels), np.float32))
            else:
                nbytes = n * self._block_align
                buf = ctypes.cast(data, POINTER(c_ubyte * nbytes)).contents
                raw = np.frombuffer(bytes(buf), dtype=np.float32 if self._is_float else np.int16,
                                    count=n * self.channels).reshape(n, self.channels)
                parts.append(raw.astype(np.float32, copy=True) if self._is_float else raw.astype(np.float32) / 32768.0)
            _vt(self._capture, 4, HRESULT, c_uint32)(self._capture, n)
        if not parts:
            return np.zeros((0, self.channels), np.float32)
        return np.concatenate(parts, axis=0)

    def close(self):
        self._running = False
        if self._client:
            try:
                _vt(self._client, 11, HRESULT)(self._client)  # Stop
            except Exception:
                pass
        _release(self._capture)
        _release(self._client)
        self._capture = c_void_p()
        self._client = c_void_p()


def co_init():
    ole32.CoInitializeEx(None, 0)  # MULTITHREADED


def co_uninit():
    try:
        ole32.CoUninitialize()
    except Exception:
        pass


def process_name(pid: int) -> str:
    import os
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(0x1000, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(32768)
            size = c_ulong(32768)
            if k32.QueryFullProcessImageNameW(h, 0, buf, byref(size)):
                return os.path.basename(buf.value)
        finally:
            k32.CloseHandle(h)
    except Exception:
        pass
    return ""
