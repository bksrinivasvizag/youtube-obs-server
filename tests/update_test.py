"""Tests for updates from GitHub Releases in app.py (no network: GitHub is faked)."""
import hashlib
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
fails = []
REAL_PLATFORM, REAL_EXE = sys.platform, sys.executable


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


def expect_error(name, fn, text):
    try:
        fn()
        check(name, False, "no error")
    except OSError as exc:
        check(name, text in str(exc), str(exc))


NEW = "2.9.0"
new_app = (APP_DIR / "app.py").read_text(encoding="utf-8").replace(f'APP_VERSION = "{app.APP_VERSION}"',
                                                                    f'APP_VERSION = "{NEW}"')
files = {"app.py": new_app.encode(), "YouTubeOBSServer-Setup-2.9.0.exe": b"MZ fake installer"}
sums = "".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in files.items())
release_json = {"tag_name": f"v{NEW}", "html_url": "https://example.invalid/releases/v2.9.0", "body": "notes",
                "assets": [{"name": n, "browser_download_url": f"https://dl.invalid/{n}"}
                           for n in list(files) + ["SHA256SUMS.txt"]]}
served = {"https://dl.invalid/SHA256SUMS.txt": sums.encode(), **{f"https://dl.invalid/{n}": d for n, d in files.items()},
          app.UPDATE_API: json.dumps(release_json).encode()}
requests = []


def fake_get(url, timeout, limit):
    requests.append(url)
    if url not in served:
        raise OSError(f"404 {url}")
    return served[url]


app.http_get = fake_get

# versions and the release ----------------------------------------------------------------------
check("2.1.10 is newer than 2.1.9", app.version_tuple("2.1.10") > app.version_tuple("v2.1.9"))
check("same version isn't newer", not app.Release(app.APP_VERSION, "", {}).newer)
release = app.latest_release()
check("reads the latest release", release.version == NEW and release.newer and "app.py" in release.assets)
check("asks GitHub's releases API for this repository", requests[-1].startswith("https://api.github.com/repos/")
      and app.UPDATE_REPO in requests[-1])
check("checksum file parsed", app.parse_checksums(sums)["app.py"] == hashlib.sha256(files["app.py"]).hexdigest())

# downloads are checked -------------------------------------------------------------------------
path = app.download_update(release, "app.py", tmp / "updates")
check("app.py downloaded and checked", path.read_bytes() == files["app.py"])
path = app.download_update(release, "installer", tmp / "updates")
check("Windows installer downloaded and checked", path.name == "YouTubeOBSServer-Setup-2.9.0.exe")
served["https://dl.invalid/app.py"] = files["app.py"] + b"\n# changed"
expect_error("damaged download refused", lambda: app.download_update(release, "app.py", tmp / "u2"), "checksum")
wrong = new_app.replace(f'APP_VERSION = "{NEW}"', 'APP_VERSION = "2.8.0"').encode()
served["https://dl.invalid/app.py"] = wrong
served["https://dl.invalid/SHA256SUMS.txt"] = sums.replace(hashlib.sha256(files["app.py"]).hexdigest(),
                                                           hashlib.sha256(wrong).hexdigest()).encode()
expect_error("app.py of another version refused", lambda: app.download_update(release, "app.py", tmp / "u3"), "isn't version")
served["https://dl.invalid/app.py"] = files["app.py"]
served["https://dl.invalid/SHA256SUMS.txt"] = sums.encode()
expect_error("no file for this computer", lambda: app.download_update(app.Release(NEW, "", {}), "app.py", tmp / "u4"),
             "no update file")

# how each kind of install updates -------------------------------------------------------------
real_file = app.__file__
try:
    sys.platform = "win32"; sys.frozen = True
    check("Windows app -> installer", app.update_method() == "installer")
    sys.platform = "darwin"
    check("PyInstaller Mac app -> release page", app.update_method() == "page")
    del sys.frozen
    app.__file__ = "/Applications/YouTube OBS Server.app/Contents/MacOS/../Resources/app.py"
    check("Mac app bundle -> replace app.py", app.update_method() == "app.py")
    app.__file__ = "/Users/me/code/youtube-obs-server/app.py"
    check("source checkout -> release page", app.update_method() == "page")
finally:
    sys.platform = REAL_PLATFORM
    app.__file__ = real_file
    if hasattr(sys, "frozen"):
        del sys.frozen

