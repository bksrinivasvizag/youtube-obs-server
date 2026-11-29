"""Tests the remote page (/control) used on phones and as an OBS custom browser dock: select-then-Play layout.

The page's script was also tried by hand in a browser (selecting never plays; Play, Clear, Esc, arrows and Enter;
"Already playing"; scroll and selection kept through the 5-second refresh). This test checks what Python can see:
the page is served, has the parts that behaviour needs, and tapping a list row only selects it.
"""
import os
import re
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


with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
store = app.Store(tmp / "settings.json")
store.update(port=port, allow_network=False)
server = app.ServerController(store, app.Scheduler(store))
server.start()
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/control", timeout=5) as r:
        page = r.read().decode("utf-8")
        status = r.status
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

print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
