"""Live editor support: a light proxy video per clip plus everything the browser needs to draw
the finished clip in real time (layout crops, words, styles, effects). Export still renders with ffmpeg."""
from __future__ import annotations

import threading
from functools import lru_cache
from pathlib import Path

from . import captions, config, effects, render, store
from .ffmpeg_utils import ffmpeg_bin, hw_decode_args, nvenc_available, run, videotoolbox_available
from .transcribe import all_words

PAD = 12.0          # extra seconds around the clip so trimming outward stays instant
PROXY_H = 960       # proxy height for landscape sources (crop width ends up ~1:1 with the 540px preview)
_locks: dict[str, threading.Lock] = {}
_glock = threading.Lock()


def _lock(key: str) -> threading.Lock:
    with _glock:
        return _locks.setdefault(key, threading.Lock())


def proxy_range(project: dict, clip: dict) -> tuple[float, float]:
    dur = float(project["meta"]["duration"])
    a = max(0.0, float(clip["start"]) - PAD)
    b = min(dur, float(clip["end"]) + PAD)
    return round(a, 2), round(b, 2)


def proxy_file(project: dict, clip: dict) -> Path:
    a, b = proxy_range(project, clip)
    return store.pdir(project["id"]) / "clips" / clip["id"] / f"proxy_{a:.2f}_{b:.2f}.mp4"


def make_proxy(project: dict, clip: dict) -> Path:
    out = proxy_file(project, clip)
    if out.exists():
        return out
    with _lock(str(out)):
        if out.exists():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        for old in out.parent.glob("proxy_*.mp4"):
            try:
                old.unlink()
            except Exception:
                pass
        a, b = proxy_range(project, clip)
        W, H = project["meta"]["width"], project["meta"]["height"]
        vf = f"scale=-2:{PROXY_H}" if W >= H else "scale=540:-2"
        tmp = out.with_suffix(".tmp.mp4")
        import sys as _sys
        if _sys.platform == "darwin" and videotoolbox_available():
            enc = ["-c:v", "h264_videotoolbox", "-b:v", "5M", "-allow_sw", "1", "-realtime", "1"]
        elif nvenc_available():
            enc = ["-c:v", "h264_nvenc", "-preset", "p1", "-cq", "28", "-b:v", "0"]
        else:
            enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "26"]
        track = int(config.load()["render"].get("audio_track", 0))
        cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y", *hw_decode_args(),
               "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", project["source"],
               "-map", "0:v:0", "-map", f"0:a:{track}?", "-vf", f"{vf},fps=30", *enc, "-g", "15", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", str(tmp)]
        p = run(cmd, timeout=900)
        if p.returncode != 0 or not tmp.exists():
            raise RuntimeError("Couldn't make the preview: " + p.stderr.decode(errors="ignore")[-300:])
        tmp.replace(out)
    return out


@lru_cache(maxsize=1)
def font_metrics() -> dict:
    """Per font: canvas px per ASS size unit and ascent share, so the browser lays text out like libass."""
    from fontTools.ttLib import TTFont
    out = {}
    for (family, italic), fn in captions.FONT_FILES.items():
        t = TTFont(str(config.FONTS / fn), lazy=True)
        upm = t["head"].unitsPerEm
        os2 = t["OS/2"]
        h = os2.usWinAscent + os2.usWinDescent
        out[f"{family}|{1 if italic else 0}"] = {"scale": upm / h, "asc": os2.usWinAscent / h}
    return out


def style_catalog() -> dict:
    return {"styles": {k: v for k, v in captions.STYLES.items()}, "hooks": captions.HOOK_STYLES,
            "style_aliases": captions.STYLE_ALIASES, "hook_aliases": captions.HOOK_ALIASES,
            "fonts": font_metrics(), "stopwords": sorted(captions.STOPWORDS),
            "fillers": sorted(render.FILLERS)}


