#!/bin/bash
# Download a relocatable CPython (python-build-standalone, MIT/PSF) for each Mac architecture and trim it.
# Usage: packaging/fetch_python.sh [arm64|x86_64|all]   (default: all)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYVER="3.12.16"
TAG="20261124"
WHICH="${1:-all}"
mkdir -p "$ROOT/build"
fetch() {
  local arch="$1" triple="$2"
  local out="$ROOT/build/python-$arch"
  if [[ -x "$out/bin/python3" ]]; then echo "python-$arch already present"; return; fi
  local tgz="$ROOT/build/cpython-$arch.tar.gz"
  local url="https://github.com/astral-sh/python-build-standalone/releases/download/$TAG/cpython-$PYVER%2B$TAG-$triple-install_only_stripped.tar.gz"
  echo "Downloading $url"
  curl -fL --retry 3 -o "$tgz" "$url"
  rm -rf "$ROOT/build/python" "$out"
  tar -xzf "$tgz" -C "$ROOT/build"
  mv "$ROOT/build/python" "$out"
  rm -f "$tgz"
  # trim what a stdlib-only engine never uses (~40 MB)
  local lib="$out/lib/python3.12"
  rm -rf "$lib/test" "$lib/idlelib" "$lib/tkinter" "$lib/turtledemo" "$lib/ensurepip" "$lib/lib2to3" \
         "$lib/pydoc_data" "$lib/unittest/test" "$lib/site-packages/"* "$out/share" "$out/include" \
         "$lib/config-3.12-darwin" "$out/lib/pkgconfig" "$out/lib/itcl"* "$out/lib/tcl"* "$out/lib/tk"* \
         "$out/lib/libtcl"* "$out/lib/libtk"* "$lib/lib-dynload/_tkinter"* "$out/bin/idle3"* "$out/bin/pydoc3"* \
         "$out/bin/2to3"* "$out/bin/pip"*
  find "$out" -name "__pycache__" -type d -prune -exec rm -rf {} +
  echo "python-$arch: $(du -sh "$out" | cut -f1)"
}
[[ "$WHICH" == "all" || "$WHICH" == "arm64" ]] && fetch arm64 aarch64-apple-darwin
[[ "$WHICH" == "all" || "$WHICH" == "x86_64" ]] && fetch x86_64 x86_64-apple-darwin
exit 0
