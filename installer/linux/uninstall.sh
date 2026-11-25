#!/bin/bash
# Removes YouTube OBS Server for the current Linux user.
DEST="$HOME/.local/share/youtube-obs-server"
pkill -f "youtube-obs-server/app.py" 2>/dev/null || true
rm -f "$HOME/.local/bin/youtube-obs-server" \
      "$HOME/.local/share/applications/youtube-obs-server.desktop" \
      "$HOME/.local/share/icons/hicolor/256x256/apps/youtube-obs-server.png" \
      "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/youtube-obs-server.desktop"
rm -rf "$DEST"
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
DATA="${XDG_CONFIG_HOME:-$HOME/.config}/YouTubeOBSServer"
if [ -d "$DATA" ]; then
  if [ "${1:-}" = "--delete-settings" ]; then
    rm -rf "$DATA"; echo "Settings deleted."
  elif [ -t 0 ]; then
    read -r -p "Also delete your saved routes, PIN and settings? [y/N] " answer
    if [[ "$answer" =~ ^[Yy] ]]; then rm -rf "$DATA"; echo "Settings deleted."; else echo "Settings kept in $DATA"; fi
  fi
fi
echo "YouTube OBS Server has been removed."
