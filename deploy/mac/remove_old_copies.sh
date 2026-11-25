#!/bin/bash
# Moves extra copies of YouTube OBS Server (anything outside /Applications) to the Trash. Keeps /Applications.
set -u
KEEP="/Applications/YouTube OBS Server.app"
STAMP=$(date +%Y%m%d-%H%M%S)
echo "== $(hostname)"
found=0
while IFS= read -r p; do
  [ -n "$p" ] || continue
  case "$p" in
    "$KEEP") echo "keep (gets the update): $p"; continue ;;
    "$HOME"/.Trash/*|/Volumes/*) continue ;;
  esac
  found=1
  v=$(defaults read "$p/Contents/Info" CFBundleShortVersionString 2>/dev/null)
  if pgrep -f "$p/Contents/" >/dev/null; then echo "in use, left alone: $p (version $v)"; continue; fi
  dest="$HOME/.Trash/$(basename "$p")"
  [ -e "$dest" ] && dest="$HOME/.Trash/$(basename "$p" .app) $STAMP.app"
  mv "$p" "$dest" && echo "moved to Trash: $p (version $v)" || echo "FAILED to move: $p"
done < <(mdfind "kMDItemCFBundleIdentifier == 'org.brahmakumaris.youtubeobsserver'" 2>/dev/null)
[ "$found" = 0 ] && echo "no extra copies"
