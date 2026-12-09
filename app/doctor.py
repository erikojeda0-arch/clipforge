"""Quick health check: python -m app.doctor"""
from __future__ import annotations

import os
import subprocess

from . import config


def main():
    print("\nClipForge check\n----------------")
    ok = True
    try:
        from . import ffmpeg_utils
        print("ffmpeg:          ", ffmpeg_utils.ffmpeg_bin())
        print("Hardware encode: ", ffmpeg_utils.hw_encoder_name() or "no (will use CPU x264)")
        if ffmpeg_utils.captions_supported():
            print("Captions:         ok (libass)")
        else:
            ok = False
            print("Captions:         MISSING -", ffmpeg_utils.CAPTIONS_FIX)
    except Exception as e:
        ok = False
        print("ffmpeg:           MISSING -", e)
    try:
        from . import transcribe
        cuda = transcribe.cuda_available()
        print("GPU transcribe:  ", "yes (CUDA)" if cuda else "no (CPU, slower)")
    except Exception as e:
        print("GPU transcribe:   error -", e)
    try:
        import cv2
        det = config.MODELS / "face_detection_yunet_2023mar.onnx"
        cv2.FaceDetectorYN.create(str(det), "", (320, 320))
        print("Face detector:    ok")
    except Exception as e:
        ok = False
        print("Face detector:    error -", e)
    cfg = config.load()
    try:
        from .select_clips import _claude_exe
        exe = _claude_exe(cfg)
        v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        print("Claude Code:     ", (v.stdout or v.stderr).strip()[:60])
    except Exception as e:
        print("Claude Code:      not found -", e)
    fonts = sorted(p.name for p in config.FONTS.glob("*.ttf"))
    print("Caption fonts:   ", len(fonts))
    print("\nAll set.\n" if ok else "\nFix the items above, then start ClipForge again.\n")


if __name__ == "__main__":
    main()
