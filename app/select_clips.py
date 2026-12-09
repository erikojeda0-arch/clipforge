"""AI clip selection: Claude reads the transcript and picks + scores the best moments."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor

from . import audio, config
from .transcribe import all_words

NO_WINDOW = 0x08000000 if os.name == "nt" else 0

CLIP_SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number", "description": "clip start, seconds from video start"},
                    "end": {"type": "number", "description": "clip end, seconds from video start"},
                    "title": {"type": "string"},
                    "hook_text": {"type": "string"},
                    "description": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "hook": {"type": "integer"},
                    "flow": {"type": "integer"},
                    "value": {"type": "integer"},
                    "trend": {"type": "integer"},
                    "reason": {"type": "string"},
                },
                "required": ["start", "end", "title", "hook_text", "description", "hashtags",
                             "keywords", "hook", "flow", "value", "trend", "reason"],
            },
        }
    },
    "required": ["clips"],
}

CONTENT_HINTS = {
    "auto": "Figure out the content type from the transcript.",
    "gaming": "Gaming stream or video with a facecam. Great clips: big plays, clutch moments, fails, rage, "
              "funny reactions, banter with chat, hot takes about the game, sudden (LOUD) moments.",
    "irl": "IRL stream. Great clips: funny interactions with people, surprising events, stories, "
           "awkward or chaotic moments, strong reactions.",
    "podcast": "Podcast / talking-heads conversation. Great clips: strong opinions, stories with a payoff, "
               "jokes, disagreements, surprising facts, quotable lines, actionable advice.",
    "gameplay": "Gameplay with commentary or voiceover and no facecam. Great clips: highlights, tips, "
                "funny commentary, surprising moments.",
}

SYSTEM_PROMPT = """You are an elite short-form video editor who cuts long videos into clips that go viral on \
TikTok, YouTube Shorts and Instagram Reels. You think in story beats: every clip is one complete beat with a \
hook, a middle and a payoff. You are picky and you have taste: a clip only makes the cut if a stranger \
scrolling their feed would stop, watch to the end, and want to share it."""

INSTRUCTIONS = """Find every short-form clip worth posting in this section of a transcript.

CONTENT: {content_hint}
CREATOR FOCUS: {focus}
LANGUAGE: write titles, hook_text, description and hashtags in the transcript's language ({language}).

TRANSCRIPT FORMAT: each line is [start-end] text, times in seconds from the start of the video.
(LOUD) = audio spike there (yelling, big reaction, explosion, hype).
"~ no speech ~" lines are stretches with no talking (gameplay, music, action).

HOW TO CUT
1. First read the whole section and split it into story beats: a question raised and answered, a challenge \
and its result, a review of one thing with a verdict, a story with a punchline, a rant with a conclusion, a \
big moment with the reaction. Each clip = one complete beat. Never a random slice of talking.
2. Clip length: {length_rule} A punchy reaction can be short, a full story or review can run long. Do not \
pad and do not cut a beat short to hit a number.
3. Start ON the hook: the first line must work with zero context and make you want the answer - a bold \
claim, a question, a price, a rating, a dare, a reaction. Cut the ramp-up. Never start mid-sentence or on \
"and", "so", "but", "like I said".
4. End right after the payoff (the verdict, the number, the punchline, the reaction). Never end mid-thought \
and never trail into the next topic.
5. start/end must come from the transcript timestamps (line boundaries or inside a line).
6. Skip dead air, intros/outros, "what's up guys", sponsor reads, reading donations or follows, technical \
issues, and repeated content, unless it is genuinely funny or wild.
7. You may cut the same beat two ways when both work (a 20s punchline cut and a 60s full-story cut). \
Never return near-duplicates.
8. Return between {min_clips} and {max_clips} clips for this section. Hit the minimum: when the big beats run \
out, add second cuts of the strongest beats (a 15-25s punchline cut next to the full-story cut) and the smaller \
moments (one funny line, a reaction, a quick tip, a price or rating). Short-form creators post a lot and they \
choose; your job is to give them the options, scored honestly. Go under the minimum only if the section is \
mostly silence or filler.

