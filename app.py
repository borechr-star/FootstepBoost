# -*- coding: utf-8 -*-
"""FootstepBoost - audio-only footstep enhancer for PUBG.

Everything happens in the audio path: no game memory access, no injection.
"""
import ctypes
import json
import math
import os
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

from core import dsp, wasapi, winproc
from core.engine import Engine, list_output_devices, default_output_index
from ui_theme import (P, FONT, FONT_TITLE, BrandBadge, Card, ControlRow, Meter,
                      PillButton, Segmented, StatusPill, Switch, reset as ui_reset)

APP_NAME = "FootstepBoost"
CONFIG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "FootstepBoost")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

C = dict(
    bg=P["root"], card=P["card"], card2=P["card2"], line=P["line"],
    text=P["text"], dim=P["dim"], faint=P["faint"],
    accent=P["accent"], accent_dim=P["accent_dim"], accent2="#7F8DE8",
    ok=P["ok"], warn=P["warn"], err=P["err"], danger=P["danger"],
    track=P["track"], value=P["value"], accent_soft=P["accent_soft"],
)

DEFAULTS = {
    "version": 2,
    "mode": "process",
    "pid": None,
    "device_id": None,
    "out_device": None,
    "duck": True,
    "duck_level": 0.03,
    "params": dict(dsp.PRESETS["arena"], preset="arena", limiter=True),
}

# the chain was rebuilt in v2; v1 numbers mean something else now, so they are
# not migrated. values are clamped in case a config was hand-edited.
PARAM_RANGES = {"footstep_db": (-2.0, 15.0), "low_cut_db": (0.0, 12.0), "lift_db": (0.0, 12.0),
                "protect_db": (0.0, 14.0), "width": (0.8, 2.0), "out_gain_db": (-12.0, 18.0),
                "vehicle_db": (0.0, 14.0)}

PRESETS = [("arena", "竞技均衡"), ("cqb", "近战贴脸"), ("long", "远距听风"), ("custom", "自定义")]

LOG_PATH = os.path.join(os.environ.get("TEMP", "."), "FootstepBoost.log")


