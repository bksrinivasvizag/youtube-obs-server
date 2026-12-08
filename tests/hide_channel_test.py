"""Tests Hide/Show for channel routes: a hidden channel is left out of the channel lists (phone remote, Now playing,
the full control page's Play tab and the schedule) but its OBS address, control links and schedule items keep working.
Hide/Show is set in the Routes tab of the app and of the full control page, and is kept when a route is edited."""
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
os.environ["XDG_CONFIG_HOME"] = str(tmp)
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

app.data_dir = lambda: tmp


def offline(url, timeout, limit=3_000_000):
    raise urllib.error.URLError("no internet in tests")


app._fetch_text = offline
fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


MURLIS = "UCBqhs3pAhj9d9D6QQq-8UUg"

# 1. settings ------------------------------------------------------------------------------------
store = app.Store(tmp / "settings.json")
check("routes start shown", not any(r["hidden"] for r in store.get("routes")))
store.set_route_hidden("/murlis", True)
check("hide a channel", store.find_route("/murlis")["hidden"] is True)
check("kept after a restart", app.Store(tmp / "settings.json").find_route("/murlis")["hidden"] is True)
store.save_route("/murlis", {"path": "/murlis", "name": "Murlis renamed", "type": "channel", "source": MURLIS})
check("editing the route keeps it hidden", store.find_route("/murlis")["hidden"] is True
      and store.find_route("/murlis")["name"] == "Murlis renamed")
store.save_route("/murlis", {"path": "/murlis", "name": "Madhuban Murlis", "type": "channel", "source": MURLIS, "hidden": True})
routes = store.get("routes")
store.replace_routes(routes)  # import
check("an imported route keeps Hide", store.find_route("/murlis")["hidden"] is True)
try:
    store.set_route_hidden("/nope", True)
    check("unknown route refused", False)
except app.SourceError:
    check("unknown route refused", True)

# 2. the phone remote, control links and the full control page ----------------------------------
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
store.update(port=port, allow_network=False, auto_start=False, schedule_enabled=False)
scheduler = app.Scheduler(store)
server = app.ServerController(store, scheduler)
server.start()
base = f"http://127.0.0.1:{port}"


def call(path, body=None, admin=False):
    headers = {"X-YTOBS": "1"} if admin else {}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw.startswith(b"{") else raw.decode()
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw.startswith(b"{") else raw.decode()


try:
    code, state = call("/api/state")
    murlis = next(r for r in state["routes"] if r["path"] == "/murlis")
    check("remote state says which channels are hidden", murlis["hidden"] is True
          and next(r for r in state["routes"] if r["path"] == "/peace")["hidden"] is False)
    with urllib.request.urlopen(base + "/control", timeout=5) as r:
        remote = r.read().decode()
    check("remote's Channels list leaves hidden channels out",
          "x.type === 'channel' && !x.switchable && !x.hidden" in remote)
    with urllib.request.urlopen(base + "/admin", timeout=5) as r:
        admin = r.read().decode()
    check("full control page: channel lists leave hidden ones out", "(!r.hidden || r.source === also)" in admin)
    check("full control page: Hide/Show button and Hidden badge", "act('route-hide'" in admin and "'Hidden'" in admin)

    code, text = call(f"/murlis")
    check("a hidden channel's OBS address still works", code == 200 and f"live_stream?channel={MURLIS}" in text, code)
    code, text = call("/set?route=/youtubelink&channel=/murlis")
    check("a control link to a hidden channel still works", code == 200
          and store.find_route("/youtubelink")["source"] == MURLIS, text)

    code, data = call("/api/admin/route-hide", {"path": "/peace", "hidden": True}, admin=True)
    check("full control page: Hide", code == 200 and store.find_route("/peace")["hidden"] is True
          and "hidden from the channel lists" in data.get("message", ""), (code, data))
    check("full control page: the answer has the new state", next(
        r for r in data["state"]["routes"] if r["path"] == "/peace")["hidden"] is True)
    code, data = call("/api/admin/route-hide", {"path": "/peace", "hidden": False}, admin=True)
    check("full control page: Show", code == 200 and store.find_route("/peace")["hidden"] is False, (code, data))
    code, data = call("/api/admin/route-hide", {"path": "/nope", "hidden": True}, admin=True)
    check("full control page: unknown route", code == 404, (code, data))
    code, data = call("/api/admin/route-hide", {"path": "/peace", "hidden": True})
    check("without the full control page's header: refused", code == 403 and store.find_route("/peace")["hidden"] is False)
    code, data = call("/api/admin/route-save", {"original": "/murlis", "path": "/murlis", "name": "Madhuban Murlis",
                                                "link": MURLIS, "mode": "live"}, admin=True)
    check("full control page: editing keeps it hidden", code == 200 and store.find_route("/murlis")["hidden"] is True, data)
finally:
    server.stop()

# 3. the app window ------------------------------------------------------------------------------
store.save_entry({"time": "06:00", "days": [0], "path": "/youtubelink", "type": "channel", "source": MURLIS,
                  "title": "Madhuban Murlis"})
root = app.tk.Tk()
win = app.App(root, store, app.ServerController(store, scheduler), scheduler, app.SingleInstance(), False)


def spin(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


try:
    spin(0.3)
    check("Now playing: hidden channel left out", "/murlis" not in win.channel_paths and "/peace" in win.channel_paths,
          win.channel_paths)

    def select(path):
        win.tree.selection_set(path)
        spin(0.1)

    select("/murlis")
    check("Routes tab: hidden channel offers Show", str(win.hide_btn.cget("text")) == "Show channel"
          and str(win.hide_btn.cget("state")) == "normal")
    check("Routes tab: marked hidden", "hidden" in win.tree.item("/murlis", "values")[2])
    select("/youtubelink")
    check("Routes tab: a switchable route can't be hidden", str(win.hide_btn.cget("state")) == "disabled")
    select("/peace")
    check("Routes tab: a channel offers Hide", str(win.hide_btn.cget("text")) == "Hide channel"
          and str(win.hide_btn.cget("state")) == "normal")
    win.toggle_route_hidden()
    spin(0.2)
    check("Hide channel hides it", store.find_route("/peace")["hidden"] is True and "/peace" not in win.channel_paths)
    check("and the button now says Show", str(win.hide_btn.cget("text")) == "Show channel")
    win.toggle_route_hidden()
    spin(0.2)
    check("Show channel shows it again", store.find_route("/peace")["hidden"] is False and "/peace" in win.channel_paths)

    dialog = app.ScheduleDialog(win, None)
    check("new schedule item: hidden channel left out", all(c["path"] != "/murlis" for c in dialog.channels)
          and any(c["path"] == "/peace" for c in dialog.channels))
    dialog.top.destroy()
    entry = store.get("schedule")[0]
    dialog = app.ScheduleDialog(win, entry)
    check("editing an item that plays a hidden channel keeps it", dialog.mode.get() == "channel"
          and dialog.channels[dialog.channel_box.current()]["path"] == "/murlis")
    dialog.top.destroy()
finally:
    win.shutdown_now("test done")

print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
