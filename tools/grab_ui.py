# -*- coding: utf-8 -*-
"""Start the app, capture its window with PrintWindow, save docs/preview.png."""
import ctypes, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ctypes import wintypes
from PIL import Image
import app as A

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

PW_RENDERFULLCONTENT = 2


def capture(hwnd, path):
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    hdc = user32.GetWindowDC(hwnd)
    mfc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mfc, bmp)
    ok = user32.PrintWindow(hwnd, mfc, PW_RENDERFULLCONTENT)
    buf = ctypes.create_string_buffer(w * h * 4)
    class BMI(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                    ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]
    bmi = BMI()
    bmi.biSize = ctypes.sizeof(BMI)
    bmi.biWidth = w
    bmi.biHeight = -h
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = 0
    gdi32.GetDIBits(mfc, bmp, 0, h, buf, ctypes.byref(bmi), 0)
    img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
    img.save(path)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mfc)
    user32.ReleaseDC(hwnd, hdc)
    print("saved", path, img.size, "printwindow ok=", ok)


class Cap(A.App):
    def __init__(self):
        super().__init__()
        self.root.after(1200, self._go)

    def _go(self):
        try:
            self.seg.select("test")
            self.toggle_run()
            self.root.after(2500, self._snap)
        except Exception as e:
            print("err", e)
            self.root.destroy()

    def _snap(self):
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "preview.png")
        try:
            capture(hwnd, out)
        finally:
            try:
                self.engine.stop()
            except Exception:
                pass
            self.root.after(300, self.root.destroy)


if __name__ == "__main__":
    # the app saves its sliders on close; never let a screenshot overwrite the
    # user's own tuning
    cfg = os.path.join(os.environ.get("APPDATA", ""), "FootstepBoost", "config.json")
    backup = None
    if os.path.exists(cfg):
        with open(cfg, encoding="utf-8") as f:
            backup = f.read()
    try:
        a = Cap()
        a.root.mainloop()
    finally:
        if backup is not None:
            with open(cfg, "w", encoding="utf-8") as f:
                f.write(backup)
            print("config restored")
