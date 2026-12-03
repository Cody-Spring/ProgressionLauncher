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

if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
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
