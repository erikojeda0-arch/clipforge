#!/bin/bash
# First-time setup for Mac. Called by "Start ClipForge (Mac).command".
cd "$(dirname "$0")/.." || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
echo
echo " Setting up ClipForge. The first time takes a few minutes."
echo
if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is needed first. Install it from https://brew.sh then open ClipForge again."
  exit 1
fi
# Homebrew's regular ffmpeg can't draw captions (no libass). ffmpeg-full can, and installs alongside it.
if [ ! -x "$(brew --prefix)/opt/ffmpeg-full/bin/ffmpeg" ]; then
  if ! command -v ffmpeg >/dev/null 2>&1 || ! ffmpeg -hide_banner -filters 2>/dev/null | grep -q " ass "; then
    echo "Installing FFmpeg with caption support (ffmpeg-full)..."
    brew install ffmpeg-full || exit 1
  fi
fi
PY=""
for p in python3.12 python3.13 python3.11; do
  if command -v "$p" >/dev/null 2>&1; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then
  echo "Installing Python 3.12..."
  brew install python@3.12 && PY="python3.12"
fi
[ -x .venv/bin/python ] || "$PY" -m venv .venv || { echo "Could not create the app environment."; exit 1; }
source .venv/bin/activate
python -m pip install --upgrade pip -q
pip install -r requirements.txt || { echo "Installing packages failed. Scroll up for the error."; exit 1; }
[ -f config.yaml ] || cp config.example.yaml config.yaml
cp requirements.txt .venv/req.txt
python -m app.doctor