SCORING - score like a short-form virality model. Each sub-score is 0-25:
- hook: how hard the first 3 seconds stop the scroll
- flow: clean start/end, tight pacing, nothing confusing
- value: entertainment / emotion / info payoff
- trend: shareability and fit for what does well on short-form right now
Calibration for the total: a solid postable clip is 70-84, a strong one 85-94, a rare standout 95+. \
A weak but usable clip is 55-69. Below 55 should not be posted.

TITLES AND HOOKS - this is where clips win or lose:
- title: max 60 characters. Specific beats vague. Use the real numbers, prices, ratings, names and places \
from the clip. Best shapes: a question ("Can Petco Park Beat LA on a $150 Budget?"), a contrast ("Great \
Museum, Zero Championships"), a verdict with a number ("Petco Park Nachos: Tri-Tip, Cheese & a 9.5/10"), \
a story hook ("Broken Bobblehead? The Fan's Fix"). No clickbait that the clip does not pay off.
- hook_text: the big on-screen text for the first 3 seconds, 5-9 words, written like a headline in caps-ready \
plain words: "PETCO'S 9.5/10 NACHOS CAME WITH A CATCH", "40,000 BOBBLEHEADS DRAW A WEDNESDAY CROWD", \
"CAN PETCO PARK DELIVER A FULL GAME DAY FOR $150?". It must state the specific thing, not tease generically.
- description: 1-2 sentence post caption
- hashtags: 3-6 relevant hashtags, each starting with #
- keywords: 2-6 important words actually spoken in the clip, to highlight in captions
- reason: one sentence on why this clip works

=== TRANSCRIPT SECTION ({sec_start}s to {sec_end}s) ===
{transcript}
=== END ===

Return JSON only: {{"clips": [ ... ]}}"""

REFINE_SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer", "description": "candidate number"},
                    "keep": {"type": "boolean"},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "title": {"type": "string"},
                    "hook_text": {"type": "string"},
                    "description": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                    "hook": {"type": "integer"},
                    "flow": {"type": "integer"},
                    "value": {"type": "integer"},
                    "trend": {"type": "integer"},
                    "reason": {"type": "string"},
                },
                "required": ["n", "keep", "start", "end", "title", "hook_text", "description", "hashtags",
                             "keywords", "hook", "flow", "value", "trend", "reason"],
            },
        }
    },
    "required": ["clips"],
}

REFINE_PROMPT = """You are doing the final editor's cut. Below are candidate clips a first pass pulled from one \
video, each with the exact words spoken in it. Judge them side by side, on ONE consistent scale, the way a \
top clipping tool ranks a video: the best clip in the video lands 95-99, strong ones 85-94, solid ones \
70-84, weak ones below 70. Use the full range; do not bunch everything in the 60s or 70s.

CONTENT: {content_hint}
CREATOR FOCUS: {focus}
LANGUAGE: {language}

Keep at least {keep_min} candidates. You are ranking, not culling: a weaker clip just gets a lower score \
(55-69) so the creator can decide. keep=false only for true near-duplicates of a better candidate (same beat, \
similar length) or clips that are unusable (cut mid-thought with no payoff, nothing happens). \
Keep two cuts of the same beat when their lengths differ a lot.

For each candidate:
- Tighten start/end when the candidate starts before the hook or runs past the payoff. Times must stay \
inside the candidate's words (use the word timestamps shown; start on a word start, end on a word end). \
Length rule: {length_rule}
- Rewrite title and hook_text to the best version. Rules: specific over vague; use the real numbers, prices, \
ratings, names and places spoken in the clip. Title max 60 characters, shaped as a question, a contrast, a \
verdict with a number, or a story hook. hook_text is the on-screen headline, 5-9 words, states the specific \
thing: "PETCO'S 9.5/10 NACHOS CAME WITH A CATCH", "GREAT MUSEUM, ZERO CHAMPIONSHIPS". No generic teases.
- Rescore hook/flow/value/trend (0-25 each) on the consistent scale above.
- keywords: 2-6 words actually spoken in the clip to highlight. hashtags: 3-6, each starting with #.

