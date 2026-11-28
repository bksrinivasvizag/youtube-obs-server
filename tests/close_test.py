"""Tests the window's close button on Windows and Linux: while the server runs it goes to the taskbar without asking;
with the server stopped it quits."""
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

if sys.platform == "darwin":
    print("ALL PASSED (skipped: on a Mac the close button is covered by quit_test.py)")
    sys.exit(0)

app.data_dir = lambda: tmp
fails = []
questions = []  # every message box the app tries to show
for name in ("askyesno", "askyesnocancel", "askokcancel", "showinfo", "showwarning"):
    setattr(app.messagebox, name, lambda *a, _n=name, **k: questions.append((_n, a)) or True)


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
        try:
            root.update()
        except app.tk.TclError:
            return
        time.sleep(0.02)


def alive(root):
    try:
        root.state()
        return True
    except app.tk.TclError:
        return False


def state(root):
    return root.state() if alive(root) else "gone"


def make(name, auto_start=True):
    store = app.Store(tmp / f"{name}.json")
    store.update(port=free_port(), allow_network=False, auto_start=auto_start)
    scheduler = app.Scheduler(store)
    server = app.ServerController(store, scheduler)
    root = app.tk.Tk()
    win = app.App(root, store, server, scheduler, app.SingleInstance(), False)  # opened by hand: window shows
    spin(root, 0.6)
    return root, win, store, server


def log():
    p = tmp / "app.log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


# 1. server running: X goes to the taskbar, no message
root, win, store, server = make("a")
check("server running at start", server.running)
win.on_close(); spin(root)
check("running: X -> taskbar", state(root) == "iconic", state(root))
check("running: server keeps running", server.running)
check("running: no message", not questions, questions)

# 2. X again from the taskbar while minimized: stays in the taskbar, still no message
win.on_close(); spin(root)
check("minimized: X keeps it in the taskbar", state(root) == "iconic" and server.running, state(root))
check("minimized: no message", not questions, questions)

# 3. server stopped: X quits
win.show_window(); spin(root)
win.stop_server(); spin(root)
check("server stopped", not server.running)
win.on_close(); spin(root)
check("stopped: X quits", not alive(root))
check("stopped: no message", not questions, questions)
check("stopped: logged", "quit: Quit in the app" in log(), log())

# 4. server never started: X quits
root, win, store, server = make("b", auto_start=False)
check("server not started", not server.running)
win.on_close(); spin(root)
check("not started: X quits", not alive(root))

print("--- app.log ---")
print(log())
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
