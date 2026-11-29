"""Tests the full control page (/admin) and its API: who may use it (this computer, or the admin PIN on other
devices), protection against other websites, and every change it can make (routes, schedule, settings, play)."""
import json
import os
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

APP_DIR = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

app.data_dir = lambda: tmp
app.lan_addresses = lambda: ["192.168.1.20"]
fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
store = app.Store(tmp / "settings.json")
store.update(port=port, allow_network=False, pin="4321")
reasons = []
store.listeners.append(reasons.append)
scheduler = app.Scheduler(store)
server = app.ServerController(store, scheduler)
server.start()
base = f"http://127.0.0.1:{port}"
CH = "UC" + "A" * 22


def call(path, body=None, headers=None, page=True, pin=""):
    h = {"X-YTOBS": "1"} if page else {}
    if pin:
        h["X-Admin-Pin"] = pin
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw.startswith(b"{") else {}


def act(action, body, **kw):
    return call("/api/admin/" + action, body, **kw)


try:
    with urllib.request.urlopen(base + "/admin", timeout=5) as r:
        page = r.read().decode()
    check("page served", "– Full control" in page and 'id="tabs"' in page)
    check("page sends its own header", "'X-YTOBS': '1'" in page)

    # who may use it -----------------------------------------------------------------------------
    code, data = call("/api/admin/state", page=False)
    check("without the page header: refused", code == 403 and data.get("adminPinRequired") is False, (code, data))
    code, data = call("/api/admin/state", headers={"Origin": "http://evil.example"})
    check("from another website (Origin): refused", code == 403, (code, data))
    code, data = call("/api/admin/state", headers={"Host": f"evil.example:{port}"})
    check("this computer via another name (DNS rebinding): refused", code == 403, (code, data))
    code, data = call("/api/admin/state")
    check("this computer: no PIN needed", code == 200 and data["local"] is True and data["adminPinSet"] is False, code)
    check("state has routes, schedule, player, qualities", all(k in data for k in ("routes", "schedule", "player", "qualities")))
    check("state never contains the admin PIN", "admin_pin" not in json.dumps(data) and "adminPin\"" not in json.dumps(data))

    real_loopback = app.is_loopback
    app.is_loopback = lambda address: False  # requests now count as coming from another device
    try:
        code, data = call("/api/admin/state")
        check("other device, no admin PIN set: refused, PIN won't help",
              code == 403 and data["adminPinRequired"] is False and "only on the computer" in data["error"], data)
        store.update(admin_pin="9876")
        code, data = call("/api/admin/state", pin="4321")
        check("other device: remote PIN doesn't open it", code == 403 and data["adminPinRequired"] is True, data)
        code, data = call("/api/admin/state", pin="9876")
        check("other device: admin PIN opens it", code == 200 and data["local"] is False, (code, data))
        code, data = act("settings", {"updateCheck": False}, pin="0000")
        check("other device: changes need the admin PIN too", code == 403, code)
        code, data = act("settings", {"updateCheck": False}, pin="9876")
        check("other device with admin PIN: can change settings", code == 200 and store.get("update_check") is False, data)
    finally:
        app.is_loopback = real_loopback
        server.admin_guard.failures.clear()

    # routes -------------------------------------------------------------------------------------
    code, data = act("route-save", {"original": "", "path": "test", "name": "Test channel", "link": CH, "switchable": False})
    check("add route", code == 200 and store.find_route("/test")["source"] == CH and "state" in data, data)
    code, data = act("route-save", {"original": "", "path": "/admin", "name": "x", "link": CH})
    check("reserved path refused", code == 400 and "used by the app" in data["error"], data)
    code, data = act("route-save", {"original": "", "path": "/bad", "name": "x", "link": "not a link"})
    check("bad link refused", code == 400, data)
    paths = [r["path"] for r in store.get("routes")]
    act("route-move", {"path": "/test", "step": -1})
    check("move up", [r["path"] for r in store.get("routes")].index("/test") == paths.index("/test") - 1)
    code, data = act("route-save", {"original": "/test", "path": "/test2", "name": "Renamed", "link": CH, "switchable": True})
    check("edit route (new path and name)", code == 200 and store.find_route("/test") is None
          and store.find_route("/test2")["name"] == "Renamed" and store.find_route("/test2")["switchable"], data)

    # play and recent ----------------------------------------------------------------------------
    code, data = act("play", {"path": "/youtubelink", "channel": "/peace"})
    check("play a channel", code == 200 and store.find_route("/youtubelink")["type"] == "channel", data)
    code, data = act("play", {"path": "/youtubelink", "link": "dQw4w9WgXcQ"})
    check("play a link", code == 200 and store.find_route("/youtubelink")["source"] == "dQw4w9WgXcQ", data)
    act("recent-clear", {})
    check("clear recent", store.get("recent") == [])

    # schedule -----------------------------------------------------------------------------------
    code, data = act("schedule-save", {"id": "", "time": "06:30", "days": [0, 1, 2, 3, 4], "path": "/youtubelink",
                                       "channel": "/murlis", "enabled": True})
    entries = store.get("schedule")
    check("add schedule item (channel)", code == 200 and len(entries) == 1 and entries[0]["days"] == [0, 1, 2, 3, 4], data)
    entry_id = entries[0]["id"]
    code, data = act("schedule-save", {"id": "", "time": "6:30", "days": [], "path": "/youtubelink", "channel": "/murlis"})
    check("no days refused", code == 400 and "day" in data["error"], data)
    code, data = act("schedule-save", {"id": "", "time": "07:00", "days": [0], "path": "/peace", "channel": "/murlis"})
    check("non-switchable route refused", code == 400, data)
    code, data = act("schedule-save", {"id": entry_id, "time": "07:15", "days": [5, 6], "path": "/youtubelink",
                                       "link": "dQw4w9WgXcQ", "enabled": True})
    entries = store.get("schedule")
    check("edit schedule item (link, new time)", code == 200 and len(entries) == 1 and entries[0]["time"] == "07:15"
          and entries[0]["type"] == "video", data)
    act("schedule-enable", {"id": entry_id, "enabled": False})
    check("turn item off", store.get("schedule")[0]["enabled"] is False)
    store.play("/youtubelink", "channel", store.find_route("/peace")["source"], "x")
    code, data = act("schedule-play", {"id": entry_id})
    check("play now", code == 200 and store.find_route("/youtubelink")["source"] == "dQw4w9WgXcQ", data)
    code, data = act("schedule-delete", {"id": entry_id})
    check("delete item", code == 200 and store.get("schedule") == [], data)
    code, data = act("schedule-delete", {"id": "nope"})
    check("missing item -> 404", code == 404, code)

    # settings -----------------------------------------------------------------------------------
    reasons.clear()
    code, data = act("settings", {"player": {"autoplay": False, "quality": "720", "nonsense": True},
                                  "scheduleEnabled": False, "updateAutoInstall": True})
    s = store.snapshot()
    check("player and schedule settings", code == 200 and s["player"]["autoplay"] is False and s["player"]["quality"] == "720"
          and "nonsense" not in s["player"] and s["schedule_enabled"] is False and s["update_auto_install"] is True, data)
    check("the app window is told to refresh its Settings", "web-settings" in reasons, reasons)
    code, data = act("settings", {"remotePin": "ab"})
    check("short remote PIN refused", code == 400 and store.get("pin") == "4321", data)
    code, data = act("settings", {"adminPin": "4321"})
    check("admin PIN equal to remote PIN refused", code == 400 and store.get("admin_pin") == "9876", data)
    code, data = act("settings", {"remotePin": "5555", "adminPin": "7777"})
    check("change both PINs", code == 200 and store.get("pin") == "5555" and store.get("admin_pin") == "7777", data)
    code, data = act("settings", {"adminPin": ""})
    check("remove admin PIN", code == 200 and store.get("admin_pin") == "", data)
    code, data = act("route-delete", {"path": "/test2"})
    check("delete route", code == 200 and store.find_route("/test2") is None, data)

    # the remote still works the same way ---------------------------------------------------------
    req = urllib.request.Request(base + "/api/play", data=json.dumps({"path": "/youtubelink", "channel": "/peace"}).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        check("remote /api/play unchanged", r.status == 200)
finally:
    server.stop()

saved = json.loads((tmp / "settings.json").read_text(encoding="utf-8"))
check("admin PIN saved in settings.json", "admin_pin" in saved)
store2 = app.Store(tmp / "settings.json")
check("settings load again", store2.get("pin") == "5555")
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
