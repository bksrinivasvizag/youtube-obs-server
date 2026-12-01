"""Tests app.log lines for server starts and stops (so a stopped server can be explained later), and the retry when
the port is still busy as the app opens."""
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
app.START_RETRY_INTERVAL_MS = 200  # quicker than the real 2 s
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


def log():
    p = tmp / "app.log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def make(name, port, at_login=False):
    store = app.Store(tmp / f"{name}.json")
    store.update(port=port, allow_network=False, auto_start=True, start_minimized=False)
    scheduler = app.Scheduler(store)
    server = app.ServerController(store, scheduler)
    root = app.tk.Tk()
    win = app.App(root, store, server, scheduler, app.SingleInstance(), at_login)
    spin(root, 0.3)
    return root, win, server


def block(port):
    sock = socket.socket()
    sock.bind(("127.0.0.1", port))
    sock.listen(5)
    return sock


# 1. starts and stops are logged, with what did it
port = free_port()
root, win, server = make("a", port)
check("opened: server running", server.running)
check("opened: start logged", f"server started on port {port} (app opened)" in log(), log())
win.toggle_server(); spin(root, 0.1)
check("Stop server button: logged", "server stopped (Stop server in the window)" in log(), log())
win.toggle_server(); spin(root, 0.1)
check("Start server button: logged", f"server started on port {port} (Start server in the window)" in log(), log())
win.menu_action("stop"); spin(root, 0.1)
check("menu bar Stop: logged", "server stopped (menu bar menu)" in log(), log())
win.menu_action("start"); spin(root, 0.1)
check("menu bar Start: logged", f"server started on port {port} (menu bar menu)" in log(), log())
win.restart_server("test restart"); spin(root, 0.1)
check("restart: logged both ways", "server restarting (test restart)" in log()
      and f"server started on port {port} (test restart)" in log() and server.running, log())
before = log().count("server stopped")
win.stop_server(); win.stop_server(); spin(root, 0.1)
check("stopping a stopped server logs once", log().count("server stopped") == before + 1, log())
win.shutdown_now("quit: test 1")
spin(root, 0.1)

# 2. at sign-in
port = free_port()
root, win, server = make("b", port, at_login=True)
check("sign-in: start logged", f"server started on port {port} (at sign-in)" in log(), log())
win.shutdown_now("quit: test 2")
spin(root, 0.1)

# 3. port busy when the app opens, free a moment later -> it starts by itself
port = free_port()
blocker = block(port)
root, win, server = make("c", port)
check("busy: not running yet", not server.running)
check("busy: status says retrying", "retrying" in win.status_text.cget("text"), win.status_text.cget("text"))
check("busy: logged once", log().count(f"server: port {port} is in use") == 1, log())
spin(root, 0.5)
check("busy: still only one log line while retrying", log().count(f"server: port {port} is in use") == 1, log())
blocker.close()
spin(root, 0.8)
check("busy then free: server started", server.running and "Running" in win.status_text.cget("text"),
      win.status_text.cget("text"))
check("busy then free: start logged", f"server started on port {port} (app opened)" in log(), log())
check("busy then free: no retry left", win.start_retry_job is None)
win.shutdown_now("quit: test 3")
spin(root, 0.1)

# 4. port busy the whole time -> gives up after START_RETRY_SECONDS, says why, and stops trying
app.START_RETRY_SECONDS = 1
port = free_port()
blocker = block(port)
root, win, server = make("d", port)
spin(root, 1.5)
check("still busy: not running", not server.running)
check("still busy: gave up and logged it", f"server couldn't start on port {port}" in log(), log())
check("still busy: message in the window", "Couldn't start the server" in win.message.cget("text"),
      win.message.cget("text"))
check("still busy: status says in use", win.status_text.cget("text") == f"Port {port} is in use",
      win.status_text.cget("text"))
gave_up = log().count(f"server couldn't start on port {port}")
spin(root, 0.6)
check("still busy: no more tries", log().count(f"server couldn't start on port {port}") == gave_up == 1, log())
win.shutdown_now("quit: test 4")
spin(root, 0.1)
blocker.close()

# 5. Start server pressed while retrying: one attempt, retry cancelled; quitting while retrying is clean
app.START_RETRY_SECONDS = 30
port = free_port()
blocker = block(port)
root, win, server = make("e", port)
check("retrying before the button", win.start_retry_job is not None)
blocker.close()
win.toggle_server(); spin(root, 0.6)
check("button while retrying: running, retry cancelled", server.running and win.start_retry_job is None)
check("button while retrying: started once", log().count(f"server started on port {port}") == 1, log())
win.stop_server("test"); spin(root, 0.1)
blocker = block(port)
win.start_server(quiet=True, why="test", retry_until=time.monotonic() + 30)
check("retry pending", win.start_retry_job is not None)
win.shutdown_now("quit: while retrying")
check("quit while retrying: retry cancelled", win.start_retry_job is None)
spin(root, 0.5)
blocker.close()

# 6. `--quit` on a Mac isn't called the Windows taskbar menu any more
REAL = sys.platform
sys.platform = "darwin"
try:
    port = free_port()
    root, win, server = make("f", port)
    win.events.put(("quit", None))
    spin(root, 0.5)
finally:
    sys.platform = REAL
check("--quit on a Mac: its own wording", "quit: asked to stop and close (--quit)" in log(), log())

print("--- app.log ---")
print(log())
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
