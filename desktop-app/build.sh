#!/usr/bin/env bash
# Build dist/MyAdBlocker.app (macOS).
#
#   ./build.sh
#
# Uses a local virtualenv (.venv). Needs a Python 3 that includes Tk: the
# python.org installer is recommended (Homebrew's python needs `brew install python-tk`).
# Override the interpreter with:  PYTHON=/path/to/python3 ./build.sh
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3}"
if [ ! -x .venv/bin/python ]; then
  echo "==> Creating virtualenv with $PY"
  "$PY" -m venv .venv
fi
.venv/bin/python -c "import tkinter" 2>/dev/null || {
  echo "ERROR: this Python has no Tk. Install Python from python.org (or brew install python-tk)." >&2
  exit 1
}

echo "==> Installing requirements"
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "==> Running tests"
.venv/bin/python -m pytest -q

echo "==> Generating icons"
.venv/bin/python make_icons.py

echo "==> Building MyAdBlocker.app"
rm -rf build dist
# --windowed on macOS produces a .app bundle (onedir; onefile .apps are deprecated).
.venv/bin/pyinstaller --windowed --noconfirm --clean \
  --name MyAdBlocker \
  --icon icon.icns \
  --osx-bundle-identifier com.myadblocker.app \
  --add-data "assets:assets" \
  --hidden-import pystray._darwin \
  main.py

echo "==> Ad-hoc code signing"
# Not notarized (that needs a paid Apple Developer ID), so on first launch
# macOS will say the developer is unidentified: right-click the app → Open.
codesign --force --deep --sign - dist/MyAdBlocker.app

echo
echo "Done: $(pwd)/dist/MyAdBlocker.app"
echo "Drag it to /Applications, then right-click → Open the first time."
