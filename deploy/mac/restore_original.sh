#!/bin/bash
# Puts the original 2.1.0 app.py back and restarts the app. Keeps the new file next to it for later.
set -u
U=$(id -u)
APP="/Applications/YouTube OBS Server.app"
T="$APP/Contents/Resources/app.py"
DATA="$HOME/Library/Application Support/YouTubeOBSServer"
B="$DATA/app-2.1.0-original.py"
APPPAT='YouTube OBS Server\.app/Contents/.*app\.py'
P=$(grep -oE '"port": *[0-9]+' "$DATA/settings.json" | grep -oE '[0-9]+')
echo "== $(hostname -s): health before $(curl -s --max-time 3 http://127.0.0.1:$P/health || echo none)"
[ "$(shasum -a 256 "$B" | cut -d' ' -f1)" = "83b6f57e55f424f0575a824adca1bbd7d8714470c90825aef8b58778c8c46dfa" ] || { echo "STOP: backup isn't the original 2.1.0"; exit 1; }
cp -p "$T" "$DATA/app-new-menubar.py" 2>/dev/null
chmod u+w "$T" && cp "$B" "$T" && chmod 444 "$T" && echo "original file back in place"
pkill -TERM -f "$APPPAT" 2>/dev/null
for i in $(seq 1 15); do pgrep -f "$APPPAT" >/dev/null || break; sleep 1; done
launchctl kickstart "gui/$U/com.youtubeobs.server" 2>&1 || open -a "$APP" --args --startup
for i in $(seq 1 20); do curl -s --max-time 2 "http://127.0.0.1:$P/health" >/dev/null && break; sleep 1; done
sleep 20
echo "after 20s: pid $(pgrep -f "$APPPAT" || echo NONE), health $(curl -s --max-time 3 http://127.0.0.1:$P/health)"
echo "running file is original: $([ "$(shasum -a 256 "$T" | cut -d' ' -f1)" = "83b6f57e55f424f0575a824adca1bbd7d8714470c90825aef8b58778c8c46dfa" ] && echo yes || echo NO)"
