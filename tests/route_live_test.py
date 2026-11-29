"""Tests "Channel live" in Add route: the channel's live stream from an @handle, a channel link or ID, or any video of
the channel (a copied live broadcast link too). YouTube is replaced by canned pages, so no internet is needed."""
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
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

app.data_dir = lambda: tmp
fails = []
A, B, C = "UC" + "A" * 22, "UC" + "B" * 22, "UC" + "C" * 22
V1, V2 = "liveVideo01", "otherVid002"


def channel_page(channel_id, name):
    return (f'<link rel="canonical" href="https://www.youtube.com/channel/{channel_id}">'
            f'<meta property="og:title" content="{name}">')


def fake_fetch(url, timeout, limit=3_000_000):
    if url.startswith("https://www.youtube.com/oembed"):
        target = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["url"][0]
        if V1 in target:
            return json.dumps({"author_name": "Chan A", "author_url": "https://www.youtube.com/@ChanA"})
        raise urllib.error.HTTPError(url, 401, "Unauthorized", None, None)  # e.g. embedding switched off
    pages = {"https://www.youtube.com/@ChanA": channel_page(A, "Chan A"),
             f"https://www.youtube.com/watch?v={V2}": f'"channelId":"{B}","ownerChannelName":"Chan \\u0026 B"',
             f"https://www.youtube.com/channel/{C}": channel_page(C, "Chan C")}
    if url in pages:
        return pages[url]
    raise urllib.error.HTTPError(url, 404, "Not Found", None, None)


app._fetch_text = fake_fetch


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


# 1. finding the channel
check("a live broadcast link -> its channel", app.resolve_channel_live(f"https://www.youtube.com/watch?v={V1}") == (A, "Chan A"))
check("a video whose oEmbed fails -> the video page", app.resolve_channel_live(f"https://youtu.be/{V2}") == (B, "Chan & B"))
check("an @handle", app.resolve_channel_live("@ChanA") == (A, "Chan A"))
check("a channel ID (name looked up)", app.resolve_channel_live(C) == (C, "Chan C"))
check("a channel link", app.resolve_channel_live(f"https://www.youtube.com/channel/{C}/live") == (C, "Chan C"))
try:
    app.resolve_channel_live("https://www.youtube.com/playlist?list=PLxxxxxxxxxxxxxxxx")
    check("a playlist is refused", False)
except app.SourceError as exc:
    check("a playlist is refused", "no live stream" in str(exc), str(exc))

# 2. the Add route dialog
store = app.Store(tmp / "settings.json")
store.update(port=8093, allow_network=False, auto_start=False)
scheduler = app.Scheduler(store)
root = app.tk.Tk()
win = app.App(root, store, app.ServerController(store, scheduler), scheduler, app.SingleInstance(), False)


def spin(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


dialog = app.RouteDialog(win, None)
spin(0.2)
check("new route: Channel live chosen", dialog.mode_var.get() == "live" and dialog.source_title.cget("text") == "CHANNEL")
dialog.source_var.set(f"https://www.youtube.com/watch?v={V1}")
spin(1.5)  # waits for typing to stop, then looks up in the background
shown = dialog.detect_label.cget("text")
check("shows the channel and its live link", f"Channel: Chan A" in shown
      and f"Live link: https://www.youtube.com/channel/{A}/live" in shown, shown)
check("name and path filled in", dialog.name_var.get() == "Chan A" and dialog.path_var.get() == "/chana",
      (dialog.name_var.get(), dialog.path_var.get()))
dialog.save()
spin(0.3)
route = store.find_route("/chana")
check("saved as the channel's live stream", route and route["type"] == "channel" and route["source"] == A, route)

dialog = app.RouteDialog(win, None)  # Save straight away, before the lookup finished
dialog.name_var.set("Other")
dialog.source_var.set(f"https://youtu.be/{V2}")
dialog.save()
spin(1.0)
route = store.find_route("/other")
check("Save waits for the lookup", route and route["type"] == "channel" and route["source"] == B, route)

dialog = app.RouteDialog(win, None)
dialog.mode_var.set("link")
dialog.mode_changed()
dialog.name_var.set("One video")
dialog.source_var.set(f"https://www.youtube.com/watch?v={V1}")
check("A video or playlist: the video itself", "Video" in dialog.detect_label.cget("text"))
dialog.save()
spin(0.3)
route = store.find_route("/onevideo")
check("saved as that one video", route and route["type"] == "video" and route["source"] == V1, route)

dialog = app.RouteDialog(win, store.find_route("/onevideo"))
check("editing a video route opens on A video or playlist", dialog.mode_var.get() == "link")
dialog.top.destroy()
dialog = app.RouteDialog(win, store.find_route("/chana"))
check("editing a channel route opens on Channel live", dialog.mode_var.get() == "live")
dialog.top.destroy()
win.shutdown_now("test done")

# 3. the full control page
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
store.update(port=port)
server = app.ServerController(store, scheduler)
server.start()
try:
    def save(body):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/admin/route-save", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "X-YTOBS": "1"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code
    code = save({"original": "", "path": "/web", "name": "Web", "link": f"https://www.youtube.com/watch?v={V1}", "mode": "live"})
    check("full control page: Channel live from a video link", code == 200 and store.find_route("/web")["type"] == "channel"
          and store.find_route("/web")["source"] == A, code)
    code = save({"original": "", "path": "/webvid", "name": "Web video", "link": f"https://www.youtube.com/watch?v={V1}", "mode": "link"})
    check("full control page: a video stays a video", code == 200 and store.find_route("/webvid")["type"] == "video", code)
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/admin", timeout=5) as r:
        page = r.read().decode()
    check("full control page has the choice", 'id="r_live"' in page and 'id="r_linkmode"' in page and "mode: $('r_live').checked" in page)
finally:
    server.stop()

print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