def prepare(pid: str, cid: str, plan_fx: bool = False, layout: str = "", log=print) -> dict:
    project = store.load(pid)
    clip = store.find_clip(project, cid)
    if not clip:
        raise RuntimeError("Clip not found")
    transcript = store.transcript(pid)
    cfg = config.load()
    r = cfg["render"]
    workdir = store.pdir(pid) / "clips" / cid
    proxy = make_proxy(project, clip)
    a, b = proxy_range(project, clip)
    layout = render.resolve_layout(project, dict(clip, layout=layout) if layout else clip)
    proj = dict(project)
    proj["_transcript"] = transcript
    geom = render.layout_geometry(proj, clip, layout, workdir, log)
    opts = project.get("options") or {}

    def opt(key, default=None):
        return render._opt(project, clip, key, default)

    start, end = float(clip["start"]), float(clip["end"])
    # plan effects now if they're on and not planned yet, so the preview shows them
    want = {k: bool(opt(k, False)) for k in ("emojis", "zoom", "graphics", "broll")}
    want_key = ",".join(k for k, v in want.items() if v) + f"|{start:.2f}-{end:.2f}"
    fx = clip.get("fx") if (clip.get("fx") or {}).get("_key") == want_key else None
    fx_pending = fx is None and any(want.values()) and not plan_fx
    if fx is None and any(want.values()) and plan_fx:
        rel = [{"w": w["w"], "s": round(w["s"] - start, 3), "e": round(min(w["e"], end) - start, 3)}
               for w in all_words(transcript) if w["s"] >= start - 0.05 and w["e"] <= end + 0.2]
        fx = effects.plan(rel, end - start, want, render._hype_times(project, start, end), log=log)
        fx["_key"] = want_key

        def save(pr):
            c = store.find_clip(pr, cid)
            if c:
                c["fx"] = fx
        store.update(pid, save)
    fx = fx or {}
    emojis = []
    for e in fx.get("emojis", []):
        f = effects.emoji_file(str(e.get("emoji", "")))
        if f:
            emojis.append({"t": start + float(e["t"]), "url": f"/assets/emoji/{f.name}"})
    broll = []
    for bi in fx.get("broll", []):
        f = effects.fetch_broll(bi["query"], float(bi["duration"]), log=log) if plan_fx else effects.cached_broll(bi["query"])
        if f:
            broll.append({"t": start + float(bi["t"]), "duration": float(bi["duration"]), "url": f"/api/broll/{f.name}",
                          "query": bi["query"]})
    brand = cfg.get("brand") or {}
    logo = None
    from . import profiles as _profiles
    lp = _profiles.logo_for_project(project)
    if lp and opts.get("brand", True) is not False:
        pf = _profiles.get(project.get("profile_id"))
        url = f"/api/profiles/{pf['id']}/logo" if pf and pf["has_logo"] else "/api/brand/logo"
        logo = {"url": url + f"?v={int(lp.stat().st_mtime)}", "position": brand.get("position", "top-right"),
                "size": float(brand.get("size", 0.16)), "opacity": float(brand.get("opacity", 0.9))}
    words = [w for w in all_words(transcript) if a - 1 <= w["s"] <= b + 1]
    if geom.get("kind") == "pan":  # keys are relative to the clip start used for tracking
        geom = dict(geom)
        geom["keys"] = [[start + t, x] for t, x in geom["keys"]]
    style = clip.get("caption_style") or project.get("caption_style") or r.get("caption_style", "mozi")
    if opt("captions", True) is False and not clip.get("caption_style"):
        style = "none"
    hook_on = clip.get("show_hook")
    if hook_on is None:
        hook_on = bool(opts.get("hook", r.get("hook_title", True)))
    return {
        "proxy_url": f"/api/projects/{pid}/clips/{cid}/proxy.mp4?f={proxy.name}",
        "proxy_start": a, "proxy_end": b,
        "src_w": project["meta"]["width"], "src_h": project["meta"]["height"],
        "start": start, "end": end, "layout": geom.get("layout", layout), "geom": geom,
        "words": words, "keywords": clip.get("keywords") or [],
        "caption_style": captions.style_key(style) if style != "none" else "none", "caption_position": clip.get("caption_position") or project.get("caption_position")
        or r.get("caption_position", "auto"),
        "hook_text": clip.get("hook_text", "") if hook_on else "", "hook_on": hook_on,
        "hook_style": captions.hook_key(clip.get("hook_style") or opts.get("hook_style")),
        "hook_seconds": float(r.get("hook_seconds", 3.0)),
        "cut_pauses": bool(opt("cut_pauses", False)), "remove_fillers": bool(opt("remove_fillers", False)),
        "transitions": bool(opt("transitions", False)), "color_fix": bool(opt("color_fix", False)),
        "zooms": [start + float(t) for t in fx.get("zooms", [])],
        "graphics": [{"t": start + float(g["t"]), "text": g["text"]} for g in fx.get("graphics", [])],
        "emojis": emojis, "broll": broll, "logo": logo, "fps": float(r["fps"]),
        "fx_pending": fx_pending, "fx_wanted": want, "sfx": bool(opt("sfx", False)),
        "game_fit": bool(opt("game_fit", False)),
        "word_edits": clip.get("word_edits") or {}, "cuts": clip.get("cuts") or [],
        "rendered": clip.get("status") == "rendered", "stale": bool(clip.get("stale")),
    }
