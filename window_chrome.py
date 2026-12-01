# -*- coding: utf-8 -*-
"""Windows client-side title region for Tk, ctypes only.

Adapted from tkwebui's WindowChrome (https://github.com/bvb6417/tkwebui,
MIT License, Copyright (c) 2025 bvb6417).  Kept here as a small vendored
module so the build stays dependency-free and the behaviour can be tuned.

What it does:
  * hides the OS caption with WM_NCCALCSIZE while keeping a real taskbar
    window, system menu, Snap layouts and Windows' own maximize;
  * keeps WS_THICKFRAME, so the window has a native shadow and the DWM
    rounded corners used by Windows 11;
  * adds eight narrow Tk frames along the edges that forward a press to
    Windows' SC_SIZE loop, which makes the grab area much wider than the
    native border and lets the content follow the drag natively;
  * bridges root.geometry() so the client size the program asked for does
    not grow by the (now hidden) frame size.

The caller owns the title bar: draw it as the first widget and call
start_drag() from its press handler, toggle_maximize() from a button.
"""
from __future__ import annotations

import sys
import tkinter as tk

WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCPAINT = 0x0085
WM_NCACTIVATE = 0x0086
WM_GETMINMAXINFO = 0x0024
WM_ENTERSIZEMOVE = 0x0231
WM_EXITSIZEMOVE = 0x0232
WM_SYSCOMMAND = 0x0112
WM_NCLBUTTONDOWN = 0x00A1
WM_NCLBUTTONDBLCLK = 0x00A3
WM_SIZE = 0x0005

SC_SIZE = 0xF000
SC_MOVE = 0xF010
SC_DRAGMOVE = 0xF012
SC_MAXIMIZE = 0xF030

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

HTCLIENT = 1
HTCAPTION = 2
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT = 10, 11, 12, 13, 14
HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 15, 16, 17

GWL_STYLE = -16
GWL_EXSTYLE = -20
GWLP_WNDPROC = -4

WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_EX_APPWINDOW = 0x00040000
WS_EX_TOOLWINDOW = 0x00000080

DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2

_RESIZE_CURSORS = {
    "left": (1, "size_we"),
    "right": (2, "size_we"),
    "top": (3, "size_ns"),
    "topleft": (4, "size_nw_se"),
    "topright": (5, "size_ne_sw"),
    "bottom": (6, "size_ns"),
    "bottomleft": (7, "size_ne_sw"),
    "bottomright": (8, "size_nw_se"),
}


