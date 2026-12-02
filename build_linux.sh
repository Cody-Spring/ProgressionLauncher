#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
APP_DIR="$(pwd)"
if [[ "$(uname -s)" != Linux || "$(uname -m)" != x86_64 ]]; then
  echo 'Build on an x86_64 Linux machine.' >&2
  exit 1
fi

BUILD_ROOT=.build/launcher-linux
VENV="$BUILD_ROOT/.venv"
if [[ ! -x "$VENV/bin/python" ]]; then python3 -m venv "$VENV"; fi
"$VENV/bin/python" -m pip install --upgrade pip pyinstaller pillow
"$VENV/bin/python" -c 'import tkinter'
mkdir -p "$BUILD_ROOT" dist

"$VENV/bin/python" -m PyInstaller --noconfirm --clean --onedir \
  --name ProgressionLauncher \
  --additional-hooks-dir "$APP_DIR/packaging/hooks" \
  --add-data "$APP_DIR/assets:assets" \
  --add-data "$APP_DIR/collection_cache.json:." \
  --distpath dist --workpath "$BUILD_ROOT/work" --specpath "$BUILD_ROOT" \
  "$(pwd)/progressor.py"

VERSION=$("$VENV/bin/python" -c 'import progressor; base, sep, suffix = progressor.APP_VERSION.partition("-"); print(base + ".0" * (2 - base.count(".")) + sep + suffix)')
ARCHIVE="ProgressionLauncher-Linux-v${VERSION}-x86_64-test.tar.gz"
tar -czf "dist/$ARCHIVE" -C dist ProgressionLauncher
(cd dist && sha256sum "$ARCHIVE" > "$ARCHIVE.sha256")
echo "Built: dist/$ARCHIVE"
