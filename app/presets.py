"""Setup options for a project, built-in presets, and saved presets."""
from __future__ import annotations

import copy
import uuid

from . import config

# length buckets like Opus: pick any mix; none picked = Auto (0m-3m)
CLIP_LENGTHS = {
    "u30": ("<30s", 8, 30),
    "30_59": ("30s~59s", 30, 59),
    "60_89": ("60s~89s", 60, 89),
    "90_3m": ("90s~3m", 90, 180),
    "3_5m": ("3m~5m", 180, 300),
    "5_10m": ("5m~10m", 300, 600),
    "10_15m": ("10m~15m", 600, 900),
}
AUTO_LENGTH = (8, 180)
_LEGACY = {"short": ["u30"], "medium": ["30_59"], "long": ["60_89"], "xl": ["90_3m"], "auto": [], "": []}


def length_list(v) -> list[str]:
    if isinstance(v, str):
        v = _LEGACY.get(v, [v])
    return [k for k in (v or []) if k in CLIP_LENGTHS]


def length_label(v) -> str:
    ks = length_list(v)
    return "Auto (0m-3m)" if not ks else ", ".join(CLIP_LENGTHS[k][0] for k in ks)


LANGUAGES = {
    "": "Auto detect", "en": "English", "es": "Spanish", "pt": "Portuguese", "fr": "French", "de": "German",
    "it": "Italian", "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "hi": "Hindi", "ru": "Russian",
    "ar": "Arabic", "tl": "Tagalog",
}

HOOK_STYLES = {"headline": "Headline", "editorial": "Editorial", "statement": "Statement", "classic": "Classic"}
HOOK_LEGACY = {"bold": "statement", "outline": "classic"}


def default_options() -> dict:
    cfg = config.load()
    r = cfg["render"]
    return {
        "language": "",
        "content_type": "auto",
        "range": None,                  # [start, end] seconds, None = whole video
        "layout": r.get("default_layout", "auto"),
        "clipping": True,
        "ai_picks": 0,                  # 0 = auto, otherwise how many clips to keep
        "clip_length": [],              # bucket keys from CLIP_LENGTHS; empty = auto
        "focus": "",
        "captions": True,
        "caption_style": r.get("caption_style", "mozi"),
        "caption_position": "auto",
        "hook": bool(r.get("hook_title", True)),
        "hook_style": "headline",
        "cut_pauses": False,
        "remove_fillers": False,
        "enhance_audio": False,
        "auto_render": 99,              # render the top N clips automatically (99 = all, like Opus; 0 = let me pick)
        "brand": True,
        "game_fit": False,              # facecam layouts: show the whole game frame (no crop) over a blurred fill
        "auto_post": {"enabled": False, "platforms": [], "top": 5, "every_hours": 6, "time": "", "privacy": "public"},
        "emojis": False,
        "graphics": False,
        "zoom": False,
        "broll": False,
        "transitions": False,
        "color_fix": False,
        "sfx": False,
    }


BUILTIN = [
    {"id": "clip_long", "name": "Clip long video", "builtin": True,
     "description": "AI finds the best moments and turns them into captioned shorts.",
     "options": {}},
    {"id": "full_send", "name": "Full send (all effects)", "builtin": True,
     "description": "Everything on: emojis, callouts, zooms, B-roll, sound effects, color and cut pauses.",
     "options": {"emojis": True, "graphics": True, "zoom": True, "broll": True, "transitions": True,
                 "color_fix": True, "sfx": True, "cut_pauses": True, "caption_style": "mozi", "hook_style": "statement"}},
    {"id": "gaming", "name": "Gaming stream", "builtin": True,
     "description": "Facecam on top, gameplay below, loud captions, zooms, emojis and sound effects.",
     "options": {"content_type": "gaming", "layout": "auto", "caption_style": "baby_steps", "hook_style": "statement",
                 "zoom": True, "emojis": True, "graphics": True, "sfx": True, "transitions": True}},
    {"id": "gaming_bar", "name": "Gaming: cam + title bar", "builtin": True,
     "description": "Facecam on top, a black bar with the clip title that stays the whole clip, gameplay below. The classic Reels look.",
     "options": {"content_type": "gaming", "layout": "facecam_bar", "caption_style": "baby_steps", "zoom": True, "sfx": True}},
    {"id": "podcast", "name": "Podcast clips", "builtin": True,
     "description": "Cuts to whoever is talking, trims pauses and ums, cleans up voices.",
     "options": {"content_type": "podcast", "layout": "podcast", "caption_style": "mozi", "cut_pauses": True,
                 "remove_fillers": True, "enhance_audio": True, "clip_length": ["30_59"], "zoom": True,
                 "emojis": True, "color_fix": True, "transitions": True}},
    {"id": "caption_only", "name": "Caption and reframe only", "builtin": True,
     "description": "No AI picking. Turns your whole video (or the range) into one vertical captioned clip.",
     "options": {"clipping": False, "hook": False, "auto_render": 1}},
]