def _log_exception(where=""):
    import traceback
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("\n=== %s %s ===\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), where))
            f.write(traceback.format_exc())
    except Exception:
        pass
    return traceback.format_exc().strip().splitlines()[-1] if traceback.format_exc() else "error"


def _install_hooks():
    import sys
    import threading
    sys.excepthook = lambda *a: _log_exception("main")
    threading.excepthook = lambda a: _log_exception("thread %s" % getattr(a.thread, "name", "?"))


def load_config():
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        cfg.update({k: v for k, v in data.items() if k in cfg and k != "params"})
        if data.get("version") == DEFAULTS["version"]:
            cfg["params"].update(data.get("params", {}))
            for k, (lo, hi) in PARAM_RANGES.items():
                try:
                    cfg["params"][k] = float(min(hi, max(lo, cfg["params"][k])))
                except Exception:
                    cfg["params"][k] = DEFAULTS["params"][k]
    except Exception:
        pass
    cfg["version"] = DEFAULTS["version"]
    return cfg


def friendly_error(err):
    """Turn raw COM/WASAPI HRESULTs into something the user can act on."""
    e = (err or "").strip() or "未知错误"
    if "80070005" in e:
        return ("被拒绝访问（0x80070005）。目标游戏可能以管理员权限运行。\n\n"
                "解决办法：右键 FootstepBoost.exe →「以管理员身份运行」，再点开始。\n\n原始信息：" + e)
    if "80070490" in e or "no such" in e.lower():
        return ("找不到目标进程或端点（0x80070490）。进程可能已经退出，\n"
                "点「选择进程」重新指定，或先进入游戏有声音的界面。\n\n原始信息：" + e)
    if "88890008" in e or "8889000A" in e:
        return ("目标音频格式不被支持（%s）。换一个「输出」设备再试（优先选扬声器/耳机，别选 HDMI 显示器）。\n\n"
                "原始信息：%s" % (e.split()[0], e))
    if "80004001" in e:
        return ("该进程没有可用的音频流（E_NOTIMPL）。确认游戏正在出声（大厅音乐即可），\n"
                "或者换「虚拟声卡」模式。\n\n原始信息：" + e)
    return e


def save_config(cfg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


class ProcessPicker(tk.Toplevel):
    """Manual target picker: every process, searchable.

    Auto detection only sees processes that own an audio session, and only on
    endpoints the session manager can activate. On other people's machines the
    game can be silent (still loading), routed elsewhere, or holding a session
    the enumerator refuses - so there has to be a way to point at it by hand.
    """

    COLS = (("name", "进程", 250), ("pid", "PID", 70), ("audio", "出声", 60))

    def __init__(self, master, procs, audio_pids, current_pid, on_pick):
        super().__init__(master)
        self.on_pick = on_pick
        self.audio_pids = set(audio_pids or ())
        self.all_rows = []
        own = os.getpid()
        for pid, name in procs:
            if int(pid) == own:
                continue          # never let the user pick the enhancer itself
            self.all_rows.append((name, int(pid), int(pid) in self.audio_pids))
        self.title("选择目标进程")
        self.configure(bg=C["bg"])
        self.resizable(False, False)
        try:
            self.transient(master)
            self.grab_set()
        except Exception:
            pass

        head = tk.Frame(self, bg=C["bg"])
        head.pack(fill="x", padx=14, pady=(12, 6))
        tk.Label(head, text="找到游戏进程后双击，或选中再点「使用此进程」。",
                 bg=C["bg"], fg=C["dim"], font=(FONT, 9)).pack(anchor="w")

        bar = tk.Frame(self, bg=C["bg"])
        bar.pack(fill="x", padx=14)
        self.q = tk.StringVar()
        ent = tk.Entry(bar, textvariable=self.q, bg=C["card2"], fg=C["text"], insertbackground=C["text"],
                       relief="flat", bd=0, highlightthickness=1, highlightbackground=C["line"],
                       highlightcolor=C["accent"], font=(FONT, 10))
        ent.pack(side="left", fill="x", expand=True, ipady=5)
        ent.bind("<Return>", lambda e: self._accept())
        self.q.trace_add("write", lambda *a: self._fill())
        tk.Label(bar, text="搜索名称 / PID", bg=C["bg"], fg=C["faint"],
                 font=(FONT, 8)).pack(side="left", padx=(8, 0))

        only = tk.Frame(self, bg=C["bg"])
        only.pack(fill="x", padx=14, pady=(6, 4))
        self.only_audio = tk.BooleanVar(value=False)
        cb = tk.Checkbutton(only, text="只看正在出声的进程", variable=self.only_audio,
                            command=self._fill, bg=C["bg"], fg=C["dim"], selectcolor=C["card2"],
                            activebackground=C["bg"], activeforeground=C["text"],
                            font=(FONT, 8), bd=0, highlightthickness=0)
        cb.pack(side="left")

        wrap = tk.Frame(self, bg=C["card"])
        wrap.pack(fill="both", expand=True, padx=14)
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Pick.Treeview", background=C["card"], fieldbackground=C["card"],
                        foreground=C["text"], rowheight=22, borderwidth=0, font=(FONT, 9))
        style.configure("Pick.Treeview.Heading", background=C["card2"], foreground=C["dim"],
                        relief="flat", font=(FONT, 8))
        style.map("Pick.Treeview", background=[("selected", C["accent_dim"])],
                  foreground=[("selected", C["text"])])
        self.tree = ttk.Treeview(wrap, columns=[c[0] for c in self.COLS], show="headings",
                                 style="Pick.Treeview", height=13, selectmode="browse")
        for key, title, width in self.COLS:
            self.tree.heading(key, text=title, anchor="w")
            self.tree.column(key, width=width, anchor="w", stretch=(key == "name"))
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self._accept())

        foot = tk.Frame(self, bg=C["bg"])
        foot.pack(fill="x", padx=14, pady=10)
        self.count = tk.Label(foot, text="", bg=C["bg"], fg=C["faint"], font=(FONT, 8))
        self.count.pack(side="left")
        cancel = tk.Label(foot, text="取消", bg=C["card2"], fg=C["dim"], font=(FONT, 9),
                          padx=16, pady=5, cursor="hand2")
        cancel.pack(side="right", padx=(8, 0))
        cancel.bind("<Button-1>", lambda e: self.destroy())
        okb = tk.Label(foot, text="使用此进程", bg=C["accent2"], fg="#00121a", font=(FONT, 9, "bold"),
                       padx=16, pady=5, cursor="hand2")
        okb.pack(side="right")
        okb.bind("<Button-1>", lambda e: self._accept())

        self.geometry("560x430+%d+%d" % (master.winfo_rootx() + 40, master.winfo_rooty() + 60))
        self._fill(current_pid)
        self.bind("<Escape>", lambda e: self.destroy())
        ent.focus_set()

    def _fill(self, select_pid=None):
        q = self.q.get().strip().lower()
        only = self.only_audio.get()
        rows = []
        for name, pid, has in self.all_rows:
            if only and not has:
                continue
            if q and not (q in name.lower() or q in str(pid)):
                continue
            rows.append((name, pid, has))
        rows.sort(key=lambda r: (not r[2], r[0].lower() not in winproc.GAME_EXES, r[0].lower(), r[1]))
        self.tree.delete(*self.tree.get_children())
        for name, pid, has in rows:
            self.tree.insert("", "end", iid=str(pid),
                             values=(name, pid, "●" if has else ""))
        self.count.configure(text="共 %d 个进程，其中 %d 个正在出声" % (
            len(rows), sum(1 for r in rows if r[2])))
        target = str(select_pid) if select_pid is not None else None
        kids = self.tree.get_children()
        if target and target in kids:
            self.tree.selection_set(target)
            self.tree.see(target)
        elif kids:
            self.tree.selection_set(kids[0])

    def _accept(self):
        sel = self.tree.selection()
        if not sel:
            return
        pid = int(sel[0])
        name = next((r[0] for r in self.all_rows if r[1] == pid), "")
        try:
            self.on_pick(pid, name)
        finally:
            self.destroy()


