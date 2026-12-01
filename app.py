# -*- coding: utf-8 -*-
"""FootstepBoost - audio-only footstep enhancer for PUBG.

Everything happens in the audio path: no game memory access, no injection.
"""
import ctypes
import json
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

from core import dsp, wasapi, winproc
from core.engine import Engine, list_output_devices, default_output_index
from ui_theme import (P, FONT, FONT_NUM, FONT_TITLE, Card, ChipButton, ControlRow, Hero,
                      Meter, PillButton, Segmented, SelectField, StatStrip, Switch,
                      init_ttk, reset as ui_reset)

APP_NAME = "FootstepBoost"
VERSION = "3.5.0"
VERSION_TAG = "v" + VERSION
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
    "out_device_name": "",
    "pick_name": "",
    "duck": True,
    "duck_level": 0.03,
    "latency": "balanced",
    "tray": True,
    "autostart": False,
    "params": dict(dsp.PRESETS["arena"], preset="arena", limiter=True),
}

LATENCY_PROFILES = {
    # look-ahead: how far the processed copy trails the live audio; it is what
    # gives the limiter time to pull the gain down before a blast
    "balanced": dict(lookahead_ms=21.3, buffer_ms=30.0, prefill_ms=30),
    "low": dict(lookahead_ms=10.7, buffer_ms=18.0, prefill_ms=18),
}

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "FootstepBoost"

# the chain was rebuilt in v2; v1 numbers mean something else now, so they are
# not migrated. values are clamped in case a config was hand-edited.
PARAM_RANGES = {"footstep_db": (-2.0, 15.0), "low_cut_db": (0.0, 12.0), "lift_db": (0.0, 12.0),
                "protect_db": (0.0, 14.0), "width": (0.8, 2.0), "out_gain_db": (-12.0, 18.0),
                "vehicle_db": (0.0, 14.0)}

PRESETS = [("arena", "竞技均衡"), ("cqb", "近战贴脸"), ("long", "远距听风"), ("custom", "自定义")]

PRESET_NOTES = {
    "arena": "车声与脚步折中，适合大多数对局",
    "cqb": "抬脚步、压枪声，房区贴脸更清楚",
    "long": "高抬脚步、宽立体声，旷野找人",
    "custom": "手动调过的组合",
}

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


def res_path(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def _autostart_command():
    """What Windows should launch at logon: the exe itself when frozen,
    otherwise pythonw + this script (a console window would flash otherwise)."""
    if getattr(sys, "frozen", False):
        return '"%s"' % os.path.abspath(sys.executable)
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    return '"%s" "%s"' % (exe, os.path.abspath(sys.argv[0]))


def autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_VALUE)
        return True
    except Exception:
        return False


def set_autostart(on):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, _autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_VALUE)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


