#!/bin/bash
# Builds YouTube OBS Server for macOS (run this on a Mac):
#   dist/YouTube OBS Server.app
#   dist/YouTubeOBSServer-<version>.dmg   (drag-to-Applications installer with an uninstaller inside)
set -euo pipefail
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python3}"
VERSION=$("$PYTHON" -c 'import re; print(re.search(r"APP_VERSION = \"([^\"]+)\"", open("app.py").read()).group(1))')
APP="dist/YouTube OBS Server.app"
DMG="dist/YouTubeOBSServer-$VERSION.dmg"

[ -x .venv/bin/python ] || "$PYTHON" -m venv .venv
.venv/bin/python -m pip install --upgrade pip --quiet
.venv/bin/python -m pip install -r requirements-build.txt --quiet

echo "Building the app..."
.venv/bin/python -m PyInstaller --noconfirm --clean --windowed --name YouTubeOBSServer \
  --icon assets/app.icns --add-data "assets:assets" \
  --osx-bundle-identifier org.brahmakumaris.youtubeobsserver app.py
rm -rf "$APP"
mv dist/YouTubeOBSServer.app "$APP"
PLIST="$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleName YouTube OBS Server" "$PLIST"
/usr/libexec/PlistBuddy -c "Add :CFBundleDisplayName string YouTube OBS Server" "$PLIST" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" "$PLIST"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $VERSION" "$PLIST"
/usr/libexec/PlistBuddy -c "Add :NSLocalNetworkUsageDescription string Lets phones and other computers on your network open the remote and the OBS routes." "$PLIST" 2>/dev/null || true
codesign --force --deep --sign - "$APP" 2>/dev/null || true   # ad-hoc signature; use a Developer ID to distribute widely

echo "Building the disk image..."
STAGE="$(mktemp -d)"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
cp installer/macos/Uninstall.command "$STAGE/Uninstall YouTube OBS Server.command"
chmod +x "$STAGE/Uninstall YouTube OBS Server.command"
rm -f "$DMG"
hdiutil create -volname "YouTube OBS Server" -srcfolder "$STAGE" -ov -format UDZO "$DMG" >/dev/null
rm -rf "$STAGE"
echo "Done: $DMG"
echo "Open it and drag \"YouTube OBS Server\" onto Applications."
