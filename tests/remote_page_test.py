"""Tests the remote page (/control) used on phones and as an OBS custom browser dock: select-then-Play layout.

The page's script was also tried by hand in a browser (selecting never plays; Play, Clear, Esc, arrows and Enter;
"Already playing"; scroll and selection kept through the 5-second refresh). This test checks what Python can see:
the page is served, has the parts that behaviour needs, and tapping a list row only selects it.
"""
import json
import os
import re
import socket
import sys
import tempfile
import urllib.error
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


with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
store = app.Store(tmp / "settings.json")
store.update(port=port, allow_network=False)
server = app.ServerController(store, app.Scheduler(store))
server.start()


def api_state():
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as r:
        return json.loads(r.read())


try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/control", timeout=5) as r:
        page = r.read().decode("utf-8")
        status = r.status
    same_on_loopback = api_state()["sameComputer"]
    real = app.cached_lan_addresses
    app.cached_lan_addresses = lambda: ["127.0.0.1"]  # as if this computer reached itself through its network address
    try:
        same_via_network = api_state()["sameComputer"]
    finally:
        app.cached_lan_addresses = real

    def post(body):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/play", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def get(path):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
            return r.read().decode()

    source_before = store.find_route("/youtubelink")["source"]
    black_on = post({"path": "/youtubelink", "black": True})
    black_embed = json.loads(get("/api/route?path=/youtubelink"))["embed"]
    black_state = [r for r in api_state()["routes"] if r["path"] == "/youtubelink"][0]["black"]
    black_refused = post({"path": "/peace", "black": True})
    resume_text = get("/set?route=/youtubelink&black=0")  # a Stream Deck / control link
    resumed = store.find_route("/youtubelink")
    get("/set?route=/youtubelink&black=1")
    black_by_link = store.find_route("/youtubelink")["black"]
    post({"path": "/youtubelink", "channel": "/peace"})
    ended_by_play = store.find_route("/youtubelink")["black"]
finally:
    server.stop()

check("served", status == 200)
for what, needle in (("link box above the lists", 'id="link"'), ("channel list box", 'id="channels"'),
                     ("recent list box", 'id="recent"'), ("Play bar: Play", 'id="go"'), ("Play bar: Clear", 'id="clear"'),
                     ("hint before a selection", "Select, then press Play"), ("already playing text", "Already playing: "),
                     ("connection banner", 'id="offline"'), ("PIN box kept", 'id="pinform"')):
    check(what, needle in page)
check("title line at the top", '<span class="k">YOUTUBE / OBS</span><span class="ttl">– Remote</span>' in page
      and page.index('class="top"') < page.index('id="app"'))
check("link box placeholder", 'placeholder="Paste YouTube link here"' in page)
check("link box comes before Channels", page.index('id="link"') < page.index('id="channels"') < page.index('id="recent"'))
check("lists scroll inside their own box", re.search(r"\.list\{[^}]*overflow-y:auto", page) is not None)
check("page fits the dock or phone height", "height:100dvh" in page)
check("a row only selects (choose), never plays straight away", "b.onclick = function () { choose(it); }" in page
      and "onclick = function () { send(" not in page)
check("Play bar plays the selection", "$('go').onclick = playSelected" in page)
check("same API as before", all(x in page for x in ("'/api/state'", "'/api/play'", "'/api/pin'")))

# hide / fold the lists (tried by hand in a browser too: fold keeps the heading, hide removes the section,
# showing again unfolds it, the choice survives a reload, and ↑/↓ skip hidden lists)
check("Channels and Recent buttons beside the title", page.index('id="showch"') < page.index('id="showrc"')
      < page.index('id="localtip"') and page.index('– Remote') < page.index('id="showch"'))
check("fold arrows on the list headings", 'id="chanhead"' in page and 'id="recenthead"' in page
      and page.count('<span class="arr">▾</span>') == 2)
check("each device remembers its view", "ytobs_remote_view" in page and "localStorage.setItem(VIEW_KEY" in page)
check("arrow keys skip hidden lists", "var visible = items.filter" in page)

# an OBS dock set to this computer's network address breaks when the address changes: the page says so
check("sameComputer false on 127.0.0.1 itself", same_on_loopback is False)
check("sameComputer true when this computer uses its network address", same_via_network is True)
check("tip suggests the 127.0.0.1 address", "'http://127.0.0.1:' + (location.port" in page and 'id="tipcopy"' in page)

# Link button and black screen
check("Link button first, beside the title", page.index('id="showlk"') < page.index('id="showch"')
      and 'id="linkwrap"' in page and "view.lkHide" in page)
check("FTB button first in the top row, old Black button gone",
      page.index('id="views"') < page.index('id="ftb"') < page.index('id="showlk"') and 'id="blackbtn"' not in page)
check("FTB asks first in a pop-up drawn in the page", 'id="modal"' in page and "'Fade to black?'" in page
      and "'End fade to black?'" in page and "$('mno').focus()" in page)
check("FTB flashes while active", ".ftb.active{animation:ftbflash" in page and "$('ftb').classList.toggle('active', !!r.black)" in page)
check("one Play only: none beside the link box", 'id="play"' not in page and page.count(">Play</button>") == 1)
check("a pasted link becomes the selection for that Play", "function pickLink()" in page
      and "$('link').addEventListener('input', pickLink)" in page and "sel.key !== 'link'" in page)
check("Enter in the link box only selects", "// Enter in the box only selects the link" in page)
check("top row centered when it wraps", ".top.wrapped{justify-content:center}" in page and "function fitTop()" in page)
check("remote: fade to black on", black_on[0] == 200 and "Faded to black on /youtubelink" in black_on[1]["message"], black_on)
check("OBS page gets the black screen", black_embed == "about:blank" and black_state is True, black_embed)
check("black screen only on switchable routes", black_refused[0] == 400, black_refused)
check("control link black=0 resumes what played before", "Playing again" in resume_text and not resumed["black"]
      and resumed["source"] == source_before, resume_text)
check("control link black=1 turns it on", black_by_link is True)
check("playing a channel ends the black screen", ended_by_play is False)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