# installing: app.py swap with a backup and a helper; Windows installer arguments -------------
started = []
real_popen = app.subprocess.Popen
app.subprocess.Popen = lambda *a, **k: started.append((a, k))
try:
    target = tmp / "bundle" / "app.py"
    target.parent.mkdir()
    target.write_text("old app\n", encoding="utf-8")
    app.start_update(tmp / "updates" / "app.py", "app.py", NEW, 8081, target=target)
    check("app.py replaced", target.read_bytes() == files["app.py"])
    check("previous app.py kept", (tmp / "app-before-update.py").read_text(encoding="utf-8") == "old app\n")
    check("helper written", (tmp / "update_helper.py").exists())
    # the Mac app's app.py is read-only, and a read-only backup from the last update used to stop every later update
    os.chmod(target, 0o444)
    os.chmod(tmp / "app-before-update.py", 0o444)
    target_mode = target.stat().st_mode
    try:
        app.start_update(tmp / "updates" / "app.py", "app.py", NEW, 8081, target=target)
        second_ok = True
    except PermissionError as exc:
        second_ok = str(exc)
    check("updates again over a read-only backup", second_ok is True, second_ok)
    check("the backup stays writable for the next update", os.access(tmp / "app-before-update.py", os.W_OK))
    check("the app's own app.py keeps its permissions", target.stat().st_mode == target_mode)
    check("the backup holds the version that was replaced", (tmp / "app-before-update.py").read_bytes() == files["app.py"])
    os.chmod(target, 0o644)
    args = started[-1][0][0]
    command = json.loads(args[-1])
    check("helper started with version, port and the restart command", args[2] == "update_helper.py" or
          args[2].endswith("update_helper.py") and NEW in args and "8081" in args and "--startup" in command, args)
    os.environ["LOCALAPPDATA"] = str(tmp / "LocalAppData")
    sys.executable = str(tmp / "LocalAppData" / "Programs" / "YouTube OBS Server" / "YouTubeOBSServer.exe")
    app.start_update(Path("C:/x/YouTubeOBSServer-Setup-2.9.0.exe"), "installer", NEW, 8081)
    line = started[-1][0][0][-1]
    check("installer runs silently, restarts the app, for this user", all(s in line for s in
          ("/VERYSILENT", "/RESTARTAPP", "/CURRENTUSER")) and "ping -n 4" in line, line)
    sys.executable = "C:/Program Files/YouTube OBS Server/YouTubeOBSServer.exe"
    app.start_update(Path("C:/x/YouTubeOBSServer-Setup-2.9.0.exe"), "installer", NEW, 8081)
    check("all-users install updates for all users", "/ALLUSERS" in started[-1][0][0][-1])
finally:
    app.subprocess.Popen = real_popen
    sys.executable = REAL_EXE


# the window -------------------------------------------------------------------------------------
class FakeBar:
    def __init__(self, on_click): self.on_click, self.entries, self.powering_off = on_click, [], False
    def set_menu(self, entries): self.entries = list(entries)
    def set_status(self, running, tooltip): pass
    def set_dock_icon(self, visible): pass
    def activate(self): pass


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def spin(root, seconds=0.5):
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


def make(name):
    sys.platform = "darwin"
    app.start_menu_bar = lambda on_click: FakeBar(on_click)
    store = app.Store(tmp / f"{name}.json")
    store.update(port=free_port(), allow_network=False)
    scheduler = app.Scheduler(store)
    root = app.tk.Tk()
    win = app.App(root, store, app.ServerController(store, scheduler), scheduler, app.SingleInstance(), False)
    spin(root)
    return root, win, store


installed = []
app.messagebox.askyesno = lambda *a, **k: True
app.update_method = lambda: "app.py"
app.download_update = lambda release, method, folder: folder / "app.py"
app.start_update = lambda path, method, version, port, target=None: installed.append((method, version))
opened = []
app.webbrowser.open = lambda url: opened.append(url)
try:
    root, win, store = make("ui")
    check("update settings on by default / off", store.get("update_check") is True
          and store.get("update_auto_install") is False)
    win.check_updates(manual=True)
    spin(root, 1.0)
    check("Settings shows the new version", f"Version {NEW} is available" in win.update_status.cget("text"),
          win.update_status.cget("text"))
    check("Install button ready", str(win.update_btn.cget("state")) == "normal" and NEW in win.update_btn.cget("text"))
    check("footer button shown", win.footer_update_btn.winfo_ismapped())
    check("menu bar offers the update", any(e and e[1] == "update" and NEW in e[0] for e in win.menubar.entries))
    check("logged once", (tmp / "app.log").read_text(encoding="utf-8").count(f"version {NEW} is available") == 1)
    win.check_updates(manual=True); spin(root, 1.0)
    check("checking again doesn't log it again",
          (tmp / "app.log").read_text(encoding="utf-8").count(f"version {NEW} is available") == 1)
    win.menu_action("update")
    spin(root, 1.0)
    check("one click installs it", installed == [("app.py", NEW)], installed)
    check("app quits for the update", not alive(root))
    check("logged the update", f"quit: updating to version {NEW}" in (tmp / "app.log").read_text(encoding="utf-8"))

    root, win, store = make("auto")
    installed.clear()
    win.check_updates(install=True)  # what 03:00 does when "install automatically" is on
    spin(root, 1.0)
    check("automatic install doesn't ask and installs", installed == [("app.py", NEW)] and not alive(root))

    root, win, store = make("page")
    app.update_method = lambda: "page"
    win.check_updates(manual=True); spin(root, 1.0)
    win.install_update(); spin(root)
    check("other installs open the release page", opened == [release_json["html_url"]] and alive(root), opened)
    root.destroy()

    root, win, store = make("same")
    served[app.UPDATE_API] = json.dumps({**release_json, "tag_name": f"v{app.APP_VERSION}"}).encode()
    win.check_updates(manual=True); spin(root, 1.0)
    check("up to date", "newest version" in win.update_status.cget("text"), win.update_status.cget("text"))
    check("no footer button when up to date", not win.footer_update_btn.winfo_ismapped())
    del served[app.UPDATE_API]
    win.check_updates(manual=True); spin(root, 1.0)
    check("no internet / not published: explains", "Couldn't check" in win.update_status.cget("text"))
    root.destroy()
finally:
    sys.platform = REAL_PLATFORM

print()
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