class WindowChrome:
    """Frameless-looking chrome around a Tk root/toplevel."""

    def __init__(self, root, bg=None, on_close=None, on_state=None):
        self.root = root
        self.bg = bg or root.cget("bg")
        self.on_close = on_close or root.destroy
        self.on_state = on_state
        self.attached = False
        self.hwnd = None
        self._old_proc = None
        self._callback = None
        self._jobs = {}
        self._drag_rects = []
        self._excluded = []
        self._native_moving = False
        self._system_move_pending = False
        self._resize = None
        self._move = None
        self._resize_pending = None
        self._resize_job = None
        self._fixed_size = None
        self._min_size = (1, 1)
        self._geometry_originals = {}
        self._last_zoomed = None
        self.resize_margin = 8
        self.resize_handles = {}
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes as w
        self.c, self.w = ctypes, w
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        self.PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.get_long = self.u.GetWindowLongPtrW
        self.get_long.argtypes = [w.HWND, ctypes.c_int]
        self.get_long.restype = ctypes.c_ssize_t
        self.set_long = self.u.SetWindowLongPtrW
        self.set_long.argtypes = [w.HWND, ctypes.c_int, ctypes.c_void_p]
        self.set_long.restype = ctypes.c_void_p
        self.u.CallWindowProcW.argtypes = [ctypes.c_void_p, w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.u.CallWindowProcW.restype = ctypes.c_ssize_t
        self.u.GetParent.argtypes = [w.HWND]
        self.u.GetParent.restype = w.HWND
        self.u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
        self.u.IsZoomed.argtypes = [w.HWND]
        self.u.IsIconic.argtypes = [w.HWND]
        self.u.IsIconic.restype = w.BOOL
        self.u.IsWindow.argtypes = [w.HWND]
        self.u.IsWindow.restype = w.BOOL
        self.u.GetMenu.argtypes = [w.HWND]
        self.u.GetMenu.restype = w.HMENU
        self.u.AdjustWindowRectEx.argtypes = [ctypes.POINTER(w.RECT), w.DWORD, w.BOOL, w.DWORD]
        try:
            self.u.AdjustWindowRectExForDpi.argtypes = [
                ctypes.POINTER(w.RECT), w.DWORD, w.BOOL, w.DWORD, w.UINT]
        except AttributeError:
            pass
        self.u.ReleaseCapture.argtypes = []
        self.u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.u.PostMessageW.restype = w.BOOL
        self.u.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.u.SendMessageW.restype = ctypes.c_ssize_t
        self.u.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.u.DefWindowProcW.restype = ctypes.c_ssize_t
        self.u.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
        self.u.MonitorFromWindow.restype = w.HANDLE
        self.u.GetMonitorInfoW.argtypes = [w.HANDLE, ctypes.c_void_p]
        self.u.SetWindowPos.argtypes = [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, w.UINT]
        self.u.RedrawWindow.argtypes = [w.HWND, ctypes.c_void_p, w.HANDLE, w.UINT]
        self.dwm.DwmSetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]
        self.dwm.DwmExtendFrameIntoClientArea.argtypes = [w.HWND, ctypes.c_void_p]

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT),
                        ("rcWork", w.RECT), ("dwFlags", w.DWORD)]

        class MinMaxInfo(ctypes.Structure):
            _fields_ = [("ptReserved", w.POINT), ("ptMaxSize", w.POINT),
                        ("ptMaxPosition", w.POINT), ("ptMinTrackSize", w.POINT),
                        ("ptMaxTrackSize", w.POINT)]

        self.MonitorInfo, self.MinMaxInfo = MonitorInfo, MinMaxInfo
        self._attach_job = root.after_idle(self.attach)
        root.bind("<Configure>", self._schedule_sync, add="+")
        root.bind("<Map>", self._schedule_sync, add="+")

    # ------------------------------------------------------------- attach
    def attach(self):
        if self.attached or sys.platform != "win32":
            return
        self._attach_job = None
        self.root.update_idletasks()
        wrapper = self.u.GetParent(self.root.winfo_id())
        if not wrapper:
            self._attach_job = self.root.after(20, self.attach)
            return
        self.hwnd = wrapper
        self.original_style = self.get_long(self.hwnd, GWL_STYLE)
        self.original_exstyle = self.get_long(self.hwnd, GWL_EXSTYLE)
        self._fixed_size = self._requested_size()
        try:
            self._min_size = tuple(int(v) for v in self.root.minsize())
        except Exception:
            self._min_size = (1, 1)
        self._install_geometry_bridge()
        self._callback = self.PROC(self.window_proc)  # keep alive for the window lifetime
        self._old_proc = self.set_long(
            self.hwnd, GWLP_WNDPROC, self.c.cast(self._callback, self.c.c_void_p))
        if not self._old_proc:
            self._callback = None
            return
        self.attached = True
        # keep caption capability bits so Snap, the system menu and Windows'
        # own maximize still work; the caption itself is clipped away.
        style = (self.original_style | WS_CAPTION | WS_SYSMENU | WS_THICKFRAME |
                 WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
        self.set_long(self.hwnd, GWL_STYLE, self.c.c_void_p(style))
        self.set_long(self.hwnd, GWL_EXSTYLE,
                      self.c.c_void_p((self.original_exstyle | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW))
        margins = (self.c.c_int * 4)(1, 1, 1, 1)
        self.dwm.DwmExtendFrameIntoClientArea(self.hwnd, self.c.byref(margins))
        corner = self.c.c_int(DWMWCP_ROUND)
        self.dwm.DwmSetWindowAttribute(
            self.hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, self.c.byref(corner), self.c.sizeof(corner))
        self.u.SetWindowPos(self.hwnd, None, 0, 0, 0, 0,
                            SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED)
        if not self.u.IsZoomed(self.hwnd) and not self.u.IsIconic(self.hwnd):
            width, height = self._fixed_size
            self.u.SetWindowPos(self.hwnd, None, 0, 0, width, height,
                                SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE)
        if not self.resize_handles:
            self._install_resize_handles()
        self.sync()
        if self.on_state:
            self.on_state(self.is_zoomed())

    def _requested_size(self):
        """Client size the program asked for, before the frame is clipped."""
        outer = self.w.RECT()
        self.u.GetWindowRect(self.hwnd, self.c.byref(outer))
        frame = self.w.RECT(0, 0, 0, 0)
        menu = bool(self.u.GetMenu(self.hwnd))
        dpi = round(self.root.winfo_fpixels("1i"))
        try:
            ok = self.u.AdjustWindowRectExForDpi(
                self.c.byref(frame), self.original_style, menu, self.original_exstyle, dpi)
        except AttributeError:
            ok = self.u.AdjustWindowRectEx(
                self.c.byref(frame), self.original_style, menu, self.original_exstyle)
        if ok and outer.right > outer.left:
            return (max(1, outer.right - outer.left - (frame.right - frame.left)),
                    max(1, outer.bottom - outer.top - (frame.bottom - frame.top)))
        return max(1, self.root.winfo_width()), max(1, self.root.winfo_height())

    def _install_geometry_bridge(self):
        """Apply geometry without letting Tk add the hidden frame.

        Tk believes the caption still exists, so wm geometry('600x700') first
        resizes the wrapper to 626x739 and only then our correction shrinks it
        back.  That is two full layout passes per mouse step.  Calling
        SetWindowPos directly gives Tk one WM_SIZE and one layout pass.
        """
        if self._geometry_originals:
            return
        original = self.root.wm_geometry
        import re
        pattern = re.compile(r"^\s*(?:(\d+)x(\d+))?((?:[+-]\d+){0,2})\s*$")
        for name in ("geometry", "wm_geometry"):
            self._geometry_originals[name] = (name in self.root.__dict__, getattr(self.root, name))

        def geometry(value=None):
            if not self.attached:
                return original(value)
            if value is None:
                rect = self.w.RECT()
                self.u.GetWindowRect(self.hwnd, self.c.byref(rect))
                return "%dx%d+%d+%d" % (max(1, rect.right - rect.left),
                                        max(1, rect.bottom - rect.top),
                                        rect.left, rect.top)
            match = pattern.match(str(value))
            if not match or (not match.group(1) and not match.group(3)):
                return original(value)
            rect = self.w.RECT()
            self.u.GetWindowRect(self.hwnd, self.c.byref(rect))
            width = int(match.group(1)) if match.group(1) else max(1, rect.right - rect.left)
            height = int(match.group(2)) if match.group(2) else max(1, rect.bottom - rect.top)
            pos = [int(v) for v in re.findall(r"[+-]\d+", match.group(3) or "")]
            x = pos[0] if len(pos) > 0 else rect.left
            y = pos[1] if len(pos) > 1 else rect.top
            self._fixed_size = (max(1, width), max(1, height))
            job = self._jobs.pop("size", None)
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
            self.u.SetWindowPos(self.hwnd, None, int(x), int(y),
                                max(1, width), max(1, height),
                                SWP_NOZORDER | SWP_NOACTIVATE)
            return None

        self._geometry_bridge = geometry
        self.root.geometry = self.root.wm_geometry = geometry

    def _apply_fixed_size(self):
        self._jobs.pop("size", None)
        if (not self.attached or self._fixed_size is None or
                self.u.IsIconic(self.hwnd) or self.u.IsZoomed(self.hwnd)):
            return
        width, height = self._fixed_size
        self.u.SetWindowPos(self.hwnd, None, 0, 0, width, height,
                            SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE)

    # ------------------------------------------------------------ resizing
    def _install_resize_handles(self):
        for name, (direction, cursor) in _RESIZE_CURSORS.items():
            handle = tk.Frame(self.root, bg=self.bg, bd=0, highlightthickness=0,
                              cursor=cursor, takefocus=0)
            handle.bind("<ButtonPress-1>",
                        lambda event, d=direction: self.start_resize(d, event))
            handle.bind("<B1-Motion>", self._resize_motion)
            handle.bind("<ButtonRelease-1>", self._resize_end)
            self.resize_handles[name] = handle
        self._layout_resize_handles()

    def _layout_resize_handles(self):
        if not self.resize_handles:
            return
        if self.attached and self.u.IsZoomed(self.hwnd):
            for handle in self.resize_handles.values():
                handle.place_forget()
            return
        edge = self.resize_margin
        corner = edge + 4
        positions = {
            "left": dict(x=0, y=corner, width=edge, relheight=1, height=-2 * corner),
            "right": dict(relx=1, x=-edge, y=corner, width=edge, relheight=1, height=-2 * corner),
            "top": dict(x=corner, y=0, relwidth=1, width=-2 * corner, height=edge),
            "bottom": dict(x=corner, rely=1, y=-edge, relwidth=1, width=-2 * corner, height=edge),
            "topleft": dict(x=0, y=0, width=corner, height=corner),
            "topright": dict(relx=1, x=-corner, y=0, width=corner, height=corner),
            "bottomleft": dict(x=0, rely=1, y=-corner, width=corner, height=corner),
            "bottomright": dict(relx=1, x=-corner, rely=1, y=-corner,
                                width=corner, height=corner),
        }
        for name, handle in self.resize_handles.items():
            handle.place(**positions[name])
            handle.lift()

    def start_resize(self, direction, event=None):
        """Begin a manual size drag.

        The native SC_SIZE loop would stop Tk's timer queue for the whole
        drag, so slider/card redraws would freeze until the mouse is released.
        Driving root.geometry() from Tk's own motion events keeps the content
        in step (and still feels native enough at these window sizes).
        """
        if not self.attached or self.u.IsZoomed(self.hwnd):
            return "break"
        if event is None or self.root.grab_current() is not None:
            return "break"
        rect = self.w.RECT()
        self.u.GetWindowRect(self.hwnd, self.c.byref(rect))
        self._resize = (direction, int(event.x_root), int(event.y_root),
                        rect.left, rect.top,
                        max(1, rect.right - rect.left), max(1, rect.bottom - rect.top))
        return "break"

    def _resize_motion(self, event):
        if self._resize is None:
            return "break"
        direction, px, py, x0, y0, w0, h0 = self._resize
        dx, dy = int(event.x_root) - px, int(event.y_root) - py
        min_w, min_h = self._min_size
        min_w = max(200, int(min_w))
        min_h = max(200, int(min_h))
        w, h, x, y = w0, h0, x0, y0
        if direction in (2, 5, 8):
            w = max(min_w, w0 + dx)
        if direction in (1, 4, 7):
            w = max(min_w, w0 - dx)
            x = x0 + (w0 - w)
        if direction in (3, 4, 5):
            h = max(min_h, h0 - dy)
            y = y0 + (h0 - h)
        if direction in (6, 7, 8):
            h = max(min_h, h0 + dy)
        # Coalesce: a full reflow costs ~60 ms here, so applying every queued
        # mouse event would make the window fall further and further behind.
        # Remember only the newest size and let one idle callback apply it.
        self._resize_pending = (w, h, x, y)
        if self._resize_job is None:
            self._resize_job = self.root.after_idle(self._apply_resize)
        return "break"

    def _apply_resize(self):
        self._resize_job = None
        pending, self._resize_pending = self._resize_pending, None
        if pending is None or self._resize is None:
            return
        w, h, x, y = pending
        self._fixed_size = (w, h)
        self.root.geometry("%dx%d+%d+%d" % (w, h, x, y))

    def _resize_end(self, event=None):
        if self._resize_job is not None:
            try:
                self.root.after_cancel(self._resize_job)
            except Exception:
                pass
            self._resize_job = None
        pending, self._resize_pending = self._resize_pending, None
        if pending is not None:
            w, h, x, y = pending
            self._fixed_size = (w, h)
            self.root.geometry("%dx%d+%d+%d" % (w, h, x, y))
        self._resize = None
        if self.attached:
            rect = self.w.RECT()
            self.u.GetWindowRect(self.hwnd, self.c.byref(rect))
            if not self.u.IsZoomed(self.hwnd):
                self._fixed_size = (max(1, rect.right - rect.left),
                                    max(1, rect.bottom - rect.top))
        return "break"

    def start_move(self, event=None):
        """Track a manual window move (no modal loop, double click stays ours)."""
        if not self.attached or self.u.IsZoomed(self.hwnd) or event is None:
            return "break"
        rect = self.w.RECT()
        self.u.GetWindowRect(self.hwnd, self.c.byref(rect))
        self._move = (int(event.x_root) - rect.left, int(event.y_root) - rect.top)
        return "break"

    def move_motion(self, event=None):
        if self._move is None or event is None:
            return "break"
        ox, oy = self._move
        self.u.SetWindowPos(self.hwnd, None,
                            int(event.x_root) - ox, int(event.y_root) - oy, 0, 0,
                            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
        return "break"

    def end_move(self, event=None):
        self._move = None
        return "break"

    def start_drag(self, event=None):
        """Hand the move to Windows so Snap and the native drag loop work."""
        if not self.attached:
            return "break"
        if self._native_moving or self._system_move_pending:
            return "break"
        self._system_move_pending = True
        self.u.ReleaseCapture()
        point = 0 if event is None else (
            ((int(event.x_root) & 0xffff)) | ((int(event.y_root) & 0xffff) << 16))
        if not self.u.PostMessageW(self.hwnd, WM_SYSCOMMAND, SC_DRAGMOVE, point):
            self._system_move_pending = False
        return "break"

    # ------------------------------------------------------------- states
    def is_zoomed(self):
        return bool(self.attached and self.u.IsZoomed(self.hwnd))

    def toggle_maximize(self):
        if not self.attached:
            return
        self.root.state("normal" if self.is_zoomed() else "zoomed")
        self.root.update_idletasks()
        self.sync()
        if self.on_state:
            self.on_state(self.is_zoomed())

    def minimize(self):
        self.root.iconify()

    def close(self):
        if self.on_close:
            self.on_close()

    # -------------------------------------------------------------- sync
    def _schedule_sync(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        if "sync" in self._jobs:
            return
        self._jobs["sync"] = self.root.after(40, self.sync)

    def sync(self):
        job = self._jobs.pop("sync", None)
        if job is not None:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        if not self.attached:
            return
        wrapper = self.u.GetParent(self.root.winfo_id())
        if wrapper and wrapper != self.hwnd:
            if self.u.IsWindow(self.hwnd) and self._old_proc:
                self.set_long(self.hwnd, GWLP_WNDPROC, self.c.c_void_p(self._old_proc))
            self.attached = False
            self._callback = None
            self.attach()
            return
        self.resize_margin = max(6, round(self.root.winfo_fpixels("1i") / 96 * 8))
        try:
            self._min_size = tuple(int(v) for v in self.root.minsize())
        except Exception:
            pass
        self._layout_resize_handles()
        zoomed = self.is_zoomed()
        if zoomed != self._last_zoomed:
            self._last_zoomed = zoomed
            if self.on_state:
                self.on_state(zoomed)

    # ------------------------------------------------------------- proc
    def window_proc(self, hwnd, message, wparam, lparam):
        try:
            if message == WM_ENTERSIZEMOVE:
                self._native_moving = True
                self._system_move_pending = False
            elif message == WM_EXITSIZEMOVE:
                self._native_moving = False
                self._system_move_pending = False
                if not self.u.IsZoomed(hwnd):
                    rect = self.w.RECT()
                    self.u.GetWindowRect(hwnd, self.c.byref(rect))
                    self._fixed_size = (max(1, rect.right - rect.left),
                                        max(1, rect.bottom - rect.top))
            if (message in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK) and
                    (wparam == HTCAPTION or HTLEFT <= wparam <= HTBOTTOMRIGHT)):
                # Windows' own caption/size handler: Snap, animations, modal
                # move/size loop, without a synchronous Tcl round trip.
                result = self.u.DefWindowProcW(hwnd, message, wparam, lparam)
                self._system_move_pending = False
                return result
            if message == WM_NCPAINT:
                return 0
            if message == WM_NCACTIVATE:
                return 1
            if message == WM_NCCALCSIZE and wparam:
                if self.u.IsZoomed(hwnd):
                    info = self._work_area()
                    if info:
                        rect = self.c.cast(lparam, self.c.POINTER(self.w.RECT)).contents
                        rect.left, rect.top = info.rcWork.left, info.rcWork.top
                        rect.right, rect.bottom = info.rcWork.right, info.rcWork.bottom
                return 0
            if message == WM_GETMINMAXINFO:
                result = self.u.CallWindowProcW(self._old_proc, hwnd, message, wparam, lparam)
                limits = self.c.cast(lparam, self.c.POINTER(self.MinMaxInfo)).contents
                # Tk's minimum size includes the (now hidden) frame; after
                # WM_NCCALCSIZE the wrapper is the client, so use it as is.
                # Never call Tk here: this callback can run while Tk is
                # creating its window, and a Tcl re-entry has no GIL.
                min_w, min_h = self._min_size
                if min_w > 1:
                    limits.ptMinTrackSize.x = int(min_w)
                if min_h > 1:
                    limits.ptMinTrackSize.y = int(min_h)
                info = self._work_area()
                if info:
                    limits.ptMaxPosition.x = info.rcWork.left - info.rcMonitor.left
                    limits.ptMaxPosition.y = info.rcWork.top - info.rcMonitor.top
                    limits.ptMaxSize.x = info.rcWork.right - info.rcWork.left
                    limits.ptMaxSize.y = info.rcWork.bottom - info.rcWork.top
                return result
            if message == WM_NCHITTEST:
                x = self.c.c_short(lparam & 0xffff).value
                y = self.c.c_short((lparam >> 16) & 0xffff).value
                rect = self.w.RECT()
                self.u.GetWindowRect(hwnd, self.c.byref(rect))
                edge = self.resize_margin
                left = x < rect.left + edge
                right = x >= rect.right - edge
                top = y < rect.top + edge
                bottom = y >= rect.bottom - edge
                if not self.u.IsZoomed(hwnd):
                    if top and left:
                        return HTTOPLEFT
                    if top and right:
                        return HTTOPRIGHT
                    if bottom and left:
                        return HTBOTTOMLEFT
                    if bottom and right:
                        return HTBOTTOMRIGHT
                    if left:
                        return HTLEFT
                    if right:
                        return HTRIGHT
                    if top:
                        return HTTOP
                    if bottom:
                        return HTBOTTOM
                if self._contains_any(self._excluded, x, y):
                    return HTCLIENT
                if self._contains_any(self._drag_rects, x, y):
                    return HTCAPTION
        except Exception:
            pass
        if self._old_proc:
            return self.u.CallWindowProcW(self._old_proc, hwnd, message, wparam, lparam)
        return self.u.DefWindowProcW(hwnd, message, wparam, lparam)

    @staticmethod
    def _contains_any(rects, x, y):
        return any(r[0] <= x < r[2] and r[1] <= y < r[3] for r in rects)

    def _work_area(self):
        info = self.MonitorInfo()
        info.cbSize = self.c.sizeof(info)
        monitor = self.u.MonitorFromWindow(self.hwnd, 2)
        return info if self.u.GetMonitorInfoW(monitor, self.c.byref(info)) else None

    # ------------------------------------------------------------ detach
    def detach(self):
        if sys.platform != "win32":
            return
        for job in list(self._jobs.values()) + [getattr(self, "_attach_job", None)]:
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except Exception:
                    pass
        self._jobs.clear()
        for handle in self.resize_handles.values():
            try:
                if handle.winfo_exists():
                    handle.destroy()
            except Exception:
                pass
        self.resize_handles.clear()
        if self.attached and self._old_proc and self.u.IsWindow(self.hwnd):
            self.set_long(self.hwnd, GWLP_WNDPROC, self.c.c_void_p(self._old_proc))
        self.attached = False
        for name, (owned, original) in self._geometry_originals.items():
            if getattr(self.root, name, None) is getattr(self, "_geometry_bridge", None):
                if owned:
                    setattr(self.root, name, original)
                else:
                    self.root.__dict__.pop(name, None)
        self._geometry_originals.clear()