class App:
    def __init__(self):
        self.W, self.H, self.PAD = 520, 860, 16
        self.cfg = load_config()
        self._manual = None
        self.engine = Engine()
        self.root = tk.Tk()
        ui_reset()
        self.root.title("FootstepBoost v3.2 · 足音增强")
        self.root.configure(bg=C["bg"])
        self.root.geometry("%dx%d" % (self.W, self.H))
        self.root.resizable(False, False)
        try:
            self.root.iconbitmap(os.path.join(os.path.dirname(__file__), "assets", "icon.ico"))
        except Exception:
            pass
        self.starting = False
        self._build()
        self._btn("idle")
        self.root.after(160, self._fit_height)
        self._dark_titlebar()
        self._restore_leftovers()
        self._restore_pick()
        self.refresh_processes()
        self.refresh_devices()
        self._tick()
        self._hotkey_thread()

    def _restore_pick(self):
        """A manually picked target is remembered by exe name and re-resolved
        at startup, so the user does not have to pick again after a relaunch."""
        name = (self.cfg.get("pick_name") or "").strip()
        if not name:
            return
        try:
            hits = winproc.find_by_name(name)
        except Exception:
            hits = []
        if len(hits) == 1:
            self._manual = (hits[0][0], hits[0][1])

    # ------------------------------------------------------------------ ui
    def _dark_titlebar(self):
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            dwm = ctypes.WinDLL("dwmapi")
            val = ctypes.c_int(1)
            for attr in (20, 19):
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
            if not getattr(self, "_dark_retry", False):
                self._dark_retry = True
                self.root.after(400, self._dark_titlebar)
        except Exception:
            pass

    def _fit_height(self):
        """One-shot: shrink/grow to exactly what the laid-out cards need."""
        self.root.update_idletasks()
        h = self.root.winfo_reqheight()
        if h > 400 and abs(h - self.root.winfo_height()) > 2:
            self.H = h
            self.root.geometry("%dx%d" % (self.W, self.H))

    def _btn(self, kind):
        states = {
            "idle": ("开始增强", "#171724", P["accent_soft"], "#5A63A8"),
            "run": ("停止增强", "#2E131C", "#FFB3C0", "#B04E62"),
            "start": ("启动中…", "#1A1A24", P["dim"], "#3A3A44"),
        }
        text, fill, fg, border = states[kind]
        self.main_btn.configure(text=text, bg=fill, fg=fg, border=border)
    def _save_clicked(self):
        save_config(self.cfg)
        self.save_lbl.configure(text="已保存", fg=C["ok"])
        self.root.after(1600, lambda: self.save_lbl.configure(text="保存设置", fg=C["faint"]))

    # ------------------------------------------------------------------ ui
    def _card(self, parent, title, pady=(0, 6)):
        card = Card(parent, title, width=self.W - 2 * self.PAD, bg=C["bg"])
        card.pack(fill="x", pady=pady)
        return card.body

    def _row(self, parent, pady=2):
        r = tk.Frame(parent, bg=C["card"])
        r.pack(fill="x", pady=pady)
        return r

    def _build(self):
        # header ---------------------------------------------------------
        head = tk.Frame(self.root, bg=C["bg"])
        head.pack(fill="x", padx=self.PAD, pady=(11, 9))
        BrandBadge(head, bg=C["bg"]).pack(side="left", pady=(1, 0))
        left = tk.Frame(head, bg=C["bg"])
        left.pack(side="left", padx=(11, 0))
        tk.Label(left, text="FootstepBoost", bg=C["bg"], fg=C["text"],
                 font=(FONT_TITLE, 15)).pack(anchor="w")
        tk.Label(left, text="足音增强 · 只处理音频流", bg=C["bg"], fg=C["faint"],
                 font=(FONT, 8)).pack(anchor="w")
        self.state_pill = StatusPill(head, bg=C["bg"], width=98)
        self.state_pill.pack(side="right", pady=(5, 0))
        self.dot = self.state_pill
        self.state_lbl = self.state_pill

        body = tk.Frame(self.root, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=self.PAD)

        # source ---------------------------------------------------------
        src = self._card(body, "音频源")
        self.seg = Segmented(src, [("process", "仅游戏进程"), ("device", "虚拟声卡"), ("test", "试听示例")],
                             self.cfg.get("mode", "process"), self._on_mode, bg=C["card"])
        self.seg.pack(anchor="w", pady=(0, 8))

        row = self._row(src)
        tk.Label(row, text="目标", bg=C["card"], fg=C["faint"], font=(FONT, 8),
                 width=4, anchor="w").pack(side="left")
        self.proc_box = self._combo(row)
        self.proc_box.pack(side="left", fill="x", expand=True, padx=(2, 7))
        self.pick_btn = self._chip_button(row, "选择进程", C["accent_soft"])
        self.pick_btn.pack(side="left")
        self.pick_btn.bind("<Button-1>", lambda e: self.open_picker())
        self.refresh_btn = self._chip_button(row, "刷新", C["faint"])
        self.refresh_btn.pack(side="left", padx=(6, 0))
        self.refresh_btn.bind("<Button-1>", lambda e: self.refresh_processes())

        row2 = self._row(src, pady=(5, 0))
        tk.Label(row2, text="输出", bg=C["card"], fg=C["faint"], font=(FONT, 8),
                 width=4, anchor="w").pack(side="left")
        self.out_box = self._combo(row2)
        self.out_box.pack(side="left", fill="x", expand=True, padx=(2, 0))

        self.hint = tk.Label(src, text="", bg=C["card"], fg=C["faint"], font=(FONT, 8), height=2,
                             anchor="w", justify="left", wraplength=self.W - 2 * self.PAD - 26)
        self.hint.pack(fill="x", pady=(6, 0))

        # presets --------------------------------------------------------
        pre = self._card(body, "调音预设")
        self.preset_seg = Segmented(pre, PRESETS, self.cfg["params"].get("preset", "arena"),
                                    self._on_preset, bg=C["card"], padx=10, font_size=8)
        self.preset_seg.pack(anchor="w")

        # params ---------------------------------------------------------
        par = self._card(body, "参数")
        self.sliders = {}
        specs = [
            ("footstep_db", "足音增强", -2, 15, 0.5, "%+.1f dB"),
            ("low_cut_db", "低频压制", 0, 12, 0.5, "-%.1f dB"),
            ("lift_db", "安静提升", 0, 12, 0.5, "+%.1f dB"),
            ("protect_db", "枪声保护", 0, 14, 0.5, "-%.1f dB"),
            ("vehicle_db", "载具压抑", 0, 14, 0.5, "-%.1f dB"),
            ("width", "立体声宽", 0.8, 2.0, 0.05, "%d%%"),
            ("out_gain_db", "输出增益", -12, 18, 0.5, "%+.1f dB"),
        ]
        for key, label, lo, hi, step, fmt in specs:
            init = self.cfg["params"].get(key, 0)
            s = ControlRow(par, label, lo, hi, init, step=step, fmt=fmt, label_w=74,
                           on_change=lambda v, k=key: self._on_param(k, v))
            s.pack(fill="x")
            self.sliders[key] = (s, None, fmt)
        self._style_limiter(par)

        # meters ---------------------------------------------------------
        met = self._card(body, "电平 / 状态")
        for label, color, attr in (("输入", "#5B63A8", "m_in"), ("输出", C["accent"], "m_out")):
            m = Meter(met, label, color, bg=C["card"])
            m.pack(fill="x", pady=1)
            setattr(self, attr, m)

        self.stat_lbl = tk.Label(met, text="延迟 -- ms   ·   CPU --", bg=C["card"], fg=C["faint"],
                                 font=(FONT, 8), anchor="w")
        self.stat_lbl.pack(fill="x", pady=(4, 0))

        # footer ---------------------------------------------------------
        foot = tk.Frame(self.root, bg=C["bg"])
        foot.pack(fill="x", padx=self.PAD, pady=(2, 8))
        self.main_btn = PillButton(foot, "开始增强", bg=C["bg"], fill="#171724",
                                   fg=P["accent_soft"], border="#5A63A8", height=44)
        self.main_btn.pack(fill="x")
        self.main_btn.bind("<Button-1>", lambda e: self.toggle_run())

        sub = tk.Frame(foot, bg=C["bg"])
        sub.pack(fill="x", pady=(9, 0))
        self.bypass_lbl = tk.Label(sub, text="旁通 A/B    Ctrl+Alt+B", bg=C["bg"], fg=C["faint"],
                                   font=(FONT, 8), cursor="hand2")
        self.bypass_lbl.pack(side="left")
        self.bypass_lbl.bind("<Button-1>", lambda e: self.toggle_bypass())
        self.save_lbl = tk.Label(sub, text="保存设置", bg=C["bg"], fg=C["faint"], font=(FONT, 8),
                                 cursor="hand2")
        self.save_lbl.pack(side="right")
        self.save_lbl.bind("<Button-1>", lambda e: self._save_clicked())

    def _chip_button(self, parent, text, fg):
        lab = tk.Label(parent, text=text, bg="#1B1B24", fg=fg, font=(FONT, 8),
                       padx=9, pady=4, cursor="hand2")
        lab.bind("<Enter>", lambda e: lab.configure(bg="#23232F"))
        lab.bind("<Leave>", lambda e: lab.configure(bg="#1B1B24"))
        return lab
    def _combo(self, parent):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("Dark.TCombobox", fieldbackground=C["card2"], background=C["card2"],
                        foreground=C["text"], arrowcolor=C["faint"], bordercolor=C["card2"],
                        lightcolor=C["card2"], darkcolor=C["card2"], selectbackground=C["card2"],
                        selectforeground=C["text"], padding=(8, 5), relief="flat")
        style.map("Dark.TCombobox", fieldbackground=[("readonly", C["card2"])],
                  foreground=[("readonly", C["text"])],
                  bordercolor=[("focus", C["card2"])])
        self.root.option_add("*TCombobox*Listbox.background", C["card2"])
        self.root.option_add("*TCombobox*Listbox.foreground", C["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", "#25274A")
        self.root.option_add("*TCombobox*Listbox.selectForeground", P["accent_soft"])
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 9))
        box = ttk.Combobox(parent, style="Dark.TCombobox", state="readonly", font=(FONT, 9))
        return box
    def _style_limiter(self, par):
        r = tk.Frame(par, bg=C["card"])
        r.pack(fill="x", pady=(6, 0))
        tk.Label(r, text="限幅器", bg=C["card"], fg=C["dim"], font=(FONT, 9)).pack(side="left")
        tk.Label(r, text="防止爆音削顶", bg=C["card"], fg=C["faint"], font=(FONT, 8)).pack(side="left", padx=(7, 0))
        self.lim_var = Switch(r, value=self.cfg["params"].get("limiter", True),
                              command=self._on_limiter, bg=C["card"])
        self.lim_var.pack(side="right")
    # ---------------------------------------------------------------- events
    def _on_mode(self, mode):
        self.cfg["mode"] = mode
        if mode == "device":
            self._fill_render_targets()
        else:
            self.refresh_processes()
        self._update_hint()

    def _on_preset(self, key):
        self.cfg["params"]["preset"] = key
        if key != "custom":
            # single source of truth: core.dsp.PRESETS (the offline tools read
            # the same table, so the two can no longer drift apart)
            base = dsp.PRESETS.get(key)
            if base:
                for k in ("footstep_db", "low_cut_db", "lift_db", "protect_db", "width", "out_gain_db"):
                    v = base[k]
                    self.sliders[k][0].set_value(v)
                    self.cfg["params"][k] = v
                    self._show_val(k, v)
                self._push_params()

    def _on_param(self, key, value):
        self.cfg["params"][key] = value
        if self.cfg["params"].get("preset") != "custom":
            # touching a slider means this is no longer the named preset
            self.cfg["params"]["preset"] = "custom"
            self.preset_seg.select("custom", notify=False)
        self._show_val(key, value)
        self._push_params()

    def _show_val(self, key, v):
        self.sliders[key][0].set_value(v)
    def _on_limiter(self):
        self.cfg["params"]["limiter"] = bool(self.lim_var.get())
        self._push_params()

    def _push_params(self):
        p = dict(self.cfg["params"])
        p["input_trim_db"] = self.engine.params.get("input_trim_db", 0.0)
        if self.engine.running:
            self.engine.set_params(p)

    def toggle_bypass(self):
        if not self.engine.running:
            return
        self.engine.set_bypass(not self.engine.bypass)
        on = self.engine.bypass
        self.bypass_lbl.configure(fg=C["warn"] if on else C["faint"],
                                  text=("旁通中（原声）  Ctrl+Alt+B" if on else "旁通 A/B  Ctrl+Alt+B"))

    # ---------------------------------------------------------------- engine
    def toggle_run(self):
        if self.engine.running:
            self.engine.stop()
            self._sync_ui_stopped()
            return
        if self.starting:
            return
        mode = self.seg.value
        pid = None
        device_id = None
        if mode == "process":
            pid = self._selected_pid()
            if not pid:
                messagebox.showwarning("缺少目标", "先选择要增强的游戏进程（PUBG 启动后会自动出现）。")
                return
        elif mode == "device":
            device_id = self._selected_device_id()
            if not device_id:
                messagebox.showwarning("缺少端点", "先选择要抓取的音频端点（例如 CABLE Output）。")
                return
        i = self.out_box.current()
        out_dev = self._out_devices[i][0] if 0 <= i < len(getattr(self, "_out_devices", [])) else None
        cfg = dict(mode=mode, pid=pid, device_id=device_id, out_device=out_dev,
                   duck=self.cfg.get("duck", True) and mode == "process",
                   duck_level=self.cfg.get("duck_level", 0.03),
                   block=512, params=dict(self.cfg["params"]))
        if out_dev is None:
            cfg["out_device"] = default_output_index()
        self.starting = True
        self._btn("start")
        threading.Thread(target=self._start_worker, args=(cfg,), daemon=True).start()

    def _start_worker(self, cfg):
        try:
            ok = self.engine.start(cfg)
        except Exception:
            self.engine.error = _log_exception("engine.start")
            ok = False
        self.root.after(0, self._after_start, ok)

    def _after_start(self, ok):
        self.starting = False
        if ok:
            self._btn("run")
            self._sync_ui_running()
        else:
            self._btn("idle")
            self.state_lbl.configure(text="启动失败", fg=C["err"])
            messagebox.showerror("启动失败", friendly_error(self.engine.error))

    def _sync_ui_running(self):
        self.state_lbl.configure(text="运行中", fg=C["ok"])
        self.dot.itemconfigure("dot", fill=C["ok"])
        self._btn("run")
        self._update_hint()

    def _sync_ui_stopped(self):
        self.state_lbl.configure(text="未运行", fg=C["dim"])
        self.dot.itemconfigure("dot", fill=C["faint"])
        self._btn("idle")
        self.bypass_lbl.configure(fg=C["faint"], text="旁通 A/B  Ctrl+Alt+B")
        self.stat_lbl.configure(text="延迟 -- ms   •   CPU --")
        self._update_hint()

    def _update_hint(self):
        mode = self.seg.value
        if mode == "process":
            if not getattr(self, "_procs", None):
                txt = ("没有找到正在出声的进程。若游戏已经开着，点「选择进程」手动指定它的 exe；\n"
                       "也可以在启动游戏后再点「刷新」。")
            else:
                txt = "免驱模式：程序只抓取该进程的音频，并把它的原始音量压到 3% 再由本程序放大补偿，\n所以不会出现双份声音。"
        elif mode == "device":
            txt = "虚拟声卡模式：把游戏输出设为 CABLE Input，这里选 CABLE Output，再输出到耳机。\n此模式不会压低原声，适合装了 VB-Cable 的用户。"
        else:
            txt = "试听示例：内置合成的脚步声与枪声，用来对比开启/旁通的效果。"
        self.hint.configure(text=txt)

    # ---------------------------------------------------------------- lists
    def refresh_processes(self, select_pid=None):
        rows = []
        try:
            sessions = wasapi.list_audio_sessions_all()
        except Exception:
            sessions = []
        audio_pids = {p for p, _ in sessions}
        seen = set()
        own = os.getpid()
        prev_pid = select_pid if select_pid is not None else self._selected_pid()
        manual = getattr(self, "_manual", None)
        if manual:
            rows.append((manual[0], manual[1]))
            seen.add(manual[0])
        for pid, disp in sessions:
            if pid <= 4 or pid in seen or pid == own:
                continue
            seen.add(pid)
            name = winproc.process_name(pid) or disp or "?"
            low = name.lower()
            if low.startswith(("python", "pip", "conhost", "svchost")):
                continue
            rows.append((pid, name))
        # manual target first, then games, then everything else
        rows.sort(key=lambda r: (0 if manual and r[0] == manual[0] else 1,
                                 r[1].lower() not in winproc.GAME_EXES,
                                 r[1].lower()))
        self._procs = rows
        labels = []
        for p, n in rows:
            tag = ""
            if manual and p == manual[0]:
                tag = "   ← 手动指定"
            elif n.lower() in winproc.GAME_EXES:
                tag = "   ← 游戏"
            labels.append("%s  ·  PID %d%s" % (n, p, tag))
        self.proc_box.configure(values=labels or ["未检测到有声音的进程 — 点「选择进程」手动指定"])
        # keep the existing choice instead of jumping back to the first row
        pos = next((i for i, (p, _) in enumerate(rows) if p == prev_pid), 0)
        if rows:
            self.proc_box.current(pos)
        self._update_hint()

    def open_picker(self):
        try:
            sessions = {p for p, _ in wasapi.list_audio_sessions_all()}
        except Exception:
            sessions = set()
        try:
            procs = winproc.list_processes()
        except Exception:
            procs = []
        if not procs:
            messagebox.showwarning("选择进程", "读取进程列表失败，请以管理员身份重新运行本程序。", parent=self.root)
            return
        cur = self._selected_pid()
        ProcessPicker(self.root, procs, sessions, cur, self._on_picked)

    def _on_picked(self, pid, name):
        self._manual = (int(pid), name)
        # remember the exe name, not the pid: pids change on every launch
        self.cfg["pick_name"] = name
        try:
            save_config(self.cfg)
        except Exception:
            pass
        self.refresh_processes(int(pid))
        self._update_hint()

    def refresh_devices(self):
        self._out_devices = list_output_devices()
        labels = ["%s" % n for _, n in self._out_devices]
        self.out_box.configure(values=labels)
        if labels:
            default_index = default_output_index()
            pos = next((i for i, (d, _) in enumerate(self._out_devices) if d == default_index), 0)
            self.out_box.current(pos)
        try:
            self._render_devices = wasapi.list_render_devices()
        except Exception:
            self._render_devices = []

    def _selected_pid(self):
        i = self.proc_box.current()
        if 0 <= i < len(getattr(self, "_procs", [])):
            return self._procs[i][0]
        return None

    def _fill_render_targets(self):
        try:
            self._render_devices = wasapi.list_render_devices()
        except Exception:
            self._render_devices = []
        labels = [name for _, name in self._render_devices] or ["无可用端点"]
        self.proc_box.configure(values=labels)
        self.proc_box.current(0)

    def _selected_device_id(self):
        # in device mode the "目标" combo lists render endpoints instead
        i = self.proc_box.current()
        if 0 <= i < len(getattr(self, "_render_devices", [])):
            return self._render_devices[i][0]
        return None

    # ---------------------------------------------------------------- loop
    def _tick(self):
        try:
            st = self.engine.stats()
            if self.engine.running:
                self.m_in.tick(st["in"])
                self.m_out.tick(st["out"])
                self.stat_lbl.configure(
                    text="延迟 %.0f ms   •   CPU %.1f%%   •   缓冲 %.0f ms%s" % (
                        st["latency_ms"], st["cpu"] * 100, st["buffer_ms"],
                        ("   •   欠载 %d" % st["under"]) if st["under"] else ""))
            else:
                self.m_in.tick(0)
                self.m_out.tick(0)
                if self.seg.value == "process" and time.time() - getattr(self, "_last_scan", 0) > 2.5:
                    self._last_scan = time.time()
                    watched = list(winproc.GAME_EXES)
                    pick = (self.cfg.get("pick_name") or "").lower()
                    if pick and pick not in watched:
                        watched.append(pick)
                    if not getattr(self, "_procs", None):
                        self.refresh_processes()
                    elif winproc.find_by_name(*watched) and not any(
                            n.lower() in watched for _, n in self._procs):
                        self.refresh_processes()
            if st["error"] and self.engine.running:
                self.state_lbl.configure(text="出错", fg=C["err"])
        except Exception:
            pass
        self.root.after(120, self._tick)

    def _restore_leftovers(self):
        try:
            wa_init = wasapi.co_init()
            n = Engine.restore_from_recovery()
            if n:
                self.state_lbl.configure(text="已恢复上次音量", fg=C["warn"])
        except Exception:
            pass

    # ---------------------------------------------------------------- hotkey
    def _hotkey_thread(self):
        def run():
            try:
                user32 = __import__("ctypes").WinDLL("user32", use_last_error=True)
                MOD_CONTROL, MOD_ALT, VK_B = 0x2, 0x1, 0x42
                if not user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT, VK_B):
                    return
                msg = __import__("ctypes").wintypes.MSG()
                while user32.GetMessageW(msg, None, 0, 0) != 0:
                    if msg.message == 0x0312:
                        self.root.after(0, self.toggle_bypass)
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()

    def on_close(self):
        try:
            self.engine.shutdown()
        except Exception:
            pass
        save_config(self.cfg)
        self.root.destroy()

    def _selftest(self):
        self.seg.select("test")
        self.root.after(200, self.toggle_run)

        def finish():
            st = self.engine.stats()
            ok = bool(self.engine.running) and st["out"] > 0.005 and st["in"] > 0.0005
            print("SELFTEST ok=%s running=%s in=%.4f out=%.4f lat=%.0fms cpu=%.3f under=%d err=%r" % (
                ok, st["running"], st["in"], st["out"], st["latency_ms"], st["cpu"], st["under"], st["error"]))
            self.engine.stop()
            self.root.after(300, self.root.destroy)

        self.root.after(5000, finish)

    def _demo(self):
        """Headless-ish smoke test for the windowed build: run the test source,
        dump stats to %TEMP%\\footstepboost_demo.json, then quit."""
        self.seg.select("test")
        self.root.after(300, self.toggle_run)

        def finish():
            st = self.engine.stats()
            try:
                path = os.path.join(os.environ.get("TEMP", "."), "footstepboost_demo.json")
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(st, f, ensure_ascii=False)
            except Exception:
                pass
            self.engine.stop()
            self.root.after(400, self.root.destroy)

        self.root.after(6500, finish)

    def run(self, selftest=False, demo=False):
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._update_hint()
        if selftest:
            self._selftest()
        elif demo:
            self._demo()
        self.root.mainloop()


if __name__ == "__main__":
    import sys
    _install_hooks()
    App().run(selftest="--selftest" in sys.argv, demo="--demo" in sys.argv)