=== CANDIDATES ===
{candidates}
=== END ===

Return JSON only: {{"clips": [ {{"n": 1, "keep": true, ...}}, ... ]}} with one entry per candidate."""


def _fmt_lines(transcript: dict, profile: dict, start: float, end: float) -> str:
    """Compact transcript lines with loudness and no-speech markers."""
    lines = []
    prev_end = start
    for seg in transcript.get("segments", []):
        if seg["end"] < start or seg["start"] > end:
            continue
        gap = seg["start"] - prev_end
        if gap > 15:
            loud = " (LOUD)" if audio.hype_in_range(profile, prev_end, seg["start"]) >= 2 else ""
            lines.append(f"[{prev_end:.1f}-{seg['start']:.1f}] ~ no speech ~{loud}")
        loud = " (LOUD)" if audio.hype_in_range(profile, seg["start"], seg["end"]) >= 1 else ""
        lines.append(f"[{seg['start']:.1f}-{seg['end']:.1f}]{loud} {seg['text']}")
        prev_end = seg["end"]
    if end - prev_end > 15:
        loud = " (LOUD)" if audio.hype_in_range(profile, prev_end, end) >= 2 else ""
        lines.append(f"[{prev_end:.1f}-{end:.1f}] ~ no speech ~{loud}")
    return "\n".join(lines)


def _extract_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        text = m.group(1)
    try:
        return json.loads(text)
    except Exception:
        a, b = text.find("{"), text.rfind("}")
        if a >= 0 and b > a:
            return json.loads(text[a:b + 1])
        raise


def _claude_exe(cfg: dict) -> str:
    p = cfg["ai"].get("claude_code_path") or ""
    if p and os.path.exists(p):
        return p
    found = shutil.which("claude")
    if not found:
        home = os.path.expanduser("~")
        for cand in (os.path.join(home, ".local", "bin", "claude.exe"), os.path.join(home, ".local", "bin", "claude"),
                     os.path.join(home, ".claude", "local", "claude"), "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
            if os.path.exists(cand):
                found = cand
                break
    if not found:
        raise RuntimeError("Claude Code (`claude`) not found. Install it, or switch AI backend to API key in Settings.")
    return found


SIGN_IN_FIX = ("Claude Code is signed out on this computer. Open a terminal, run: claude  then type /login and finish the "
               "sign-in in your browser (if that loops, run: claude logout  first). Then click Try again.")
_auth_ok: dict = {"t": 0.0}


def check_claude_code(cfg: dict, log=print) -> None:
    """Fail fast with a clear message if Claude Code is installed but signed out (cached for 10 minutes)."""
    import time
    if time.time() - _auth_ok["t"] < 600:
        return
    exe = _claude_exe(cfg)
    workdir = tempfile.mkdtemp(prefix="clipforge_ai_")
    try:
        p = subprocess.run([exe, "-p", "Reply with the single word OK.", "--output-format", "json", "--model", "haiku"],
                           input="", capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=120,
                           cwd=workdir, creationflags=NO_WINDOW)
        blob = (p.stdout or "") + (p.stderr or "")
        try:
            data = json.loads(p.stdout)
        except Exception:
            data = {}
        if data.get("is_error") or p.returncode != 0:
            if re.search(r"authenticat|oauth|log ?in|expired|not logged", blob, re.I):
                raise RuntimeError(SIGN_IN_FIX)
            raise RuntimeError(f"Claude Code isn't answering: {blob.strip()[-300:]}")
    except subprocess.TimeoutExpired:
        raise RuntimeError("Claude Code didn't answer in 2 minutes. Check your internet, or run: claude  in a terminal to see what it says.")
    _auth_ok["t"] = time.time()


def _ask_claude_code(prompt: str, cfg: dict, schema: dict | None = None, system: str | None = None) -> dict:
    schema = schema or CLIP_SCHEMA
    system = system or SYSTEM_PROMPT
    exe = _claude_exe(cfg)
    model = cfg["ai"].get("claude_code_model") or ""
    instr = "The input contains your instructions and a transcript. Follow them and reply with the JSON only. Do not use any tools."
    base = [exe, "-p", instr, "--output-format", "json"]
    if model:
        base += ["--model", model]
    workdir = tempfile.mkdtemp(prefix="clipforge_ai_")  # clean dir: no project CLAUDE.md / hooks
    full_input = system + "\n\n" + prompt
    for with_schema in (True, False):
        cmd = base + (["--json-schema", json.dumps(schema)] if with_schema else [])
        p = subprocess.run(cmd, input=full_input, capture_output=True, text=True, encoding="utf-8",
                           errors="ignore", timeout=900, cwd=workdir, creationflags=NO_WINDOW)
        if p.returncode != 0 and with_schema and "schema" in (p.stderr or "").lower():
            continue  # older Claude Code without --json-schema
        try:
            data = json.loads(p.stdout)
        except Exception:
            raise RuntimeError(f"Claude Code returned no JSON. stderr: {(p.stderr or '')[-500:]} stdout: {(p.stdout or '')[-500:]}")
        if data.get("is_error"):
            msg = str(data.get("result"))
            if re.search(r"authenticat|oauth|log ?in|expired|not logged", msg, re.I):
                raise RuntimeError(SIGN_IN_FIX)
            raise RuntimeError(f"Claude Code error: {msg[:500]}")
        if isinstance(data.get("structured_output"), dict):
            return data["structured_output"]
        return _extract_json(str(data.get("result", "")))
    raise RuntimeError("Claude Code call failed.")


def _ask_api(prompt: str, cfg: dict, schema: dict | None = None, system: str | None = None) -> dict:
    schema = schema or CLIP_SCHEMA
    system = system or SYSTEM_PROMPT
    import anthropic
    key = cfg["ai"].get("anthropic_api_key") or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise RuntimeError("No Anthropic API key set. Add one in Settings or switch to Claude Code.")
    client = anthropic.Anthropic(api_key=key)
    msg = client.messages.create(
        model=cfg["ai"].get("api_model") or "claude-sonnet-5-5",
        max_tokens=8000,
        system=system,
        tools=[{"name": "submit", "description": "Submit the result.", "input_schema": schema}],
        tool_choice={"type": "tool", "name": "submit"},
        messages=[{"role": "user", "content": prompt}],
    )
    for block in msg.content:
        if getattr(block, "type", "") == "tool_use":
            return block.input
    raise RuntimeError("API returned no result.")


def _ask_mock(prompt: str, cfg: dict) -> dict:
    """Offline backend used by the self-test: picks evenly spaced windows."""
    times = [float(m.group(1)) for m in re.finditer(r"^\[(\d+\.?\d*)-", prompt, re.M)]
    if not times:
        return {"clips": []}
    lo, hi = min(times), max(times)
    mn = cfg["clips"]["min_seconds"]
    clips, t, i = [], lo, 0
    while t + mn + 10 < hi and i < 3:
        clips.append({"start": t, "end": t + mn + 10, "title": f"Test clip {i+1}", "hook_text": "Wait for it",
                      "description": "Self-test clip.", "hashtags": ["#test"], "keywords": ["insane", "crazy"],
                      "hook": 20 - i * 3, "flow": 18, "value": 17 - i, "trend": 15, "reason": "mock"})
        t += mn + 25
        i += 1
    return {"clips": clips}


def ai_mode(cfg: dict | None = None) -> str:
    """Which backend will actually run: claude_code, api, mock, or '' if none is set up."""
    cfg = cfg or config.load()
    b = cfg["ai"].get("backend", "auto")
    has_key = bool(cfg["ai"].get("anthropic_api_key") or os.environ.get("ANTHROPIC_API_KEY"))
    if b in ("api", "mock"):
        return b if (b == "mock" or has_key) else ""
    try:
        _claude_exe(cfg)
        return "claude_code"
    except Exception:
        if b == "auto" and has_key:
            return "api"
        return ""


def ask_json(prompt: str, schema: dict, system: str, cfg: dict | None = None) -> dict:
    """Generic structured call used by other features (effects planning)."""
    cfg = cfg or config.load()
    backend = ai_mode(cfg)
    if backend == "api":
        return _ask_api(prompt, cfg, schema, system)
    if backend == "claude_code":
        return _ask_claude_code(prompt, cfg, schema, system)
    raise RuntimeError("No AI set up")


def _ask(prompt: str, cfg: dict) -> dict:
    backend = ai_mode(cfg)
    if not backend:
        raise RuntimeError("Clip picking needs Claude. Install Claude Code and sign in, or add an Anthropic API key in Settings.")
    if backend == "api":
        return _ask_api(prompt, cfg)
    if backend == "mock":
        return _ask_mock(prompt, cfg)
    return _ask_claude_code(prompt, cfg)


def _snap(clip: dict, words: list[dict], duration: float, mn: float, mx: float) -> dict:
    s, e = float(clip["start"]), float(clip["end"])
    if e < s:
        s, e = e, s
    inside = [w for w in words if w["s"] >= s - 0.35 and w["e"] <= e + 0.35]
    if inside:
        s = max(0.0, inside[0]["s"] - 0.12)
        e = inside[-1]["e"] + 0.35
        if e - s > mx + 3:  # too long: end at the last word that fits, prefer a sentence end
            fit = [w for w in inside if w["e"] <= s + mx]
            enders = [w for w in fit if re.search(r"[.!?…]$", w["w"]) and w["e"] - s >= mn]
            last = (enders or fit or inside)[-1]
            e = last["e"] + 0.35
        if e - s < mn:  # too short: extend with following words
            after = [w for w in words if w["s"] >= e - 0.35]
            for w in after:
                e = w["e"] + 0.35
                if e - s >= mn:
                    break
            if e - s < mn:
                e = s + mn
    else:
        if e - s < mn:
            e = s + mn
        if e - s > mx:
            e = s + mx
    e = min(e, duration)
    s = max(0.0, min(s, e - 1))
    clip["start"], clip["end"] = round(s, 2), round(e, 2)
    return clip


def _overlap(a: dict, b: dict) -> float:
    inter = max(0.0, min(a["end"], b["end"]) - max(a["start"], b["start"]))
    shorter = max(0.01, min(a["end"] - a["start"], b["end"] - b["start"]))
    return inter / shorter


def _clip_words_text(words: list[dict], s: float, e: float, every: int = 6) -> str:
    """The words of a clip with a timestamp every few words so the editor can re-cut precisely."""
    out = []
    inside = [w for w in words if w["s"] >= s - 0.05 and w["e"] <= e + 0.05]
    for i, w in enumerate(inside):
        if i % every == 0:
            out.append(f"[{w['s']:.1f}]")
        out.append(w["w"])
    if inside:
        out.append(f"[end {inside[-1]['e']:.1f}]")
    return " ".join(out)


def refine(cands: list[dict], words: list[dict], cfg: dict, content_type: str, focus: str, lang: str,
           mn: float, mx: float, keep_min: int = 0, log=print, batch: int = 30, length_rule: str = "") -> list[dict]:
    """Editor's cut: rescore all candidates on one scale, re-cut, rewrite titles/hooks, drop weak ones."""
    if not cands or ai_mode(cfg) in ("", "mock"):
        return cands
    out: list[dict] = []
    dropped: list[dict] = []
    for b0 in range(0, len(cands), batch):
        group = cands[b0:b0 + batch]
        lines = []
        for i, c in enumerate(group, 1):
            lines.append(f"#{i} [{c['start']:.1f}-{c['end']:.1f}] ({c['end'] - c['start']:.0f}s) draft title: {c.get('title', '')}\n"
                         f"   words: {_clip_words_text(words, c['start'], c['end'])}")
        prompt = REFINE_PROMPT.format(content_hint=CONTENT_HINTS.get(content_type, CONTENT_HINTS["auto"]),
                                      focus=focus.strip() or "Find whatever would perform best.", language=lang,
                                      min_s=int(mn), max_s=int(mx), candidates="\n".join(lines),
                                      length_rule=length_rule or f"Keep it {int(mn)}-{int(mx)} seconds.",
                                      keep_min=max(1, round(keep_min * len(group) / max(1, len(cands)))))
        try:
            res = ask_json(prompt, REFINE_SCHEMA, SYSTEM_PROMPT, cfg)
        except Exception as e:  # noqa: BLE001
            log(f"Editor's cut failed, keeping first-pass picks: {e}")
            out.extend(group)
            continue
        by_n = {int(r.get("n", 0)): r for r in (res.get("clips") or []) if isinstance(r, dict)}
        for i, c in enumerate(group, 1):
            r = by_n.get(i)
            if not r:
                out.append(c)
                continue
            if not r.get("keep", True):
                dropped.append(c)
                continue
            merged = dict(c)
            s, e = float(r.get("start", c["start"])), float(r.get("end", c["end"]))
            if c["start"] - 0.5 <= s < e <= c["end"] + 0.5 and e - s >= mn * 0.8:
                merged["start"], merged["end"] = s, e
            for k in ("title", "hook_text", "description", "reason"):
                if isinstance(r.get(k), str) and r[k].strip():
                    merged[k] = r[k].strip()
            for k in ("hashtags", "keywords"):
                if isinstance(r.get(k), list) and r[k]:
                    merged[k] = [x for x in r[k] if isinstance(x, str)]
            for k in ("hook", "flow", "value", "trend"):
                if r.get(k) is not None:
                    merged[k] = int(max(0, min(25, int(r[k]))))
            out.append(merged)
    if len(out) < keep_min and dropped:  # Opus-style: give the creator plenty to choose from
        dropped.sort(key=lambda c: sum(int(c.get(k, 0) or 0) for k in ("hook", "flow", "value", "trend")), reverse=True)
        for c in dropped[: keep_min - len(out)]:
            c = dict(c)
            for k in ("hook", "flow", "value", "trend"):  # they were judged weaker: score them like it
                c[k] = max(10, int(c.get(k, 0) or 0) - 3)
            out.append(c)
    log(f"Editor's cut kept {len(out)} of {len(cands)} candidates")
    return out


