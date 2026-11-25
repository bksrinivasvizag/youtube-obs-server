#!/bin/bash
# Makes YouTubeOBSServer-<version>.dmg on a Mac from an existing release's app bundle (its own Python + launcher),
# with a new app.py, the version set in Info.plist, an ad-hoc signature (like the original) and the uninstaller.
# Nothing is installed; everything happens in /tmp/ytobs-dmg.
#
#   bash make_dmg.sh <version> <sha256 of the new app.py> [source .dmg]
#
# Before running, copy the new app.py to /tmp/ytobs-build/app.py and installer/macos/Uninstall.command to
# /tmp/ytobs-build/installer/macos/Uninstall.command. The source disk image defaults to the 2.1.0 one in Downloads.
set -eu
VERSION="$1"
EXPECTED_SHA="$2"
SRC_DMG="${3:-$HOME/Downloads/YouTubeOBSServer-2.1.0.dmg}"
W=/tmp/ytobs-dmg
rm -rf "$W"; mkdir -p "$W/stage"
[ "$(shasum -a 256 /tmp/ytobs-build/app.py | cut -d' ' -f1)" = "$EXPECTED_SHA" ] || { echo "STOP: app.py isn't the expected file"; exit 1; }
grep -q "APP_VERSION = \"$VERSION\"" /tmp/ytobs-build/app.py || { echo "STOP: app.py isn't version $VERSION"; exit 1; }
MNT=$(mktemp -d /tmp/ytobs-dmg-mnt.XXXX)
hdiutil attach -readonly -nobrowse -mountpoint "$MNT" "$SRC_DMG" >/dev/null 2>&1
ditto "$MNT/YouTube OBS Server.app" "$W/stage/YouTube OBS Server.app"
hdiutil detach "$MNT" >/dev/null 2>&1; rmdir "$MNT"
A="$W/stage/YouTube OBS Server.app"
chmod u+w "$A/Contents/Resources/app.py" "$A/Contents/Info.plist"
cp /tmp/ytobs-build/app.py "$A/Contents/Resources/app.py"
chmod 444 "$A/Contents/Resources/app.py"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" -c "Set :CFBundleVersion $VERSION" "$A/Contents/Info.plist"
chmod 444 "$A/Contents/Info.plist"
codesign --force --deep --sign - "$A" 2>&1 | tail -n 3
codesign --verify --deep --strict "$A" && echo "signature OK (ad-hoc)"
sed 's/\r$//' /tmp/ytobs-build/installer/macos/Uninstall.command > "$W/stage/Uninstall YouTube OBS Server.command"
chmod 555 "$W/stage/Uninstall YouTube OBS Server.command"
ln -s /Applications "$W/stage/Applications"
hdiutil create -volname "YouTube OBS Server" -srcfolder "$W/stage" -ov -format UDZO "$W/YouTubeOBSServer-$VERSION.dmg" >/dev/null 2>&1
echo "dmg: $(ls -lh "$W/YouTubeOBSServer-$VERSION.dmg" | awk '{print $5}') sha256 $(shasum -a 256 "$W/YouTubeOBSServer-$VERSION.dmg" | cut -c1-16)"
echo "app version inside: $(defaults read "$A/Contents/Info" CFBundleShortVersionString)"
