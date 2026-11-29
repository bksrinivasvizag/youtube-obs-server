"""Tests "Start in FTB": when the app starts, switchable routes start faded to black so nothing plays until someone
chooses; not after an update restart; the schedule doesn't catch up at that start; the setting can be turned off."""
import datetime as dt
import json
import os
import socket
import sys
import tempfile
import urllib.request
from pathlib import Path

APP_DIR = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

app.data_dir = lambda: tmp
fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


def fresh(name):
    (tmp / "app.log").unlink(missing_ok=True)
    store = app.Store(tmp / f"{name}.json")
    return store, app.Scheduler(store)


def write_log(*lines):
    (tmp / "app.log").write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def stamp(minutes_ago):
    return (dt.datetime.now() - dt.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")


# 1. on by default; only switchable routes fade to black
store, scheduler = fresh("a")
check("on by default", store.get("start_ftb") is True)
applied = app.apply_start_ftb(store, scheduler, app.started_after_update())
routes = {r["path"]: r for r in store.get("routes")}
check("applied at start", applied is True)
check("switchable route faded to black", routes["/youtubelink"]["black"] is True)
check("fixed channel routes untouched", not any(r["black"] for r in routes.values() if not r["switchable"]))
check("the schedule won't catch up at this start", scheduler.skip_catch_up is True)
check("logged", "start in FTB: /youtubelink faded to black" in (tmp / "app.log").read_text(encoding="utf-8"))
page = app.player_page(store.find_route("/youtubelink"), store.get("player"))
check("OBS page starts black, no YouTube player", 'src="about:blank"' in page and "display:block;opacity:1" in page)

# 2. turned off: plays as before
store, scheduler = fresh("b")
store.update(start_ftb=False)
check("off: not applied", app.apply_start_ftb(store, scheduler, False) is False
      and not store.find_route("/youtubelink")["black"] and scheduler.skip_catch_up is False)

# 3. after an update restart: OBS keeps playing
store, scheduler = fresh("c")
write_log(f"{stamp(30)} start, version 2.1.5, opened, pid 1", f"{stamp(1)} update: installing version 2.1.6",
          f"{stamp(1)} quit: updating to version 2.1.6")
check("update restart detected", app.started_after_update() is True)
check("after an update: not applied", app.apply_start_ftb(store, scheduler, app.started_after_update()) is False
      and not store.find_route("/youtubelink")["black"])
check("after an update: logged why", "start in FTB skipped" in (tmp / "app.log").read_text(encoding="utf-8"))
write_log(f"{stamp(90)} quit: updating to version 2.1.6")
check("an old update quit doesn't count", app.started_after_update() is False)
write_log(f"{stamp(1)} quit: updating to version 2.1.6", f"{stamp(0)} start, version 2.1.6, opened, pid 2",
          f"{stamp(0)} quit: Quit in the app")
check("a normal quit after it doesn't count", app.started_after_update() is False)
(tmp / "app.log").unlink()
check("no log: normal start", app.started_after_update() is False)

# 4. the schedule's catch-up at start is skipped in FTB, later items still play
now = dt.datetime(2026, 11, 30, 10, 0, 0)
for skip, expect_fired in ((True, False), (False, True)):
    store, scheduler = fresh(f"d{skip}")
    store.save_entry({"time": "09:00", "days": list(range(7)), "path": "/youtubelink", "type": "video",
                      "source": "dQw4w9WgXcQ", "title": "Morning"})
    scheduler = app.Scheduler(store, clock=lambda: now)
    scheduler.skip_catch_up = skip
    fired = scheduler.tick()
    check(f"catch-up {'skipped' if skip else 'kept'} at start", bool(fired) is expect_fired, fired)
store.set_black("/youtubelink", True)
store.save_entry({"time": "10:05", "days": list(range(7)), "path": "/youtubelink", "type": "video",
                  "source": "jNQXAC9IVRw", "title": "Later"})
scheduler.clock = lambda: now + dt.timedelta(minutes=6)
scheduler.tick()
check("a later scheduled item plays and ends FTB", store.find_route("/youtubelink")["source"] == "jNQXAC9IVRw"
      and not store.find_route("/youtubelink")["black"])

# 5. kept in settings.json, and the full control page can change it
store, scheduler = fresh("e")
store.update(start_ftb=False)
check("saved off", app.Store(tmp / "e.json").get("start_ftb") is False)
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
store.update(port=port, allow_network=False)
server = app.ServerController(store, scheduler)
server.start()
try:
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/admin/settings", data=json.dumps({"startFtb": True}).encode(),
                                 headers={"Content-Type": "application/json", "X-YTOBS": "1"})
    with urllib.request.urlopen(req, timeout=5) as r:
        data = json.loads(r.read())
    check("full control page turns it on", store.get("start_ftb") is True and data["state"]["startFtb"] is True)
finally:
    server.stop()

print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
