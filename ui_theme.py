# -*- coding: utf-8 -*-
"""Rounded dark UI kit for FootstepBoost.

Visual language borrowed from the NeverwinMenu sources: near-black navy root,
soft 1px borders, 14 px card radius, a single periwinkle accent, thin 4 px
slider tracks with a white dot handle, pill values and compact 20 px switches.
Everything rounded is pre-rendered with Pillow (4x supersampled, pre-blended
against the known backdrop colour) so the corners stay clean in Tk 8.6, which
has no antialiasing of its own.
"""
import tkinter as tk
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageTk

P = dict(
    root="#06080F",
    card="#15151D",
    card2="#1B1B24",
    line="#2E2E38",
    text="#D6D6DB",
    bright="#F2F2F2",
    dim="#BDBDC2",
    faint="#6E7078",
    caption="#7E808C",
    accent="#96A4FF",
    accent_soft="#C9D0FF",
    accent_dim="#3F4680",
    track="#262A33",
    value="#232333",
    ok="#7BD8A0",
    warn="#F2C879",
    err="#FF8A9B",
    danger="#D94F66",
    danger_text="#FFB4C0",
)

FONT = "Microsoft YaHei UI"
FONT_TITLE = "Segoe UI Semibold"

_cache = {}


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def rounded(w, h, r, fill, border=None, bw=1, under=None, ss=4):
    """Rounded rectangle as a PhotoImage, pre-blended over `under`."""
    w, h = max(1, int(round(w))), max(1, int(round(h)))
    key = (w, h, r, fill, border, bw, under, ss)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    big = Image.new("RGBA", (w * ss, h * ss), (_hex(under) + (255,)) if under else (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    box = (0, 0, w * ss - 1, h * ss - 1)
    fc = None
    if fill is not None:
        fc = fill if (isinstance(fill, tuple) and len(fill) == 4) else (_hex(fill) + (255,))
    bc = None
    if border:
        bc = border if (isinstance(border, tuple) and len(border) == 4) else (_hex(border) + (255,))
    d.rounded_rectangle(box, radius=r * ss, fill=fc, outline=bc, width=(bw * ss if bc else 0))
    photo = ImageTk.PhotoImage(big.resize((w, h), Image.LANCZOS))
    _cache[key] = photo
    return photo


def dot(d, fill, under, ss=4):
    """Antialiased filled circle of diameter d."""
    d = max(2, int(round(d)))
    key = ("dot", d, fill, under, ss)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    big = Image.new("RGBA", (d * ss, d * ss), (_hex(under) + (255,)) if under else (0, 0, 0, 0))
    ImageDraw.Draw(big).ellipse((0, 0, d * ss - 1, d * ss - 1), fill=_hex(fill) + (255,))
    photo = ImageTk.PhotoImage(big.resize((d, d), Image.LANCZOS))
    _cache[key] = photo
    return photo


def reset():
    """Drop cached PhotoImages when a new Tk interpreter takes over."""
    _cache.clear()


def measure(text, fnt):
    return tkfont.Font(font=fnt).measure(text)


def lift(color, amount):
    """Lighten (amount > 0) or darken a hex colour by a flat step."""
    r, g, b = _hex(color)
    return "#%02X%02X%02X" % tuple(max(0, min(255, v + amount)) for v in (r, g, b))


class Card(tk.Canvas):
    """Rounded panel with a caption row and a 1 px separator above the body."""

    def __init__(self, master, title, width, bg=P["root"], fill=P["card"], pad=13, r=14):
        super().__init__(master, width=width, height=60, bg=bg, highlightthickness=0, bd=0)
        self._fill, self._pad, self._r, self._bgc = fill, pad, r, bg
        self._body_h = 10
        self._img = self.create_image(0, 0, anchor="nw")
        self._cap = self.create_text(pad, 11, anchor="nw", text=title.upper(),
                                     fill=P["caption"], font=(FONT, 8, "bold"))
        self._sep = self.create_line(pad, 26, width - pad, 26, fill="#24242C")
        self.body = tk.Frame(self, bg=fill, bd=0, highlightthickness=0)
        self._win = self.create_window(pad, 33, window=self.body, anchor="nw",
                                       width=width - 2 * pad)
        self.body.bind("<Configure>", self._on_body)
        self.bind("<Configure>", self._on_resize)

    def _paint(self):
        w = max(60, self.winfo_width())
        h = max(40, self.winfo_height())
        self.itemconfigure(self._img, image=rounded(w, h, self._r, self._fill,
                                                    P["line"], 1, self._bgc))
        self.coords(self._cap, self._pad, 11)
        self.coords(self._sep, self._pad, 26, w - self._pad, 26)
        self.itemconfigure(self._win, width=w - 2 * self._pad)

    def _on_resize(self, e):
        self._paint()

    def _on_body(self, e):
        need = 33 + e.height + self._pad
        if abs(need - int(self.cget("height"))) > 0:
            self.configure(height=need)
        self._paint()


class BrandBadge(tk.Canvas):
    """38 px rounded mark with accent halo, 'FB' in white."""

    S = 40

    def __init__(self, master, bg=P["root"]):
        super().__init__(master, width=self.S, height=self.S, bg=bg, highlightthickness=0, bd=0)
        s = self.S
        self.create_image(0, 0, anchor="nw", image=rounded(s, s, 11, "#0C0C14", None, 0, bg))
        for i, a in ((3, "#101223"), (2, "#131628"), (1, "#171B31")):
            self.create_image(0, 0, anchor="nw",
                              image=rounded(s, s, 11, None, a, 1, bg))
        self.create_image(0, 0, anchor="nw", image=rounded(s, s, 11, "#0B0B12", "#8B97E8", 1, bg))
        self.create_text(s / 2, s / 2 - 1, text="FB", fill="#FFFFFF", font=(FONT_TITLE, 12))


class StatusPill(tk.Canvas):
    """Rounded status badge: coloured dot + label. Doubles as `dot` for the app."""

    H = 26

    def __init__(self, master, bg=P["root"], width=96):
        super().__init__(master, width=width, height=self.H, bg=bg, highlightthickness=0, bd=0)
        self._pw, self._bg, self._text, self._col, self._dot = width, bg, "未运行", P["dim"], P["faint"]
        self._bgimg = self.create_image(0, 0, anchor="nw")
        self._dotimg = self.create_image(15, self.H / 2, anchor="center")
        self._txt = self.create_text(26, self.H / 2, anchor="w", text=self._text, fill=self._col,
                                     font=(FONT, 8))
        self._paint()

    def _paint(self):
        self.itemconfigure(self._bgimg, image=rounded(self._pw, self.H, self.H // 2, "#12131B",
                                                      "#2A2A33", 1, self._bg))
        self.itemconfigure(self._dotimg, image=dot(7, self._dot, "#12131B"))
        self.itemconfigure(self._txt, text=self._text, fill=self._col)

    def configure(self, text=None, fg=None, **kw):
        if text is not None:
            self._text = text
        if fg is not None:
            self._col = fg
        self._paint()
        return super().configure(**kw)

    def itemconfigure(self, tag, fill=None, **kw):
        if tag == "dot" and fill is not None:
            self._dot = fill
            self._paint()
            return None
        return super().itemconfigure(tag, **kw)


class PillButton(tk.Canvas):
    """Full-width action button; `configure(text=, bg=)` keeps Label-style callers."""

    def __init__(self, master, text, bg=P["root"], fill="#171724", fg="#C9D0FF",
                 border="#5A63A8", height=46, r=10, font_size=10):
        super().__init__(master, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._text, self._fill, self._fg, self._border = text, fill, fg, border
        self._h, self._r, self._fs = height, r, font_size
        self._bgc = bg
        self._img = self.create_image(0, 0, anchor="nw")
        self._txt = self.create_text(0, 0, text=text, fill=fg, font=(FONT, font_size, "bold"))
        self._hover = False
        self.bind("<Configure>", lambda e: self._paint())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self._paint()

    def _paint(self):
        w = max(80, self.winfo_width())
        fill = lift(self._fill, 10) if self._hover else self._fill
        self.itemconfigure(self._img, image=rounded(w, self._h, self._r, fill,
                                                    self._border, 1, self._bgc))
        self.coords(self._txt, w / 2, self._h / 2 + 1)
        self.itemconfigure(self._txt, text=self._text, fill=self._fg)

    def _on_enter(self, e):
        self._hover = True
        self._paint()

    def _on_leave(self, e):
        self._hover = False
        self._paint()

    def configure(self, text=None, bg=None, fg=None, border=None, **kw):
        if text is not None:
            self._text = text
        if bg is not None:
            self._fill = bg
        if fg is not None:
            self._fg = fg
        if border is not None:
            self._border = border
        self._paint()
        return super().configure(**kw)


class Segmented(tk.Canvas):
    """Chip row. Same API as the old frame-of-labels version."""

    H = 28

    def __init__(self, master, items, value, on_change=None, bg=P["card"], padx=11,
                 height=30, font_size=9, gap=8):
        super().__init__(master, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._items = list(items)
        self.value = value
        self.on_change = on_change
        self._bg, self._padx, self._fs, self._gap = bg, padx, font_size, gap
        self._hit = []
        self._photos = {}
        self.bind("<Button-1>", self._click)
        self.bind("<Configure>", lambda e: self._redraw())
        self._redraw()

    def _w_of(self, label):
        return measure(label, (FONT, self._fs)) + self._padx * 2

    def _redraw(self):
        self.delete("all")
        self._hit = []
        x, y, h = 0, 2, self.H - 4
        for key, label in self._items:
            w = self._w_of(label)
            on = key == self.value
            fill = "#25274A" if on else "#1A1A24"
            border = "#646ED4" if on else "#2A2A33"
            img = rounded(w, h, 7, fill, border, 1, self._bg)
            self._photos[(key, on, w)] = img
            self.create_image(x, y, anchor="nw", image=img)
            self.create_text(x + w / 2, y + h / 2 + 1, text=label,
                             fill=(P["accent_soft"] if on else P["dim"]), font=(FONT, self._fs))
            self._hit.append((x, x + w, key))
            x += w + self._gap
        self.configure(width=max(1, x - self._gap))

    def _click(self, e):
        for x0, x1, key in self._hit:
            if x0 <= e.x <= x1:
                if key != self.value:
                    self.select(key)
                return
            if e.x < x0:
                break

    def select(self, key, notify=True):
        self.value = key
        self._redraw()
        if notify and self.on_change:
            self.on_change(key)


class ControlRow(tk.Canvas):
    """One parameter row: caption, thin track, white dot, pill value."""

    H = 29

    def __init__(self, master, label, vmin, vmax, value, step=0.1, fmt="%+.1f dB",
                 width=460, on_change=None, value_w=60, bg=P["card"], label_w=0):
        super().__init__(master, height=self.H, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.label, self.vmin, self.vmax, self.step = label, float(vmin), float(vmax), step
        self.fmt, self.value, self.on_change = fmt, float(value), on_change
        self._vw, self._bg = value_w, bg
        self._drag = False
        self._lw = max(label_w, measure(label, (FONT, 9)))
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Configure>", lambda e: self._redraw())

    # geometry -------------------------------------------------------
    def _track(self):
        w = max(120, self.winfo_width())
        x0 = self._lw + 16
        x1 = w - self._vw - 14
        return x0, max(x0 + 10, x1)

    def _x_for(self, v):
        x0, x1 = self._track()
        f = (v - self.vmin) / (self.vmax - self.vmin) if self.vmax > self.vmin else 0
        return x0 + max(0.0, min(1.0, f)) * (x1 - x0)

    def _v_for(self, x):
        x0, x1 = self._track()
        f = max(0.0, min(1.0, (x - x0) / max(1, x1 - x0)))
        v = self.vmin + f * (self.vmax - self.vmin)
        return round(v / self.step) * self.step

    def text(self):
        if self.fmt == "%d%%":
            return "%d%%" % int(round(self.value * 100))
        out = self.fmt % self.value
        return out[1:] if out.startswith("-0.0") else out

    # drawing --------------------------------------------------------
    def _redraw(self):
        self.delete("all")
        w = max(120, self.winfo_width())
        mid = self.H // 2
        self.create_text(0, mid, anchor="w", text=self.label, fill=P["dim"], font=(FONT, 9))
        # value pill
        px = w - self._vw
        self._pill = rounded(self._vw, 24, 5, P["value"], None, 0, self._bg)
        self.create_image(px, mid - 12, anchor="nw", image=self._pill)
        self.create_text(px + self._vw / 2, mid, text=self.text(), fill=P["bright"],
                         font=(FONT, 9, "bold"))
        x0, x1 = self._track()
        # track
        self.create_rectangle(x0, mid - 2, x1, mid + 2, fill=P["track"], width=0)
        kx = self._x_for(self.value)
        if kx > x0:
            self.create_rectangle(x0, mid - 2, kx, mid + 2, fill=P["accent"], width=0)
        self._knob = dot(13, "#FFFFFF", P["accent"] if kx > x0 + 1 else P["track"])
        self.create_image(kx, mid, anchor="center", image=self._knob)

    # interaction -----------------------------------------------------
    def _press(self, e):
        self._drag = True
        self._apply(e.x)

    def _move(self, e):
        if self._drag:
            self._apply(e.x)

    def _release(self, e):
        self._drag = False

    def _wheel(self, e):
        v = self.value + (self.step if e.delta > 0 else -self.step)
        v = max(self.vmin, min(self.vmax, round(v / self.step) * self.step))
        if v != self.value:
            self.value = v
            self._redraw()
            if self.on_change:
                self.on_change(v)

    def _apply(self, x):
        v = self._v_for(x)
        if abs(v - self.value) < 1e-9:
            return
        self.value = v
        self._redraw()
        if self.on_change:
            self.on_change(v)

    def set_value(self, v):
        self.value = float(v)
        self._redraw()


class Switch(tk.Canvas):
    """20 px pill switch with a white knob; BooleanVar-compatible get()/set()."""

    W, H = 36, 20

    def __init__(self, master, value=False, command=None, bg=P["card"]):
        super().__init__(master, width=self.W, height=self.H, bg=bg, highlightthickness=0,
                         bd=0, cursor="hand2")
        self._on = bool(value)
        self._cmd = command
        self._bg = bg
        self._img = self.create_image(0, 0, anchor="nw")
        self._knob = self.create_image(0, 0, anchor="nw")
        self.bind("<Button-1>", self._toggle)
        self._paint()

    def _paint(self):
        self.itemconfigure(self._img,
                           image=rounded(self.W, self.H, self.H // 2,
                                         P["accent"] if self._on else "#0B0E15",
                                         P["accent"] if self._on else "#3A3A44", 1, self._bg))
        kx = (self.W - 14 - 3) if self._on else 3
        self.itemconfigure(self._knob, image=dot(14, "#FFFFFF",
                                                 P["accent"] if self._on else "#0B0E15"))
        self.coords(self._knob, kx, 3)

    def _toggle(self, e=None):
        self._on = not self._on
        self._paint()
        if self._cmd:
            self._cmd()

    def get(self):
        return self._on

    def set(self, v):
        self._on = bool(v)
        self._paint()


class Meter(tk.Canvas):
    """Input/output level: label, 4 px track, accent fill, peak tick."""

    H = 22

    def __init__(self, master, label, color, width=460, bg=P["card"]):
        super().__init__(master, height=self.H, bg=bg, highlightthickness=0, bd=0, width=width)
        self._label, self._color, self._bg = label, color, bg
        self._mw = width
        self.level = 0.0
        self.peak = 0.0

    def tick(self, rms):
        import math
        db = 20 * math.log10(max(rms, 1e-6))
        frac = max(0.0, min(1.0, (db + 60) / 60))
        self.level = self.level * 0.75 + frac * 0.25
        self.peak = max(self.peak * 0.94, self.level)
        self.delete("all")
        w = max(120, self.winfo_width())
        mid = self.H // 2
        self.create_text(0, mid, anchor="w", text=self._label, fill=P["faint"], font=(FONT, 8))
        x0, x1 = 46, w - 2
        self.create_rectangle(x0, mid - 2, x1, mid + 2, fill=P["track"], width=0)
        if self.level > 0.005:
            self.create_rectangle(x0, mid - 2, x0 + int((x1 - x0) * self.level), mid + 2,
                                  fill=self._color, width=0)
        px = x0 + int((x1 - x0) * self.peak)
        if px > x0 + 2:
            self.create_line(px, mid - 5, px, mid + 5, fill=P["bright"], width=1)
