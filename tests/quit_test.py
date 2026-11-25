"""Tests how YouTubeOBS-Server-v2.1/app.py answers Quit requests from macOS or other apps (run on Windows, faking macOS)."""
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
REAL = sys.platform


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


class FakeBar:
    def __init__(self, on_click):
        self.on_click, self.powering_off_at = on_click, 0.0

    @property
    def powering_off(self):
        return bool(self.powering_off_at) and time.monotonic() - self.powering_off_at < 300

    def power_off(self):  # what MacMenuBar._power_off does
        self.powering_off_at = time.monotonic()
        self.on_click("power_off")

    def set_menu(self, entries): pass
    def set_status(self, running, tooltip): pass
    def set_dock_icon(self, visible): pass
    def activate(self): pass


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


bars = []


def make(name):
    sys.platform = "darwin"
    app.start_menu_bar = lambda on_click: bars.append(FakeBar(on_click)) or bars[-1]
    store = app.Store(tmp / f"{name}.json")
    store.update(port=free_port(), allow_network=False, auto_start=True)
    scheduler = app.Scheduler(store)
    server = app.ServerController(store, scheduler)
    root = app.tk.Tk()
    win = app.App(root, store, server, scheduler, app.SingleInstance(), True)  # at sign-in: starts hidden
    spin(root, 0.6)
    return root, win, store, server


def log():
    p = tmp / "app.log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


try:
    # 1. hidden in the menu bar: an outside Quit (Vorssaint) is ignored
    root, win, store, server = make("a")
    check("starts hidden", win.window_hidden)
    root.tk.call("::tk::mac::Quit")  # what macOS / another app's Quit runs
    spin(root)
    check("hidden: outside Quit ignored, app keeps running", alive(root) and server.running)
    check("hidden: logged as ignored", "ignored a Quit from another app" in log(), log())
    # ... and a log out right after makes it quit
    bars[-1].power_off()
    spin(root)
    check("log out after an ignored Quit -> quits", not alive(root) and not server.running)
    check("logged the log out", "logging out, restarting or shutting down" in log())

    # 2. hidden, log out announced first, then the Quit
    root, win, store, server = make("b")
    bars[-1].power_off()
    spin(root)
    check("log out alone doesn't quit", alive(root) and server.running)
    root.tk.call("::tk::mac::Quit")
    spin(root)
    check("Quit while logging out -> quits", not alive(root) and not server.running)
    check("logged as quit while logging out", "requested by macOS or another app while logging out" in log())

    # 3. window open: an outside Quit is obeyed (as before)
    root, win, store, server = make("c")
    win.show_window()
    spin(root)
    root.tk.call("::tk::mac::Quit")
    spin(root)
    check("window open: outside Quit obeyed", not alive(root) and not server.running)

    # 4. menu-bar-only off (Dock icon): outside Quit obeyed even when minimized
    root, win, store, server = make("d")
    win.set_menu_bar_only(False)
    win.hide_window()
    spin(root)
    root.tk.call("::tk::mac::Quit")
    spin(root)
    check("Dock mode: outside Quit obeyed", not alive(root))

    # 5. the app's own Quit always works, even when hidden
    root, win, store, server = make("e")
    win.menu_action("quit")
    spin(root)
    check("Quit in the menu bar menu quits", not alive(root) and not server.running)
    check("logged the app's own Quit", "quit: Quit in the app" in log())

    # 6. red close button while in the menu bar: hides, and the Quit that Vorssaint sends next is ignored
    root, win, store, server = make("f")
    win.show_window(); spin(root)
    win.on_close(); spin(root)
    root.tk.call("::tk::mac::Quit"); spin(root)
    check("close button then Vorssaint's Quit: still running", alive(root) and server.running and win.window_hidden)
    win.quit_app(); spin(root)
finally:
    sys.platform = REAL

print("--- app.log ---")
print(log())
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
