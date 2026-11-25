"""Tests for the old-Mac-server fix in YouTubeOBS-Server-v2/app.py. Runs on Windows by faking macOS where needed."""
import errno
import os
import plistlib
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

APP_DIR = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(tmp)
os.environ["XDG_CONFIG_HOME"] = str(tmp)
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

fails = []
HAS_SCHEDULER = hasattr(app, "Scheduler")  # 2.1.0 adds a scheduler to the server and window
print("testing", app.APP_VERSION)


def make_server(store):
    return app.ServerController(store, app.Scheduler(store)) if HAS_SCHEDULER else app.ServerController(store)


def make_app(root, store, server, instance, at_login):
    if HAS_SCHEDULER:
        return app.App(root, store, server, server.scheduler, instance, at_login)
    return app.App(root, store, server, instance, at_login)


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


REAL_PLATFORM = sys.platform

# 1. macOS/Linux bind refuses a port that already has a listener -----------------------------
sys.platform = "darwin"
try:
    port = free_port()
    old = socket.socket()
    old.bind(("127.0.0.1", port))
    old.listen(5)  # plays the old server.py on 127.0.0.1
    s = socket.socket()
    try:
        app.bind_exclusive(s, ("0.0.0.0", port))
        check("bind refused when old server listens", False, "bind succeeded")
    except OSError as exc:
        check("bind refused when old server listens", exc.errno == errno.EADDRINUSE, repr(exc))
    finally:
        s.close()
        old.close()
    s = socket.socket()
    try:
        app.bind_exclusive(s, ("127.0.0.1", port))
        check("bind works on a free port", True)
    except OSError as exc:
        check("bind works on a free port", False, repr(exc))
    finally:
        s.close()

    # 2. finding the old LaunchAgents -----------------------------------------------------------
    agents_dir = tmp / "LaunchAgents"
    agents_dir.mkdir()
    app.MAC_AGENTS_DIR = agents_dir
    app.MAC_AGENT = agents_dir / "com.youtubeobs.server.plist"
    (agents_dir / "com.youtube.obs.server.plist").write_bytes(plistlib.dumps(
        {"Label": "com.youtube.obs.server", "ProgramArguments": ["/opt/homebrew/bin/python3", "/Users/studio/youtube-obs/server.py"]}))
    (agents_dir / "my.custom.plist").write_bytes(plistlib.dumps(
        {"Label": "my.custom", "ProgramArguments": ["/usr/bin/python3", "/Users/sshyd_tv/Youtube-obs-5/server.py"]}))
    app.MAC_AGENT.write_bytes(plistlib.dumps({"Label": "com.youtubeobs.server", "ProgramArguments": ["/x/server.py"]}))
    (agents_dir / "com.other.thing.plist").write_bytes(plistlib.dumps({"Label": "com.other.thing", "ProgramArguments": ["/bin/true"]}))
    (agents_dir / "broken.plist").write_text("not a plist")
    found = app.legacy_mac_agents()
    labels = sorted(a["label"] for a in found)
    check("finds both old setups, skips the app's own and others", labels == ["com.youtube.obs.server", "my.custom"], labels)
    check("reports the script path", any(a["script"] == "/Users/studio/youtube-obs/server.py" for a in found))

    # 3. turning one off ------------------------------------------------------------------------
    calls = []

    def fake_run(cmd, **_kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 3 if cmd[1] == "bootout" else 0)  # bootout "not loaded" -> unload fallback

    real_run = app.subprocess.run
    app.subprocess.run = fake_run
    app.os.getuid = lambda: 501
    agent = next(a for a in found if a["label"] == "com.youtube.obs.server")
    moved = app.disable_legacy_mac_agent(agent)
    app.subprocess.run = real_run
    check("bootout called", calls[0] == ["launchctl", "bootout", "gui/501/com.youtube.obs.server"], calls)
    check("unload fallback called", calls[1][:2] == ["launchctl", "unload"], calls)
    check("plist moved to backup", moved.exists() and not agent["path"].exists() and moved.parent.name == "old-server-backup")
    check("only the other old setup remains", [a["label"] for a in app.legacy_mac_agents()] == ["my.custom"])
finally:
    sys.platform = REAL_PLATFORM

# 4. setting survives reload --------------------------------------------------------------------
store_path = tmp / "s.json"
st = app.Store(store_path)
st.update(keep_old_mac_server=True)
check("keep_old_mac_server saved", app.Store(store_path).get("keep_old_mac_server") is True)
check("default is False", app.default_settings()["keep_old_mac_server"] is False)

# 5. window flow (Tk) ---------------------------------------------------------------------------
fake_agents = [{"path": tmp / "fake.plist", "label": "com.youtube.obs.server", "script": "/Users/x/youtube-obs/server.py"}]
disabled = []
app.legacy_mac_agents = lambda: list(fake_agents)
app.disable_legacy_mac_agent = lambda a: disabled.append(a["label"]) or tmp
app.wait_for_free_port = lambda port, seconds=6.0: True
asked = []


def run_app(answer, keep_flag=False, at_login=False):
    store = app.Store(tmp / f"gui-{answer}-{keep_flag}.json")
    store.update(port=free_port(), allow_network=False, auto_start=True, keep_old_mac_server=keep_flag)
    server = make_server(store)
    app.messagebox.askyesno = lambda *a, **k: asked.append(a[0]) or answer
    root = app.tk.Tk()
    root.withdraw()
    win = make_app(root, store, server, app.SingleInstance(), at_login)
    end = time.monotonic() + 2.5
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)
    return root, win, store, server


asked.clear()
root, win, store, server = run_app(True)
check("asks at startup", len(asked) == 1, asked)
check("Yes turns the old server off", disabled == ["com.youtube.obs.server"], disabled)
check("Yes then starts the server", server.running)
check("button enabled again", str(win.power_btn.cget("state")) == "normal")
server.stop(); root.destroy()

asked.clear(); disabled.clear()
root, win, store, server = run_app(False)
check("No keeps the old server", disabled == [])
check("No remembers the choice", store.get("keep_old_mac_server") is True)
check("No still starts the server", server.running)
server.stop(); root.destroy()

asked.clear()
root, win, store, server = run_app(False, keep_flag=True)
check("not asked again when kept", asked == [], asked)
check("server starts normally when kept", server.running)
# 6. Start server fails because the port is taken -> asks again
server.stop()
blocker = socket.socket()
blocker.bind(("127.0.0.1", store.get("port")))
blocker.listen(5)
offered = []
win.offer_old_server_shutdown = lambda agents, start_after: offered.append(start_after)
win.start_server()  # not quiet, like pressing the button
check("busy port + old server -> offer shown", offered == [True], offered)
check("status shows port in use", "in use" in win.status_text.cget("text"), win.status_text.cget("text"))
win.start_server(quiet=True)
check("quiet start doesn't pop up", offered == [True], offered)
check("quiet flash mentions old server", "server.py" in win.message.cget("text"), win.message.cget("text"))
blocker.close()
root.destroy()

print()
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