class ProcessPicker(tk.Toplevel):
    """Manual target picker: every process, searchable.

    Auto detection only sees processes that own an audio session, and only on
    endpoints the session manager can activate. On other people's machines the
    game can be silent (still loading), routed elsewhere, or holding a session
    the enumerator refuses - so there has to be a way to point at it by hand.
    """

    COLS = (("name", "进程", 250), ("pid", "进程号", 70), ("audio", "出声", 60))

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
        tk.Label(bar, text="搜索名称 / 进程号", bg=C["bg"], fg=C["faint"],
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


class Tray:
    """pystray wrapper.

    Menu clicks arrive on the tray thread, so they are only pushed into a
    queue; the Tk loop drains it. Touching Tk from another thread is the usual
    way to get a random "main thread is not in main loop" crash.
    """

    def __init__(self, app, icon_path):
        import pystray
        from PIL import Image
        self.app = app
        self._icon = pystray.Icon(
            "FootstepBoost",
            Image.open(icon_path),
            "FootstepBoost",
            menu=pystray.Menu(
                pystray.MenuItem("显示窗口", lambda: app.tray_q.put("show"), default=True),
                pystray.MenuItem("开始 / 停止", lambda: app.tray_q.put("run")),
                pystray.MenuItem("旁通对比", lambda: app.tray_q.put("bypass")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", lambda: app.tray_q.put("quit")),
            ),
        )

    def start(self):
        self._icon.run_detached()

    def notify(self, title, text):
        try:
            self._icon.notify(text, title)
        except Exception:
            pass

    def stop(self):
        try:
            self._icon.stop()
        except Exception:
            pass


class App:
    def __init__(self):
        self.W, self.H, self.PAD = 520, 880, 16
        self.cfg = load_config()
        self._manual = None
        self.engine = Engine()
        self.root = tk.Tk()
        ui_reset()
        init_ttk(self.root)
        self.root.title("PUBG脚步声增强 " + VERSION_TAG)
        self.root.configure(bg=C["bg"])
        self.root.geometry("%dx%d" % (self.W, self.H))
        self.root.resizable(False, False)
        try:
            self.root.iconbitmap(res_path("assets", "icon.ico"))
        except Exception:
            pass
        self.starting = False
        self._save_job = None
        self._save_seq = 0
        self.tray_q = queue.Queue()
        self._tray = None
        self._hidden = False
        self._state_text = "未运行"
        self._build()
        self._btn("idle")
        self._apply_mode_ui(self.cfg.get("mode", "process"))
        self.root.after(160, self._fit_height)
        self._dark_titlebar()
        self._restore_leftovers()
        self._restore_pick()
        self.refresh_processes()
        self.refresh_devices()
        self._tick()
        self._hotkey_thread()
        if self.cfg.get("tray", True):
            self.root.after(400, lambda: self._start_tray(silent=True))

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
        """One-shot: shrink/grow to exactly what the laid-out cards need.

        Only the height is adjusted: the window keeps the top-left corner the
        user put it at, so switching source mode no longer yanks it back to the
        middle of the screen. The first fit (startup) still centers it.
        """
        self.root.update_idletasks()
        h = self.root.winfo_reqheight()
        limit = max(600, self.root.winfo_screenheight() - 80)
        h = min(h, limit)
        if h > 400 and abs(h - self.root.winfo_height()) > 2:
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            if not getattr(self, "_placed", False):
                # startup: pick a stable resting place once
                x = max(0, (sw - self.W) // 2)
                y = max(0, (sh - h) // 2 - 24)
                self._placed = True
            else:
                # keep the corner the user dragged it to, clamped to the screen
                x = min(max(0, self.root.winfo_x()), max(0, sw - self.W))
                y = min(max(0, self.root.winfo_y()), max(0, sh - h))
            self.H = h
            self.root.geometry("%dx%d+%d+%d" % (self.W, self.H, x, y))

    def _btn(self, kind):
        states = {
            "idle": ("开始增强", "#7684E8", "#0A0C14", "#98A5FF"),
            "run": ("停止增强", "#2A121A", "#FFADBA", "#8E4556"),
            "start": ("启动中…", "#20222C", "#8C8FA0", "#343746"),
        }
        text, fill, fg, border = states[kind]
        seg = getattr(self, "seg", None)
        if seg is not None and seg.value == "test":
            text = {"idle": "开始试听", "run": "停止试听", "start": "启动中…"}[kind]
        self.main_btn.configure(text=text, bg=fill, fg=fg, border=border)

    def _set_state(self, text, fg, dot_color=None):
        self._state_text = text
        self.hero.set_state(text, fg, dot_color or fg)

    def _tiny_switch(self, parent, text, value, cmd):
        box = tk.Frame(parent, bg=C["bg"])
        box.pack(side="left", padx=(0, 18))
        sw = Switch(box, value=value, command=cmd, bg=C["bg"])
        sw.pack(side="left")
        tk.Label(box, text=text, bg=C["bg"], fg="#6E7183", font=(FONT, 8)).pack(
            side="left", padx=(6, 0))
        return sw

    # settings persist on their own; the footer only reports it
    def _autosave(self, delay=600):
        self._save_seq += 1
        seq = self._save_seq
        if self._save_job:
            try:
                self.root.after_cancel(self._save_job)
            except Exception:
                pass
        self._save_job = self.root.after(delay, lambda: self._flush_save(seq))

    def _flush_save(self, seq=None):
        self._save_job = None
        save_config(self.cfg)
        if seq is not None and seq != self._save_seq:
            return
        self.save_state.configure(text="已保存", fg=C["ok"])
        self.root.after(1500, lambda: self.save_state.configure(
            text="设置自动保存", fg="#4E5162"))

    def _apply_mode_ui(self, mode):
        """Test mode has no target to pick; device mode picks an endpoint,
        not a process. Hide what cannot be used instead of greying it out."""
        if mode == "test":
            self.t_label.configure(text="音源")
            self.proc_box.pack_forget()
            self.src_note.pack(side="left", fill="x", expand=True, padx=(2, 0))
            self.t_act.pack_forget()
        else:
            self.src_note.pack_forget()
            if not self.proc_box.winfo_manager():
                self.proc_box.pack(side="left", fill="x", expand=True, padx=(2, 0))
            if mode == "device":
                self.t_label.configure(text="端点")
                self.pick_btn.pack_forget()
                self.refresh_btn.configure(text="刷新设备")
                self.count_lbl.configure(text="")
            else:
                self.t_label.configure(text="目标")
                if not self.pick_btn.winfo_manager():
                    self.pick_btn.pack(side="left", before=self.refresh_btn)
                self.refresh_btn.configure(text="刷新列表")
            if not self.t_act.winfo_manager():
                self.t_act.pack(fill="x", pady=(5, 0), before=self.out_row)

    def _on_refresh(self):
        if self.seg.value == "device":
            self.refresh_devices()
            self._fill_render_targets()
        else:
            self.refresh_processes()
        self._update_hint()


    # ------------------------------------------------------------------ ui
    def _card(self, parent, title, note="", pady=(0, 1)):
        card = Card(parent, title, width=self.W - 2 * self.PAD, bg=C["bg"], note=note)
        card.pack(fill="x", pady=pady)
        return card.body

    def _row(self, parent, pady=2):
        r = tk.Frame(parent, bg=C["card"])
        r.pack(fill="x", pady=pady)
        return r

    def _build(self):
        # header ---------------------------------------------------------
        self.hero = Hero(self.root, width=self.W - 2 * self.PAD, bg=C["bg"], version=VERSION_TAG)
        self.hero.pack(fill="x", padx=self.PAD, pady=(2, 5))
        self._set_state("未运行", C["dim"], C["faint"])

        # footer first, anchored to the bottom edge: on a short screen the
        # cards may run out of room, but the start button must never be cut off
        foot = tk.Frame(self.root, bg=C["bg"])
        foot.pack(side="bottom", fill="x", padx=self.PAD, pady=(1, 6))
        self.main_btn = PillButton(foot, "开始增强", bg=C["bg"], fill="#7684E8",
                                   fg="#0A0C14", border="#98A5FF", height=42)
        self.main_btn.pack(fill="x")
        self.main_btn.bind("<Button-1>", lambda e: self.toggle_run())

        sub = tk.Frame(foot, bg=C["bg"])
        sub.pack(fill="x", pady=(5, 0))
        self.bypass_btn = ChipButton(sub, "旁通对比   Ctrl+Alt+B", bg=C["bg"])
        self.bypass_btn.pack(side="left")
        self.bypass_btn.bind_click(self.toggle_bypass)
        self.bypass_btn.set_enabled(False)
        self.save_state = tk.Label(sub, text="设置自动保存", bg=C["bg"], fg="#4E5162",
                                   font=(FONT, 8))
        self.save_state.pack(side="right")
        res = tk.Frame(foot, bg=C["bg"])
        res.pack(fill="x", pady=(5, 0))
        self.tray_switch = self._tiny_switch(res, "关闭驻留托盘",
                                            bool(self.cfg.get("tray", True)), self._on_tray)
        self.auto_switch = self._tiny_switch(res, "开机自启",
                                            autostart_enabled(), self._on_autostart)
        self.hotkey_lbl = tk.Label(foot, text="全局热键  Ctrl+Alt + B 旁通", bg=C["bg"],
                                   fg="#4A4D5E", font=(FONT, 8), anchor="w")
        self.hotkey_lbl.pack(fill="x", pady=(3, 0))

        body = tk.Frame(self.root, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=self.PAD)

        # source ---------------------------------------------------------
        src = self._card(body, "音频源", note="系统音频")
        self.seg = Segmented(src, [("process", "仅游戏进程"), ("device", "虚拟声卡"), ("test", "试听示例")],
                             self.cfg.get("mode", "process"), self._on_mode, bg=C["card"])
        self.seg.pack(anchor="w", pady=(0, 6))

        # one full-width select per line; actions get their own row so the
        # dropdown is never squeezed by buttons
        self.t_row = tk.Frame(src, bg=C["card"])
        self.t_row.pack(fill="x")
        self.t_label = tk.Label(self.t_row, text="目标", bg=C["card"], fg=C["faint"],
                                font=(FONT, 8), width=4, anchor="w")
        self.t_label.pack(side="left")
        self.proc_box = SelectField(self.t_row, bg=C["card"])
        self.proc_box.pack(side="left", fill="x", expand=True, padx=(2, 0))
        self.src_note = tk.Label(self.t_row, text="内置合成素材（脚步 + 枪声），不需要选进程",
                                 bg=C["card"], fg=C["dim"], font=(FONT, 9), anchor="w")

        self.t_act = tk.Frame(src, bg=C["card"])
        self.t_act.pack(fill="x", pady=(5, 0))
        self.pick_btn = ChipButton(self.t_act, "选择进程", bg=C["card"], accent=True)
        self.pick_btn.pack(side="left")
        self.pick_btn.bind_click(self.open_picker)
        self.refresh_btn = ChipButton(self.t_act, "刷新列表", bg=C["card"])
        self.refresh_btn.pack(side="left", padx=(6, 0))
        self.refresh_btn.bind_click(self._on_refresh)
        self.count_lbl = tk.Label(self.t_act, text="", bg=C["card"], fg="#5E6170", font=(FONT, 8))
        self.count_lbl.pack(side="right")

        self.out_row = tk.Frame(src, bg=C["card"])
        self.out_row.pack(fill="x", pady=(6, 0))
        tk.Label(self.out_row, text="输出", bg=C["card"], fg=C["faint"], font=(FONT, 8),
                 width=4, anchor="w").pack(side="left")
        self.out_box = SelectField(self.out_row, bg=C["card"])
        self.out_box.pack(side="left", fill="x", expand=True, padx=(2, 0))
        self.out_box.combo.bind("<<ComboboxSelected>>", self._on_out_device)

        # latency profile: the only knob that trades protection for response
        lat_row = tk.Frame(src, bg=C["card"])
        lat_row.pack(fill="x", pady=(6, 0))
        tk.Label(lat_row, text="延迟", bg=C["card"], fg=C["faint"], font=(FONT, 8),
                 width=4, anchor="w").pack(side="left")
        self.lat_switch = Switch(lat_row, value=self.cfg.get("latency") == "low",
                                 command=self._on_latency, bg=C["card"])
        self.lat_switch.pack(side="left", padx=(2, 8))
        self.lat_note = tk.Label(lat_row, text="", bg=C["card"], fg=C["dim"],
                                 font=(FONT, 8), anchor="w")
        self.lat_note.pack(side="left", fill="x", expand=True)
        self._refresh_latency_note()

        self.hint = tk.Label(src, text="", bg=C["card"], fg=C["faint"], font=(FONT, 8), height=1,
                             anchor="w", justify="left", wraplength=self.W - 2 * self.PAD - 30)
        self.hint.pack(fill="x", pady=(6, 0))

        # tuning: presets, then three labelled parameter groups -------------
        par = self._card(body, "调音", note="4 组预设")
        self.preset_seg = Segmented(par, PRESETS, self.cfg["params"].get("preset", "arena"),
                                    self._on_preset, bg=C["card"], padx=10, font_size=8, gap=6)
        self.preset_seg.pack(anchor="w", pady=(0, 4))
        self.preset_desc = tk.Label(par, text="", bg=C["card"], fg="#8B8E9D",
                                    font=(FONT, 8), anchor="w")
        self.preset_desc.pack(fill="x", pady=(0, 2))
        self._refresh_preset_note()

        self.sliders = {}
        groups = [
            ("脚步", [
                ("footstep_db", "脚步声增强", -2, 15, 0.5, "%+.1f 分贝"),
                ("lift_db", "安静提升", 0, 12, 0.5, "+%.1f 分贝"),
                ("low_cut_db", "低频压制", 0, 12, 0.5, "-%.1f 分贝"),
            ]),
            ("保护", [
                ("protect_db", "枪声保护", 0, 14, 0.5, "-%.1f 分贝"),
                ("vehicle_db", "载具压抑", 0, 14, 0.5, "-%.1f 分贝"),
            ]),
            ("空间与输出", [
                ("width", "立体声宽", 0.8, 2.0, 0.05, "%.2f 倍"),
                ("out_gain_db", "输出增益", -12, 18, 0.5, "%+.1f 分贝"),
            ]),
        ]
        for gname, specs in groups:
            self._group(par, gname)
            for key, label, lo, hi, step, fmt in specs:
                init = self.cfg["params"].get(key, 0)
                s = ControlRow(par, label, lo, hi, init, step=step, fmt=fmt, label_w=76,
                               on_change=lambda v, k=key: self._on_param(k, v))
                s.pack(fill="x")
                self.sliders[key] = (s, None, fmt)
            if gname == "保护":
                self._style_limiter(par)

        # meters ---------------------------------------------------------
        met = self._card(body, "电平 / 状态", note="48 千赫")
        self.m_in = Meter(met, "输入", "#5C6496", bg=C["card"])
        self.m_in.pack(fill="x")
        self.m_out = Meter(met, "输出", "#8B98F0", bg=C["card"])
        self.m_out.pack(fill="x", pady=(2, 0))
        self.stats = StatStrip(met, bg=C["card"])
        self.stats.pack(fill="x", pady=(5, 0))

    def _group(self, parent, title):
        """Left caption with a hairline filling the rest of the row."""
        r = tk.Frame(parent, bg=C["card"])
        r.pack(fill="x", pady=(6, 1))
        tk.Label(r, text=title, bg=C["card"], fg="#707385", font=(FONT, 8)).pack(side="left")
        tk.Frame(r, bg="#20222C", height=1).pack(side="left", fill="x", expand=True, padx=(8, 0))

    def _style_limiter(self, par):
        r = tk.Frame(par, bg=C["card"])
        r.pack(fill="x", pady=(3, 0))
        tk.Label(r, text="限幅器", bg=C["card"], fg=C["dim"], font=(FONT, 9)).pack(side="left")
        tk.Label(r, text="峰值保护 · 防削顶", bg=C["card"], fg=C["faint"],
                 font=(FONT, 8)).pack(side="left", padx=(8, 0))
        self.lim_var = Switch(r, value=self.cfg["params"].get("limiter", True),
                              command=self._on_limiter, bg=C["card"])
        self.lim_var.pack(side="right")
    # ---------------------------------------------------------------- events
    def _on_mode(self, mode):
        if self.engine.running:
            # switching source mid-run would leave the UI describing something
            # the engine is not doing; require a stop first
            self.seg.select(self.cfg.get("mode", "process"), notify=False)
            return
        self.cfg["mode"] = mode
        self._apply_mode_ui(mode)
        self._set_source_locked(self.engine.running)
        if mode == "device":
            self._fill_render_targets()
        elif mode == "process":
            self.refresh_processes()
        self._btn("idle")
        self._update_hint()
        self._autosave()
        self.root.after(60, self._fit_height)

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
        self._refresh_preset_note()
        self._autosave()

    def _on_param(self, key, value):
        self.cfg["params"][key] = value
        if self.cfg["params"].get("preset") != "custom":
            # touching a slider means this is no longer the named preset
            self.cfg["params"]["preset"] = "custom"
            self.preset_seg.select("custom", notify=False)
            self._refresh_preset_note()
        self._show_val(key, value)
        self._push_params()
        self._autosave()

    def _refresh_preset_note(self):
        key = self.cfg["params"].get("preset", "arena")
        label = dict(PRESETS).get(key, "自定义")
        self.preset_desc.configure(text="%s · %s" % (label, PRESET_NOTES.get(key, "")))

    def _show_val(self, key, v):
        self.sliders[key][0].set_value(v)

    def _on_limiter(self):
        self.cfg["params"]["limiter"] = bool(self.lim_var.get())
        self._push_params()
        self._autosave()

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
        self.bypass_btn.configure(fg=C["warn"] if on else C["dim"],
                                  text=("旁通中（原声）  Ctrl+Alt+B" if on else "旁通对比   Ctrl+Alt+B"))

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
                self.hint.configure(text="先选一个目标进程 — 在列表里挑一个，或手动选择。", fg=C["warn"])
                self.open_picker()
                return
        elif mode == "device":
            device_id = self._selected_device_id()
            if not device_id:
                self.hint.configure(text="先选一个要抓取的音频端点（如 CABLE Output）。", fg=C["warn"])
                return
        i = self.out_box.current()
        out_dev = self._out_devices[i][0] if 0 <= i < len(getattr(self, "_out_devices", [])) else None
        if 0 <= i < len(getattr(self, "_out_devices", [])):
            self.cfg["out_device"] = self._out_devices[i][0]
            self.cfg["out_device_name"] = self._out_devices[i][1]
        target_name = ""
        if mode == "process":
            target_name = next((n for p, n in getattr(self, "_procs", []) if p == pid), "")
            target_name = target_name or (self.cfg.get("pick_name") or "").strip()
        prof = LATENCY_PROFILES.get(self.cfg.get("latency", "balanced"), LATENCY_PROFILES["balanced"])
        cfg = dict(mode=mode, pid=pid, device_id=device_id, out_device=out_dev,
                   target_name=target_name,
                   duck=self.cfg.get("duck", True) and mode == "process",
                   duck_level=self.cfg.get("duck_level", 0.03),
                   block=512, params=dict(self.cfg["params"]), **prof)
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
            self._set_state("启动失败", C["err"])
            messagebox.showerror("启动失败", friendly_error(self.engine.error))

    def _set_source_locked(self, locked):
        """While the engine runs, the source it was started with is frozen."""
        self.seg.set_enabled(not locked)
        try:
            self.out_box.combo.configure(state="disabled" if locked else "readonly")
        except Exception:
            pass
        self.refresh_btn.set_enabled(not locked)
        self.pick_btn.set_enabled(not locked)

    def _sync_ui_running(self):
        self._set_state("运行中", C["ok"], C["ok"])
        self._btn("run")
        self._set_source_locked(True)
        self.bypass_btn.set_enabled(True)
        self.bypass_btn.set_accent(True)
        self.bypass_btn.configure(fg=C["accent_soft"], text="旁通对比   Ctrl+Alt+B")
        self._update_hint()

    def _sync_ui_stopped(self):
        self._set_state("未运行", C["dim"], C["faint"])
        self._btn("idle")
        self._set_source_locked(False)
        self.bypass_btn.set_accent(False)
        self.bypass_btn.set_enabled(False)
        self.bypass_btn.configure(text="旁通对比   Ctrl+Alt+B")
        self.stats.reset()
        self._update_hint()

    def _update_hint(self):
        self.hint.configure(fg=C["faint"])
        mode = self.seg.value
        if mode == "process":
            n = len(getattr(self, "_procs", []) or [])
            if self.engine.running:
                txt = "运行中锁定音源；游戏重启会自动重挂，要换目标或模式先点「停止增强」。"
            elif not n:
                txt = "① 启动 PUBG　② 点「刷新列表」　③ 点「开始增强」；列表为空时用「选择进程」。"
            else:
                txt = "找到 %d 个在出声的进程；只抓选中的那个，原声压到 3%% 再由本程序补回。" % n
        elif mode == "device":
            txt = "游戏输出设为 CABLE Input，这里选 CABLE Output；此模式不压低原声。"
        else:
            txt = ("正在播放内置素材；点「停止试听」结束，期间可用旁通对比。"
                   if self.engine.running else
                   "内置合成脚步与枪声，会从所选输出设备播放；运行中可用旁通对比。")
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
            labels.append("%s  ·  进程号 %d%s" % (n, p, tag))
        self.proc_box.configure(values=labels or ["未检测到出声进程 · 点「选择进程」"])
        # keep the existing choice instead of jumping back to the first row
        pos = next((i for i, (p, _) in enumerate(rows) if p == prev_pid), 0)
        if rows:
            self.proc_box.current(pos)
        else:
            self.proc_box.current(0)
        if self.seg.value == "process":
            self.count_lbl.configure(text=("%d 个在出声" % len(rows)) if rows else "")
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
            want = (self.cfg.get("out_device_name") or "").strip()
            pos = next((i for i, (_, n) in enumerate(self._out_devices) if n == want), None)
            if pos is None:
                default_index = default_output_index()
                pos = next((i for i, (d, _) in enumerate(self._out_devices)
                            if d == default_index), 0)
            self.out_box.current(pos)
        try:
            self._render_devices = wasapi.list_render_devices()
        except Exception:
            self._render_devices = []

    def _on_out_device(self, event=None):
        i = self.out_box.current()
        if 0 <= i < len(getattr(self, "_out_devices", [])):
            self.cfg["out_device"] = self._out_devices[i][0]
            self.cfg["out_device_name"] = self._out_devices[i][1]
            self._autosave()

    def _on_latency(self):
        self.cfg["latency"] = "low" if self.lat_switch.get() else "balanced"
        self._refresh_latency_note()
        if self.engine.running:
            self.hint.configure(text="延迟档已记录，停止后重新开始才会生效。", fg=C["warn"])
        self._autosave()

    def _refresh_latency_note(self):
        low = self.cfg.get("latency") == "low"
        self.lat_note.configure(
            text=("低延迟 · 前瞻 10.7 + 缓冲 18 毫秒，比标准档少 22 毫秒" if low
                  else "标准 · 前瞻 21.3 + 缓冲 30 毫秒，枪声保护更足"),
            fg=(C["accent_soft"] if low else C["dim"]))

    # ------------------------------------------------------------- resident
    def _start_tray(self, silent=True):
        if self._tray is not None:
            return True
        try:
            self._tray = Tray(self, res_path("assets", "icon.ico"))
            self._tray.start()
            return True
        except Exception:
            self._tray = None
            if not silent:
                messagebox.showwarning("托盘不可用",
                                       "未能启动托盘图标（需要 pystray 与 Pillow）。\n"
                                       "重新打包后的版本会自带这两项依赖。", parent=self.root)
            return False

    def _stop_tray(self):
        tray, self._tray = self._tray, None
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass

    def _on_tray(self):
        on = bool(self.tray_switch.get())
        self.cfg["tray"] = on
        self._autosave()
        if on:
            if not self._start_tray(silent=False):
                self.cfg["tray"] = False
                self.tray_switch.set(False)
        else:
            self._stop_tray()
            if self._hidden:
                self.show_window()

    def _on_autostart(self):
        on = bool(self.auto_switch.get())
        if not set_autostart(on):
            messagebox.showwarning("开机自启", "写入启动项失败，可能被安全软件拦截。",
                                   parent=self.root)
            self.auto_switch.set(autostart_enabled())
            return
        self.cfg["autostart"] = on
        self._autosave()

    def hide_window(self):
        self._hidden = True
        try:
            self.root.withdraw()
        except Exception:
            pass
        if self._tray is not None and not getattr(self, "_hide_notified", False):
            self._hide_notified = True
            self._tray.notify("已驻留托盘", "双击图标恢复窗口")

    def show_window(self):
        self._hidden = False
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass

    def quit_app(self):
        try:
            self.engine.shutdown()
        except Exception:
            pass
        save_config(self.cfg)
        self._stop_tray()
        try:
            self.root.destroy()
        except Exception:
            pass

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
        self.count_lbl.configure(text=("%d 个端点" % len(self._render_devices)) if self._render_devices else "")

    def _selected_device_id(self):
        # in device mode the "目标" combo lists render endpoints instead
        i = self.proc_box.current()
        if 0 <= i < len(getattr(self, "_render_devices", [])):
            return self._render_devices[i][0]
        return None

    # ---------------------------------------------------------------- loop
    def _tick(self):
        if self._drain_tray():
            return
        try:
            st = self.engine.stats()
            if self.engine.running:
                self.m_in.tick(st["in"])
                self.m_out.tick(st["out"])
                self.stats.set_values(st["latency_ms"], st["cpu"], st["buffer_ms"], st["under"])
                self._stats_zero = False
            else:
                self.m_in.tick(0)
                self.m_out.tick(0)
                if not getattr(self, "_stats_zero", False):
                    self.stats.reset()
                    self._stats_zero = True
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
            if self.engine.running:
                if st.get("capture_lost"):
                    self._set_state("等待游戏进程…", C["warn"], C["warn"])
                elif st["error"]:
                    self._set_state("出错", C["err"])
                elif self._state_text != "运行中":
                    self._set_state("运行中", C["ok"], C["ok"])
        except Exception:
            pass
        self.root.after(120, self._tick)

    def _drain_tray(self):
        """Run pending tray commands on the Tk thread. Returns True when the
        app is shutting down (the caller must stop rescheduling)."""
        try:
            while True:
                act = self.tray_q.get_nowait()
                if act == "show":
                    self.show_window()
                elif act == "run":
                    self.toggle_run()
                elif act == "bypass":
                    self.toggle_bypass()
                elif act == "quit":
                    self.quit_app()
                    return True
        except queue.Empty:
            return False

    def _restore_leftovers(self):
        try:
            wa_init = wasapi.co_init()
            n = Engine.restore_from_recovery()
            if n:
                self._set_state("已恢复音量", C["warn"], C["warn"])
        except Exception:
            pass

    # ---------------------------------------------------------------- hotkey
    # id, virtual-key, action. Ctrl+Alt is the modifier for all of them.
    HOTKEYS = (
        (1, 0x42, "bypass"),        # B
        (2, 0x31, ("preset", "arena")),
        (3, 0x32, ("preset", "cqb")),
        (4, 0x33, ("preset", "long")),
        (5, 0x26, ("nudge", 1.0)),  # Up
        (6, 0x28, ("nudge", -1.0)),  # Down
        (7, 0x20, "run"),           # Space
    )

    def _hotkey_thread(self):
        def run():
            try:
                import ctypes
                from ctypes import wintypes
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                MOD_CONTROL, MOD_ALT = 0x2, 0x1
                live = {}
                for hid, vk, action in self.HOTKEYS:
                    if user32.RegisterHotKey(None, hid, MOD_CONTROL | MOD_ALT, vk):
                        live[hid] = (vk, action)
                if not live:
                    return
                self.root.after(0, lambda: self._hotkey_legend(live))
                msg = wintypes.MSG()
                while user32.GetMessageW(msg, None, 0, 0) != 0:
                    if msg.message != 0x0312:
                        continue
                    entry = live.get(int(msg.wParam))
                    if entry is not None:
                        action = entry[1]
                        self.root.after(0, lambda a=action: self._hotkey_fire(a))
            except Exception:
                pass
        threading.Thread(target=run, daemon=True).start()

    def _hotkey_fire(self, action):
        try:
            if action == "bypass":
                self.toggle_bypass()
            elif action == "run":
                self.toggle_run()
            elif isinstance(action, tuple):
                kind, arg = action
                if kind == "preset":
                    self._hotkey_preset(arg)
                elif kind == "nudge":
                    self._hotkey_nudge(arg)
        except Exception:
            pass

    def _hotkey_preset(self, key):
        try:
            self.preset_seg.select(key, notify=False)
        except Exception:
            pass
        self._on_preset(key)

    def _hotkey_nudge(self, delta):
        cur = float(self.cfg["params"].get("footstep_db", 0.0))
        val = max(-2.0, min(15.0, round(cur + delta, 1)))
        if abs(val - cur) > 1e-9:
            self._on_param("footstep_db", val)

    def _hotkey_legend(self, live):
        names = {0x42: "B 旁通", 0x31: "1 竞技", 0x32: "2 近战",
                 0x33: "3 远距", 0x26: "↑ 强度+", 0x28: "↓ 强度−", 0x20: "空格 启停"}
        got = []
        for hid, vk, _action in self.HOTKEYS:
            if hid in live:
                got.append(names.get(vk, ""))
        text = ("全局热键  Ctrl+Alt + " + " · ".join(g for g in got if g)) if got else \
               "全局热键不可用（已被其他程序占用）"
        try:
            self.hotkey_lbl.configure(text=text)
        except Exception:
            pass

    def on_close(self):
        # with a tray icon the window is just a view of a resident process:
        # closing it must not cut the audio chain the user is listening to
        if self._tray is not None and self.cfg.get("tray", True):
            self.hide_window()
            return
        self.quit_app()

    def _selftest(self):
        self.seg.select("test")
        self.root.after(200, self.toggle_run)

        def finish():
            st = self.engine.stats()
            ok = bool(self.engine.running) and st["out"] > 0.005 and st["in"] > 0.0005
            print("SELFTEST ok=%s running=%s in=%.4f out=%.4f lat=%.0fms cpu=%.3f under=%d err=%r" % (
                ok, st["running"], st["in"], st["out"], st["latency_ms"], st["cpu"], st["under"], st["error"]))
            self.engine.stop()
            self.root.after(300, self.quit_app)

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
            self.root.after(400, self.quit_app)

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
