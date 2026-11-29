"""Tests "Stop server and close" from the Windows taskbar menu: `app --quit` asks the running copy to stop its server
and close, never opens a window itself, and the menu item is written to Windows' jump list."""
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

APP_DIR = Path(sys.argv[1])
REAL_APPDATA = os.environ.get("APPDATA", "")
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


def log():
    p = tmp / "app.log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def make(name):
    app.INSTANCE_PORT = free_port()  # never the real app's port: it may be running on this computer
    instance = app.SingleInstance()
    assert instance.acquire()
    store = app.Store(tmp / f"{name}.json")
    store.update(port=free_port(), allow_network=False, auto_start=True)
    scheduler = app.Scheduler(store)
    server = app.ServerController(store, scheduler)
    root = app.tk.Tk()
    win = app.App(root, store, server, scheduler, instance, False)
    spin(root, 0.6)
    return root, win, store, server, instance


def in_background(fn):
    """notify_running_copy waits for the answer, which comes from the app's own thread; run it beside the window."""
    result = {}
    thread = threading.Thread(target=lambda: result.update(value=fn()), daemon=True)
    thread.start()
    return thread, result


# 1. --quit while the app runs (minimized, server running): server stops, app closes, no question asked
root, win, store, server, instance = make("a")
asked = []
app.messagebox.askyesno = lambda *a, **k: asked.append(a) or True
win.hide_window(); spin(root)
check("running before", server.running and alive(root))
thread, result = in_background(lambda: app.SingleInstance.notify_running_copy(app.INSTANCE_QUIT))
spin(root, 1.0)
thread.join(3)
check("--quit: running copy answered", result.get("value") is True, result)
check("--quit: app closed", not alive(root))
check("--quit: server stopped", not server.running)
check("--quit: no question asked", not asked, asked)
check("--quit: logged", "quit: Stop server and close (taskbar menu)" in log(), log())
if instance.sock:
    instance.sock.close()
    instance.sock = None

# 2. a normal second launch still only brings the window forward
root, win, store, server, instance = make("b")
hint = win.message.cget("text")
check("bottom line: how to close", hint == app.close_hint() and "Stop server, then" in hint, hint)
if sys.platform == "win32":
    check("bottom line: mentions the taskbar menu", app.JUMP_LIST_QUIT in hint, hint)
win.flash("Copied")
check("bottom line: a message replaces it", win.message.cget("text") == "Copied")
win.root.after_cancel(win.flash_job)
win.message.configure(text=app.close_hint(), style="Muted.TLabel")  # what the 5-second timer does
footer = win.message.master
check("bottom line: footer is packed before the tabs (never cut off)",
      win.root.nametowidget(footer.winfo_parent()).pack_slaves().index(footer)
      < win.root.nametowidget(footer.winfo_parent()).pack_slaves().index(win.notebook))
win.hide_window(); spin(root)
check("minimized before", root.state() == "iconic", root.state())
thread, result = in_background(app.SingleInstance.notify_running_copy)
spin(root, 1.0)
thread.join(3)
check("second launch: window shown", alive(root) and root.state() == "normal", alive(root) and root.state())
check("second launch: server still running", server.running)
win.shutdown_now("test done")
spin(root, 0.2)
instance.sock.close()
instance.sock = None

# 3. `app --quit` with nothing running: returns at once, opens no window, starts nothing
app.INSTANCE_PORT = free_port()
made = []
real_tk = app.tk.Tk
app.tk.Tk = lambda *a, **k: made.append(1) or real_tk(*a, **k)
sys.argv = ["app.py", "--quit"]
started = time.monotonic()
code = app.main()
app.tk.Tk = real_tk
check("--quit alone: exit code 0", code == 0, code)
check("--quit alone: quick", time.monotonic() - started < 3, time.monotonic() - started)
check("--quit alone: no window", not made)
check("--quit alone: didn't start the app", "start, version" not in log(), log())

# 4. Windows: the jump list item is written (under a test app ID, so the real app's menu is untouched)
if sys.platform == "win32":
    folder = Path(REAL_APPDATA) / "Microsoft/Windows/Recent/CustomDestinations"
    before = time.time() - 1
    error = ""
    try:
        app.set_windows_jump_list(sys.executable, app_id="BrahmaKumaris.YouTubeOBSServer.Test")
    except Exception as exc:  # noqa: BLE001
        error = repr(exc)
    check("jump list: written without errors", not error, error)
    title, arg, exe = (s.encode("utf-16-le") for s in (app.JUMP_LIST_QUIT, "--quit", sys.executable))
    written = [p for p in folder.glob("*.customDestinations-ms") if p.stat().st_mtime >= before]
    ours = [p for p in written if title in p.read_bytes() and arg in p.read_bytes() and exe in p.read_bytes()]
    check("jump list: has 'Stop server and close' starting --quit", bool(ours), [p.name for p in written])
    for p in ours:  # remove the test app ID's list again
        try:
            p.unlink()
        except OSError:
            pass

print("--- app.log ---")
print(log())
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
