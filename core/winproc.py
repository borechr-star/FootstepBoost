# -*- coding: utf-8 -*-
"""Process helpers (Toolhelp32) used for the target picker and tree ducking."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w

TH32CS_SNAPPROCESS = 0x2
MAX_PATH = 260


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", w.DWORD),
                ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", w.DWORD),
                ("szExeFile", ctypes.c_char * MAX_PATH)]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)


def _snapshot():
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == -1:
        return []
    rows = []
    try:
        entry = PROCESSENTRY32()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
        ok = _k32.Process32First(snap, ctypes.byref(entry))
        while ok:
            rows.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID),
                         entry.szExeFile.decode("mbcs", "ignore")))
            ok = _k32.Process32Next(snap, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snap)
    return rows


def all_processes():
    return _snapshot()


def list_processes():
    """-> [(pid, exe_name)] for every user-visible process (no filtering).

    Used by the manual picker, so it must not hide anything: the game the user
    knows about may well be missing from the audio-session list.
    """
    out = []
    for p, pp, name in _snapshot():
        if p <= 4 or not name:
            continue
        out.append((p, name))
    return out


def process_tree(pid: int):
    """pid plus every descendant."""
    rows = _snapshot()
    children = {}
    for p, pp, name in rows:
        children.setdefault(pp, []).append(p)
    out, stack = [], [int(pid)]
    while stack:
        cur = stack.pop()
        if cur in out:
            continue
        out.append(cur)
        stack.extend(children.get(cur, []))
    return out


def process_name(pid: int) -> str:
    for p, pp, name in _snapshot():
        if p == pid:
            return name
    return ""


def find_by_name(*names):
    """-> [(pid, exe_name)] matching any of the given exe names (case-insensitive)."""
    want = {n.lower() for n in names}
    return [(p, n) for p, pp, n in _snapshot() if n.lower() in want]


GAME_EXES = ("tslgame.exe", "tslgame_win64_shipping.exe", "pubg.exe", "pubg_win64_shipping.exe")
