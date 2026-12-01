# -*- coding: utf-8 -*-
"""Rounded dark UI kit for FootstepBoost — v3.4 "instrument" pass.

Compared with the first NeverwinMenu-derived skin this version adds:
  * soft drop shadows and a 1 px top highlight under every card
  * a hero header with an accent aura, version chip and built-in status pill
  * gradient primary button with play / stop glyphs and press feedback
  * sliders with a rounded track, glossy fill, halo knob and stateful value pill
  * level meters with dB read-outs, peak hold and a clip dot
  * a three-cell stat strip (latency / CPU / buffer) in tabular figures
  * a dark rounded select field instead of a bare ttk combobox

All rounded shapes are pre-rendered with Pillow (supersampled, pre-blended
against the known backdrop) because Tk 8.6 cannot antialias its own primitives.
"""
import math
import tkinter as tk
from tkinter import font as tkfont, ttk

from PIL import Image, ImageDraw, ImageFilter, ImageTk

P = dict(
    root="#05070D",
    card="#15161F",
    card2="#1B1D27",
    line="#2B2D3A",
    text="#D9DAE1",
    bright="#F4F5F9",
    dim="#B4B6C3",
    faint="#747786",
    caption="#8E91A1",
    accent="#93A2FF",
    accent_soft="#CDD4FF",
    accent_dim="#3C4380",
    track="#232530",
    value="#1A1B24",
    ok="#79DCA4",
    warn="#F2C97D",
    err="#FF8F9F",
    danger="#D94F66",
    danger_text="#FFB4C0",
    num="#E7E8EF",
)

FONT = "Microsoft YaHei UI"
FONT_NUM = "Consolas"
FONT_TITLE = "Segoe UI Semibold"

_cache = {}
_font_cache = {}


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _rgba(c):
    if isinstance(c, tuple):
        return c if len(c) == 4 else c + (255,)
    return _hex(c) + (255,)


def lift(color, amount):
    """Lighten (amount > 0) or darken a hex colour by a flat step."""
    r, g, b = _hex(color)
    return "#%02X%02X%02X" % tuple(max(0, min(255, v + amount)) for v in (r, g, b))


def reset():
    """Drop cached PhotoImages when a new Tk interpreter takes over."""
    _cache.clear()
    _font_cache.clear()


def _font(spec):
    key = tuple(spec) if isinstance(spec, (tuple, list)) else spec
    f = _font_cache.get(key)
    if f is None:
        f = tkfont.Font(font=spec)
        _font_cache[key] = f
    return f


def measure(text, fnt):
    return _font(fnt).measure(text)


