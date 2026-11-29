"""Checks the OBS player page from YouTubeOBS-Server-v2.1/app.py: page settings, script syntax (with node if present)."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import app  # noqa: E402

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))
    if not cond:
        fails.append(name)


route = {"path": "/youtubelink", "name": "Link </script><b>", "type": "video", "source": "dQw4w9WgXcQ"}
page = app.player_page(route, dict(app.DEFAULT_PLAYER))
cfg = json.loads(re.search(r"window\.YTOBS_PAGE = (\{.*?\});</script>", page).group(1).replace("<\\/", "</"))
check("page settings", cfg == {"path": "/youtubelink", "embed": app.embed_url(route, app.DEFAULT_PLAYER), "quality": "auto",
                                "width": 0, "height": 0, "autoUpdate": True}, cfg)
check("route name escaped in title", "<title>Link &lt;/script&gt;&lt;b&gt;</title>" in page)
check("only the two expected scripts", page.count("<script>") == 2 and page.count("</script>") == 2)
check("no hidden loading or waiting any more", "iframe_api" not in page and "obsstudio" not in page
      and "pointer-events" not in page
      and not any(f"frame.style.{p}" in app.PLAYER_SCRIPT for p in ("opacity", "visibility", "display"))
      and "opacity" not in page.split("#black{")[0])  # only the fade-to-black panel fades, never the player
check("switches straight away", "show(current)" in app.PLAYER_SCRIPT and "frame.src = embed" in app.PLAYER_SCRIPT)
check("checks for changes every second", "CHECK_EVERY = 1000" in app.PLAYER_SCRIPT)
check("first video still loads straight away", f'src="{app.html.escape(cfg["embed"], quote=True)}"' in page)
off = app.player_page(route, {**app.DEFAULT_PLAYER, "auto_update": False})
check("auto-update off is passed on", '"autoUpdate": false' in off)

# black screen: a black panel over everything (OBS may make the page background transparent) and no player
check("normal page: black panel there but hidden", '<div id="black"></div>' in page and "display:none" in page)
black = app.player_page({**route, "black": True}, dict(app.DEFAULT_PLAYER))
check("black route: no YouTube player", app.embed_url({**route, "black": True}, app.DEFAULT_PLAYER) == "about:blank"
      and 'src="about:blank"' in black and "youtube.com" not in black)
check("black route: black panel shown", "#black{position:fixed;inset:0;background:#000;z-index:1;transition:opacity 1s;"
      "display:block;opacity:1}" in black)
check("fade to black: panel fades in over 1 s, then the player stops",
      "cover.style.opacity = '1'" in app.PLAYER_SCRIPT and "var FADE = 1000" in app.PLAYER_SCRIPT
      and "setTimeout(function () { frame.src = embed; }, FADE)" in app.PLAYER_SCRIPT)
check("playing again: player starts and the black fades away", "cover.style.opacity = '0'" in app.PLAYER_SCRIPT)

# the store: black screen on and off, kept in settings, and ended by playing anything
tmp = Path(tempfile.mkdtemp())
store = app.Store(tmp / "settings.json")
store.set_black("/youtubelink", True)
check("black screen saved", app.Store(tmp / "settings.json").find_route("/youtubelink")["black"] is True)
before = store.find_route("/youtubelink")["source"]
store.set_black("/youtubelink", False)
check("resume keeps what it played", store.find_route("/youtubelink")["source"] == before
      and store.find_route("/youtubelink")["black"] is False)
store.set_black("/youtubelink", True)
store.play("/youtubelink", "video", "dQw4w9WgXcQ", "x")
check("playing anything ends black screen", store.find_route("/youtubelink")["black"] is False)

node = shutil.which("node")
if node:
    script = Path(tempfile.mkdtemp()) / "player.js"
    script.write_text(app.PLAYER_SCRIPT, encoding="utf-8")
    result = subprocess.run([node, "--check", str(script)], capture_output=True, text=True)
    check("player script parses (node --check)", result.returncode == 0, result.stderr)
else:
    print("SKIP script syntax check: node isn't installed (the browser test covers it)")

print()
print("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
