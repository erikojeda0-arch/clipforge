"""Animated captions as ASS subtitles, rendered by ffmpeg/libass.

Every word is placed on its own (\\pos), measured with the real font files, so each word can animate,
get a box, an underline, a dot, a glitch, etc. Styles are plain data in STYLES below.
"""
from __future__ import annotations

import re
from functools import lru_cache

from . import config

# ------------------------------------------------------------------ fonts + measuring

FONT_FILES = {
    ("Poppins Black", False): "Poppins-Black.ttf",
    ("Poppins ExtraBold", False): "Poppins-ExtraBold.ttf",
    ("Poppins ExtraBold", True): "Poppins-ExtraBoldItalic.ttf",
    ("Poppins SemiBold", False): "Poppins-SemiBold.ttf",
    ("Anton", False): "Anton-Regular.ttf",
    ("Luckiest Guy", False): "LuckiestGuy-Regular.ttf",
    ("Bangers", False): "Bangers-Regular.ttf",
    ("Permanent Marker", False): "PermanentMarker-Regular.ttf",
    ("Special Elite", False): "SpecialElite-Regular.ttf",
    ("DM Serif Display", True): "DMSerifDisplay-Italic.ttf",
}


@lru_cache(maxsize=32)
def _font_metrics(family: str, italic: bool):
    from fontTools.ttLib import TTFont
    fn = FONT_FILES.get((family, italic)) or FONT_FILES.get((family, False)) or "Poppins-Black.ttf"
    t = TTFont(str(config.FONTS / fn), lazy=True)
    cmap = t.getBestCmap()
    hmtx = t["hmtx"].metrics
    os2 = t["OS/2"]
    height = os2.usWinAscent + os2.usWinDescent  # libass sizes text by these
    default = hmtx.get(".notdef", (t["head"].unitsPerEm // 2, 0))[0]
    adv = {cp: hmtx.get(glyph, (default, 0))[0] for cp, glyph in cmap.items()}
    return adv, height, default


def text_width(text: str, family: str, size: float, italic: bool = False) -> float:
    adv, height, default = _font_metrics(family, italic)
    return sum(adv.get(ord(ch), default) for ch in text) * size / height


# ------------------------------------------------------------------ styles

def _s(**k):
    base = dict(size=92, upper=True, max_words=3, max_chars=16, color="FFFFFF", active=None, keyword="FFE600",
                spoken=None, dim=None, outline=7, outline_color="000000", shadow=3, italic=False,
                reveal="group", appear=None, active_fx="color", line_height=1.12, margin=80)
    base.update(k)
    return base


# The 44 looks, named and ordered like Opus's library so switching over is painless.
STYLES = {
    "word_cut": _s(label="Word Cut", font="Poppins ExtraBold", size=84, upper=False, max_words=4, max_chars=20,
                   outline=6, keyword=None, reveal="progressive", appear="fast_fade", active_fx="none"),
    "marker_sweep": _s(label="Marker Sweep", font="Poppins Black", size=92, outline=0, shadow=0, active_fx="sweep",
                       box="7B5CFF", keyword="FFE600"),
    "negative_keywords": _s(label="Negative keywords", font="Poppins Black", size=92, dim="8C8C96", active="FFFFFF",
                            keyword="FFFFFF", active_fx="color"),
    "karaoke": _s(label="Karaoke", font="Poppins Black", size=92, max_words=4, max_chars=20, active="3BE36B",
                  spoken="3BE36B", keyword=None, active_fx="color"),
    "handwritten": _s(label="Handwritten", font="Permanent Marker", size=92, upper=False, max_chars=18, outline=5,
                      shadow=2, keyword="FFD84D", active_fx="underline", underline="FFD84D", appear="fade"),
    "mozi": _s(label="Mozi", font="Poppins ExtraBold", size=96, active="3BE36B", keyword="FFD400", shadow=2,
               active_fx="pop"),
    "simple": _s(label="Simple", font="Anton", size=150, max_words=2, max_chars=14, outline=8, shadow=3,
                 keyword=None, active_fx="none"),
    "soft_build": _s(label="Soft Build", font="Poppins SemiBold", size=78, upper=False, max_words=5, max_chars=24,
                     outline=0, shadow=3, keyword=None, reveal="progressive", appear="fade", active_fx="none"),
    "typewriter": _s(label="Typewriter", font="Special Elite", size=78, upper=False, max_words=5, max_chars=22,
                     outline=4, shadow=0, keyword="FFD84D", reveal="progressive", appear="fast_fade",
                     active_fx="none", cursor="FFD84D"),
    "glide": _s(label="Glide", font="Poppins Black", size=92, upper=False, max_words=3, max_chars=16, keyword=None,
                outline=0, shadow=3, chip=None, active_fx="sweep", box="FF3B30", color="FFFFFF"),
    "doodle": _s(label="Doodle", font="Permanent Marker", size=88, upper=False, max_chars=18, outline=4, shadow=2,
                 keyword="FFE600", active="FFE600", active_fx="underline", underline="FFE600", appear="pop"),
    "editorial": _s(label="Editorial", font="Poppins SemiBold", size=82, upper=False, max_words=4, max_chars=22,
                    outline=0, shadow=3, keyword="FFD27A", alt_font="DM Serif Display", alt_italic=True,
                    appear="fade", active_fx="none"),
    "soft_cut": _s(label="Soft Cut", font="Poppins SemiBold", size=72, upper=False, max_words=6, max_chars=26,
                   outline=0, shadow=3, keyword=None, appear="fast_fade", active_fx="none"),
    "beasty": _s(label="Beasty", font="Poppins Black", italic=True, size=60, max_words=4, max_chars=20, outline=4,
                 shadow=2, keyword=None, active_fx="pop"),
    "think_media": _s(label="Think Media", font="Bangers", size=112, max_words=3, max_chars=16, color="FFFFFF",
                      active="FFE600", keyword="FFE600", outline=6, shadow=4, active_fx="color"),
    "popline": _s(label="Popline", font="Poppins Black", size=88, outline=0, shadow=3, active_fx="sweep",
                  box="7B2BFF", keyword=None),
    "deep_diver": _s(label="Deep Diver", font="Poppins ExtraBold", size=70, upper=False, max_words=4, max_chars=20,
                     color="111111", dim="9A9A9A", active="111111", keyword=None, outline=0, shadow=0,
                     line_box="FFFFFF", line_box_alpha=0x10, active_fx="none"),
    "youshaei": _s(label="Youshaei", font="Poppins SemiBold", size=62, max_words=4, max_chars=22, color="DADADA",
                   active="2EE6D6", keyword="2EE6D6", outline=0, shadow=3, active_fx="color"),
    "pod_p": _s(label="Pod P", font="Poppins ExtraBold", size=66, max_words=3, max_chars=16, color="FFFFFF",
                active="FF2BD6", keyword="FF2BD6", outline=0, shadow=3, active_fx="pop"),
    "punch": _s(label="Punch", font="Anton", size=150, max_words=3, max_chars=14, color="FFE600", active="FFFFFF",
                keyword=None, outline=9, shadow=4, active_fx="pop"),
    "retro_3d": _s(label="Retro 3D", font="Luckiest Guy", size=104, max_chars=14, color="FFC21A", active="FF7A1A",
                   keyword=None, outline=4, outline_color="2B1200", shadow=0, deep=(7, 8, "6B2600"),
                   active_fx="pop"),
    "bouncing_dot": _s(label="Bouncing dot", font="Poppins Black", size=92, keyword=None, active_fx="dot",
                       dot="FF3B5C"),
    "breathe": _s(label="Breathe", font="Bangers", size=116, max_chars=14, color="FFFFFF", active="3BE36B",
                  keyword=None, outline=6, shadow=3, active_fx="grow"),
    "crossline": _s(label="Crossline", font="Poppins ExtraBold", size=76, upper=False, max_words=2, max_chars=16,
                    stack=True, stack_sizes=(1.0, 1.0), stack_colors=("FFFFFF", "FFFFFF"), keyword=None, outline=0,
                    shadow=3, appear="fast_fade", active_fx="none"),
    "focus": _s(label="Focus", font="DM Serif Display", italic=True, size=96, max_chars=16, color="FFFFFF",
                active="FFE600", keyword="FFE600", outline=0, shadow=4, active_fx="color"),
    "with_backdrop": _s(label="With Backdrop", font="Poppins ExtraBold", italic=True, size=80, max_words=4,
                        max_chars=20, color="FFE600", active="FFFFFF", keyword=None, outline=0, shadow=0,
                        line_box="000000", line_box_alpha=0x55),
    "elastic": _s(label="Elastic", font="Anton", size=118, max_chars=14, active="38E1FF", keyword=None,
                  active_fx="elastic"),
    "handheld": _s(label="Handheld", font="Poppins SemiBold", size=68, upper=False, max_words=5, max_chars=24,
                   outline=0, shadow=3, active="FFE600", keyword="FFE600", active_fx="color"),
    "stack_cut": _s(label="Stack Cut", font="Anton", size=124, max_words=2, max_chars=16, stack=True,
                    stack_sizes=(1.0, 1.32), stack_colors=("FFFFFF", "FFE600"), keyword=None, appear="pop",
                    active_fx="none"),
    "negative_text": _s(label="Negative text", font="Poppins Black", size=92, color="8C8C96", dim="8C8C96",
                        active="E8C9A0", keyword=None, outline=0, shadow=3, active_fx="color"),
    "chip_background": _s(label="Chip background", font="Poppins ExtraBold", size=76, upper=False, max_chars=18,
                          color="111111", outline=0, shadow=0, keyword=None, chip="FFFFFF", chip_active="FFD400",
                          active_fx="none", appear="pop"),
    "glitch_infinite": _s(label="Glitch Infinite", font="Anton", size=116, max_chars=14, outline=5, keyword=None,
                          color="FF7A1A", active="FFFFFF", active_fx="glitch"),
    "highlighter_box": _s(label="Highlighter Box", font="Poppins Black", size=92, outline=0, shadow=0,
                          color="FFFFFF", active_fx="sweep", box="FF4FA3", keyword=None),
    "baby_earthquake": _s(label="Baby Earthquake", font="Poppins SemiBold", size=72, upper=False, max_words=4,
                          max_chars=20, outline=0, shadow=3, active="FF4D4D", keyword=None, active_fx="shake"),
    "grow": _s(label="Grow", font="Poppins Black", size=92, active="B57BFF", keyword=None, active_fx="grow"),
    "seamless_bounce": _s(label="Seamless Bounce", font="Poppins Black", size=96, active="3BE36B", keyword=None,
                          reveal="progressive", appear="bounce", active_fx="color"),
    "soft_landing": _s(label="Soft Landing", font="Poppins ExtraBold", size=76, upper=False, max_words=4,
                       max_chars=20, outline=0, shadow=3, active="2EE6D6", keyword="2EE6D6", appear="fade",
                       active_fx="color"),
    "blur_switch": _s(label="Blur Switch", font="Poppins SemiBold", size=70, max_words=4, max_chars=22, outline=0,
                      shadow=3, keyword=None, reveal="group", appear="blur", active_fx="none"),
    "sticker": _s(label="Sticker", font="Luckiest Guy", size=88, max_chars=14, color="111111", outline=0, shadow=0,
                  keyword=None, chip="FFFFFF", chip_active="FF5C7A", tilt=4, active_fx="none", appear="pop"),
    "font_shuffle": _s(label="Font Shuffle", font="Anton", size=104, upper=False, max_words=3, max_chars=16,
                       shuffle=("Anton", "DM Serif Display", "Poppins Black"), keyword=None, outline=5, shadow=3,
                       active_fx="pop"),
    "decode": _s(label="Decode", font="Special Elite", size=92, max_words=3, max_chars=16, outline=4, shadow=2,
                 keyword=None, reveal="progressive", appear="blur", active_fx="none"),
    "comic": _s(label="Comic", font="Luckiest Guy", size=108, max_chars=14, active="FFB800", keyword="38E1FF",
                outline=8, shadow=4, active_fx="pop"),
    "blur_in": _s(label="Blur In", font="Poppins SemiBold", size=82, upper=False, max_words=4, max_chars=22,
                  outline=0, shadow=4, reveal="progressive", appear="blur", active_fx="none"),
    "baby_steps": _s(label="Baby Steps", font="Poppins Black", size=92, active="FF4FA3", keyword="FF4FA3",
                     reveal="progressive", appear="pop", active_fx="color"),
    "none": {"label": "No captions"},
}

# keys from earlier versions keep working
STYLE_ALIASES = {
    "bold_pop": "baby_steps", "hormozi": "mozi", "word_build": "word_cut", "highlighter": "marker_sweep",
    "one_word": "simple", "clean": "deep_diver", "chips": "chip_background", "glitch": "glitch_infinite",
    "bounce": "seamless_bounce", "neon": "popline", "stack": "stack_cut", "backdrop": "with_backdrop",
    "minimal": "soft_cut", "hollow": "punch", "spotlight": "negative_keywords", "earthquake": "baby_earthquake",
}


def style_key(key: str | None) -> str:
    key = key or "mozi"
    return key if key in STYLES else STYLE_ALIASES.get(key, "mozi")


HOOK_ALIASES = {"bold": "statement", "outline": "classic"}


def hook_key(key: str | None) -> str:
    key = key or "headline"
    return key if key in HOOK_STYLES else HOOK_ALIASES.get(key, "headline")


HOOK_STYLES = {
    "headline": {"label": "Headline", "font": "Poppins ExtraBold", "size": 78, "text": "111111", "edge": "FFFFFF",
                 "border_style": 3, "outline": 18, "upper": False},
    "editorial": {"label": "Editorial", "font": "DM Serif Display", "size": 96, "text": "FFFFFF", "edge": "000000",
                  "border_style": 1, "outline": 0, "shadow": 4, "upper": False},
    "statement": {"label": "Statement", "font": "Anton", "size": 104, "text": "FFFFFF", "edge": "FF3B5C",
                  "border_style": 3, "outline": 18, "upper": True},
    "classic": {"label": "Classic", "font": "Poppins Black", "size": 92, "text": "FFFFFF", "edge": "000000",
                "border_style": 1, "outline": 8, "shadow": 3, "upper": False},
    # used by the title-bar layouts: plain text in the band, no box
    "bar_dark": {"label": "Title bar", "font": "Poppins SemiBold", "size": 62, "text": "FFFFFF", "edge": "000000",
                 "border_style": 1, "outline": 0, "upper": False, "hidden": True},
    "bar_light": {"label": "Title bar", "font": "Poppins SemiBold", "size": 62, "text": "111111", "edge": "FFFFFF",
                  "border_style": 1, "outline": 0, "upper": False, "hidden": True},
}

STOPWORDS = set("the and you that this was for are with his her they them their what when where who why how not but "
                "can just its it's i'm don't did does has have had from into out our your yours then than too very "
                "the el la los las que con por para una uno pero como".split())


# ------------------------------------------------------------------ helpers

def ass_color(rgb: str, alpha: int = 0) -> str:
    rgb = rgb.lstrip("#")
    return f"&H{alpha:02X}{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}".upper()


def _c(rgb: str) -> str:
    """Inline colour tag value (BGR)."""
    rgb = rgb.lstrip("#")
    return f"&H{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}&".upper()


def _esc(t: str) -> str:
    return t.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def _ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _norm(w: str) -> str:
    return re.sub(r"[^\w']", "", w.lower())


def rrect(w: float, h: float, r: float) -> str:
    """Rounded rectangle as an ASS drawing path (origin top-left)."""
    r = max(0.0, min(r, h / 2, w / 2))
    k = 0.552 * r
    p = lambda v: f"{v:.1f}"
    return (f"m {p(r)} 0 l {p(w - r)} 0 b {p(w - r + k)} 0 {p(w)} {p(r - k)} {p(w)} {p(r)} "
            f"l {p(w)} {p(h - r)} b {p(w)} {p(h - r + k)} {p(w - r + k)} {p(h)} {p(w - r)} {p(h)} "
            f"l {p(r)} {p(h)} b {p(r - k)} {p(h)} 0 {p(h - r + k)} 0 {p(h - r)} "
            f"l 0 {p(r)} b 0 {p(r - k)} {p(r - k)} 0 {p(r)} 0")


def circle(d: float) -> str:
    return rrect(d, d, d / 2)


def group_words(words: list[dict], max_words: int, max_chars: int) -> list[list[dict]]:
    groups, cur = [], []
    for w in words:
        if cur:
            gap = w["s"] - cur[-1]["e"]
            chars = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
            if len(cur) >= max_words or chars > max_chars or gap > 0.6 or re.search(r"[.!?…]$", cur[-1]["w"]):
                groups.append(cur)
                cur = []
        cur.append(w)
        if re.search(r"[,;:]$", w["w"]) and len(cur) >= 2:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


# ------------------------------------------------------------------ layout

def _layout(texts: list[str], st: dict, W: int, y: int, kw_flags: list[bool]) -> list[dict]:
    """Position every word: cx, cy, w, size, font, italic, line, line_w."""
    items = []
    size = st["size"]
    if st.get("stack"):
        sizes = st.get("stack_sizes") or (1.0,)
        rows = [(i, size * sizes[min(i, len(sizes) - 1)]) for i in range(len(texts))]
        top = y - sum(sz * 0.98 for _, sz in rows) / 2
        for i, sz in rows:
            w = text_width(texts[i], st["font"], sz, st.get("italic", False))
            items.append({"i": i, "cx": W / 2, "cy": top + sz * 0.49, "w": w, "size": sz, "line": i,
                          "font": st["font"], "italic": st.get("italic", False), "line_w": w})
            top += sz * 0.98
        return items
    maxw = W - 2 * st["margin"]
    widths, fonts = [], []
    for i, (t, is_kw) in enumerate(zip(texts, kw_flags)):
        fam, it = st["font"], st.get("italic", False)
        if st.get("shuffle"):
            fam = st["shuffle"][i % len(st["shuffle"])]
            it = fam == "DM Serif Display"
        if is_kw and st.get("alt_font"):
            fam, it = st["alt_font"], st.get("alt_italic", False)
        fonts.append((fam, it))
        widths.append(text_width(t, fam, size, it))
    space = text_width(" ", st["font"], size, st.get("italic", False)) + size * 0.10 + st["outline"] * 1.2
    if st["active_fx"] in ("pop", "grow", "elastic") or st.get("appear") == "pop":
        space += size * 0.10  # room for the active word to scale up
    if st["active_fx"] == "grow":
        space += size * 0.12
    if st.get("chip"):
        space += size * 0.28
    lines, cur, curw = [], [], 0.0
    for i, w in enumerate(widths):
        add = w if not cur else space + w
        if cur and curw + add > maxw:
            lines.append(cur)
            cur, curw = [i], w
        else:
            cur.append(i)
            curw += add
    if cur:
        lines.append(cur)
    lh = size * st["line_height"] + (size * 0.25 if st.get("chip") else 0)
    top = y - lh * len(lines) / 2 + lh / 2
    for li, line in enumerate(lines):
        lw = sum(widths[i] for i in line) + space * (len(line) - 1)
        x = W / 2 - lw / 2
        for i in line:
            items.append({"i": i, "cx": x + widths[i] / 2, "cy": top + li * lh, "w": widths[i], "size": size,
                          "line": li, "font": fonts[i][0], "italic": fonts[i][1], "line_w": lw})
            x += widths[i] + space
    return items


# ------------------------------------------------------------------ main builder

def build_ass(words: list[dict], style_key: str, y: int, keywords: list[str] | None = None,
              hook_text: str = "", hook_seconds: float = 3.0, hook_y: int = 300,
              width: int = 1080, height: int = 1920, clip_dur: float = 0, hook_style: str = "classic",
              graphics: list[dict] | None = None, hook_center: bool = False) -> str:
    st = STYLES[globals()["style_key"](style_key)]
    kw = {_norm(part) for phrase in (keywords or []) for part in str(phrase).split()}
    kw = {k for k in kw if len(k) >= 3 and k not in STOPWORDS}
    hs = HOOK_STYLES[hook_key(hook_style)]
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Hook,{hs['font']},{hs['size']},{ass_color(hs['text'])},{ass_color(hs['text'])},"
        f"{ass_color(hs['edge'])},{ass_color(hs['edge'])},0,0,0,0,100,100,0,0,{hs['border_style']},"
        f"{hs['outline']},{hs.get('shadow', 0)},8,90,90,0,1",
        f"Style: Gfx,Anton,128,{ass_color('FFFFFF')},{ass_color('FFFFFF')},{ass_color('FF3B5C')},"
        f"{ass_color('FF3B5C')},0,0,0,0,100,100,0,0,3,22,0,5,80,80,0,1",
        f"Style: Draw,Arial,20,{ass_color('FFFFFF')},{ass_color('FFFFFF')},{ass_color('000000')},"
        f"{ass_color('000000', 0x60)},0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1",
    ]
    if "font" in st:
        head.append(f"Style: Cap,{st['font']},{st['size']},{ass_color(st['color'])},{ass_color(st['color'])},"
                    f"{ass_color(st['outline_color'])},{ass_color('000000', 0x40)},0,{-1 if st.get('italic') else 0},"
                    f"0,0,100,100,0,0,1,{st['outline']},{st['shadow']},5,70,70,0,1")
    ev = ["", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]

    def add(layer, a, b, style, text):
        if b - a >= 0.02:
            ev.append(f"Dialogue: {layer},{_ts(a)},{_ts(b)},{style},,0,0,0,,{text}")

    if hook_text.strip() and hook_seconds > 0:
        end = min(hook_seconds, clip_dur) if clip_dur else hook_seconds
        ht = hook_text.strip().upper() if hs.get("upper") else hook_text.strip()
        an = 5 if hook_center else 8
        add(8, 0, end, "Hook", f"{{\\an{an}\\pos({width // 2},{hook_y})\\fad(120,200)}}{_esc(ht)}")

    for g in graphics or []:
        t0 = float(g.get("t", 0))
        d = float(g.get("duration", 1.4))
        txt = _esc(str(g.get("text", "")).upper())[:28]
        if not txt:
            continue
        gy = int(g.get("y", height * 0.33))
        tilt = -4 if int(t0 * 10) % 2 else 4
        add(9, t0, t0 + d, "Gfx", f"{{\\an5\\pos({width // 2},{gy})\\frz{tilt}\\fscx20\\fscy20"
                                  f"\\t(0,140,\\fscx112\\fscy112)\\t(140,240,\\fscx100\\fscy100)\\fad(0,180)}}{txt}")

    if style_key == "none" or "font" not in st or not words:
        return "\n".join(head + ev) + "\n"

    cap = lambda w: w["w"].upper() if st["upper"] else w["w"]
    groups = group_words(words, st["max_words"], st["max_chars"])
    prev_dot = None
    for gi, g in enumerate(groups):
        g_start = g[0]["s"]
        nxt = groups[gi + 1][0]["s"] if gi + 1 < len(groups) else None
        g_end = g[-1]["e"] + 0.25
        if nxt is not None:
            g_end = min(g_end if nxt - g[-1]["e"] > 0.35 else nxt, nxt)
        if clip_dur:
            g_end = min(g_end, clip_dur)
        texts = [_esc(cap(w)) for w in g]
        kw_flags = [_norm(w["w"]) in kw for w in g]
        if st["reveal"] == "single":
            items = []
            for i, t in enumerate(texts):
                it = _layout([t], st, width, y, [kw_flags[i]])[0]
                it["i"] = i
                items.append(it)
        else:
            items = _layout(texts, st, width, y, kw_flags)
        items.sort(key=lambda d: d["i"])
        starts = [g_start] + [w["s"] for w in g[1:]]
        ends = [g[i + 1]["s"] for i in range(len(g) - 1)] + [g_end]

        if st.get("line_box"):
            seen = {}
            for it in items:
                seen.setdefault(it["line"], it)
            for it in seen.values():
                bw, bh = it["line_w"] + st["size"] * 0.7, st["size"] * 1.28
                add(0, g_start, g_end, "Draw",
                    f"{{\\an5\\pos({width / 2:.1f},{it['cy'] + st['size'] * 0.02:.1f})\\p1\\bord0\\shad0"
                    f"\\c{_c(st['line_box'])}\\1a&H{st.get('line_box_alpha', 0x40):02X}&}}"
                    f"{rrect(bw, bh, st['size'] * 0.28)}{{\\p0}}")

        if st.get("cursor"):
            for i, it in enumerate(items):
                a = starts[i]
                b = ends[i] if i < len(items) - 1 else g_end
                cx = it["cx"] + it["w"] / 2 + it["size"] * 0.12
                blink = "".join(f"\\t({k * 450},{k * 450 + 1},\\alpha&H{'FF' if k % 2 else '00'}&)"
                                for k in range(1, int((b - a) / 0.45) + 1))
                add(2, a, b, "Draw", f"{{\\an5\\pos({cx:.1f},{it['cy']:.1f})\\p1\\bord0\\shad0"
                                     f"\\c{_c(st['cursor'])}{blink}}}{rrect(it['size'] * 0.09, it['size'] * 0.82, 2)}{{\\p0}}")

        for i, it in enumerate(items):
            s_i, e_i = starts[i], ends[i]
            if st["reveal"] == "group":
                vis_a, vis_b = g_start, g_end
            elif st["reveal"] == "single":
                vis_a, vis_b = s_i, e_i
            else:
                vis_a, vis_b = s_i, g_end
            is_kw = kw_flags[i]
            cx, cy, sz = it["cx"], it["cy"], it["size"]
            tilt = (st["tilt"] if (gi + i) % 2 else -st["tilt"]) if st.get("tilt") else 0
            tilt_tag = f"\\frz{tilt}" if tilt else ""
            font_tag = ""
            if it["font"] != st["font"] or it["italic"] != st.get("italic", False):
                font_tag = f"\\fn{it['font']}\\i{1 if it['italic'] else 0}"
            size_tag = f"\\fs{sz:.0f}" if abs(sz - st["size"]) > 0.5 else ""
            stack_col = None
            if st.get("stack"):
                cols = st.get("stack_colors") or ("FFFFFF",)
                stack_col = cols[min(i, len(cols) - 1)]
            deep = ""
            if st.get("deep"):
                dx, dy, dc = st["deep"]
                deep = f"\\xshad{dx}\\yshad{dy}\\4c{_c(dc)}\\4a&H00&"
            glow = "\\blur5" if st.get("glow") else ""

            def color_for(state):
                if state == "active" and st.get("active"):
                    return st["active"]
                if state == "after" and st.get("spoken"):
                    return st["spoken"]
                if is_kw and st.get("keyword") and state != "active":
                    return st["keyword"]
                if stack_col:
                    return stack_col
                if st.get("dim") and state != "active":
                    return st["dim"]
                return st["color"]

            segs = []
            if vis_a < s_i:
                segs.append(("before", vis_a, s_i))
            segs.append(("active", max(vis_a, s_i), min(vis_b, e_i)))
            if e_i < vis_b:
                segs.append(("after", e_i, vis_b))
            first = True
            for state, a, b in segs:
                if b - a < 0.02:
                    continue
                pos = f"\\pos({cx:.1f},{cy:.1f})"
                anim = ""
                if first and st.get("appear"):
                    ap = st["appear"]
                    if ap == "pop":
                        anim = "\\fscx55\\fscy55\\t(0,90,\\fscx110\\fscy110)\\t(90,170,\\fscx100\\fscy100)"
                    elif ap == "fade":
                        anim = "\\alpha&HFF&\\t(0,160,\\alpha&H00&)"
                    elif ap == "fast_fade":
                        anim = "\\alpha&HFF&\\t(0,60,\\alpha&H00&)"
                    elif ap == "bounce":
                        pos = f"\\move({cx:.1f},{cy + 70:.1f},{cx:.1f},{cy:.1f},0,160)"
                        anim = "\\fscy120\\fscx90\\t(120,220,\\fscy100\\fscx100)"
                    elif ap == "blur":
                        anim = "\\blur14\\alpha&H90&\\t(0,220,\\blur0\\alpha&H00&)"
                first = False
                fx = ""
                if state == "active" and not anim:
                    afx = st["active_fx"]
                    if afx == "pop":
                        fx = "\\fscx100\\fscy100\\t(0,70,\\fscx116\\fscy116)\\t(70,150,\\fscx108\\fscy108)"
                    elif afx == "grow":
                        fx = "\\t(0,120,\\fscx132\\fscy132)"
                    elif afx == "elastic":
                        fx = "\\fscx140\\fscy82\\t(0,90,\\fscx92\\fscy108)\\t(90,190,\\fscx100\\fscy100)"
                    elif afx == "shake":
                        fx = "".join(f"\\t({k * 45},{k * 45 + 45},\\frz{v})"
                                     for k, v in enumerate((6, -6, 4, -4, 2, 0)))
                fill = "\\1a&HFF&" if (st.get("hollow") and state != "active") else ""
                tags = f"{{\\an5{pos}{font_tag}{size_tag}{tilt_tag}\\c{_c(color_for(state))}{deep}{glow}{fill}{anim}{fx}}}"
                add(5, a, b, "Cap", tags + texts[i])

                if st.get("chip"):
                    cc = st["chip_active"] if (state == "active" and st.get("chip_active")) else st["chip"]
                    bw, bh = it["w"] + sz * 0.42, sz * 1.18
                    canim = anim if anim.startswith("\\fsc") else ""
                    add(3, a, b, "Draw", f"{{\\an5\\pos({cx:.1f},{cy + sz * 0.03:.1f}){tilt_tag}\\p1\\bord0\\shad3"
                                         f"\\4a&H90&\\c{_c(cc)}{canim}}}{rrect(bw, bh, sz * 0.22)}{{\\p0}}")
                if state == "active" and st["active_fx"] == "sweep":
                    bw, bh = it["w"] + sz * 0.36, sz * 1.12
                    x1 = cx - bw / 2
                    y1, y2 = cy - bh / 2 - 4, cy + bh / 2 + 4
                    add(3, a, b, "Draw", f"{{\\an5\\pos({cx:.1f},{cy + sz * 0.03:.1f})\\p1\\bord0\\shad0"
                                         f"\\c{_c(st['box'])}\\clip({x1:.0f},{y1:.0f},{x1 + 1:.0f},{y2:.0f})"
                                         f"\\t(0,130,\\clip({x1:.0f},{y1:.0f},{x1 + bw:.0f},{y2:.0f}))}}"
                                         f"{rrect(bw, bh, sz * 0.2)}{{\\p0}}")
                if st["active_fx"] == "underline" and (state == "active" or is_kw):
                    uw, uh = it["w"] * 1.02, sz * 0.13
                    ux1 = cx - uw / 2
                    uy = cy + sz * 0.5
                    add(4, a, b, "Draw", f"{{\\an5\\pos({cx:.1f},{uy:.1f})\\p1\\bord0\\shad0\\c{_c(st['underline'])}"
                                         f"\\clip({ux1:.0f},{uy - 30:.0f},{ux1 + 1:.0f},{uy + 30:.0f})"
                                         f"\\t(0,180,\\clip({ux1:.0f},{uy - 30:.0f},{ux1 + uw:.0f},{uy + 30:.0f}))}}"
                                         f"{rrect(uw, uh, uh / 2)}{{\\p0}}")
                if state == "active" and st["active_fx"] == "dot":
                    d = sz * 0.24
                    dy = cy - sz * 0.72
                    if prev_dot and prev_dot[2] == gi:
                        mv = f"\\move({prev_dot[0]:.1f},{prev_dot[1]:.1f},{cx:.1f},{dy:.1f},0,120)"
                    else:
                        mv = f"\\pos({cx:.1f},{dy:.1f})"
                    add(4, a, b, "Draw", f"{{\\an5{mv}\\p1\\bord0\\shad0\\c{_c(st['dot'])}}}{circle(d)}{{\\p0}}")
                    prev_dot = (cx, dy, gi)
                if state == "active" and st["active_fx"] == "glitch":
                    for off, gc in ((-6, "FF2D55"), (6, "2DE1FF")):
                        flick = "".join(f"\\t({k * 70},{k * 70 + 1},\\alpha&H{'FF' if k % 2 else '50'}&)"
                                        for k in range(1, 8))
                        add(4, a, b, "Cap", f"{{\\an5\\pos({cx + off:.1f},{cy:.1f})\\c{_c(gc)}\\bord0\\shad0"
                                            f"\\alpha&H50&{flick}}}{texts[i]}")
    return "\n".join(head + ev) + "\n"
