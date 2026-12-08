"""Tests a channel's live address (https://www.youtube.com/channel/UC…/live, or @handle/live) pasted where something is
played or saved: the phone remote, the full control page, Now playing and the schedule. It must be saved by its
channel ID, shown with the channel's name, and play whatever the channel streams live now, so it keeps working after
one broadcast ends and the next gets a new link. YouTube is replaced by canned pages, so no internet is needed."""
import json
import os
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

APP_DIR = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(tmp)
os.environ["XDG_CONFIG_HOME"] = str(tmp)
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

app.data_dir = lambda: tmp
fails = []
AWAKENING = "UCQ8kxAu_on_YzVPMjB03rqA"   # a default route (/awakening): its name is known without YouTube
NEW = "UC" + "D" * 22                    # a channel that isn't a route: its name comes from its channel page
HANDLE = "UC" + "E" * 22
OLD_BROADCAST, NEW_BROADCAST = "lQf1fVdu89Y", "VMfBOntYZuQ"
fetched = []


def channel_page(channel_id, name):
    return (f'<link rel="canonical" href="https://www.youtube.com/channel/{channel_id}">'
            f'<meta property="og:title" content="{name}">')


def fake_fetch(url, timeout, limit=3_000_000):
    fetched.append(url)
    pages = {f"https://www.youtube.com/channel/{NEW}": channel_page(NEW, "Some Live TV &amp; Friends"),
             "https://www.youtube.com/@HandleTV": channel_page(HANDLE, "Handle TV")}
    if url in pages:
        return pages[url]
    raise urllib.error.HTTPError(url, 404, "Not Found", None, None)


app._fetch_text = fake_fetch


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


def wait_for(test, seconds=3.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.05)
    return test()


# 1. the address itself -------------------------------------------------------------------------
for text in (f"https://www.youtube.com/channel/{AWAKENING}/live", f"youtube.com/channel/{AWAKENING}/live?si=abc",
             f"https://m.youtube.com/channel/{AWAKENING}/live", f"www.youtube.com/channel/{AWAKENING}/live/"):
    check(f"parse {text}", app.parse_source(text) == ("channel", AWAKENING), app.parse_source(text))
check("parse @handle/live", app.parse_source("https://www.youtube.com/@HandleTV/live") == ("lookup", "https://www.youtube.com/@HandleTV"))
check("its live address is /channel/<id>/live", app.watch_url("channel", AWAKENING) == f"https://www.youtube.com/channel/{AWAKENING}/live")
check("channel name from its channel page", app.fetch_title("channel", NEW) == "Some Live TV & Friends")
check("unknown channel: no name, no error", app.fetch_title("channel", "UC" + "Z" * 22) == "")

# 2. the phone remote and the full control page -------------------------------------------------
store = app.Store(tmp / "settings.json")
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
store.update(port=port, allow_network=False, auto_start=False)
scheduler = app.Scheduler(store)
server = app.ServerController(store, scheduler)
server.start()
base = f"http://127.0.0.1:{port}"


def call(path, body=None, admin=False):
    headers = {"Content-Type": "application/json"}
    if admin:
        headers["X-YTOBS"] = "1"
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def recent_item(source):
    return next((r for r in store.get("recent") if r["source"] == source), None)


