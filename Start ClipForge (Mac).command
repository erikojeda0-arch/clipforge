#!/bin/bash
# Double-click to start ClipForge. The first time, right-click it and choose Open.
cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
has_caps() { [ -x "$(brew --prefix 2>/dev/null)/opt/ffmpeg-full/bin/ffmpeg" ] || ffmpeg -hide_banner -filters 2>/dev/null | grep -q " ass "; }
if [ ! -x .venv/bin/python ] || ! cmp -s requirements.txt .venv/req.txt || ! has_caps; then
  bash scripts/setup_mac.sh || { read -r -p "Press Enter to close."; exit 1; }
fi
source .venv/bin/activate
# sites change often; a fresh yt-dlp keeps link downloads working (skipped quietly when offline)
python -m pip install -q --upgrade yt-dlp >/dev/null 2>&1 &
python -m app.server
