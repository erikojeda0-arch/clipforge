"""Per-clip effects planning: AI emojis, zoom punch-ins, motion-graphic callouts and B-roll.

Claude reads the clip's words (times relative to the clip start) and picks moments. Without AI,
emojis and zooms fall back to keyword and loudness heuristics; graphics and B-roll need AI.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import requests

from . import config

EMOJI_DIR = config.ROOT / "assets" / "emoji"
SFX_DIR = config.ROOT / "assets" / "sfx"
BROLL_DIR = config.DATA / "broll"
_lock = threading.Lock()


def emoji_index() -> dict:
    try:
        return json.loads((EMOJI_DIR / "index.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def emoji_file(e: str) -> Path | None:
    code = emoji_index().get(e)
    if not code:
        code = "-".join(f"{ord(c):x}" for c in e if ord(c) != 0xFE0F)
    f = EMOJI_DIR / f"{code}.png"
    return f if f.exists() else None


FX_SCHEMA = {
    "type": "object",
    "properties": {
        "emojis": {"type": "array", "items": {"type": "object", "properties": {
            "t": {"type": "number"}, "emoji": {"type": "string"}}, "required": ["t", "emoji"]}},
        "zooms": {"type": "array", "items": {"type": "number"}},
        "graphics": {"type": "array", "items": {"type": "object", "properties": {
            "t": {"type": "number"}, "text": {"type": "string"}}, "required": ["t", "text"]}},
        "broll": {"type": "array", "items": {"type": "object", "properties": {
            "t": {"type": "number"}, "duration": {"type": "number"}, "query": {"type": "string"}},
            "required": ["t", "duration", "query"]}},
    },
    "required": ["emojis", "zooms", "graphics", "broll"],
}

FX_SYSTEM = ("You are a short-form video editor adding finishing touches to a vertical clip. "
             "You are tasteful: effects land on the moments that matter and never clutter the clip.")

FX_PROMPT = """Plan effects for this {dur:.0f}-second clip. Times are seconds from the clip start.

TRANSCRIPT (each line starts at the time of its first word):
{lines}

