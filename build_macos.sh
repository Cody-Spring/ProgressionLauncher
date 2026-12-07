#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

# Builds the Mac app twice: arm64 for Apple Silicon (M-series) Macs and x86_64 for older Intel Macs.
# MAC_ARCHS="arm64" (or "x86_64") builds just one. MAC_ARCH still works the same way.
#
# On an Apple Silicon Mac the Intel build runs under Rosetta, so it needs Rosetta and a Python that
# includes x86_64 (the python.org installer is universal2; Homebrew's arm64-only Python is not).
# An Intel Mac can only build x86_64.

if [ "$(uname -s)" != Darwin ]; then
  echo "Build the Mac app on a Mac." >&2
  exit 1
fi

ARCHS="${MAC_ARCHS:-${MAC_ARCH:-arm64 x86_64}}"
BUILD_ROOT=".build/ferny_progressor_build_macos"
DIST="dist"
APP_DIR="$(pwd)"
APP_NAME="Progression Launcher"

# Release asset names use the launcher's version padded to three parts (1.0 -> 1.0.0), the same
# names the in-app updater looks for: ProgressionLauncher-macOS-v<version>-<arch>.zip (+ .sha256).
APP_VERSION="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' launcher/config.py)"
if [ -z "$APP_VERSION" ]; then
  echo "Couldn't read APP_VERSION from launcher/config.py." >&2
  exit 1
fi
VERSION_BASE="${APP_VERSION%%-*}"
VERSION_SUFFIX="${APP_VERSION#"$VERSION_BASE"}"
DOTS="${VERSION_BASE//[^.]/}"
while [ "${#DOTS}" -lt 2 ]; do VERSION_BASE="$VERSION_BASE.0"; DOTS="$DOTS."; done
VERSION="$VERSION_BASE$VERSION_SUFFIX"

# The launcher needs Python 3.10+ (CI builds with 3.12). Apple's /usr/bin/python3 is 3.9, so
# look for a python.org install first. PYTHON=/path/to/python3 picks one explicitly.
is_new_enough() { "$@" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; }
PY=""
for candidate in ${PYTHON:-} python3.12 python3.13 python3.11 python3.10 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && is_new_enough "$candidate"; then
    PY="$(command -v "$candidate")"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.10+ not found (python3 is $(python3 --version 2>&1))." >&2
  echo "Install Python 3.12 from python.org, or set PYTHON=/path/to/python3." >&2
  exit 1
fi

# Check every requested architecture can run before spending time on any build.
for ARCH in $ARCHS; do
  case "$ARCH" in
    arm64|x86_64) ;;
    *) echo "Unknown Mac architecture '$ARCH' (use arm64 or x86_64)." >&2; exit 1 ;;
  esac
  if ! /usr/bin/arch "-$ARCH" /usr/bin/true 2>/dev/null; then
    if [ "$ARCH" = x86_64 ]; then
      echo "Can't run Intel code: install Rosetta (softwareupdate --install-rosetta --agree-to-license)," >&2
      echo "or build only Apple Silicon with MAC_ARCHS=arm64." >&2
    else
      echo "An Intel Mac can't build the arm64 app. Build it on an Apple Silicon Mac, or use MAC_ARCHS=x86_64." >&2
    fi
    exit 1
  fi
  if ! is_new_enough /usr/bin/arch "-$ARCH" "$PY"; then
    echo "$PY can't run as $ARCH. Install the universal2 Python 3.12 from python.org" >&2
    echo "(Homebrew's Python is single-architecture), or set PYTHON=/path/to/python3." >&2
    exit 1
  fi
done

mkdir -p "$DIST"
BUILT=()