def all_presets() -> list[dict]:
    cfg = config.load()
    user = [dict(p, builtin=False) for p in (cfg.get("presets") or []) if isinstance(p, dict) and p.get("id")]
    return BUILTIN + user


def resolve(preset_id: str | None) -> dict:
    """Full option set for a preset (defaults + preset overrides)."""
    opts = default_options()
    pid = preset_id or config.load().get("default_preset") or "clip_long"
    for p in all_presets():
        if p["id"] == pid:
            opts.update(copy.deepcopy(p.get("options") or {}))
            break
    opts["clip_length"] = length_list(opts.get("clip_length"))
    return opts


ALLOWED = set(default_options().keys())


def clean(options: dict) -> dict:
    """Keep only known option keys with sane types."""
    out = default_options()
    for k, v in (options or {}).items():
        if k in ALLOWED:
            out[k] = v
    out["ai_picks"] = int(out.get("ai_picks") or 0)
    ap = out.get("auto_post") if isinstance(out.get("auto_post"), dict) else {}
    out["auto_post"] = {
        "enabled": bool(ap.get("enabled")),
        "platforms": [str(x) for x in (ap.get("platforms") or []) if str(x).strip()][:12],
        "top": max(1, min(60, int(ap.get("top") or 5))),
        "every_hours": max(0.5, min(168, float(ap.get("every_hours") or 6))),
        "time": str(ap.get("time") or "")[:5],
        "privacy": ap.get("privacy") if ap.get("privacy") in ("private", "unlisted", "public") else "public",
    }
    out["auto_render"] = max(0, int(out.get("auto_render") or 0))
    out["clip_length"] = length_list(out.get("clip_length"))
    if out.get("caption_position") not in ("auto", "top", "middle", "bottom"):
        out["caption_position"] = "auto"
    out["hook_style"] = HOOK_LEGACY.get(out.get("hook_style"), out.get("hook_style"))
    if out["hook_style"] not in HOOK_STYLES:
        out["hook_style"] = "headline"
    rng = out.get("range")
    if rng and isinstance(rng, (list, tuple)) and len(rng) == 2:
        a, b = float(rng[0]), float(rng[1])
        out["range"] = [round(min(a, b), 2), round(max(a, b), 2)]
    else:
        out["range"] = None
    for b in ("clipping", "captions", "hook", "cut_pauses", "remove_fillers", "enhance_audio", "brand", "game_fit",
              "emojis", "graphics", "zoom", "broll", "transitions", "color_fix", "sfx"):
        out[b] = bool(out.get(b))
    return out


def save_user_preset(name: str, options: dict, preset_id: str | None = None) -> dict:
    cfg = config.load()
    presets = [p for p in (cfg.get("presets") or []) if isinstance(p, dict)]
    opts = clean(options)
    opts.pop("range", None)  # a range only makes sense for one video
    pid = preset_id or ("u_" + uuid.uuid4().hex[:8])
    entry = {"id": pid, "name": name.strip()[:60] or "My preset", "description": "Saved by you", "options": opts}
    presets = [p for p in presets if p.get("id") != pid] + [entry]
    config.save({"presets": presets})
    return entry


def delete_user_preset(preset_id: str) -> None:
    cfg = config.load()
    presets = [p for p in (cfg.get("presets") or []) if isinstance(p, dict) and p.get("id") != preset_id]
    # config.save merges dicts but replaces lists, so this overwrites the list
    config.save({"presets": presets})


def clip_bounds(options: dict) -> tuple[float, float]:
    ks = length_list(options.get("clip_length"))
    if not ks:
        return float(AUTO_LENGTH[0]), float(AUTO_LENGTH[1])
    return float(min(CLIP_LENGTHS[k][1] for k in ks)), float(max(CLIP_LENGTHS[k][2] for k in ks))


def length_rule(options: dict) -> str:
    """Plain-words rule for the AI about which lengths the creator asked for."""
    ks = length_list(options.get("clip_length"))
    if not ks:
        return "Any length from 8 seconds to 3 minutes; use what each beat needs."
    parts = [f"{CLIP_LENGTHS[k][1]}-{CLIP_LENGTHS[k][2]}s" for k in ks]
    return ("Only these lengths: " + ", ".join(parts) + ". Every clip must land inside one of those ranges; "
            "when a beat does not fit any of them, cut it to the nearest allowed length or skip it.")
