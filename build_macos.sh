#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

BUILD_ROOT=".build/ferny_progressor_build_macos"
VENV="$BUILD_ROOT/.venv"
DIST="dist"
APP_DIR="$(pwd)"
# arm64 (Apple Silicon) is the main Mac build. MAC_ARCH=x86_64 builds the Intel app,
# which needs an Intel Python (an Intel Mac or runner).
ARCH="${MAC_ARCH:-$(uname -m)}"

# The launcher needs Python 3.10+ (CI builds with 3.12). Apple's /usr/bin/python3 is 3.9, so
# look for a python.org install first. PYTHON=/path/to/python3 picks one explicitly.
is_new_enough() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; }
PY=""
for candidate in ${PYTHON:-} python3.12 python3.13 python3.11 python3.10 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && is_new_enough "$candidate"; then
    PY="$candidate"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.10+ not found (python3 is $(python3 --version 2>&1))." >&2
  echo "Install Python 3.12 from python.org, or set PYTHON=/path/to/python3." >&2
  exit 1
fi

# A venv left over from an older Python builds an app that crashes on launch.
if [ -x "$VENV/bin/python" ] && ! is_new_enough "$VENV/bin/python"; then
  rm -rf "$VENV"
fi
if [ ! -x "$VENV/bin/python" ]; then
  "$PY" -m venv "$VENV"
fi

"$VENV/bin/python" -m pip install --upgrade pip pyinstaller pillow

mkdir -p "$DIST"

"$VENV/bin/pyinstaller" \
  --noconfirm \
  --clean \
  --windowed \
  --target-arch "$ARCH" \
  --icon "$APP_DIR/assets/launcher.icns" \
  --name "Progression Launcher" \
  --additional-hooks-dir "$APP_DIR/packaging/hooks" \
  --add-data "$APP_DIR/assets:assets" \
  --add-data "$APP_DIR/collection_cache.json:." \
  --distpath "$DIST" \
  --workpath "$BUILD_ROOT/pyinstaller-work" \
  --specpath "$BUILD_ROOT" \
  progressor.py

BINARY="$DIST/Progression Launcher.app/Contents/MacOS/Progression Launcher"
BUILT_ARCHS="$(file -b "$BINARY")"
case "$BUILT_ARCHS" in
  *"$ARCH"*) ;;
  *) echo "Expected a $ARCH app but got: $BUILT_ARCHS" >&2; exit 1 ;;
esac

APP="$DIST/Progression Launcher.app"
# Ad-hoc signature (Apple Silicon refuses unsigned code). Notarization would replace this.
codesign --force --deep --sign - "$APP"
codesign --verify --deep --strict "$APP"

# Disk image with an Applications shortcut, so people drag the app in instead of running it
# from Downloads (macOS runs apps there from a hidden read-only copy).
DMG="${MAC_DMG:-$DIST/Progression Launcher-$ARCH.dmg}"
DMG_STAGE="$BUILD_ROOT/dmg"
rm -rf "$DMG_STAGE"
mkdir -p "$DMG_STAGE"
ditto "$APP" "$DMG_STAGE/Progression Launcher.app"
ln -s /Applications "$DMG_STAGE/Applications"
rm -f "$DMG"
hdiutil create -volname "Progression Launcher" -srcfolder "$DMG_STAGE" -fs HFS+ -format UDZO -ov "$DMG"
rm -rf "$DMG_STAGE"

echo
echo "Built ($ARCH): $APP"
echo "Disk image: $DMG"