for ARCH in $ARCHS; do
  echo
  echo "=== Building $APP_NAME $VERSION for $ARCH ==="
  RUN=(/usr/bin/arch "-$ARCH")
  ARCH_ROOT="$BUILD_ROOT/$ARCH"
  VENV="$ARCH_ROOT/.venv"
  ARCH_DIST="$ARCH_ROOT/dist"

  # One venv per architecture, so pip installs Pillow and PyInstaller's bootloader for that chip.
  # A venv left over from an older Python, or that can't run as this architecture, is rebuilt.
  if [ -x "$VENV/bin/python" ] && ! is_new_enough "${RUN[@]}" "$VENV/bin/python"; then
    rm -rf "$VENV"
  fi
  if [ ! -x "$VENV/bin/python" ]; then
    "${RUN[@]}" "$PY" -m venv "$VENV"
  fi
  VENV_ARCH="$("${RUN[@]}" "$VENV/bin/python" -c 'import platform; print(platform.machine())')"
  if [ "$VENV_ARCH" != "$ARCH" ]; then
    echo "The $ARCH build environment runs as $VENV_ARCH." >&2
    exit 1
  fi

  "${RUN[@]}" "$VENV/bin/python" -m pip install --upgrade pip pyinstaller pillow

  rm -rf "$ARCH_DIST"
  "${RUN[@]}" "$VENV/bin/python" -m PyInstaller \
    --noconfirm \
    --clean \
    --windowed \
    --target-arch "$ARCH" \
    --icon "$APP_DIR/assets/launcher.icns" \
    --name "$APP_NAME" \
    --additional-hooks-dir "$APP_DIR/packaging/hooks" \
    --add-data "$APP_DIR/assets:assets" \
    --add-data "$APP_DIR/collection_cache.json:." \
    --distpath "$ARCH_DIST" \
    --workpath "$ARCH_ROOT/pyinstaller-work" \
    --specpath "$ARCH_ROOT" \
    progressor.py

  APP="$ARCH_DIST/$APP_NAME.app"
  BINARY="$APP/Contents/MacOS/$APP_NAME"
  BUILT_ARCHS="$(lipo -archs "$BINARY")"
  if [ "$BUILT_ARCHS" != "$ARCH" ]; then
    echo "Expected a $ARCH app but got: $BUILT_ARCHS" >&2
    exit 1
  fi
  # Every bundled library must run on this chip too (a wrong-arch Pillow would crash on launch).
  while IFS= read -r -d '' lib; do
    if ! lipo -archs "$lib" 2>/dev/null | tr ' ' '\n' | grep -qx "$ARCH"; then
      echo "Bundled library isn't $ARCH: $lib ($(lipo -archs "$lib" 2>&1))" >&2
      exit 1
    fi
  done < <(find "$APP" -type f \( -name '*.so' -o -name '*.dylib' \) -print0)

  # Ad-hoc signature (Apple Silicon refuses unsigned code). Notarization would replace this.
  codesign --force --deep --sign - "$APP"
  codesign --verify --deep --strict "$APP"

  BASENAME="ProgressionLauncher-macOS-v$VERSION-$ARCH"

  # Zip for the in-app updater (ditto keeps the .app's symlinks and signature), with its checksum.
  ZIP="$DIST/$BASENAME.zip"
  rm -f "$ZIP" "$ZIP.sha256"
  ditto -c -k --sequesterRsrc --keepParent "$APP" "$ZIP"
  (cd "$DIST" && shasum -a 256 "$BASENAME.zip" > "$BASENAME.zip.sha256")

  # Disk image with an Applications shortcut, so people drag the app in instead of running it
  # from Downloads (macOS runs apps there from a hidden read-only copy).
  DMG="$DIST/$BASENAME.dmg"
  DMG_STAGE="$ARCH_ROOT/dmg"
  rm -rf "$DMG_STAGE"
  mkdir -p "$DMG_STAGE"
  ditto "$APP" "$DMG_STAGE/$APP_NAME.app"
  ln -s /Applications "$DMG_STAGE/Applications"
  rm -f "$DMG"
  hdiutil create -volname "$APP_NAME" -srcfolder "$DMG_STAGE" -fs HFS+ -format UDZO -ov "$DMG"
  rm -rf "$DMG_STAGE"

  BUILT+=("$ARCH: $DMG" "      $ZIP (+ .sha256)")
done

echo
echo "Built Progression Launcher $VERSION:"
printf '  %s\n' "${BUILT[@]}"
