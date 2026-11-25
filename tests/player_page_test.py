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
      and "pointer-events" not in page and "opacity" not in page)
check("switches straight away", "frame.src = current" in app.PLAYER_SCRIPT)
check("checks for changes every second", "CHECK_EVERY = 1000" in app.PLAYER_SCRIPT)
check("first video still loads straight away", f'src="{app.html.escape(cfg["embed"], quote=True)}"' in page)
off = app.player_page(route, {**app.DEFAULT_PLAYER, "auto_update": False})
check("auto-update off is passed on", '"autoUpdate": false' in off)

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
