#!/bin/bash
# Build build/PacketPup.app (self-contained: Swift app + Python engine + Python runtime).
# Usage: packaging/build_app.sh [--universal]   (default: this Mac's architecture only)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "$ROOT/engine/core.py")"
BUILD_NO="$(date +%Y%m%d%H%M)"
APP="$ROOT/build/PacketPup.app"
UNIVERSAL=0; [[ "${1:-}" == "--universal" ]] && UNIVERSAL=1
HOST_ARCH="$(uname -m)"
ARCHS=("$HOST_ARCH"); [[ $UNIVERSAL == 1 ]] && ARCHS=(arm64 x86_64)

echo "==> PacketPup $VERSION ($BUILD_NO) for ${ARCHS[*]}"
for a in "${ARCHS[@]}"; do "$ROOT/packaging/fetch_python.sh" "$a"; done

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/engine" "$APP/Contents/Resources/hermes-skill"
TMP="$(mktemp -d)"
SLICES=()
for a in "${ARCHS[@]}"; do
  echo "==> swiftc $a"
  if ! swiftc -O -target "$a-apple-macos13" -o "$TMP/PacketPup-$a" "$ROOT"/mac/Sources/*.swift; then
    echo "BUILD FAILED ($a)" >&2; exit 1
  fi
  SLICES+=("$TMP/PacketPup-$a")
done
lipo -create "${SLICES[@]}" -output "$APP/Contents/MacOS/PacketPup"

sed -e "s/__VERSION__/$VERSION/" -e "s/__BUILD__/$BUILD_NO/" "$ROOT/mac/PacketPup-Info.plist" > "$APP/Contents/Info.plist"
plutil -lint "$APP/Contents/Info.plist" >/dev/null

# engine (stdlib-only Python) + IEEE vendor registry
cp "$ROOT"/engine/*.py "$APP/Contents/Resources/engine/"
if [[ ! -s "$ROOT/build/oui.tsv" ]]; then
  echo "==> IEEE OUI registry"
  curl -fsSL -A "Mozilla/5.0 (Macintosh)" https://standards-oui.ieee.org/oui/oui.csv -o "$ROOT/build/oui.csv"
  python3 - "$ROOT/build/oui.csv" "$ROOT/build/oui.tsv" <<'PY'
import csv, sys
rows = csv.reader(open(sys.argv[1], encoding="utf-8", errors="replace"))
next(rows)
with open(sys.argv[2], "w", encoding="utf-8") as f:
    f.write("# IEEE MA-L registry (public), converted for PacketPup\n")
    for r in rows:
        if len(r) >= 3 and len(r[1]) == 6:
            a = r[1].lower()
            f.write("%s:%s:%s\t%s\n" % (a[0:2], a[2:4], a[4:6], r[2].strip()))
PY
fi
cp "$ROOT/build/oui.tsv" "$APP/Contents/Resources/engine/oui.tsv"
cp "$ROOT/hermes-skill/SKILL.md" "$APP/Contents/Resources/hermes-skill/SKILL.md"
cp "$ROOT/LICENSE" "$APP/Contents/Resources/LICENSE.txt"
for a in "${ARCHS[@]}"; do cp -R "$ROOT/build/python-$a" "$APP/Contents/Resources/python-$a"; done

# icon
if [[ ! -f "$ROOT/build/AppIcon.icns" ]]; then
  swift "$ROOT/packaging/make_icon.swift" "$ROOT/build/AppIcon.iconset" >/dev/null
  iconutil -c icns "$ROOT/build/AppIcon.iconset" -o "$ROOT/build/AppIcon.icns"
fi
cp "$ROOT/build/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"

# smoke test the bundled engine before signing
for a in "${ARCHS[@]}"; do
  PY="$APP/Contents/Resources/python-$a/bin/python3"
  # Running the other architecture goes through Rosetta, and macOS 27 pops an "Intel apps are ending" notice
  # every time. Only the native slice is run; the other is checked statically below. PUP_TEST_OTHER_ARCH=1 forces it.
  if [[ "$a" != "$HOST_ARCH" ]]; then
    file "$PY" | grep -q "$a" || { echo "FAILED: $a python is not $a"; exit 1; }
    echo "engine runtime present ($a, not executed: avoids the Rosetta notice)"
  fi
  if [[ "$a" == "$HOST_ARCH" || "${PUP_TEST_OTHER_ARCH:-0}" == "1" ]]; then
    PUP_HOME="$TMP/home-$a" arch -"$a" "$PY" "$APP/Contents/Resources/engine/cli.py" version
    # every engine module must import (a missing file once shipped a dead engine)
    PUP_HOME="$TMP/home-$a" arch -"$a" "$PY" -c "import sys; sys.path.insert(0, '$APP/Contents/Resources/engine'); import core, extras, tools, cli, daemon, mailer; print('engine modules OK ($a)')" || { echo "FAILED: engine import ($a)"; exit 1; }
  fi
done
find "$APP" -name "__pycache__" -type d -prune -exec rm -rf {} +

# ad-hoc signature (for Developer ID + notarization use packaging/notarize.sh)
codesign --force --deep --sign - --identifier io.github.keerthivinod.packetpup "$APP"
codesign --verify --deep "$APP" && echo "==> Built $APP ($(du -sh "$APP" | cut -f1))"
