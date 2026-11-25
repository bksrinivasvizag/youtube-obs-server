#!/bin/bash
# Removes YouTube OBS Server from this Mac. Double-click to run.
echo "This removes YouTube OBS Server from this Mac."
read -r -p "Continue? [y/N] " answer
[[ "$answer" =~ ^[Yy] ]] || { echo "Nothing was changed."; exit 0; }

# Stop the sign-in job first (it stops the copy it started), then any copy opened by hand. This matches both
# app builds: the PyInstaller one (Contents/MacOS/YouTubeOBSServer) and the one that runs Contents/Resources/app.py
# with its own Python. A signal is used because the app ignores Quit requests from other apps while it is hidden
# in the menu bar.
launchctl bootout "gui/$(id -u)/com.youtubeobs.server" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/com.youtubeobs.server.plist"
APPS='(YouTube OBS Server|YouTubeOBSServer)\.app/Contents/'
pkill -TERM -f "$APPS" 2>/dev/null || true
for i in 1 2 3 4 5 6 7 8 9 10; do pgrep -f "$APPS" >/dev/null || break; sleep 1; done
pkill -KILL -f "$APPS" 2>/dev/null || true

for app in "/Applications/YouTube OBS Server.app" "/Applications/YouTubeOBSServer.app" \
           "$HOME/Applications/YouTube OBS Server.app" "$HOME/Applications/YouTubeOBSServer.app"; do
  if [ -d "$app" ]; then
    rm -rf "$app" 2>/dev/null || sudo rm -rf "$app"
    echo "Removed $app"
  fi
done

DATA="$HOME/Library/Application Support/YouTubeOBSServer"
if [ -d "$DATA" ]; then
  read -r -p "Also delete your saved routes, PIN, settings and logs? [y/N] " answer
  if [[ "$answer" =~ ^[Yy] ]]; then rm -rf "$DATA"; echo "Settings deleted."; else echo "Settings kept in $DATA"; fi
fi
echo "YouTube OBS Server has been removed."
