#!/bin/bash
# Read-only: is the app up, since when, and the last lines of its app.log.
D="$HOME/Library/Application Support/YouTubeOBSServer"
P=$(grep -oE '"port": *[0-9]+' "$D/settings.json" | grep -oE '[0-9]+')
echo "== $(hostname -s) at $(date +%H:%M:%S)"
echo "server on $P: $(curl -s --max-time 4 "http://127.0.0.1:$P/health" || echo NOT ANSWERING)"
PID=$(pgrep -f 'YouTube OBS Server\.app/Contents/.*app\.py' | head -n 1)
[ -n "$PID" ] && echo "app running for $(ps -o etime= -p "$PID" | tr -d ' ') (pid $PID)" || echo "app NOT RUNNING"
echo "installed app.py: $(shasum -a 256 '/Applications/YouTube OBS Server.app/Contents/Resources/app.py' | cut -c1-16)"
echo "app.log (last ${1:-15} lines):"
tail -n "${1:-15}" "$D/app.log" 2>/dev/null | sed 's/^/   /'
echo "Vorssaint: $(pgrep -x Vorssaint >/dev/null && echo running || echo off)"
