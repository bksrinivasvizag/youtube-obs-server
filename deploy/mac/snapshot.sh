#!/bin/bash
# Read-only snapshot: the app's memory/CPU now, and OBS's own processes for comparison.
PID=$(pgrep -f 'YouTube OBS Server\.app/Contents/.*app\.py' | head -n 1)
echo "== $(hostname -s) | app pid $PID, running $(ps -o etime= -p "$PID" | tr -d ' ')"
echo "app memory: rss $(( $(ps -o rss= -p "$PID") / 1024 )) MB, $(footprint "$PID" 2>/dev/null | grep -oE 'Footprint: [0-9.]+ [KMG]B' | head -n 1)"
echo "app threads $(( $(ps -M -p "$PID" | wc -l) - 1 )), open files $(( $(lsof -p "$PID" 2>/dev/null | wc -l) - 1 ))"
echo "app CPU over 10 s: $(top -l 2 -s 10 -pid "$PID" -stats cpu | tail -n 1 | tr -d ' ')%"
echo "OBS and its browser sources (where YouTube actually plays):"
ps -axo rss=,pcpu=,comm= | awk '/OBS.app|obs-browser|obs-ffmpeg|OBS Helper/ { n++; rss += $1; cpu += $2 } END { if (n) printf "  %d processes, %.0f MB, %.0f%% CPU (100%% = one core)\n", n, rss/1024, cpu; else print "  OBS not running" }'
echo "Mac: $(sysctl -n hw.memsize | awk '{printf "%.0f GB RAM", $1/1073741824}'), $(sysctl -n hw.ncpu) cores, memory pressure: $(memory_pressure -Q 2>/dev/null | grep -oE '[0-9]+%' | head -n 1) free"
