"""Grab a video from a link (YouTube, Twitch VODs, Kick, and most sites) with yt-dlp, in the background."""
from __future__ import annotations

import re
import threading
import time
import uuid

from . import config

DL: dict[str, dict] = {}
_lock = threading.Lock()


def _ytdlp():
    try:
        import yt_dlp  # noqa
        return yt_dlp
    except ImportError:
        raise RuntimeError("yt-dlp isn't installed. Run the setup script again (or: pip install yt-dlp).")


def _opts(progress=None):
    return {"quiet": True, "no_warnings": True, "noplaylist": True, "retries": 5, "fragment_retries": 10,
            "progress_hooks": [progress] if progress else [], "cookiesfrombrowser": None, "nocheckcertificate": False}


def info(url: str) -> dict:
    """Quick look at the link: title, duration and thumbnail, before downloading."""
    y = _ytdlp()
    with y.YoutubeDL({**_opts(), "skip_download": True, "extract_flat": False}) as ydl:
        i = ydl.extract_info(url, download=False)
    if i.get("_type") == "playlist" and i.get("entries"):
        i = next(e for e in i["entries"] if e)
    if i.get("is_live"):
        raise RuntimeError("That stream is still live. Wait until the VOD is up, then paste the link.")
    return {"title": i.get("title") or "Video", "duration": float(i.get("duration") or 0), "thumbnail": i.get("thumbnail") or "",
            "site": i.get("extractor_key") or ""}


def start(url: str) -> dict:
    meta = info(url)
    did = uuid.uuid4().hex[:8]
    safe = re.sub(r"[^\w\- ]+", "", meta["title"]).strip()[:60] or "video"
    rec = {"id": did, "url": url, "title": meta["title"], "duration": meta["duration"], "thumbnail": meta["thumbnail"],
           "progress": 0.0, "status": "downloading", "error": "", "project": None, "path": "", "speed": "", "started": time.time()}
    with _lock:
        DL[did] = rec
    threading.Thread(target=_run, args=(rec, safe), daemon=True).start()
    return rec


def _run(rec: dict, safe: str):
    try:
        y = _ytdlp()
        out = config.UPLOADS / f"{rec['id']}_{safe}.%(ext)s"

        def hook(d):
            if d.get("status") == "downloading":
                tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                if tot:
                    rec["progress"] = min(0.99, (d.get("downloaded_bytes") or 0) / tot)
                rec["speed"] = d.get("_speed_str", "").strip()
            elif d.get("status") == "finished":
                rec["progress"] = 0.99
                rec["speed"] = "merging..."

        opts = {**_opts(hook), "outtmpl": str(out), "merge_output_format": "mp4",
                # best video up to 1080p + best audio; fall back to anything with both
                "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/bv*[height<=1080]+ba/b[height<=1080]/b"}
        with y.YoutubeDL(opts) as ydl:
            i = ydl.extract_info(rec["url"], download=True)
            if i.get("_type") == "playlist" and i.get("entries"):
                i = next(e for e in i["entries"] if e)
            path = None
            for rd in i.get("requested_downloads") or []:
                path = rd.get("filepath") or rd.get("filename")
            path = path or ydl.prepare_filename(i)
        from .server import _new_project
        p = _new_project(str(path), rec["title"])
        rec.update(path=str(path), project=p, progress=1.0, status="done")
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "Sign in to confirm" in msg or "cookies" in msg.lower():
            msg = "That site wants a sign-in to download this. Download it with another tool and drop the file in instead."
        rec.update(status="error", error=msg[-400:])
