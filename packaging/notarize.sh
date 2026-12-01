#!/bin/bash
# For when you have an Apple Developer ID ($99/yr). Signs with hardened runtime, builds the DMG, notarizes, staples.
# One-time setup:
#   xcrun notarytool store-credentials packetpup --apple-id YOU@EXAMPLE.COM --team-id TEAMID   (asks for an app-specific password)
# Then:
#   DEVELOPER_ID="Developer ID Application: Your Name (TEAMID)" packaging/notarize.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/build/PacketPup.app"
: "${DEVELOPER_ID:?Set DEVELOPER_ID to your 'Developer ID Application: ...' identity}"
PROFILE="${NOTARY_PROFILE:-packetpup}"
ENT="$ROOT/packaging/entitlements.plist"
"$ROOT/packaging/build_app.sh" --universal
# sign inside-out: every Mach-O in the Python runtime, then the app
find "$APP/Contents/Resources" -type f \( -name "*.dylib" -o -name "*.so" -o -perm -111 \) -print0 |
  while IFS= read -r -d '' f; do
    if file "$f" | grep -q "Mach-O"; then
      codesign --force --timestamp --options runtime --entitlements "$ENT" --sign "$DEVELOPER_ID" "$f"
    fi
  done
codesign --force --timestamp --options runtime --entitlements "$ENT" --sign "$DEVELOPER_ID" "$APP"
codesign --verify --deep --strict "$APP"
"$ROOT/packaging/make_dmg.sh"
DMG="$(ls -t "$ROOT"/dist/PacketPup-*.dmg | head -1)"
codesign --force --timestamp --sign "$DEVELOPER_ID" "$DMG"
xcrun notarytool submit "$DMG" --keychain-profile "$PROFILE" --wait
xcrun stapler staple "$DMG"
spctl -a -t open --context context:primary-signature -v "$DMG"
echo "==> Notarized: $DMG"
