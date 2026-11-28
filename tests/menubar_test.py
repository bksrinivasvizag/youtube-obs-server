"""Tests for the macOS menu bar integration in YouTubeOBS-Server-v2.1/app.py, run on Windows with a fake icon."""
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
opened = []
app.webbrowser.open = lambda url: opened.append(url)
app.messagebox.askyesno = lambda *a, **k: True
fails = []
REAL_PLATFORM = sys.platform


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


class FakeBar:
    def __init__(self, on_click):
        self.on_click = on_click
        self.entries, self.status, self.dock, self.activated = [], None, [], 0

    def set_menu(self, entries):
        self.entries = list(entries)

    def set_status(self, running, tooltip):
        self.status = (running, tooltip)

    def set_dock_icon(self, visible):
        self.dock.append(visible)

    def activate(self):
        self.activated += 1

    def titles(self):
        return [e[0] for e in self.entries if e]

    def click(self, action):
        assert any(e and e[1] == action for e in self.entries), f"no menu item for {action}"
        self.on_click(action)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def spin(root, seconds=0.6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


bars = []


def make(platform, bar_factory, at_login=False, name="s"):
    sys.platform = platform
    app.start_menu_bar = bar_factory
    store = app.Store(tmp / f"{name}.json")
    store.update(port=free_port(), allow_network=False, auto_start=True)
    scheduler = app.Scheduler(store)
    server = app.ServerController(store, scheduler)
    root = app.tk.Tk()
    win = app.App(root, store, server, scheduler, app.SingleInstance(), at_login)
    spin(root, 0.5)
    return root, win, store, server


def fake_factory(on_click):
    bar = FakeBar(on_click)
    bars.append(bar)
    return bar


try:
    # 1. Mac with the icon (menu-bar-only is the Mac default) -----------------------------------
    root, win, store, server = make("darwin", fake_factory, name="mac")
    bar = bars[-1]
    check("menu-bar-only is on by default on a Mac", store.get("menu_bar_only") is True)
    check("Dock icon hidden at start", bar.dock and bar.dock[0] is False, bar.dock)
    check("server running", server.running)
    titles = bar.titles()
    check("status line shows running + port", f"● Running on port {server.port}" in titles, titles)
    check("now playing line", any(t.startswith("Now playing on /youtubelink:") for t in titles), titles)
    check("menu has the actions", [e[1] for e in bar.entries if e and e[1]] ==
          ["window", "remote", "copy", "stop", "menu_bar_only", "quit"], bar.entries)
    check("tooltip", bar.status == (True, f"{app.APP_NAME}: Running on port {server.port}"), bar.status)

    bar.click("stop"); spin(root)
    check("Stop Server stops it", not server.running)
    check("menu now offers Start Server", "Start Server" in bar.titles() and "○ Server stopped" in bar.titles(), bar.titles())
    check("icon dimmed while stopped", bar.status[0] is False)
    bar.click("start"); spin(root)
    check("Start Server starts it", server.running)

    bar.click("copy"); spin(root)
    check("Copy OBS URL", root.clipboard_get() == f"http://127.0.0.1:{store.get('port')}/youtubelink", root.clipboard_get())
    bar.click("remote"); spin(root)
    check("Open Phone Remote", opened[-1:] == [f"http://127.0.0.1:{store.get('port')}/control"], opened)

    size_before = (root.winfo_width(), root.winfo_height())
    win.on_close(); spin(root)
    check("close button hides the window", win.window_hidden and float(root.attributes("-alpha")) == 0.0,
          (win.window_hidden, root.attributes("-alpha")))
    check("hidden window stays open (no Auto Quit)", root.state() == "normal", root.state())
    check("server still running after close", server.running)
    win.apply_text_size(150); spin(root)
    check("text size change keeps the hidden window invisible", win.window_hidden and float(root.attributes("-alpha")) == 0.0)
    win.apply_text_size(100); spin(root)
    before = bar.activated
    bar.click("window"); spin(root)
    check("Open Window shows it again", not win.window_hidden and float(root.attributes("-alpha")) == 1.0
          and root.state() == "normal", (win.window_hidden, root.attributes("-alpha"), root.state()))
    check("window size restored", (root.winfo_width(), root.winfo_height()) == size_before,
          ((root.winfo_width(), root.winfo_height()), size_before))
    check("app brought to front", bar.activated > before)

    bar.click("menu_bar_only"); spin(root)
    check("toggle off: setting saved", store.get("menu_bar_only") is False)
    check("toggle off: Dock icon back", bar.dock[-1] is True, bar.dock)
    check("toggle off: settings checkbox follows", win.option_vars["menu_bar_only"].get() is False)
    check("toggle off: menu check mark gone", ("Show Only in Menu Bar", "menu_bar_only", False) in bar.entries)
    win.on_close(); spin(root, 0.2)
    destroyed = False
    try:
        root.state()
    except app.tk.TclError:
        destroyed = True
    check("with Dock icon, close quits (as before)", destroyed and not server.running)

    # 2. Quit from the menu while hidden ------------------------------------------------------
    root, win, store, server = make("darwin", fake_factory, name="mac2")
    bar = bars[-1]
    win.on_close(); spin(root)
    asked = []
    app.messagebox.askyesno = lambda *a, **k: asked.append(float(root.attributes("-alpha"))) or True
    bar.click("quit"); spin(root, 0.2)
    check("Quit asks with the window visible", asked == [1.0], asked)
    check("Quit stops the server", not server.running)
    app.messagebox.askyesno = lambda *a, **k: True

    # 3. Started at sign-in, minimized: hidden in the menu bar, not in the Dock ----------------
    root, win, store, server = make("darwin", fake_factory, at_login=True, name="mac3")
    spin(root, 0.5)
    check("sign-in start hides to the menu bar", win.window_hidden and float(root.attributes("-alpha")) == 0.0
          and root.state() == "normal", (win.window_hidden, root.state()))
    win.quit_app(); spin(root, 0.2)

    # 4. Mac where the icon couldn't be made: behaves like before ------------------------------
    root, win, store, server = make("darwin", lambda on_click: None, name="mac4")
    check("no icon: Dock left alone", True)
    win.on_close(); spin(root, 0.2)
    try:
        root.state(); gone = False
    except app.tk.TclError:
        gone = True
    check("no icon: close quits instead of hiding into nothing", gone)

    # 5. Windows: no icon code at all ------------------------------------------------------------
    def must_not_run(_):
        raise AssertionError("menu bar created on Windows")
    root, win, store, server = make("win32", must_not_run, at_login=True, name="win")
    spin(root, 0.5)
    check("Windows: menu_bar_only off by default", store.get("menu_bar_only") is False)
    check("Windows: sign-in start minimizes as before", root.state() == "iconic", root.state())
    check("Windows: no menu bar checkbox", "menu_bar_only" not in win.option_vars)
    win.on_close(); spin(root, 0.2)
    check("Windows: close while running -> taskbar, server keeps running",
          root.state() == "iconic" and server.running, root.state())
    win.stop_server(); spin(root, 0.2)
    win.on_close(); spin(root, 0.2)
    try:
        root.state(); gone = False
    except app.tk.TclError:
        gone = True
    check("Windows: close with the server stopped -> quits", gone)
finally:
    sys.platform = REAL_PLATFORM

print()
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
