"""Tests for the Video quality setting in YouTubeOBS-Server-v2.1/app.py (runs on this PC)."""
import json
import os
import socket
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

APP_DIR = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(tmp)
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

app.data_dir = lambda: tmp
app.legacy_mac_agents = lambda: []
fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


route = {"path": "/peace", "name": "Peace", "type": "channel", "source": "UCmw4wZ3FRso2TsS36FQ6heA"}
video = {"path": "/youtubelink", "name": "Link", "type": "video", "source": "dQw4w9WgXcQ"}
player = dict(app.DEFAULT_PLAYER)
check("default quality is automatic", player["quality"] == "auto")
check("automatic: no vq hint", "vq=" not in app.embed_url(route, player))
for key, (_label, w, h, hint) in app.VIDEO_QUALITIES.items():
    if key == "auto":
        continue
    url = app.embed_url(video, {**player, "quality": key})
    page = app.player_page(video, {**player, "quality": key})
    check(f"{key}: vq={hint} in the YouTube link", f"vq={hint}" in url, url)
    check(f"{key}: player sized {w}x{h}", f"width:{w}px;height:{h}px" in page and f'"width": {w}, "height": {h}' in page)
page = app.player_page(route, player)
check("automatic: player fills the page", "inset:0;width:100%;height:100%" in page and '"width": 0, "height": 0' in page)
check("unknown quality falls back to automatic", app.player_quality({"quality": "8k"}) == "auto"
      and "vq=" not in app.embed_url(route, {**player, "quality": "8k"}))

# settings file
for raw, want in (("1080", "1080"), ("999", "auto"), (True, "auto"), (720, "auto")):
    p = tmp / "q.json"
    p.write_text(json.dumps({"version": 2, "player": {"quality": raw, "controls": False}}))
    s = app.Store(p)
    check(f"saved quality {raw!r} -> {want}", s.get("player")["quality"] == want and s.get("player")["controls"] is False)

# server answers with the quality so OBS pages can resize
with socket.socket() as sk:
    sk.bind(("127.0.0.1", 0))
    port = sk.getsockname()[1]
store = app.Store(tmp / "srv.json")
store.update(port=port, allow_network=False)
server = app.ServerController(store, app.Scheduler(store))
server.start()


def get(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
        return r.read().decode()


d = json.loads(get("/api/route?path=/peace"))
check("/api/route reports automatic", d["quality"] == "auto")
store.update_player(quality="720")
d = json.loads(get("/api/route?path=/peace"))
check("/api/route reports 720 + hint", d["quality"] == "720" and "vq=hd720" in d["embed"], d)
check("/peace page built at 1280x720", "width:1280px;height:720px" in get("/peace"))
server.stop()

# Settings drop-down
store = app.Store(tmp / "ui.json")
store.update(port=port, allow_network=False, auto_start=False)
store.update_player(quality="480")
scheduler = app.Scheduler(store)
root = app.tk.Tk()
win = app.App(root, store, app.ServerController(store, scheduler), scheduler, app.SingleInstance(), False)
root.update()
check("drop-down shows the saved quality", win.quality_box.get() == app.VIDEO_QUALITIES["480"][0], win.quality_box.get())
win.quality_box.current(win.quality_keys.index("1080"))
win.set_quality()
check("choosing 1080p saves it", store.get("player")["quality"] == "1080")
check("message explains OBS reloads", "OBS sources reload" in win.message.cget("text"))
store.reset()
end = time.monotonic() + 0.5
while time.monotonic() < end:
    root.update()
    time.sleep(0.02)
check("Reset all settings -> automatic", win.quality_box.get() == app.VIDEO_QUALITIES["auto"][0])
root.update_idletasks()
need = win.tab_settings.winfo_reqheight()
check("Settings tab fits the window at 100%", need <= win.notebook.winfo_height(), (need, win.notebook.winfo_height()))
root.destroy()

print()
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
