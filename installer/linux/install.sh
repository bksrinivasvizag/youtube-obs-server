#!/bin/bash
# Installs YouTube OBS Server for the current Linux user (no admin rights needed).
set -euo pipefail
SRC="$(cd "$(dirname "$0")/../.." && pwd)"
DEST="$HOME/.local/share/youtube-obs-server"
PYTHON="$(command -v python3 || true)"
[ -n "$PYTHON" ] || { echo "Python 3 is needed. Install it with your package manager, then run this again."; exit 1; }
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "Python 3.10 or newer is needed."; exit 1; }
"$PYTHON" -c 'import tkinter' 2>/dev/null || { echo "Tkinter is needed for the window. Install it (for example: sudo apt install python3-tk) and run this again."; exit 1; }

mkdir -p "$DEST/assets" "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/256x256/apps"
cp "$SRC/app.py" "$DEST/app.py"
cp "$SRC/assets/icon.png" "$DEST/assets/icon.png"
cp "$SRC/assets/icon.png" "$HOME/.local/share/icons/hicolor/256x256/apps/youtube-obs-server.png"
cp "$SRC/installer/linux/uninstall.sh" "$DEST/uninstall.sh"; chmod +x "$DEST/uninstall.sh"
printf '#!/bin/sh\nexec "%s" "%s" "$@"\n' "$PYTHON" "$DEST/app.py" > "$HOME/.local/bin/youtube-obs-server"
chmod +x "$HOME/.local/bin/youtube-obs-server"
cat > "$HOME/.local/share/applications/youtube-obs-server.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=YouTube OBS Server
Comment=YouTube routes and a phone remote for OBS browser sources
Exec="$PYTHON" "$DEST/app.py"
Icon=youtube-obs-server
Terminal=false
Categories=AudioVideo;Video;
DESKTOP
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true

if [ "${1:-}" = "--autorun" ]; then
  "$PYTHON" -c "import sys; sys.path.insert(0, '$DEST'); import app; app.set_launch_at_login(True)"
  echo "Auto run at sign-in is on."
fi
echo "Installed. Open \"YouTube OBS Server\" from your applications menu, or run: youtube-obs-server"
echo "To remove it later, run: $DEST/uninstall.sh"
