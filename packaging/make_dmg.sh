#!/bin/bash
# Wrap build/PacketPup.app into dist/PacketPup-<version>.dmg with an Applications shortcut and install notes.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/build/PacketPup.app"
[[ -d "$APP" ]] || { echo "Run packaging/build_app.sh first" >&2; exit 1; }
VERSION="$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$APP/Contents/Info.plist")"
STAGE="$ROOT/build/dmg"
OUT="$ROOT/dist/PacketPup-$VERSION.dmg"
rm -rf "$STAGE"; mkdir -p "$STAGE" "$ROOT/dist"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
cp "$ROOT/docs/INSTALL.txt" "$STAGE/Read Me First.txt"
rm -f "$OUT"
hdiutil create -volname "PacketPup $VERSION" -srcfolder "$STAGE" -ov -format UDZO -imagekey zlib-level=9 "$OUT" >/dev/null
shasum -a 256 "$OUT" | tee "$OUT.sha256"
echo "==> $OUT ($(du -h "$OUT" | cut -f1))"
