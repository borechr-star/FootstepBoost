# -*- coding: utf-8 -*-
"""Headless checks for the manual process picker."""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A

tmp = os.path.join(tempfile.gettempdir(), "fbs_test_cfg.json")
if os.path.exists(tmp):
    os.remove(tmp)
A.CONFIG_PATH = tmp
A.CONFIG_DIR = os.path.dirname(tmp)

ok = True


def check(name, cond, extra=""):
    global ok
    ok = ok and bool(cond)
    print("%-42s %s %s" % (name, "PASS" if cond else "FAIL", extra))


a = A.App()
a.root.withdraw()

# 1) manual pick shows up and is selected
a._on_picked(4321, "SomeGame.exe")
check("manual pick selected", a._selected_pid() == 4321, "pid=%s" % a._selected_pid())
check("label marks manual", "手动指定" in a.proc_box.get(), a.proc_box.get())

# 2) a refresh keeps the manual process instead of jumping to row 0
a._refresh = a.refresh_processes
a.refresh_processes()
check("refresh keeps selection", a._selected_pid() == 4321, "pid=%s" % a._selected_pid())

# 3) picker filters by text / pid and by the audio-only flag
pk = A.ProcessPicker(a.root, [(1, "Alpha.exe"), (2, "Beta.exe"), (3, "Gamma.exe")],
                     {2}, None, lambda pid, name: None)
pk.only_audio.set(True)
pk._fill()
check("only-audio filter", len(pk.tree.get_children()) == 1, str(pk.tree.get_children()))
pk.only_audio.set(False)
pk.q.set("gam")
pk._fill()
check("text filter", len(pk.tree.get_children()) == 1, str(pk.tree.get_children()))
pk.q.set("3")
pk._fill()
check("pid filter", len(pk.tree.get_children()) == 1, str(pk.tree.get_children()))
pk.q.set("")
pk._fill()
check("reset filter", len(pk.tree.get_children()) == 3)
pk.destroy()

# 4) pick survives a restart by exe name
a.cfg["pick_name"] = "SomeGame.exe"
A.save_config(a.cfg)
a.root.destroy()

b = A.App()
b._restore_pick()
has = b._manual is not None
check("restores pick by name (absent exe -> none)", not has, str(b._manual))
b.root.destroy()

print("\nRESULT:", "ALL PASS" if ok else "HAS FAILURES")
sys.exit(0 if ok else 1)
