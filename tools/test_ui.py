import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A

fails = []
def check(name, cond, info=""):
    print(("PASS " if cond else "FAIL ") + name + ("  " + str(info) if info else ""))
    if not cond:
        fails.append(name)

a = A.App()
a.root.update()

# 1. all rows present and drawn
check("7 parameter rows", len(a.sliders) == 7, sorted(a.sliders))
for k, (row, _, fmt) in a.sliders.items():
    check("row drawn " + k, len(row.find_all()) > 4, len(row.find_all()))

# 2. drag on the footstep row to ~80%
row = a.sliders["footstep_db"][0]
x0, x1 = row._track()
row.event_generate("<Button-1>", x=int(x0 + (x1 - x0) * 0.8), y=row.H // 2)
row.event_generate("<B1-Motion>", x=int(x0 + (x1 - x0) * 0.8), y=row.H // 2)
row.event_generate("<ButtonRelease-1>", x=int(x0 + (x1 - x0) * 0.8), y=row.H // 2)
a.root.update()
check("drag updates value", abs(a.cfg["params"]["footstep_db"] - 11.5) < 0.51, a.cfg["params"]["footstep_db"])
check("drag updates text", "11" in row.text(), row.text())

# 3. switch toggles limiter
before = a.lim_var.get()
a.lim_var._toggle()
a.root.update()
check("switch flips state", a.lim_var.get() != before, a.lim_var.get())
check("switch writes config", a.cfg["params"]["limiter"] == a.lim_var.get())

# 4. chips switch mode
a.seg.select("test", notify=False)
a.seg.select("test")
a.root.update()
check("chip selects", a.seg.value == "test" and a.cfg["mode"] == "test")
check("hint updates", "试听示例" in a.hint.cget("text"), a.hint.cget("text"))

# 5. preset button applies numbers
a.preset_seg.select("long")
a.root.update()
check("preset applied", abs(a.cfg["params"]["footstep_db"] - A.dsp.PRESETS["long"]["footstep_db"]) < 1e-6,
      a.cfg["params"]["footstep_db"])

# 6. main button states
a._btn("run")
a.root.update()
check("button run label", a.main_btn._text == "停止增强", a.main_btn._text)
a._btn("idle")
check("button idle label", a.main_btn._text == "开始增强", a.main_btn._text)

# 7. status pill
a.state_lbl.configure(text="运行中", fg=A.C["ok"])
a.dot.itemconfigure("dot", fill=A.C["ok"])
a.root.update()
check("status pill text", a.state_pill._text == "运行中", a.state_pill._text)

a.root.destroy()
print("RESULT:", "ALL PASS" if not fails else "FAILED " + ",".join(fails))