def select(transcript: dict, profile: dict, duration: float, content_type: str = "auto", focus: str = "",
           on_progress=None, log=print, start: float = 0.0, end: float | None = None,
           min_s: float | None = None, max_s: float | None = None, target: int = 0,
           length_rule: str = "") -> list[dict]:
    cfg = config.load()
    ai = cfg["ai"]
    cl = cfg["clips"]
    if ai_mode(cfg) == "claude_code":
        check_claude_code(cfg, log)
    mn = float(min_s if min_s is not None else cl["min_seconds"])
    mx = float(max_s if max_s is not None else cl["max_seconds"])
    end = duration if end is None else min(end, duration)
    span = max(1.0, end - start)
    chunk = float(ai["chunk_minutes"]) * 60
    overlap = float(ai["overlap_minutes"]) * 60
    if span <= chunk * 1.3:
        windows = [(start, end)]
    else:
        windows, t = [], start
        while t < end:
            b = min(end, t + chunk)
            if end - b < chunk * 0.4:  # don't leave a tiny last section
                b = end
            windows.append((t, b))
            if b >= end:
                break
            t = b - overlap
    if not target:  # auto: about one clip per 35 seconds of content, like Opus Clip
        target_auto = int(max(8, min(60, round(span / 33))))
    else:
        target_auto = target

    def counts(a: float, b: float) -> tuple[int, int]:
        w = b - a
        if target:
            share = target / len(windows)
            return max(2, math.ceil(share * 1.2)), max(3, math.ceil(share * 1.7))
        lo = max(4, round(w / 40))
        return lo, max(lo + 3, round(w / 22))

    lang = transcript.get("language") or "auto"
    prompts = []
    for (a, b) in windows:
        body = _fmt_lines(transcript, profile, a, b)
        if not body.strip():
            continue
        lo, hi = counts(a, b)
        base = dict(content_hint=CONTENT_HINTS.get(content_type, CONTENT_HINTS["auto"]),
                    focus=focus.strip() or "Find whatever would perform best.",
                    language=lang, min_s=int(mn), max_s=int(mx), sec_start=int(a), sec_end=int(b), transcript=body,
                    length_rule=length_rule or f"Each clip is {int(mn)}-{int(mx)} seconds.")
        prompts.append(INSTRUCTIONS.format(min_clips=lo, max_clips=hi, **base))
        # second read of the same section, hunting specifically for the short punchy moments the first read
        # tends to fold into longer story cuts; the editor's cut merges and ranks both reads
        short_hi = min(int(mx), max(int(mn) + 10, 35))
        if mn >= 60:  # the creator only wants long clips: no short-moment pass
            continue
        prompts.append(INSTRUCTIONS.format(min_clips=max(3, lo // 2), max_clips=max(5, hi // 2), **dict(
            base, focus=(base["focus"] + " SECOND READ: this pass is only for short, punchy standalone moments of "
                         f"{int(mn)}-{short_hi} seconds: one killer line, a reaction, a price or rating reveal, a joke "
                         "with its punchline, a quick tip. Different cuts from the obvious long story clips."))))
    if not prompts:
        log("Transcript is empty - nothing for the AI to read.")
        return []
    log(f"Asking Claude to review {len(prompts)} section(s) via {ai.get('backend')}")
    results: list[dict] = []
    done = 0

    def work(p):
        return _ask(p, cfg)

    errors = []
    with ThreadPoolExecutor(max_workers=max(1, int(ai.get("parallel", 3)))) as ex:
        futs = [ex.submit(work, p) for p in prompts]
        for f in futs:
            try:
                out = f.result()
                results.extend(out.get("clips", []) or [])
            except Exception as e:
                errors.append(str(e))
                log(f"AI section failed: {e}")
            done += 1
            if on_progress:
                on_progress(done / len(prompts))
    if errors and not results:
        raise RuntimeError(errors[0])

    words = all_words(transcript)
    pre = []
    for c in results:
        try:
            pre.append(_snap(dict(c), words, duration, mn, mx))
        except Exception:
            continue
    if on_progress:
        on_progress(0.85)
    keep_min = target if target else int(max(8, min(60, round(span / 40))))  # ~15 clips for a 10 minute video, like Opus
    results = refine(pre, words, cfg, content_type, focus, lang, mn, mx, keep_min=keep_min, log=log,
                     length_rule=length_rule)
    clean = []
    for c in results:
        try:
            c = _snap(dict(c), words, duration, mn, mx)
        except Exception:
            continue
        subs = {k: int(max(0, min(25, int(c.get(k, 0) or 0)))) for k in ("hook", "flow", "value", "trend")}
        c.update(subs)
        c["score"] = sum(subs.values())
        c["hashtags"] = [h if h.startswith("#") else "#" + h.lstrip("#") for h in (c.get("hashtags") or [])][:8]
        c["keywords"] = [k for k in (c.get("keywords") or []) if isinstance(k, str)][:8]
        clean.append(c)
    clean.sort(key=lambda c: c["score"], reverse=True)
    def dup(a: dict, b: dict) -> bool:
        la, lb = a["end"] - a["start"], b["end"] - b["start"]
        similar_len = min(la, lb) / max(la, lb, 0.01) >= 0.75
        return _overlap(a, b) >= 0.6 and similar_len

    kept: list[dict] = []
    for c in clean:
        same_moment = [k for k in kept if _overlap(c, k) >= 0.6]
        # keep a different-length cut of the same moment (short punchy vs longer story), max 2 per moment
        if not any(dup(c, k) for k in kept) and len(same_moment) < 2:
            kept.append(c)
    kept = [c for c in kept if c["start"] >= start - 1 and c["end"] <= end + 1]
    kept = kept[:target_auto]
    for c in kept:
        c["id"] = uuid.uuid4().hex[:10]
        c["status"] = "candidate"
    log(f"AI picked {len(kept)} clips")
    return kept