try:
    live_link = f"https://www.youtube.com/channel/{NEW}/live"
    code, data = call("/api/play", {"path": "/youtubelink", "link": live_link})
    route = store.find_route("/youtubelink")
    check("remote: a /live link plays", code == 200 and route["type"] == "channel" and route["source"] == NEW, data)
    check("saved in Recent by its channel ID", (recent_item(NEW) or {}).get("type") == "channel", store.get("recent"))
    check("Recent shows the channel's name", wait_for(lambda: (recent_item(NEW) or {}).get("title") == "Some Live TV & Friends"),
          recent_item(NEW))
    check("Now playing shows the channel's name", store.find_route("/youtubelink")["title"] == "Some Live TV & Friends")
    code, state = call("/api/state")
    shown = next((r for r in state["recent"] if r["source"] == NEW), {})
    check("remote's Recent list: name and Live channel", shown.get("title") == "Some Live TV & Friends"
          and shown.get("typeLabel") == "Live channel", shown)
    code, data = call("/api/route?path=/youtubelink")
    check("plays the channel's current live stream", f"embed/live_stream?channel={NEW}" in data.get("embed", ""), data)

    # the next day the channel streams a new broadcast with a new link: nothing saved names a broadcast
    saved = (tmp / "settings.json").read_text(encoding="utf-8")
    check("no broadcast link saved", OLD_BROADCAST not in saved and NEW_BROADCAST not in saved and NEW in saved)
    store.play("/youtubelink", "video", OLD_BROADCAST, "Yesterday's broadcast")   # something else in between
    restarted = app.Store(tmp / "settings.json")                                    # and an app restart
    item = next((r for r in restarted.get("recent") if r["source"] == NEW), None)
    check("after a restart Recent still has the channel and its name",
          item == {"type": "channel", "source": NEW, "title": "Some Live TV & Friends"}, item)
    code, data = call("/api/play", {"path": "/youtubelink", "link": NEW})  # the remote plays a Recent item by its source
    check("playing it again plays the channel live", code == 200 and f"live_stream?channel={NEW}" in
          app.embed_url(store.find_route("/youtubelink"), store.get("player")), data)

    fetched.clear()
    code, data = call("/api/play", {"path": "/youtubelink", "link": f"https://www.youtube.com/channel/{AWAKENING}/live"})
    check("a channel that is a route: named at once, no lookup", code == 200 and data["route"]["title"] == "Awakening TV"
          and not fetched, (data, fetched))
    code, data = call("/api/play", {"path": "/youtubelink", "link": "https://www.youtube.com/@HandleTV/live"})
    check("@handle/live: the channel and its name", code == 200 and data["route"]["source"] == HANDLE
          and data["route"]["title"] == "Handle TV", data)
    with urllib.request.urlopen(base + "/set?route=/youtubelink&link=" + urllib.parse.quote(live_link, safe=""), timeout=5) as r:
        code, text = r.status, r.read().decode()
    check("control link (Stream Deck) with a /live link", code == 200 and store.find_route("/youtubelink")["source"] == NEW
          and "Some Live TV & Friends" in text, text)

    # the full control page: schedule and routes
    code, data = call("/api/admin/schedule-save", {"id": "", "time": "09:42", "days": [0, 1, 2, 3, 4, 5, 6],
                                                    "path": "/youtubelink", "link": "https://www.youtube.com/channel/" + NEW + "/live",
                                                    "enabled": True}, admin=True)
    entry = next((e for e in store.get("schedule") if e["time"] == "09:42"), None)
    check("schedule: saved by channel ID", code == 200 and entry and entry["type"] == "channel" and entry["source"] == NEW, data)
    check("schedule: shows the channel's name", entry and (entry["title"] == "Some Live TV & Friends" or wait_for(
        lambda: next(e for e in store.get("schedule") if e["time"] == "09:42")["title"] == "Some Live TV & Friends")))
    code, data = call("/api/admin/route-save", {"original": "", "path": "/someday", "name": "", "mode": "link",
                                                 "link": f"https://www.youtube.com/channel/{NEW}/live"}, admin=True)
    route = store.find_route("/someday")
    check("route (A video or playlist) with a /live link: a live channel", code == 200 and route["type"] == "channel"
          and route["source"] == NEW, (code, data, route))
    check("that route gets the channel's name", wait_for(lambda: store.find_route("/someday")["title"] == "Some Live TV & Friends"))
finally:
    server.stop()

# 3. Now playing in the app window ---------------------------------------------------------------
UNNAMED = "UC" + "D" * 21 + "x"
store.delete_route("/someday")  # so the next play has to look the name up again
store.update(schedule=[])        # else the 09:42 item above catches up when the window opens
app._fetch_text = lambda url, timeout, limit=3_000_000: (channel_page(UNNAMED, "Older TV") if url.endswith(UNNAMED)
                                                         else fake_fetch(url, timeout, limit))
# a channel saved by an older version, which kept only the ID
store.update(recent=[{"type": "channel", "source": UNNAMED, "title": ""}])
root = app.tk.Tk()
win = app.App(root, store, app.ServerController(store, scheduler), scheduler, app.SingleInstance(), False)


def spin(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


try:
    spin(0.3)
    check("Now playing hint names the channel live link", any(
        "/channel/UC…/live" in str(w.cget("text")) for w in win.tab_now.winfo_children() if w.winfo_class() == "TLabel"))
    win.recent_list.selection_set(0)
    win.play_recent()
    end = time.monotonic() + 3
    while time.monotonic() < end and "Older TV" not in win.recent_list.get(0):
        spin(0.1)
    check("playing an unnamed Recent channel fills in its name", "Older TV" in win.recent_list.get(0)
          and "Live channel" in win.recent_list.get(0), win.recent_list.get(0))
    win.link_var.set(f"https://www.youtube.com/channel/{NEW}/live")
    win.play_link()
    end = time.monotonic() + 3
    while time.monotonic() < end and "Some Live TV" not in win.recent_list.get(0):
        spin(0.1)
    check("Play a /live link in the window: Recent shows the name", "Some Live TV & Friends" in win.recent_list.get(0),
          win.recent_list.get(0))
finally:
    win.shutdown_now("test done")

print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
