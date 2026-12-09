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
VPY=.venv/bin/python
$VPY -c "import tkinter" 2>/dev/null || {
  echo "ERROR: this Python has no Tk. Install Python from python.org (or brew install python-tk)." >&2
  exit 1
}

echo "==> Installing requirements"
$VPY -m pip install -q --upgrade pip
$VPY -m pip install -q -r requirements.txt

echo "==> Running tests (shared + macOS)"
$VPY -m pytest -q ../desktop-shared/tests
$VPY -m pytest -q tests

echo "==> Generating icons"
$VPY make_icons.py

echo "==> Building MyAdBlocker.app"
rm -rf build dist
# The spec bundles ../desktop-shared too, so the .app is self-contained.
$VPY -m PyInstaller --noconfirm --clean MyAdBlocker.spec

echo "==> Ad-hoc code signing"
# Not notarized (that needs a paid Apple Developer ID), so on first launch
# macOS will say the developer is unidentified: right-click the app → Open.
codesign --force --deep --sign - dist/MyAdBlocker.app

echo
echo "Done: $(pwd)/dist/MyAdBlocker.app"
echo "Drag it to /Applications, then right-click → Open the first time."