def rounded(w, h, r, fill, border=None, bw=1, under=None, ss=4):
    """Rounded rectangle as a PhotoImage, pre-blended over `under`."""
    w, h = max(1, int(round(w))), max(1, int(round(h)))
    key = ("rr", w, h, r, fill, border, bw, under, ss)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    big = Image.new("RGBA", (w * ss, h * ss), _rgba(under) if under else (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    box = (0, 0, w * ss - 1, h * ss - 1)
    fc = _rgba(fill) if fill else None
    bc = _rgba(border) if border else None
    d.rounded_rectangle(box, radius=r * ss, fill=fc, outline=bc, width=(bw * ss if bc else 0))
    photo = ImageTk.PhotoImage(big.resize((w, h), Image.LANCZOS))
    _cache[key] = photo
    return photo


def vgrad(w, h, r, top, bottom, border=None, under=None, ss=3):
    """Vertically graded rounded rectangle (used by buttons and switches)."""
    w, h = max(1, int(round(w))), max(1, int(round(h)))
    key = ("vg", w, h, r, top, bottom, border, under, ss)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    W, H = w * ss, h * ss
    t, b = _hex(top), _hex(bottom)
    strip = Image.new("RGBA", (1, H))
    strip.putdata([(int(t[0] + (b[0] - t[0]) * y / max(1, H - 1)),
                    int(t[1] + (b[1] - t[1]) * y / max(1, H - 1)),
                    int(t[2] + (b[2] - t[2]) * y / max(1, H - 1)), 255) for y in range(H)])
    strip = strip.resize((W, H))
    mask = Image.new("L", (W, H), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, H - 1), radius=r * ss, fill=255)
    out = Image.new("RGBA", (W, H), _rgba(under) if under else (0, 0, 0, 0))
    out.paste(strip, (0, 0), mask)
    if border:
        ImageDraw.Draw(out).rounded_rectangle((0, 0, W - 1, H - 1), radius=r * ss,
                                              outline=_rgba(border), width=max(1, ss))
    photo = ImageTk.PhotoImage(out.resize((w, h), Image.LANCZOS))
    _cache[key] = photo
    return photo


def dot(d, fill, under, ss=4, glow=None):
    """Antialiased filled circle of diameter d, optional halo of accent colour."""
    d = max(2, int(round(d)))
    key = ("dot", d, fill, under, ss, glow)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    big = Image.new("RGBA", (d * ss, d * ss), _rgba(under) if under else (0, 0, 0, 0))
    dr = ImageDraw.Draw(big)
    if glow:
        dr.ellipse((0, 0, d * ss - 1, d * ss - 1), fill=_rgba((*_hex(glow), 70)))
    inset = int(d * ss * 0.17) if glow else 0
    dr.ellipse((inset, inset, d * ss - 1 - inset, d * ss - 1 - inset), fill=_rgba(fill))
    photo = ImageTk.PhotoImage(big.resize((d, d), Image.LANCZOS))
    _cache[key] = photo
    return photo


def knob(d=18):
    """White core, periwinkle ring, faint outer glow."""
    d = max(8, int(round(d)))
    key = ("knob", d)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    ss = 4
    big = Image.new("RGBA", (d * ss, d * ss), (0, 0, 0, 0))
    dr = ImageDraw.Draw(big)
    dr.ellipse((0, 0, d * ss - 1, d * ss - 1), fill=_rgba((*_hex(P["accent"]), 60)))
    dr.ellipse((2 * ss, 2 * ss, d * ss - 1 - 2 * ss, d * ss - 1 - 2 * ss),
               fill=_rgba(P["accent"]))
    dr.ellipse((5 * ss, 5 * ss, d * ss - 1 - 5 * ss, d * ss - 1 - 5 * ss),
               fill=(255, 255, 255, 255))
    photo = ImageTk.PhotoImage(big.resize((d, d), Image.LANCZOS))
    _cache[key] = photo
    return photo


def _rounded_points(x0, y0, x1, y1, r, steps=6):
    """Point list for a rounded rectangle, dense enough to skip smoothing."""
    r = max(0.0, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = []
    corners = ((x1 - r, y0 + r, 270), (x1 - r, y1 - r, 0),
               (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180))
    for cx, cy, start in corners:
        for i in range(steps + 1):
            a = math.radians(start + 90.0 * i / steps)
            pts.extend((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def aura(w, h, color, under, alpha=52):
    """Soft radial glow for the header, pre-blended over the window colour."""
    w, h = max(1, int(w)), max(1, int(h))
    key = ("aura", w, h, color, under, alpha)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    ss = 2
    img = Image.new("RGBA", (w * ss, h * ss), _rgba(under))
    lay = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    d.ellipse((-40 * ss, -60 * ss, 210 * ss, 150 * ss), fill=_rgba((*_hex(color), alpha)))
    lay = lay.filter(ImageFilter.GaussianBlur(34 * ss))
    img = Image.alpha_composite(img, lay).convert("RGB")
    photo = ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS))
    _cache[key] = photo
    return photo


# --------------------------------------------------------------------- card
class Card(tk.Canvas):
    """Rounded panel: accent tick + caption on the left, technical note right."""

    SHADOW = 8
    BODY_Y = 31

    def __init__(self, master, title, width, bg=P["root"], fill=P["card"], pad=15,
                 r=14, note=""):
        super().__init__(master, width=width, height=60 + self.SHADOW, bg=bg,
                         highlightthickness=0, bd=0)
        self._fill, self._pad, self._r, self._bgc = fill, pad, r, bg
        self._body_h = 10
        self._shadow = self.create_polygon(0, 0, 0, 0, fill="#030409", outline="")
        self._plate = self.create_polygon(0, 0, 0, 0, fill=fill, outline=P["line"], width=1)
        self._bar = self.create_rectangle(pad, 9, pad + 3, 22, fill=P["accent"], width=0)
        self._cap = self.create_text(pad + 11, 7, anchor="nw", text=title,
                                     fill=P["caption"], font=(FONT, 9, "bold"))
        self._note = self.create_text(width - pad, 13, anchor="e", text=note,
                                      fill="#5E6170", font=(FONT_NUM, 7))
        self._sep = self.create_line(pad, 26, width - pad, 26, fill="#21232D")
        self.body = tk.Frame(self, bg=fill, bd=0, highlightthickness=0)
        self._body_w = width - 2 * pad
        self._win = self.create_window(pad, self.BODY_Y, window=self.body, anchor="nw",
                                       width=self._body_w)
        self.body.bind("<Configure>", self._on_body)
        self.bind("<Configure>", self._on_resize)
        self._paint_job = None
        self._refit_job = None

    def _redraw(self):
        """Native rounded plate; cheap enough to follow every resize event."""
        w = max(60, self.winfo_width())
        h = max(60, self.winfo_height())
        ph = h - self.SHADOW
        self.coords(self._shadow, *_rounded_points(2, 4, w - 3, ph + 2, self._r))
        self.coords(self._plate, *_rounded_points(0, 0, w - 1, ph - 1, self._r))
        self.coords(self._bar, self._pad, 9, self._pad + 3, 22)
        self.coords(self._cap, self._pad + 11, 7)
        self.coords(self._note, w - self._pad, 13)
        self.coords(self._sep, self._pad, 26, w - self._pad, 26)
        body_w = w - 2 * self._pad
        if body_w != self._body_w:
            # each itemconfigure(width=...) re-lays out every widget in the
            # card, and a single drag step fires <Configure> several times;
            # only touch the body when its width really changed
            self._body_w = body_w
            self.itemconfigure(self._win, width=body_w)

    def _on_resize(self, e):
        # the plate is a handful of polygon points now, cheap enough to follow
        # every native resize step instead of waiting for idle (which starves
        # while the mouse is held down)
        self._redraw()

    def _on_body(self, e):
        self._body_h = max(1, e.height)
        # a width change fires this many times in a row; fitting the height
        # on every pass is what costs the most, so always let the burst settle
        self._schedule()
        self._refit_later()

    def _apply_fit(self):
        need = self.BODY_Y + self._body_h + 9 + self.SHADOW
        if abs(need - int(self.cget("height"))) > 0:
            self.configure(height=need)
        self._schedule()

    def _refit_later(self):
        # arm once per burst: re-arming on every body <Configure> costs more
        # than the fit itself
        if self._refit_job is None:
            self._refit_job = self.after(220, self._refit_now)

    def _refit_now(self):
        self._refit_job = None
        try:
            if getattr(self.winfo_toplevel(), "_resizing", False):
                self._refit_job = self.after(200, self._refit_now)
                return
            self._apply_fit()
        except tk.TclError:
            pass

    def _schedule(self):
        # one refresh per idle cycle: a width change re-enters <Configure>
        # several times, and repainting on every pass is what made dragging
        # feel heavy
        if self._paint_job is None:
            self._paint_job = self.after_idle(self._refresh)

    def _refresh(self):
        self._paint_job = None
        try:
            self._redraw()
        except tk.TclError:
            pass


# --------------------------------------------------------------------- hero
class Hero(tk.Canvas):
    """Brand block and title bar: logo, title, status pill, window buttons.

    The native caption is hidden by window_chrome, so this widget doubles as
    the drag area.  The three caption buttons are drawn as canvas items and
    keep the same footprint as the Windows 11 caption buttons.
    """

    H = 54
    BTN_W = 36
    BTN_H = 30
    BTN_TOP = 12
    BTN_AREA = BTN_W * 3
    PILL_GAP = 8

    def __init__(self, master, width, bg=P["root"]):
        super().__init__(master, width=width, height=self.H, bg=bg,
                         highlightthickness=0, bd=0)
        self._bg = bg
        self._width = width
        self.on_minimize = None
        self.on_maximize = None
        self.on_close = None
        self._maxed = False
        self._hover_btn = None
        self.create_image(0, 0, anchor="nw", image=aura(260, self.H, "#8FA0FF", bg, 60))
        self.create_image(0, 6, anchor="nw",
                          image=vgrad(42, 42, 11, "#272B4A", "#171A2B", "#46507E", bg))
        self.create_text(21, 27, text="声", fill="#E9ECFF", font=(FONT_TITLE, 14))
        self._title = self.create_text(56, 15, anchor="nw", text="PUBG脚步声增强",
                                       fill=P["bright"], font=(FONT_TITLE, 17))
        self._pill_w = 104
        self._px = max(180, width - self.BTN_AREA - self.PILL_GAP - self._pill_w)
        self._pill = self.create_image(self._px, 14, anchor="nw",
                                       image=rounded(self._pill_w, 26, 13, "#101219", "#2A2C38", 1, bg))
        self._dot = self.create_image(0, 0, anchor="center",
                                      image=dot(7, P["faint"], "#101219"))
        self._txt = self.create_text(0, 0, anchor="w", text="未运行",
                                     fill=P["dim"], font=(FONT, 8))
        self._state_text, self._state_fg, self._state_dot = "未运行", P["dim"], P["faint"]
        self.bind("<Configure>", self._on_resize)
        self.set_state("未运行", P["dim"], P["faint"])
        self._init_buttons()

    # ------------------------------------------------------- caption buttons
    def _init_buttons(self):
        self._btn_rects = {}
        for name in ("min", "max", "close"):
            tag = "wb_" + name
            rect = self.create_rectangle(0, 0, 0, 0, fill=self._bg, outline="",
                                         tags=(tag, "wb"))
            self._btn_rects[name] = rect
            self.tag_bind(tag, "<Enter>", lambda e, n=name: self._hover(n, True))
            self.tag_bind(tag, "<Leave>", lambda e, n=name: self._hover(n, False))
            self.tag_bind(tag, "<Button-1>", lambda e, n=name: self._click(n))
        self._layout_buttons()

    def _layout_buttons(self):
        if not getattr(self, "_btn_rects", None):
            return
        width = self.winfo_width()
        if width <= 1:
            width = self._width
        x0 = width - self.BTN_AREA
        for i, name in enumerate(("min", "max", "close")):
            x = x0 + i * self.BTN_W
            self.coords(self._btn_rects[name], x + 2, self.BTN_TOP,
                        x + self.BTN_W - 2, self.BTN_TOP + self.BTN_H)
            self._draw_glyph(name, x + self.BTN_W / 2, self.BTN_TOP + self.BTN_H / 2)

    def _glyph_color(self, name):
        if self._hover_btn == name:
            return "#FFFFFF" if name == "close" else "#EDEFF8"
        return "#A9ACBB"

    def _draw_glyph(self, name, cx, cy):
        self.delete("wbg_" + name)
        color = self._glyph_color(name)
        tags = ("wb_" + name, "wbg_" + name, "wb")
        if name == "min":
            self.create_line(cx - 5, cy, cx + 5, cy, fill=color, width=1, tags=tags)
        elif name == "close":
            self.create_line(cx - 5, cy - 5, cx + 5, cy + 5, fill=color, width=1, tags=tags)
            self.create_line(cx - 5, cy + 5, cx + 5, cy - 5, fill=color, width=1, tags=tags)
        elif self._maxed:
            self.create_rectangle(cx - 5, cy - 3, cx + 3, cy + 5, outline=color,
                                  width=1, tags=tags)
            self.create_line(cx - 3, cy - 5, cx + 5, cy - 5, cx + 5, cy + 3,
                             fill=color, width=1, tags=tags)
        else:
            self.create_rectangle(cx - 5, cy - 5, cx + 5, cy + 5, outline=color,
                                  width=1, tags=tags)

    def _hover(self, name, on):
        if on:
            self._hover_btn = name
            self.configure(cursor="hand2")
        elif self._hover_btn == name:
            self._hover_btn = None
            self.configure(cursor="")
        hovered = self._hover_btn == name
        if name == "close" and hovered:
            self.itemconfigure(self._btn_rects[name], fill="#C42B1C")
        elif hovered:
            self.itemconfigure(self._btn_rects[name], fill="#1E2029")
        else:
            self.itemconfigure(self._btn_rects[name], fill=self._bg)
        self._paint_glyph(name)

    def _paint_glyph(self, name):
        color = self._glyph_color(name)
        for item in self.find_withtag("wbg_" + name):
            if self.type(item) == "rectangle":
                self.itemconfigure(item, outline=color)
            else:
                self.itemconfigure(item, fill=color)

    def _click(self, name):
        cb = {"min": self.on_minimize, "max": self.on_maximize,
              "close": self.on_close}.get(name)
        if cb is not None:
            cb()
        return "break"

    def set_maximized(self, flag):
        flag = bool(flag)
        if flag != self._maxed:
            self._maxed = flag
            self._layout_buttons()

    # ------------------------------------------------------------- layout
    def _on_resize(self, e):
        """Keep the status pill and caption buttons glued to the right edge."""
        px = max(180, e.width - self.BTN_AREA - self.PILL_GAP - self._pill_w)
        if abs(px - self._px) > 1:
            self._px = px
            self.coords(self._pill, self._px, 14)
            self.set_state(self._state_text, self._state_fg, self._state_dot)
        self._layout_buttons()

    def set_state(self, text, fg, dot_color=None):
        self._state_text, self._state_fg, self._state_dot = text, fg, dot_color or fg
        tw = measure(text, (FONT, 8))
        group = 7 + 8 + tw
        left = self._px + (self._pill_w - group) / 2
        self.coords(self._dot, left + 3.5, 27)
        self.coords(self._txt, left + 15, 27)
        self.itemconfigure(self._txt, text=text, fill=fg)
        self.itemconfigure(self._dot, image=dot(7, dot_color or fg, "#101219"))


# --------------------------------------------------------------------- buttons
class PillButton(tk.Canvas):
    """Gradient action button with a play / stop glyph."""

    def __init__(self, master, text, bg=P["root"], fill="#7684E8", fg="#0A0C14",
                 border="#98A5FF", height=46, r=11, font_size=10):
        super().__init__(master, height=height, bg=bg, highlightthickness=0, bd=0,
                         cursor="hand2")
        self._text, self._fill, self._fg, self._border = text, fill, fg, border
        self._h, self._r, self._fs, self._bgc = height, r, font_size, bg
        self._hover = False
        self._pressed = False
        self.bind("<Configure>", lambda e: self._paint())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._paint()

    def _paint(self):
        w = max(80, self.winfo_width())
        fill = self._fill
        if self._pressed:
            fill = lift(fill, -10)
        elif self._hover:
            fill = lift(fill, 10)
        self.delete("all")
        self.create_image(0, 0, anchor="nw",
                          image=vgrad(w, self._h, self._r, lift(fill, 18), fill,
                                      self._border, self._bgc))
        icon = None
        if "停止" in self._text:
            icon = "stop"
        elif "开始" in self._text:
            icon = "play"
        tw = measure(self._text, (FONT, self._fs, "bold"))
        total = tw + (22 if icon else 0)
        x = (w - total) / 2
        if icon == "play":
            self.create_polygon(x, self._h / 2 - 6, x, self._h / 2 + 6, x + 9, self._h / 2,
                                fill=self._fg, outline="")
            x += 13
        elif icon == "stop":
            self.create_rectangle(x + 2, self._h / 2 - 4, x + 9, self._h / 2 + 4,
                                  fill=self._fg, outline="")
            x += 13
        self.create_text(x, self._h / 2 + 1, anchor="w", text=self._text,
                         fill=self._fg, font=(FONT, self._fs, "bold"))

    def _on_enter(self, e):
        self._hover = True
        self._paint()

    def _on_leave(self, e):
        self._hover = self._pressed = False
        self._paint()

    def _on_press(self, e):
        self._pressed = True
        self._paint()

    def _on_release(self, e):
        self._pressed = False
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


class ChipButton(tk.Canvas):
    """Small rounded ghost / accent chip used for secondary actions."""

    H = 26

    def __init__(self, master, text, bg=P["card"], accent=False, fg=None, pad=11):
        super().__init__(master, height=self.H, bg=bg, highlightthickness=0, bd=0,
                         cursor="hand2")
        self._text, self._bgc, self._pad = text, bg, pad
        self._accent = accent
        self._enabled = True
        self._fg = fg or (P["accent_soft"] if accent else P["dim"])
        self._hover = False
        self._line = self.create_image(0, 0, anchor="nw")
        self._txt = self.create_text(0, 0, text=text, fill=self._fg, font=(FONT, 8))
        self.bind("<Configure>", lambda e: self._paint())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self._sync_width()

    def _sync_width(self):
        self.configure(width=measure(self._text, (FONT, 8)) + self._pad * 2)

    def _paint(self):
        w = max(20, self.winfo_width())
        if not self._enabled:
            fill, border, fg = "#14161F", "#212330", "#4B4E5D"
        elif self._accent:
            fill = "#20243F" if not self._hover else "#272C4C"
            border = "#4E57A8" if not self._hover else "#6672D6"
            fg = self._fg
        else:
            fill = "#171922" if not self._hover else "#1E202B"
            border = "#2B2D3A" if not self._hover else "#3B3E52"
            fg = self._fg
        self.itemconfigure(self._line, image=rounded(w, self.H, 13, fill, border, 1, self._bgc))
        self.itemconfigure(self._txt, fill=fg)
        self.coords(self._txt, w / 2, self.H / 2 + 1)

    def _enter(self, e):
        if self._enabled:
            self._hover = True
            self._paint()

    def _leave(self, e):
        self._hover = False
        self._paint()

    def set_enabled(self, on):
        self._enabled = bool(on)
        try:
            self.configure(cursor="hand2" if self._enabled else "arrow")
        except Exception:
            pass
        self._paint()

    def set_accent(self, on):
        self._accent = bool(on)
        self._paint()

    def configure(self, text=None, fg=None, **kw):
        if text is not None:
            self._text = text
            self._sync_width()
        if fg is not None:
            self._fg = fg
        self.itemconfigure(self._txt, text=self._text, fill=self._fg)
        self._paint()
        return super().configure(**kw)

    def bind_click(self, fn):
        self.bind("<Button-1>", lambda e: fn() if self._enabled else None)


# --------------------------------------------------------------------- chips
class Segmented(tk.Canvas):
    """Chip row with hover feedback and a filled active state."""

    H = 30

    def __init__(self, master, items, value, on_change=None, bg=P["card"], padx=11,
                 height=30, font_size=9, gap=7):
        super().__init__(master, height=height, bg=bg, highlightthickness=0, bd=0,
                         cursor="hand2")
        self._items = list(items)
        self.value = value
        self.on_change = on_change
        self._bg, self._padx, self._fs, self._gap = bg, padx, font_size, gap
        self._hit = []
        self._hover = None
        self._enabled = True
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", self._leave)
        self._redraw_job = None
        self.bind("<Configure>", self._queue_redraw)
        self._redraw()

    def _queue_redraw(self, e=None):
        if self._redraw_job is not None:
            try:
                self.after_cancel(self._redraw_job)
            except Exception:
                pass
        self._redraw_job = self.after(40, self._redraw_now)

    def _redraw_now(self):
        self._redraw_job = None
        try:
            self._redraw()
        except tk.TclError:
            pass

    def _w_of(self, label):
        return measure(label, (FONT, self._fs)) + self._padx * 2

    def _redraw(self):
        self.delete("all")
        self._hit = []
        x, y, h = 0, 2, self.H - 4
        for key, label in self._items:
            w = self._w_of(label)
            on = key == self.value
            hot = key == self._hover and not on and self._enabled
            if not self._enabled:
                fill = "#20233A" if on else "#161821"
                border = "#3A4170" if on else "#22242F"
                fg = "#8C96D6" if on else "#4C4F5D"
            else:
                fill = "#252A4C" if on else ("#20222E" if hot else "#181A23")
                border = "#6572DA" if on else ("#383B50" if hot else "#292B38")
                fg = (P["accent_soft"] if on else ("#C6C9D6" if hot else P["dim"]))
            img = rounded(w, h, 8, fill, border, 1, self._bg)
            self.create_image(x, y, anchor="nw", image=img)
            self.create_text(x + w / 2, y + h / 2 + 1, text=label,
                             fill=fg,
                             font=(FONT, self._fs, "bold" if on else "normal"))
            self._hit.append((x, x + w, key))
            x += w + self._gap
        self.configure(width=max(1, x - self._gap))

    def _at(self, x):
        for x0, x1, key in self._hit:
            if x0 <= x <= x1:
                return key
        return None

    def _motion(self, e):
        key = self._at(e.x)
        if key != self._hover:
            self._hover = key
            self._redraw()

    def _leave(self, e):
        if self._hover is not None:
            self._hover = None
            self._redraw()

    def _click(self, e):
        if not self._enabled:
            return
        key = self._at(e.x)
        if key is not None and key != self.value:
            self.select(key)

    def set_enabled(self, on):
        self._enabled = bool(on)
        try:
            self.configure(cursor="hand2" if self._enabled else "arrow")
        except Exception:
            pass
        if not self._enabled:
            self._hover = None
        self._redraw()

    def select(self, key, notify=True):
        self.value = key
        self._redraw()
        if notify and self.on_change:
            self.on_change(key)


# --------------------------------------------------------------------- slider
class ControlRow(tk.Canvas):
    """Caption, rounded track, glossy fill, halo knob and a stateful value pill."""

    H = 26

    def __init__(self, master, label, vmin, vmax, value, step=0.1, fmt="%+.1f 分贝",
                 width=460, on_change=None, value_w=70, bg=P["card"], label_w=0):
        super().__init__(master, height=self.H, bg=bg, highlightthickness=0, bd=0,
                         cursor="hand2")
        self.label, self.vmin, self.vmax, self.step = label, float(vmin), float(vmax), step
        self.fmt, self.value, self.on_change = fmt, float(value), on_change
        self._vw, self._bg = value_w, bg
        self._drag = False
        self._hover = False
        self._lw = max(label_w, measure(label, (FONT, 9)))
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self._redraw_job = None
        self.bind("<Configure>", self._queue_redraw)

    def _queue_redraw(self, e=None):
        if self._redraw_job is not None:
            try:
                self.after_cancel(self._redraw_job)
            except Exception:
                pass
        self._redraw_job = self.after(40, self._redraw_now)

    def _redraw_now(self):
        self._redraw_job = None
        try:
            self._redraw()
        except tk.TclError:
            pass

    # geometry -------------------------------------------------------
    def _track(self):
        w = max(120, self.winfo_width())
        x0 = self._lw + 15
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
        hot = self._hover or self._drag
        self.create_text(0, mid, anchor="w", text=self.label,
                         fill=(P["dim"] if not hot else P["text"]), font=(FONT, 9))
        x0, x1 = self._track()
        # a plain rectangle avoids rendering a fresh PIL pill for every width
        # step while the window is being dragged (the track is only 6 px tall)
        self.create_rectangle(x0, mid - 3, x1, mid + 3, fill=P["track"], width=0)
        kx = self._x_for(self.value)
        if kx > x0 + 1:
            self.create_rectangle(x0 + 2, mid - 2, kx, mid + 2, fill="#8491F0", width=0)
            self.create_rectangle(x0 + 2, mid - 2, kx, mid - 1, fill="#AFB9FF", width=0)
        self.create_image(kx, mid, anchor="center", image=knob(18 if hot else 16))
        # value pill
        px = w - self._vw
        pill_fill = "#20233A" if hot else P["value"]
        pill_line = "#5863B8" if hot else "#2C2E3C"
        self.create_image(px, mid - 11, anchor="nw",
                          image=rounded(self._vw, 22, 6, pill_fill, pill_line, 1, self._bg))
        self.create_text(px + self._vw / 2, mid, text=self.text(),
                         fill=(P["accent_soft"] if hot else P["num"]),
                         font=(FONT_NUM, 8, "bold"))

    # interaction -----------------------------------------------------
    def _enter(self, e):
        self._hover = True
        self._redraw()

    def _leave(self, e):
        if not self._drag:
            self._hover = False
            self._redraw()

    def _press(self, e):
        self._drag = True
        self._apply(e.x)

    def _move(self, e):
        if self._drag:
            self._apply(e.x)

    def _release(self, e):
        self._drag = False
        self._hover = False
        self._redraw()

    def _wheel(self, e):
        # A bare wheel scrolls the page, not the slider: changing an audio
        # parameter by accident while reading the cards is worse than useful.
        # Ctrl + wheel still offers fine adjustment for people who want it.
        if not (e.state & 0x0004):
            return
        v = self.value + (self.step if e.delta > 0 else -self.step)
        v = max(self.vmin, min(self.vmax, round(v / self.step) * self.step))
        if v != self.value:
            self.value = v
            self._redraw()
            if self.on_change:
                self.on_change(v)
        return "break"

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


# --------------------------------------------------------------------- switch
class Switch(tk.Canvas):
    """40 px gradient switch with a shadowed knob; BooleanVar-compatible."""

    W, H = 40, 22

    def __init__(self, master, value=False, command=None, bg=P["card"]):
        super().__init__(master, width=self.W, height=self.H, bg=bg,
                         highlightthickness=0, bd=0, cursor="hand2")
        self._on = bool(value)
        self._cmd = command
        self._bg = bg
        self._hover = False
        self.bind("<Button-1>", self._toggle)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self._paint()

    def _paint(self):
        self.delete("all")
        if self._on:
            self.create_image(0, 0, anchor="nw",
                              image=vgrad(self.W, self.H, self.H // 2, "#9AA8FF", "#6C79DF",
                                          "#AEB9FF" if self._hover else "#8C99F6", self._bg))
        else:
            self.create_image(0, 0, anchor="nw",
                              image=rounded(self.W, self.H, self.H // 2, "#0B0D15",
                                            "#3B3D4C" if self._hover else "#343644", 1, self._bg))
        kx = (self.W - 16 - 3) if self._on else 3
        self.create_image(kx, 3, anchor="nw", image=dot(16, "#FFFFFF", None, ss=4))

    def _enter(self, e):
        self._hover = True
        self._paint()

    def _leave(self, e):
        self._hover = False
        self._paint()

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


# --------------------------------------------------------------------- meters
class Meter(tk.Canvas):
    """Level bar with dB ticks, a peak-hold marker and a clip dot."""

    H = 26

    def __init__(self, master, label, color, width=460, bg=P["card"]):
        super().__init__(master, height=self.H, bg=bg, highlightthickness=0, bd=0, width=width)
        self._label, self._color, self._bg = label, color, bg
        self._mw = width
        self.level = 0.0
        self.peak = 0.0
        self._db = None
        self._clip = False
        self._draw_job = None
        self.bind("<Configure>", self._queue_draw)

    def _queue_draw(self, e=None):
        if self._draw_job is not None:
            try:
                self.after_cancel(self._draw_job)
            except Exception:
                pass
        self._draw_job = self.after(40, self._draw_now)

    def _draw_now(self):
        self._draw_job = None
        try:
            self._draw()
        except tk.TclError:
            pass

    def tick(self, rms):
        db = 20 * math.log10(max(rms, 1e-6))
        frac = max(0.0, min(1.0, (db + 60) / 60))
        self.level = self.level * 0.72 + frac * 0.28
        self.peak = max(self.peak * 0.94, self.level)
        self._db = db if rms > 1e-4 else None
        self._clip = self._db is not None and db > -0.3
        self._draw()

    def reset(self):
        self.level = self.peak = 0.0
        self._db = None
        self._clip = False
        self._draw()

    def _draw(self):
        self.delete("all")
        w = max(120, self.winfo_width())
        mid = self.H // 2
        self.create_text(0, mid, anchor="w", text=self._label, fill="#727588",
                         font=(FONT, 8, "bold"))
        x0, x1 = 34, w - 60
        self.create_rectangle(x0, mid - 4, x1, mid + 4, fill=P["track"], width=0)
        if self.level > 0.004:
            fx = x0 + int((x1 - x0) * self.level)
            self.create_rectangle(x0 + 3, mid - 3, fx, mid + 3, fill=self._color, width=0)
            self.create_rectangle(x0 + 3, mid - 3, fx, mid - 2,
                                  fill=lift(self._color, 28), width=0)
        # -48 / -36 / -24 / -12 dB notches, drawn on top so the scale stays readable
        for db in (-48, -36, -24, -12):
            tx = x0 + (x1 - x0) * ((db + 60) / 60.0)
            self.create_line(tx, mid - 4, tx, mid + 4, fill="#0C0E15", width=1)
        px = x0 + int((x1 - x0) * self.peak)
        if px > x0 + 4:
            self.create_line(px, mid - 6, px, mid + 6, fill="#AEB3C8", width=1)
        if self._clip:
            self.create_image(x0 - 7, mid, anchor="center", image=dot(5, P["err"], self._bg))
        txt = "−∞ 分贝" if self._db is None else "%d 分贝" % round(self._db)
        self.create_text(w - 2, mid, anchor="e", text=txt,
                         fill=(P["err"] if self._clip else "#8D91A4"), font=(FONT_NUM, 8))


class StatStrip(tk.Canvas):
    """Three tabular read-outs separated by hairlines."""

    H = 41

    def __init__(self, master, bg=P["card"], width=460):
        super().__init__(master, height=self.H, bg=bg, highlightthickness=0, bd=0, width=width)
        self._bg = bg
        self._vals = ("-- 毫秒", "--", "-- 毫秒")
        self._under = 0
        self._draw_job = None
        self.bind("<Configure>", self._queue_draw)

    def _queue_draw(self, e=None):
        if self._draw_job is not None:
            try:
                self.after_cancel(self._draw_job)
            except Exception:
                pass
        self._draw_job = self.after(40, self._draw_now)

    def _draw_now(self):
        self._draw_job = None
        try:
            self._draw()
        except tk.TclError:
            pass

    def set_values(self, latency, cpu, buffer_ms, under=0):
        self._vals = ("%.0f 毫秒" % latency, "%.1f %%" % (cpu * 100), "%.0f 毫秒" % buffer_ms)
        self._under = under
        self._draw()

    def reset(self):
        self._vals = ("-- 毫秒", "--", "-- 毫秒")
        self._under = 0
        self._draw()

    def _draw(self):
        self.delete("all")
        w = max(120, self.winfo_width())
        labels = ("延迟", "处理器", "缓冲")
        for i in range(3):
            x = w * i / 3
            x0 = (x + 2) if i else 0
            if i:
                self.create_line(x, 4, x, self.H - 4, fill="#2A2D3B")
            self.create_text(x0, 3, anchor="nw",
                             text=(labels[i] if i != 0 or not self._under
                                   else "%s · 欠载 %d" % (labels[i], self._under)),
                             fill=("#F2C97D" if (i == 0 and self._under) else "#7C7F90"),
                             font=(FONT, 8))
            raw = self._vals[i]
            num, _, unit = raw.partition(" ")
            col = P["warn"] if (i == 0 and self._under) else "#E9EAF0"
            self.create_text(x0, 35, anchor="sw", text=num,
                             fill=col, font=(FONT_NUM, 13, "bold"))
            if unit:
                self.create_text(x0 + measure(num, (FONT_NUM, 13, "bold")) + 4, 34,
                                 anchor="sw", text=unit, fill="#858998", font=(FONT, 8))


# --------------------------------------------------------------------- select
def init_ttk(root):
    """One dark combobox theme shared by every select field."""
    if getattr(root, "_fb_ttk", False):
        return
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure("Dark.TCombobox", fieldbackground="#191B25", background="#191B25",
                    foreground=P["text"], arrowcolor="#7A7D8E", bordercolor="#191B25",
                    lightcolor="#191B25", darkcolor="#191B25", selectbackground="#191B25",
                    selectforeground=P["text"], padding=(8, 4), relief="flat", borderwidth=0)
    style.map("Dark.TCombobox",
              fieldbackground=[("readonly", "#191B25"), ("active", "#191B25")],
              background=[("readonly", "#191B25"), ("active", "#191B25")],
              foreground=[("readonly", P["text"])],
              arrowcolor=[("active", P["accent"])],
              bordercolor=[("focus", "#191B25")])
    root.option_add("*TCombobox*Listbox.background", "#1B1D27")
    root.option_add("*TCombobox*Listbox.foreground", P["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", "#2A2E50")
    root.option_add("*TCombobox*Listbox.selectForeground", P["accent_soft"])
    root.option_add("*TCombobox*Listbox.font", (FONT, 9))
    style.configure("Dark.Vertical.TScrollbar", background="#232633", troughcolor=P["root"],
                    bordercolor=P["root"], darkcolor="#232633", lightcolor="#232633",
                    arrowcolor="#6C7080", relief="flat", borderwidth=0, width=9)
    style.map("Dark.Vertical.TScrollbar",
              background=[("active", "#333750"), ("pressed", "#3D4263")])
    root._fb_ttk = True


class SelectField(tk.Canvas):
    """Rounded well that hosts a borderless ttk combobox; same API as Combobox."""

    H = 37

    def __init__(self, master, bg=P["card"], width=300):
        super().__init__(master, height=self.H, width=width, bg=bg,
                         highlightthickness=0, bd=0)
        self._bg = bg
        self._hover = False
        init_ttk(self.winfo_toplevel())
        self._img = self.create_image(0, 0, anchor="nw")
        self.combo = ttk.Combobox(self, state="readonly", style="Dark.TCombobox",
                                  font=(FONT, 9))
        self._win = self.create_window(8, 4, anchor="nw", window=self.combo,
                                       width=max(40, width - 16), height=self.H - 8)
        self.bind("<Configure>", self._on_resize)
        for w in (self, self.combo):
            w.bind("<Enter>", self._enter, add="+")
            w.bind("<Leave>", self._leave, add="+")
        self._paint()

    def _on_resize(self, e):
        self.coords(self._win, 8, 4)
        self.itemconfigure(self._win, width=max(40, e.width - 16))
        self._paint()

    def _paint(self):
        w = max(60, self.winfo_width())
        self.itemconfigure(self._img, image=rounded(w, self.H, 9, "#191B25",
                                                    "#3A3D52" if self._hover else "#2C2E3C",
                                                    1, self._bg))

    def _enter(self, e):
        self._hover = True
        self._paint()

    def _leave(self, e):
        x, y = self.winfo_pointerx(), self.winfo_pointery()
        if not (self.winfo_rootx() <= x <= self.winfo_rootx() + self.winfo_width() and
                self.winfo_rooty() <= y <= self.winfo_rooty() + self.winfo_height()):
            self._hover = False
            self._paint()

    def configure(self, values=None, **kw):
        if values is not None:
            self.combo.configure(values=values)
            if values and self.combo.current() < 0:
                self.combo.current(0)
        if kw:
            return super().configure(**kw)
        return None

    def current(self, index=None):
        if index is None:
            return self.combo.current()
        self.combo.current(index)
        return None

    def get(self):
        return self.combo.get()
