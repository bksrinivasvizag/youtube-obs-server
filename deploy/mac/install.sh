#!/bin/bash
# Installs the new app.py (with the menu bar icon) into YouTube OBS Server.app, keeping the original, and restarts the app.
# Expects the new file at /tmp/ytobs-new-app.py and its sha256 in $1.
set -u
U=$(id -u)
APP="/Applications/YouTube OBS Server.app"
TARGET="$APP/Contents/Resources/app.py"
NEW=/tmp/ytobs-new-app.py
DATA="$HOME/Library/Application Support/YouTubeOBSServer"
BACKUP="$DATA/app-2.1.0-original.py"

echo "== 1. check the new file"
[ "$(shasum -a 256 "$NEW" | cut -d' ' -f1)" = "$1" ] && echo "checksum OK" || { echo "STOP: checksum mismatch, nothing changed"; exit 1; }
"$APP/Contents/MacOS/python3" -I -B -c "import ast,sys; ast.parse(open('$NEW').read())" && echo "syntax OK" || { echo "STOP: syntax error"; exit 1; }

echo; echo "== 2. keep the original"
if [ -e "$BACKUP" ]; then echo "backup already there: $BACKUP"
else cp -p "$TARGET" "$BACKUP" && echo "backup: $BACKUP"; fi
[ "$(shasum -a 256 "$BACKUP" | cut -d' ' -f1)" = "83b6f57e55f424f0575a824adca1bbd7d8714470c90825aef8b58778c8c46dfa" ] && echo "backup is the original 2.1.0 file" || echo "NOTE: backup differs from the original 2.1.0 file"

echo; echo "== 3. replace app.py inside the app"
chmod u+w "$TARGET" && cp "$NEW" "$TARGET" && chmod 444 "$TARGET" && echo "replaced" || { echo "STOP: couldn't replace (macOS may protect the app); original untouched"; chmod 444 "$TARGET" 2>/dev/null; exit 1; }
[ "$(shasum -a 256 "$TARGET" | cut -d' ' -f1)" = "$1" ] && echo "installed file matches" || echo "WARNING: installed file doesn't match"
rm -f "$NEW"

echo; echo "== 4. restart the app (same job that starts it at sign-in)"
rm -f "$DATA/menubar.log"
APPPAT='YouTube OBS Server\.app/Contents/.*app\.py'
OLD_PIDS=$(pgrep -f "$APPPAT" | tr '\n' ' ')
echo "running before: ${OLD_PIDS:-none}"
# Close every running copy first, including one opened by hand; otherwise the new copy hands over to it and exits.
pkill -TERM -f "$APPPAT" 2>/dev/null
for i in $(seq 1 15); do pgrep -f "$APPPAT" >/dev/null || break; sleep 1; done
pgrep -f "$APPPAT" >/dev/null && { echo "STOP: the old app didn't quit; it keeps running the old code"; exit 1; }
if launchctl print "gui/$U/com.youtubeobs.server" >/dev/null 2>&1; then
  launchctl kickstart "gui/$U/com.youtubeobs.server" 2>&1 && echo "started through the sign-in job"
else
  open -a "$APP" --args --startup && echo "started with open"
fi
P=$(grep -oE '"port": *[0-9]+' "$DATA/settings.json" | grep -oE '[0-9]+')
for i in $(seq 1 25); do curl -s --max-time 2 "http://127.0.0.1:$P/health" >/dev/null && break; sleep 1; done
sleep 8  # give the window side time to settle

echo; echo "== 5. check"
echo "health on $P: $(curl -s --max-time 4 "http://127.0.0.1:$P/health")"
echo "peace: $(curl -s --max-time 4 "http://127.0.0.1:$P/peace" | grep -oE 'embed/live_stream\?channel=[A-Za-z0-9_-]+' | head -n 1)"
NEW_PIDS=$(pgrep -f "$APPPAT" | tr '\n' ' ')
echo "process: ${NEW_PIDS:-NOT RUNNING} (before: ${OLD_PIDS:-none})"
echo "checks every second: $(curl -s --max-time 4 "http://127.0.0.1:$P/youtubelink" | grep -c 'CHECK_EVERY = 1000')"
echo "launchd: $(launchctl list | grep com.youtubeobs.server)"
echo "menubar.log: $(cat "$DATA/menubar.log" 2>/dev/null || echo missing)"
grep -oE '"menu_bar_only": *(true|false)' "$DATA/settings.json" || echo "menu_bar_only not saved yet (default: on)"
sleep 15
if pgrep -f "$APPPAT" >/dev/null && curl -s --max-time 3 "http://127.0.0.1:$P/health" >/dev/null; then
  echo "still running ~25s after the update: yes"
else
  echo "NOT running ~25s after the update: putting the original 2.1.0 file back"
  chmod u+w "$TARGET" && cp "$BACKUP" "$TARGET" && chmod 444 "$TARGET"
  launchctl kickstart "gui/$U/com.youtubeobs.server" 2>&1 || open -a "$APP" --args --startup
  sleep 8
  echo "after putting the original back: $(curl -s --max-time 3 "http://127.0.0.1:$P/health")"
fi
echo "== done"
