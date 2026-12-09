"""Rendered previews of every caption style (still PNG + short looping MP4), cached on disk."""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

from . import captions, config
from .ffmpeg_utils import ffmpeg_bin, run

PREVIEW_DIR = config.DATA / "previews"
_lock = threading.Lock()
SAMPLE = "To get started".split()


def _words():
    out, t = [], 0.15
    for w in SAMPLE:
        out.append({"w": w, "s": round(t, 2), "e": round(t + 0.34, 2)})
        t += 0.42
    return out


def _key(style: str) -> str:
    data = json.dumps(captions.STYLES.get(style, {}), sort_keys=True, default=str)
    return hashlib.sha1((data + "v3").encode()).hexdigest()[:10]


def preview(style: str, kind: str = "png") -> Path:
    if style not in captions.STYLES or style == "none":
        raise KeyError(style)
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    out = PREVIEW_DIR / f"{style}_{_key(style)}.{kind}"
    if out.exists():
        return out
    from .ffmpeg_utils import CAPTIONS_FIX, captions_supported
    if not captions_supported():
        raise RuntimeError(CAPTIONS_FIX)
    with _lock:
        if out.exists():
            return out
        ass_file = PREVIEW_DIR / f"{style}.ass"
        ass_file.write_text(captions.build_ass(_words(), style, 400, ["started"], width=600, height=800,
                                               clip_dur=2.4), encoding="utf-8")
        rel_ass = ass_file.resolve().relative_to(config.ROOT.resolve()).as_posix()
        rel_fonts = config.FONTS.resolve().relative_to(config.ROOT.resolve()).as_posix()
        bg = ["-f", "lavfi", "-i", "color=c=0x2B2731:s=600x800:d=2.4:r=30"]
        if kind == "png":
            cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", *bg,
                   "-vf", f"ass=filename={rel_ass}:fontsdir={rel_fonts},scale=300:400", "-ss", "1.10", "-frames:v", "1", str(out)]
        else:
            cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", *bg,
                   "-vf", f"ass=filename={rel_ass}:fontsdir={rel_fonts},scale=300:400", "-c:v", "libx264", "-preset",
                   "veryfast", "-crf", "30", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(out)]
        p = run(cmd, cwd=str(config.ROOT), timeout=60)
        if p.returncode != 0 or not out.exists():
            raise RuntimeError(p.stderr.decode(errors="ignore")[-300:])
    return out
