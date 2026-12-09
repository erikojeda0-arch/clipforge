"""ffmpeg / ffprobe helpers."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from . import config

NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _has_libass(path: str) -> bool:
    try:
        p = subprocess.run([path, "-hide_banner", "-filters"], capture_output=True, timeout=30, creationflags=NO_WINDOW)
        return b" ass " in p.stdout
    except Exception:
        return False


def _candidates() -> list[str]:
    cfg = config.load()
    out = []
    p = cfg.get("ffmpeg_path") or ""
    if p and Path(p).exists():
        out.append(p)
    # Homebrew's regular ffmpeg is a lean build without libass (no captions); ffmpeg-full has it
    for cand in ("/opt/homebrew/opt/ffmpeg-full/bin/ffmpeg", "/usr/local/opt/ffmpeg-full/bin/ffmpeg"):
        if Path(cand).exists():
            out.append(cand)
    found = shutil.which("ffmpeg")
    if found:
        out.append(found)
    for cand in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if Path(cand).exists():
            out.append(cand)
    seen, uniq = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


@lru_cache(maxsize=1)
def ffmpeg_bin() -> str:
    cands = _candidates()
    if not cands:
        raise RuntimeError("ffmpeg not found. Start ClipForge with its Start file so setup can install it, "
                           "or set ffmpeg_path in config.yaml.")
    for c in cands:  # first one that can draw captions wins
        if _has_libass(c):
            return c
    return cands[0]


@lru_cache(maxsize=1)
def captions_supported() -> bool:
    try:
        return _has_libass(ffmpeg_bin())
    except Exception:
        return False


CAPTIONS_FIX = ("Your FFmpeg can't draw captions (it was built without libass). "
                + ("On Mac, run: brew install ffmpeg-full  then restart ClipForge." if sys.platform == "darwin"
                   else "Install a full FFmpeg build (on Windows: winget install Gyan.FFmpeg) and restart ClipForge."))


@lru_cache(maxsize=1)
def ffprobe_bin() -> str:
    ff = Path(ffmpeg_bin())
    cand = ff.with_name("ffprobe" + ff.suffix)
    if cand.exists():
        return str(cand)
    found = shutil.which("ffprobe")
    if found:
        return found
    raise RuntimeError("ffprobe not found next to ffmpeg.")


def run(cmd: list[str], cwd: str | Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)


def probe(path: str | Path) -> dict:
    cmd = [ffprobe_bin(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    p = run(cmd, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {p.stderr.decode(errors='ignore')[-400:]}")
    info = json.loads(p.stdout.decode("utf-8", errors="ignore"))
    v = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    audio = [s for s in info["streams"] if s.get("codec_type") == "audio"]
    if not v:
        raise RuntimeError("No video stream found in file.")
    fps = 30.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        r = v.get(key, "0/0")
        try:
            n, d = r.split("/")
            if float(d) > 0 and float(n) > 0:
                fps = float(n) / float(d)
                break
        except Exception:
            pass
    duration = float(info.get("format", {}).get("duration") or v.get("duration") or 0)
    w, h = int(v["width"]), int(v["height"])
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rot = int(sd["rotation"])
    if abs(rot) in (90, 270):
        w, h = h, w
    return {"duration": duration, "width": w, "height": h, "fps": round(fps, 3),
            "audio_tracks": len(audio), "vcodec": v.get("codec_name")}


def extract_audio(src: str | Path, out_wav: str | Path, track: int = 0, start: float = 0.0,
                  duration: float | None = None) -> None:
    rng = (["-ss", f"{start:.3f}"] if start > 0 else []) + (["-t", f"{duration:.3f}"] if duration else [])
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", *rng, "-i", str(src),
           "-map", f"0:a:{track}?", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)]
    p = run(cmd)
    if p.returncode != 0 or not Path(out_wav).exists():
        raise RuntimeError(f"Audio extract failed: {p.stderr.decode(errors='ignore')[-400:]}")


def grab_frame(src: str | Path, t: float, width: int | None = None) -> bytes:
    """Return one frame as JPEG bytes."""
    vf = f"scale={width}:-2" if width else "null"
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, t):.3f}", "-i", str(src),
           "-frames:v", "1", "-vf", vf, "-q:v", "3", "-f", "image2", "-c:v", "mjpeg", "pipe:1"]
    p = run(cmd, timeout=60)
    return p.stdout


@lru_cache(maxsize=1)
def nvenc_available() -> bool:
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=256x256:r=30",
           "-frames:v", "5", "-c:v", "h264_nvenc", "-f", "null", "-"]
    try:
        return run(cmd, timeout=30).returncode == 0
    except Exception:
        return False


@lru_cache(maxsize=1)
def videotoolbox_available() -> bool:
    if sys.platform != "darwin":
        return False
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=256x256:r=30",
           "-frames:v", "5", "-c:v", "h264_videotoolbox", "-f", "null", "-"]
    try:
        return run(cmd, timeout=30).returncode == 0
    except Exception:
        return False


def hw_encoder_name() -> str:
    if nvenc_available():
        return "NVENC"
    if videotoolbox_available():
        return "Apple VideoToolbox"
    return ""


def hw_decode_args() -> list[str]:
    """Hardware video decoding (big speedup for 4K/HEVC phone footage). Mac only: VideoToolbox is reliable there."""
    if sys.platform == "darwin" and config.load()["render"].get("hw_decode", True):
        return ["-hwaccel", "videotoolbox"]
    return []


def video_encoder_args(cfg: dict) -> list[str]:
    r = cfg["render"]
    enc = r.get("encoder", "auto")
    q = str(int(r.get("quality", 21)))
    if enc == "videotoolbox" or (enc == "auto" and sys.platform == "darwin" and videotoolbox_available()):
        # quality 21 -> ~12 Mbps; each step lower/higher moves the bitrate ~10%
        mbps = max(4, min(30, round(12 * (1.1 ** (21 - int(q))))))
        return ["-c:v", "h264_videotoolbox", "-b:v", f"{mbps}M", "-maxrate", f"{int(mbps * 1.4)}M",
                "-bufsize", f"{mbps * 2}M", "-profile:v", "high", "-allow_sw", "1", "-pix_fmt", "yuv420p"]
    if enc == "nvenc" or (enc == "auto" and nvenc_available()):
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", q, "-b:v", "0",
                "-maxrate", "20M", "-bufsize", "40M", "-profile:v", "high", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", q, "-profile:v", "high", "-pix_fmt", "yuv420p"]


_time_re = re.compile(r"out_time_(?:us|ms)=(\d+)")


def run_with_progress(cmd: list[str], duration: float, on_progress=None, cwd=None) -> None:
    """Run ffmpeg with -progress on stdout and report 0..1."""
    full = cmd[:1] + ["-progress", "pipe:1", "-nostats"] + cmd[1:]
    proc = subprocess.Popen(full, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=NO_WINDOW, text=True, encoding="utf-8", errors="ignore")
    err_tail: list[str] = []

    import threading

    def _drain_err():
        for line in proc.stderr:
            err_tail.append(line)
            if len(err_tail) > 60:
                del err_tail[:20]

    t = threading.Thread(target=_drain_err, daemon=True)
    t.start()
    for line in proc.stdout:
        m = _time_re.search(line)
        if m and on_progress and duration > 0:
            us = int(m.group(1))
            on_progress(min(1.0, us / 1e6 / duration))
    proc.wait()
    t.join(timeout=2)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + "".join(err_tail)[-1500:])
