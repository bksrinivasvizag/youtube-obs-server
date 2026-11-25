"""Smoke test for YouTubeOBS-Server-v2/app.py. Uses a temp settings folder and a free port; no YouTube network calls."""
import json
import os
import socket
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

APP_DIR = Path(sys.argv[1])
tmp = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(tmp)
os.environ["XDG_CONFIG_HOME"] = str(tmp)
sys.path.insert(0, str(APP_DIR))
import app  # noqa: E402

app.fetch_title = lambda kind, value, timeout=8: "Fake title"
app.lookup_channel = lambda url, timeout=10: ("UC" + "a" * 22, "Fake channel")

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


# parse_source ---------------------------------------------------------------
cases = {
    "dQw4w9WgXcQ": ("video", "dQw4w9WgXcQ"),
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10": ("video", "dQw4w9WgXcQ"),
    "youtu.be/dQw4w9WgXcQ": ("video", "dQw4w9WgXcQ"),
    "https://www.youtube.com/shorts/dQw4w9WgXcQ": ("video", "dQw4w9WgXcQ"),
    "https://www.youtube.com/live/dQw4w9WgXcQ?si=x": ("video", "dQw4w9WgXcQ"),
    "https://m.youtube.com/watch?v=dQw4w9WgXcQ": ("video", "dQw4w9WgXcQ"),
    "https://www.youtube.com/playlist?list=PLabcdefgh12345": ("playlist", "PLabcdefgh12345"),
    "https://www.youtube.com/channel/UCmw4wZ3FRso2TsS36FQ6heA": ("channel", "UCmw4wZ3FRso2TsS36FQ6heA"),
    "UCmw4wZ3FRso2TsS36FQ6heA": ("channel", "UCmw4wZ3FRso2TsS36FQ6heA"),
    "@SomeHandle": ("lookup", "https://www.youtube.com/@SomeHandle"),
    "https://www.youtube.com/@SomeHandle/live": ("lookup", "https://www.youtube.com/@SomeHandle"),
}
for text, want in cases.items():
    try:
        got = app.parse_source(text)
    except Exception as exc:  # noqa: BLE001
        got = repr(exc)
    check(f"parse {text}", got == want, f"got {got}")
for bad in ("", "hello world", "https://vimeo.com/123"):
    try:
        app.parse_source(bad)
        check(f"reject {bad!r}", False, "accepted")
    except app.SourceError:
        check(f"reject {bad!r}", True)

# settings -------------------------------------------------------------------
store = app.Store(tmp / "settings.json")
check("default routes", len(store.get("routes")) == 9)
check("pin generated", bool(app.PIN_RE.fullmatch(store.get("pin"))))
v1 = tmp / "v1.json"
v1.write_text(json.dumps({"video_id": "dQw4w9WgXcQ"}))
migrated = app.Store(v1)
check("v1 migration", migrated.find_route("/youtubelink")["source"] == "dQw4w9WgXcQ")
check("case-insensitive find", store.find_route("/AVYAKTMURLIS") is not None)
try:
    store.save_route(None, {"path": "/control", "name": "x", "type": "video", "source": "dQw4w9WgXcQ"})
    check("reserved path rejected", False)
except app.SourceError:
    check("reserved path rejected", True)

# server ---------------------------------------------------------------------
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
store.update(port=port, allow_network=False, pin="4321")
print("testing", app.APP_VERSION)
server = app.ServerController(store, app.Scheduler(store)) if hasattr(app, "Scheduler") else app.ServerController(store)
server.start()
base = f"http://127.0.0.1:{port}"


def get(path, data=None):
    req = urllib.request.Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


for path, status in (("/", 200), ("/control", 200), ("/api/state", 200), ("/peace", 200), ("/PEACE", 200),
                     ("/youtubelink", 200), ("/health", 200), ("/icon.png", 200), ("/nope", 404),
                     ("/api/route?path=/peace", 200), ("/api/route?path=/nope", 404)):
    code, body = get(path)
    check(f"GET {path} -> {status}", code == status, f"got {code}")

code, body = get("/peace")
check("channel embed", "embed/live_stream?channel=UCmw4wZ3FRso2TsS36FQ6heA" in body)
code, body = get("/set?route=/youtubelink&link=https://youtu.be/dQw4w9WgXcQ")
check("GET /set switches video", code == 200 and store.find_route("/youtubelink")["source"] == "dQw4w9WgXcQ", body)
code, body = get("/set?route=/peace&link=dQw4w9WgXcQ")
check("non-switchable refused", code == 400, f"{code} {body}")
code, body = get("/api/play", {"path": "/youtubelink", "channel": "/murlis"})
check("POST channel play", code == 200 and store.find_route("/youtubelink")["type"] == "channel", body)
code, body = get("/api/route?path=/youtubelink")
check("api/route returns new embed", "live_stream" in json.loads(body)["embed"], body)
code, body = get("/api/play", {"path": "/youtubelink", "link": "@SomeHandle"})
check("handle lookup play", code == 200 and store.find_route("/youtubelink")["source"] == "UC" + "a" * 22, body)
code, body = get("/api/play", {"path": "/youtubelink", "link": "not a link"})
check("bad link -> 400", code == 400, f"{code} {body}")
check("pinRequired false on loopback", json.loads(get("/api/state")[1])["pinRequired"] is False)

server.stop()
print()
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
