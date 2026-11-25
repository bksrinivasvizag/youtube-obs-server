"""Tests for the Text size setting in YouTubeOBS-Server-v2.1/app.py (runs on this PC)."""
import json
import os
import socket
import sys
import tempfile
import time
from pathlib import Path

APP_DIR = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

app.data_dir = lambda: tmp
app.legacy_mac_agents = lambda: []
app.messagebox.askyesno = lambda *a, **k: True
fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def spin(root, seconds=0.4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


def make(path):
    store = app.Store(path)
    store.update(port=free_port(), allow_network=False, auto_start=False)
    scheduler = app.Scheduler(store)
    server = app.ServerController(store, scheduler)
    root = app.tk.Tk()
    win = app.App(root, store, server, scheduler, app.SingleInstance(), False)
    spin(root)
    return root, win, store


def size(points, bold=False):
    return int(app.ui_font(points, bold).cget("size"))


settings = tmp / "s.json"
root, win, store = make(settings)
check("default on this PC is 100%", store.get("text_size") == app.DEFAULT_TEXT_SIZE == 100)
check("Settings shows 100%", win.text_size_var.get() == "100%")
check("10 pt text at 100%", size(10) == 10)
style = app.ttk.Style(root)
check("table rows 30 px", int(style.lookup("Treeview", "rowheight")) == 30)
wrap0 = int(str(win.now_title.cget("wraplength")))
col0 = int(win.tree.column("name", "width"))
check("start sizes", wrap0 == 760 and col0 == 170, (wrap0, col0))

win.apply_text_size(150); spin(root)
check("150%: text 15 pt", size(10) == 15 and size(18, True) == 27, (size(10), size(18, True)))
check("150%: button font is the named font", str(style.lookup("TButton", "font")) == str(app.ui_font(9, True)))
boxes = [win.link_entry, win.target_box]
spin_boxes = []


def find(widget, kind):
    for child in widget.winfo_children():
        if isinstance(child, kind):
            spin_boxes.append(child)
        find(child, kind)


find(win.tab_settings, app.ttk.Spinbox)
fonts = [str(b.cget("font")) for b in boxes + spin_boxes[:1]]
check("150%: text boxes (entry, list, number) use the scaled font", fonts == [str(app.ui_font(10))] * 3, fonts)
check("150%: table rows 45 px", int(style.lookup("Treeview", "rowheight")) == 45)
check("150%: wrapping width scaled", int(str(win.now_title.cget("wraplength"))) == 1140)
check("150%: table column scaled", int(win.tree.column("name", "width")) == 255, win.tree.column("name", "width"))
check("150%: saved", store.get("text_size") == 150 and json.loads(settings.read_text())["text_size"] == 150)
check("150%: Settings shows it", win.text_size_var.get() == "150%")
most_w = root.winfo_screenwidth() - 40
check("150%: window minimum grew", root.minsize()[0] == min(app.px(860), most_w), root.minsize())

win.refresh_connect()
labels = [w for w in win.remote_frame.winfo_children() if isinstance(w, app.ttk.Label)]
check("labels rebuilt later use the new size", all(int(str(w.cget("wraplength"))) == 1170 for w in labels if
                                                   int(str(w.cget("wraplength"))) > 0),
      [str(w.cget("wraplength")) for w in labels])

win.step_text_size(1); spin(root)
check("Larger: 150 -> 175", store.get("text_size") == 175)
win.step_text_size(-1); win.step_text_size(-1); spin(root)
check("Smaller twice: 175 -> 130", store.get("text_size") == 130 and size(10) == 13)
win.apply_text_size(500); spin(root)
check("too big is capped at 200%", store.get("text_size") == 200)
win.step_text_size(1); spin(root)
check("Larger at 200% stays 200%", store.get("text_size") == 200)
win.apply_text_size(10); spin(root)
check("too small is capped at 100%", store.get("text_size") == 100 and size(10) == 10)
win.step_text_size(-1)
check("Smaller at 100% stays 100%", store.get("text_size") == 100)
win.apply_text_size(115); spin(root)
check("back to start: wrapping 874", int(str(win.now_title.cget("wraplength"))) == 874, win.now_title.cget("wraplength"))

check("Ctrl + shortcut bound", bool(root.bind("<Control-equal>")) and bool(root.bind("<Control-minus>"))
      and bool(root.bind("<Control-Key-0>")))
win.apply_text_size(175); spin(root)
root.destroy()

# survives a restart
root, win, store = make(settings)
check("restart keeps 175%", store.get("text_size") == 175 and size(10) == 18 and win.text_size_var.get() == "175%")
check("restart: wrapping built at 175%", int(str(win.now_title.cget("wraplength"))) == 1330)

# reset all settings goes back to the default
store.reset(); spin(root)
check("Reset all settings -> default size", size(10) == 10 and win.text_size_var.get() == "100%")
root.destroy()

# bad values in settings.json fall back to the default
for bad in (999, True, "150", 50):
    p = tmp / "bad.json"
    p.write_text(json.dumps({"version": 2, "text_size": bad}))
    check(f"bad text_size {bad!r} -> default", app.Store(p).get("text_size") == app.DEFAULT_TEXT_SIZE)
p.write_text(json.dumps({"version": 2, "text_size": 130}))
check("good text_size kept", app.Store(p).get("text_size") == 130)

print()
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