Return JSON with these lists. Use an empty list for anything not requested.
- emojis ({emoji_n}): emoji that pop up on screen at a word that clearly matches it (money, fire, shock, laughing, food...). Space them at least 4 seconds apart. Only use emoji from this set: {emoji_set}
- zooms ({zoom_n}): times of the punchiest moments (punchline, reveal, shouted word, big claim) for a quick camera punch-in. At least 3 seconds apart.
- graphics ({gfx_n}): big on-screen callout text at key moments, 1 to 4 words, like a number, a reaction or a summary ("+$40K", "NO WAY", "STEP 1"). Never repeat what the captions already say word for word.
- broll ({broll_n}): moments where a short stock-footage cutaway would help a viewer picture what is said. duration 2 to 3.5 seconds. query = 2 to 4 plain words for a stock video search, describing a concrete visual (e.g. "stacks of cash", "city traffic night"). Avoid moments where the speaker's reaction is the point.
"""

KEYWORD_EMOJI = [
    (r"money|cash|dollar|paid|rich|\$|bucks|grand|\d+k\b", "💰"), (r"fire|insane|crazy|lit|hot", "🔥"),
    (r"dead|died|kill|rip", "💀"), (r"lol|funny|laugh|haha|joke", "😂"), (r"wow|what|omg|shock|no way", "😱"),
    (r"love|heart", "❤️"), (r"win|won|champion|first|best", "🏆"), (r"think|idea|smart|brain", "🧠"),
    (r"look|see|watch", "👀"), (r"game|gaming|play", "🎮"), (r"cold|ice|freez", "🥶"), (r"angry|mad|rage", "😡"),
    (r"time|clock|late|hour", "⏰"), (r"up|grow|more|increase", "📈"), (r"down|lose|lost|drop", "📉"),
    (r"food|eat|hungry", "🍕"), (r"music|song", "🎵"), (r"car|drive", "🚗"), (r"home|house", "🏠"),
]


def _lines(words: list[dict], every: int = 7) -> str:
    out = []
    for i in range(0, len(words), every):
        chunk = words[i:i + every]
        out.append(f"[{chunk[0]['s']:.1f}] " + " ".join(w["w"] for w in chunk))
    return "\n".join(out)


def _spaced(times: list[float], gap: float, n: int) -> list[float]:
    out = []
    for t in sorted(times):
        if all(abs(t - o) >= gap for o in out):
            out.append(t)
        if len(out) >= n:
            break
    return out


def heuristic(words: list[dict], dur: float, want: dict, hype_times: list[float]) -> dict:
    fx = {"emojis": [], "zooms": [], "graphics": [], "broll": []}
    if want.get("emojis"):
        last = -99
        for w in words:
            lw = w["w"].lower()
            for pat, emo in KEYWORD_EMOJI:
                if re.search(pat, lw) and w["s"] - last >= 4:
                    fx["emojis"].append({"t": w["s"], "emoji": emo})
                    last = w["s"]
                    break
            if len(fx["emojis"]) >= max(1, int(dur / 10)):
                break
    if want.get("zoom"):
        cands = list(hype_times) + [w["s"] for w in words if w["w"].endswith("!") or w["w"].isupper() and len(w["w"]) > 2]
        if not cands:
            cands = [dur * f for f in (0.2, 0.55, 0.85)]
        fx["zooms"] = _spaced([t for t in cands if 0.5 < t < dur - 0.8], 3.0, max(1, int(dur / 9)))
    return fx


def plan(words: list[dict], dur: float, want: dict, hype_times: list[float] | None = None, log=print) -> dict:
    """want: {emojis, zoom, graphics, broll} booleans. words are clip-relative."""
    from . import select_clips
    hype_times = hype_times or []
    base = heuristic(words, dur, want, hype_times)
    need_ai = any(want.get(k) for k in ("emojis", "zoom", "graphics", "broll")) and words
    mode = select_clips.ai_mode()
    if not need_ai or not mode:
        return base
    if mode == "mock":
        out = dict(base)
        if want.get("graphics"):
            out["graphics"] = [{"t": min(dur - 1.5, dur * 0.4), "text": "NO WAY"}]
        if want.get("broll"):
            out["broll"] = [{"t": dur * 0.6, "duration": 2.5, "query": "city night"}]
        return out
    per = lambda k, n: f"up to {n}" if want.get(k) else "0, not requested"
    prompt = FX_PROMPT.format(dur=dur, lines=_lines(words),
                              emoji_n=per("emojis", max(1, int(dur / 10))),
                              zoom_n=per("zoom", max(1, int(dur / 9))),
                              gfx_n=per("graphics", max(1, int(dur / 20))),
                              broll_n=per("broll", max(1, int(dur / 15))),
                              emoji_set=" ".join(emoji_index().keys()))
    try:
        ai = select_clips.ask_json(prompt, FX_SCHEMA, FX_SYSTEM)
    except Exception as e:
        log(f"Effects AI failed, using simple picks: {e}")
        return base
    out = {"emojis": [], "zooms": [], "graphics": [], "broll": []}
    if want.get("emojis"):
        out["emojis"] = [e for e in (ai.get("emojis") or []) if emoji_file(str(e.get("emoji", "")))
                         and 0 <= float(e.get("t", -1)) < dur - 0.8][:8] or base["emojis"]
    if want.get("zoom"):
        out["zooms"] = _spaced([float(t) for t in (ai.get("zooms") or []) if 0.3 < float(t) < dur - 0.6], 2.5, 8) \
            or base["zooms"]
    if want.get("graphics"):
        out["graphics"] = [{"t": float(g["t"]), "text": str(g["text"])[:28]} for g in (ai.get("graphics") or [])
                           if 0 <= float(g.get("t", -1)) < dur - 1.0][:4]
    if want.get("broll"):
        out["broll"] = [{"t": float(b["t"]), "duration": max(1.5, min(4.0, float(b.get("duration", 2.5)))),
                         "query": str(b["query"])[:60]} for b in (ai.get("broll") or [])
                        if 0.5 <= float(b.get("t", -1)) < dur - 1.5][:4]
    return out


# ------------------------------------------------------------------ B-roll (Pexels)

def _slug(q: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", q.lower()).strip("-")[:50] or "clip"


def fetch_broll(query: str, min_dur: float, log=print) -> Path | None:
    key = (config.load().get("broll") or {}).get("pexels_api_key") or ""
    if not key:
        return None
    BROLL_DIR.mkdir(parents=True, exist_ok=True)
    out = BROLL_DIR / f"{_slug(query)}.mp4"
    if out.exists() and out.stat().st_size > 10000:
        return out
    try:
        r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": key}, timeout=20,
                         params={"query": query, "orientation": "portrait", "per_page": 10, "size": "medium"})
        r.raise_for_status()
        best = None
        for v in r.json().get("videos", []):
            if v.get("duration", 0) < min_dur:
                continue
            files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4"
                     and (f.get("height") or 0) >= (f.get("width") or 0) and 720 <= (f.get("height") or 0) <= 2400]
            if not files:
                files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4"
                         and (f.get("width") or 0) >= 720]
            if files:
                best = sorted(files, key=lambda f: abs((f.get("height") or 0) - 1920))[0]
                break
        if not best:
            log(f"No B-roll found for '{query}'")
            return None
        tmp = out.with_suffix(".part")
        with requests.get(best["link"], stream=True, timeout=60) as d:
            d.raise_for_status()
            with open(tmp, "wb") as f:
                for chunk in d.iter_content(1 << 20):
                    f.write(chunk)
        tmp.replace(out)
        return out
    except Exception as e:
        log(f"B-roll download failed for '{query}': {e}")
        return None


def cached_broll(query: str) -> Path | None:
    out = BROLL_DIR / f"{_slug(query)}.mp4"
    return out if out.exists() and out.stat().st_size > 10000 else None
