"""Render a clip: 9:16 layout + animated captions + loudness, encoded with NVENC when available."""
from __future__ import annotations

import json
from pathlib import Path

from . import analyze, captions, config
from .ffmpeg_utils import ffmpeg_bin, grab_frame, hw_decode_args, run_with_progress, video_encoder_args
from .transcribe import all_words

LAYOUTS = {
    "auto": "Auto (detect)",
    "facecam": "Facecam top + gameplay bottom",
    "facecam_bar": "Facecam + title bar (black) + gameplay",
    "facecam_bar_light": "Facecam + title bar (white) + gameplay",
    "track": "Follow face (IRL)",
    "podcast": "Podcast: cut to speaker",
    "podcast_stack": "Podcast: two speakers stacked",
    "gameplay": "Gameplay fit + blurred background",
    "gameplay_crop": "Gameplay center crop (full screen)",
}


def _even(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def _rel(p: Path) -> str:
    """Path relative to the app folder with forward slashes (keeps ffmpeg filter args escape-free)."""
    return p.resolve().relative_to(config.ROOT.resolve()).as_posix()


def resolve_layout(project: dict, clip: dict) -> str:
    lay = clip.get("layout") or project.get("layout") or "auto"
    if lay == "auto":
        lay = (project.get("analysis") or {}).get("layout") or "gameplay"
    return lay


def caption_y(layout: str, H: int, cam_h: int, position: str) -> int:
    if position == "top":
        return int(H * 0.22)
    if position == "middle":
        return int(H * 0.5)
    if position == "bottom":
        return int(H * 0.78)
    if layout == "facecam":
        return cam_h  # right on the seam between cam and gameplay
    if layout.startswith("facecam_bar"):
        return int(H * 0.80)  # the title bar owns the seam, words go low on the gameplay
    if layout == "podcast_stack":
        return H // 2
    if layout == "gameplay":
        return int(H * 0.74)
    return int(H * 0.72)


def _tracks(project: dict, clip: dict, workdir: Path, log=print) -> dict:
    """Face tracks for the clip range, cached so the live preview and the render share them."""
    start, end = float(clip["start"]), float(clip["end"])
    f = workdir / "tracks.json"
    if f.exists():
        try:
            d = json.loads(f.read_text())
            if abs(d.get("_start", -1) - start) < 0.01 and abs(d.get("_end", -1) - end) < 0.01:
                return d
        except Exception:
            pass
    log("Tracking faces in clip...")
    trk = analyze.track_faces(project["source"], start, end - start, project["meta"], fps=8.0)
    trk["_start"], trk["_end"] = start, end
    workdir.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(trk))
    return trk


def layout_geometry(project: dict, clip: dict, layout: str, workdir: Path, log=print) -> dict:
    """Crop plan in source pixels. Used by the ffmpeg render and by the browser live preview."""
    cfg = config.load()["render"]
    meta = project["meta"]
    W, H = meta["width"], meta["height"]
    OW, OH = int(cfg["width"]), int(cfg["height"])
    start, end = float(clip["start"]), float(clip["end"])
    g = {"layout": layout, "W": W, "H": H, "OW": OW, "OH": OH, "cam_h": 0}
    gcenter = clip.get("gameplay_center")
    if gcenter is None:
        gcenter = project.get("gameplay_center")
    if gcenter is None:
        gcenter = cfg.get("gameplay_center_preset", 0.5)
    gcenter = float(gcenter)

    if layout.startswith("facecam"):
        rect = clip.get("facecam_rect") or project.get("facecam_rect") or (project.get("analysis") or {}).get("facecam_rect") \
            or cfg.get("facecam_preset") or [0.0, 0.0, 0.25, 0.25]
        ratio = float(project.get("split_cam_ratio") or cfg.get("split_cam_ratio", 0.38))
        bar_h = 0
        if layout.startswith("facecam_bar"):
            ratio = min(ratio, 0.30)
            bar_h = _even(OH * 0.075)
        cam_h = _even(OH * ratio)
        game_h = OH - cam_h - bar_h
        cx, cy, cw, ch = rect[0] * W, rect[1] * H, rect[2] * W, rect[3] * H
        target = OW / cam_h
        if cw / ch > target:
            nw = ch * target
            cx += (cw - nw) / 2
            cw = nw
        else:
            nh = cw / target
            cy += (ch - nh) / 2
            ch = nh
        cw, ch = _even(cw), _even(ch)
        cx, cy = int(max(0, min(W - cw, cx))), int(max(0, min(H - ch, cy)))
        gzoom = float(project.get("gameplay_zoom") or 1.0)
        g_aspect = OW / game_h
        gh = min(H, H / gzoom)
        gw = min(W, gh * g_aspect)
        gh = gw / g_aspect
        gw, gh = _even(gw), _even(gh)
        gx = int(max(0, min(W - gw, gcenter * W - gw / 2)))
        gy = int(max(0, (H - gh) / 2))
        g.update(kind="facecam", cam=[cx, cy, cw, ch], game=[gx, gy, gw, gh], cam_h=cam_h, bar_h=bar_h,
                 bar="FFFFFF" if layout.endswith("light") else "000000",
                 game_fit=bool(_opt(project, clip, "game_fit", False)))
        return g

    if layout in ("track", "podcast", "podcast_stack"):
        if H > W:
            g.update(kind="fill")
            return g
        crop_w = min(_even(H * OW / OH), W)
        trk = _tracks(project, clip, workdir, log)
        if layout == "podcast_stack":
            sp = sorted([t for t in trk["tracks"] if t["presence"] > 0.25], key=lambda t: -t["presence"])[:2]
            if len(sp) == 2:
                sp.sort(key=lambda t: t["cx"])
                half = OH // 2
                aspect = OW / half
                parts = []
                for s_ in sp:
                    fh = s_["size"] * H
                    ch = min(H, max(fh * 2.6, H * 0.45))
                    cw = min(W, ch * aspect)
                    ch = cw / aspect
                    cw, ch = _even(cw), _even(ch)
                    x = int(max(0, min(W - cw, s_["cx"] * W - cw / 2)))
                    y = int(max(0, min(H - ch, s_["cy"] * H - ch * 0.42)))
                    parts.append([cw, ch, x, y])
                g.update(kind="stack", parts=parts, half=half)
                return g
            log("Podcast stack needs 2 people on screen - using speaker cuts instead.")
            layout = "podcast"
            g["layout"] = layout
        fps = float(cfg["fps"])
        if layout == "podcast":
            words = [w for w in all_words(project.get("_transcript") or {}) if start <= w["s"] < end]
            rel_words = [{"w": w["w"], "s": w["s"] - start, "e": w["e"] - start} for w in words]
            keys, _ = analyze.speaker_shots(trk, W, crop_w, rel_words)
            step = True
        else:
            keys = analyze.follow_path(trk, W, H, crop_w, out_fps=fps)
            step = False
        g.update(kind="pan", crop_w=crop_w, keys=[[round(t, 3), int(x)] for t, x in keys], step=step)
        return g

    if layout == "gameplay_crop":
        cw = min(W, _even(H * OW / OH))
        x = int(max(0, min(W - cw, gcenter * W - cw / 2)))
        g.update(kind="crop", x=x, cw=cw)
        return g

    g.update(kind="fit")
    return g


def build_filter(project: dict, clip: dict, layout: str, workdir: Path, log=print) -> tuple[str, dict]:
    """Return (filter_complex producing [vbase], info)."""
    cfg = config.load()["render"]
    OW, OH = int(cfg["width"]), int(cfg["height"])
    fps = float(cfg["fps"])
    g = layout_geometry(project, clip, layout, workdir, log)
    info = {"cam_h": g.get("cam_h", 0), "layout": g["layout"]}
    k = g["kind"]
    if k == "facecam":
        cx, cy, cw, ch = g["cam"]
        gx, gy, gw, gh = g["game"]
        cam_h, bar_h = g["cam_h"], g.get("bar_h", 0)
        if g.get("game_fit"):  # whole game frame at full width, blurred copy fills the rest of the bottom area
            game_h = OH - cam_h - bar_h
            fit_h = _even(OW * g["H"] / g["W"])
            game = (f"[b]split=2[gb][gf];"
                    f"[gb]scale={OW}:{game_h}:force_original_aspect_ratio=increase:flags=fast_bilinear,crop={OW}:{game_h},"
                    f"gblur=sigma=28,eq=brightness=-0.08:saturation=1.1[gbg];"
                    f"[gf]scale={OW}:{fit_h}:flags=lanczos,setsar=1[gfg];"
                    f"[gbg][gfg]overlay=0:(H-h)/2:format=auto[game];")
            if bar_h:
                f = (f"[0:v]split=2[a][b];"
                     f"[a]crop={cw}:{ch}:{cx}:{cy},scale={OW}:{cam_h}:flags=lanczos,setsar=1[cam];"
                     f"color=c=0x{g['bar']}:s={OW}x{bar_h}:r={fps},format=yuv420p[bar];" + game +
                     f"[cam][bar][game]vstack=inputs=3,fps={fps}[vbase]")
                info["bar_h"], info["bar"] = bar_h, g["bar"]
            else:
                f = (f"[0:v]split=2[a][b];"
                     f"[a]crop={cw}:{ch}:{cx}:{cy},scale={OW}:{cam_h}:flags=lanczos,setsar=1[cam];" + game +
                     f"[cam][game]vstack=inputs=2,fps={fps}[vbase]")
            return f, info
        if bar_h:
            f = (f"[0:v]split=2[a][b];"
                 f"[a]crop={cw}:{ch}:{cx}:{cy},scale={OW}:{cam_h}:flags=lanczos,setsar=1[cam];"
                 f"color=c=0x{g['bar']}:s={OW}x{bar_h}:r={fps},format=yuv420p[bar];"
                 f"[b]crop={gw}:{gh}:{gx}:{gy},scale={OW}:{OH - cam_h - bar_h}:flags=lanczos,setsar=1[game];"
                 f"[cam][bar][game]vstack=inputs=3,fps={fps}[vbase]")
            info["bar_h"], info["bar"] = bar_h, g["bar"]
            return f, info
        f = (f"[0:v]split=2[a][b];"
             f"[a]crop={cw}:{ch}:{cx}:{cy},scale={OW}:{cam_h}:flags=lanczos,setsar=1[cam];"
             f"[b]crop={gw}:{gh}:{gx}:{gy},scale={OW}:{OH - cam_h}:flags=lanczos,setsar=1[game];"
             f"[cam][game]vstack=inputs=2,fps={fps}[vbase]")
        return f, info
    if k == "fill":
        return (f"[0:v]scale={OW}:{OH}:force_original_aspect_ratio=increase:flags=lanczos,crop={OW}:{OH},"
                f"setsar=1,fps={fps}[vbase]"), info
    if k == "stack":
        (a, b) = g["parts"]
        half = g["half"]
        f = (f"[0:v]split=2[p0][p1];"
             f"[p0]crop={a[0]}:{a[1]}:{a[2]}:{a[3]},scale={OW}:{half}:flags=lanczos,setsar=1[s0];"
             f"[p1]crop={b[0]}:{b[1]}:{b[2]}:{b[3]},scale={OW}:{OH - half}:flags=lanczos,setsar=1[s1];"
             f"[s0][s1]vstack=inputs=2,fps={fps}[vbase]")
        return f, info
    if k == "pan":
        cmd_file = workdir / "crop_cmds.txt"
        with open(cmd_file, "w", encoding="utf-8") as fh_:
            last = None
            for t, x in g["keys"]:
                if x != last:
                    fh_.write(f"{t:.3f} crop x {x};\n")
                    last = x
        x0 = g["keys"][0][1] if g["keys"] else int((g["W"] - g["crop_w"]) / 2)
        f = (f"[0:v]sendcmd=f={_rel(cmd_file)},crop={g['crop_w']}:{g['H']}:{x0}:0,"
             f"scale={OW}:{OH}:flags=lanczos,setsar=1,fps={fps}[vbase]")
        return f, info
    if k == "crop":
        f = f"[0:v]crop={g['cw']}:{g['H']}:{g['x']}:0,scale={OW}:{OH}:flags=lanczos,setsar=1,fps={fps}[vbase]"
        return f, info
    f = (f"[0:v]split=2[bg][fg];"
         f"[bg]scale={OW // 4}:{OH // 4}:force_original_aspect_ratio=increase,crop={OW // 4}:{OH // 4},"
         f"boxblur=12:3,eq=brightness=-0.10:saturation=1.15,scale={OW}:{OH}:flags=bicubic,setsar=1[bgb];"
         f"[fg]scale={OW}:-2:flags=lanczos,setsar=1[fgs];"
         f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,fps={fps}[vbase]")
    return f, info


FILLERS = {"um", "uh", "uhm", "umm", "uhh", "erm", "er", "ah", "hmm", "mm", "mhm", "eh", "ehm"}


def _norm(w: str) -> str:
    import re
    return re.sub(r"[^\w']", "", w.lower())


def keep_segments(words: list[dict], dur: float, fps: float, cut_pauses: bool, remove_fillers: bool,
                  max_gap: float = 0.55, pad: float = 0.12, cuts: list | None = None) -> list[tuple[float, float]] | None:
    """Parts of the clip to keep after removing long pauses, filler words and the editor's manual cuts
    (clip-relative seconds). Boundaries snap to the frame grid so audio and video stay in sync. None = keep everything."""
    cuts = [(float(a), float(b)) for a, b in (cuts or []) if float(b) > float(a)]
    if not (cut_pauses or remove_fillers or cuts) or not (words or cuts):
        return None
    remove = list(cuts)
    spoken = words
    if remove_fillers:
        spoken = []
        for w in words:
            if _norm(w["w"]) in FILLERS:
                remove.append((w["s"] - 0.03, w["e"] + 0.03))
            else:
                spoken.append(w)
    if cut_pauses and spoken:
        if spoken[0]["s"] > max_gap:
            remove.append((0.0, spoken[0]["s"] - pad))
        for prev, nxt in zip(spoken, spoken[1:]):
            if nxt["s"] - prev["e"] > max_gap:
                remove.append((prev["e"] + pad, nxt["s"] - pad))
        if dur - spoken[-1]["e"] > max_gap + 0.4:
            remove.append((spoken[-1]["e"] + 0.4, dur))
    remove = sorted((max(0.0, a), min(dur, b)) for a, b in remove if b - a > 0.12)
    merged = []
    for a, b in remove:
        if merged and a <= merged[-1][1] + 0.02:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    keep, t = [], 0.0
    for a, b in merged:
        if a > t:
            keep.append((t, a))
        t = max(t, b)
    if t < dur:
        keep.append((t, dur))
    snap = lambda x: round(x * fps) / fps
    keep = [(snap(a), snap(b)) for a, b in keep]
    keep = [(a, b) for a, b in keep if b - a >= 2 / fps]
    if not keep or (len(keep) == 1 and keep[0][0] <= 0.001 and keep[0][1] >= snap(dur) - 0.001):
        return None
    return keep


def remap_time(t: float, keep: list[tuple[float, float]]) -> float | None:
    acc = 0.0
    for a, b in keep:
        if t < a:
            return acc
        if t <= b:
            return acc + (t - a)
        acc += b - a
    return acc


def _between_expr(keep: list[tuple[float, float]], fps: float, video: bool) -> str:
    if video:  # frame indices after the fps filter: exact frame counts, no drift
        return "+".join(f"between(n,{round(a * fps)},{round(b * fps) - 1})" for a, b in keep)
    return "+".join(f"between(t,{a:.4f},{b:.4f})" for a, b in keep)


def word_key(w: dict) -> str:
    return f"{float(w['s']):.2f}"


def apply_word_edits(words: list[dict], edits: dict | None) -> list[dict]:
    """Caption text fixes from the editor, keyed by each word's start time. "" hides the word from captions."""
    if not edits:
        return words
    out = []
    for w in words:
        k = word_key(w)
        out.append(dict(w, w=str(edits[k]).strip()) if k in edits else w)
    return out


def _opt(project: dict, clip: dict, key: str, default=None):
    if clip.get(key) not in (None, ""):
        return clip[key]
    o = project.get("options") or {}
    if key in o and o[key] not in (None, ""):
        return o[key]
    return project.get(key, default) if project.get(key) not in (None, "") else default


def _zoom_expr(events: list[tuple[float, float, float, float, float]]) -> str:
    """events: (t0, amp, rise, hold, fall). Smooth bumps summed into one zoom expression on input time."""
    terms = []
    for t0, amp, r, h, f in events:
        end = t0 + r + h + f
        terms.append(f"{amp:.3f}*clip((it-{t0:.3f})/{r:.3f},0,1)*clip(({end:.3f}-it)/{f:.3f},0,1)")
    return "1+" + "+".join(terms) if terms else "1"


def _hype_times(project: dict, start: float, end: float) -> list[float]:
    try:
        import json as _json
        prof = _json.loads((config.PROJECTS / project["id"] / "loudness.json").read_text())
    except Exception:
        return []
    w, off = prof.get("window", 0.5), prof.get("offset", 0.0)
    out = []
    for i, h in enumerate(prof.get("hype", [])):
        t = off + i * w
        if h and start <= t < end:
            out.append(round(t - start, 2))
    return out


def render_clip(project: dict, clip: dict, transcript: dict, on_progress=None, log=print) -> dict:
    from . import effects
    cfg = config.load()
    r = cfg["render"]
    pdir = config.PROJECTS / project["id"]
    workdir = pdir / "clips" / clip["id"]
    workdir.mkdir(parents=True, exist_ok=True)
    start, end = float(clip["start"]), float(clip["end"])
    dur = end - start
    OW, OH = int(r["width"]), int(r["height"])
    fps = float(r["fps"])
    layout = resolve_layout(project, clip)
    opts = project.get("options") or {}
    project = dict(project)
    project["_transcript"] = transcript
    log(f"Rendering '{clip.get('title', clip['id'])}' ({dur:.1f}s, layout={layout})")
    if on_progress:
        on_progress(0.02)

    fgraph, info = build_filter(project, clip, layout, workdir, log=log)
    layout = info.get("layout", layout)
    label = "vbase"
    cam_h = info.get("cam_h", 0)
    if on_progress:
        on_progress(0.12)

    # words in clip-relative time
    words = apply_word_edits([w for w in all_words(transcript) if w["s"] >= start - 0.05 and w["e"] <= end + 0.2],
                             clip.get("word_edits"))
    rel = [{"w": w["w"], "s": round(w["s"] - start, 3), "e": round(min(w["e"], end) - start, 3)} for w in words]

    # ---- effects plan (AI picks moments; cached on the clip)
    want = {k: bool(_opt(project, clip, k, False)) for k in ("emojis", "zoom", "graphics", "broll")}
    want_key = ",".join(k for k, v in want.items() if v) + f"|{start:.2f}-{end:.2f}"
    fx = clip.get("fx") if (clip.get("fx") or {}).get("_key") == want_key else None
    if fx is None and any(want.values()):
        log("Planning effects...")
        fx = effects.plan(rel, dur, want, _hype_times(project, start, end), log=log)
        fx["_key"] = want_key
    fx = fx or {"emojis": [], "zooms": [], "graphics": [], "broll": []}

    # ---- pause / filler removal
    rel_cuts = [(max(0.0, float(a) - start), min(dur, float(b) - start)) for a, b in (clip.get("cuts") or [])]
    keep = keep_segments(rel, dur, fps, bool(_opt(project, clip, "cut_pauses", False)),
                         bool(_opt(project, clip, "remove_fillers", False)), cuts=rel_cuts)
    out_dur = sum(b - a for a, b in keep) if keep else dur
    rm = (lambda t: remap_time(t, keep)) if keep else (lambda t: t)

    # ---- colour fix
    if _opt(project, clip, "color_fix", False):
        fgraph += f";[{label}]eq=contrast=1.07:saturation=1.22:brightness=0.012,unsharp=5:5:0.35[vcol]"
        label = "vcol"

    # ---- zoom punch-ins + zoom transitions at cuts (input time, before cutting)
    zev = []
    for t in fx.get("zooms", []):
        zev.append((float(t), 0.13, 0.12, 0.9, 0.35))
    if _opt(project, clip, "transitions", False) and keep:
        for a, _b in keep[1:]:
            zev.append((max(0.0, a - 0.02), 0.06, 0.05, 0.12, 0.18))
    if zev:
        fy = (cam_h / 2 / OH) if layout == "facecam" else (0.42 if layout in ("track", "podcast") else 0.5)
        z = _zoom_expr(sorted(zev))
        fgraph += (f";[{label}]zoompan=z='{z}':d=1:s={OW}x{OH}:fps={fps:g}"
                   f":x='iw/2-(iw/zoom/2)':y='{fy:.3f}*(ih-ih/zoom)'[vzoom]")
        label = "vzoom"

    # ---- cut
    if keep:
        fgraph += f";[{label}]select='{_between_expr(keep, fps, True)}',setpts=N/FRAME_RATE/TB[vcut]"
        label = "vcut"
        cut_words = []
        rmf = bool(_opt(project, clip, "remove_fillers", False))
        for w in rel:
            mid = (w["s"] + w["e"]) / 2
            if rmf and _norm(w["w"]) in FILLERS:
                continue
            if any(a <= mid <= b for a, b in keep):
                cut_words.append({"w": w["w"], "s": round(rm(w["s"]), 3), "e": round(rm(w["e"]), 3)})
        rel = cut_words
        log(f"Cut pauses/fillers: {dur:.1f}s -> {out_dur:.1f}s")

    extra_inputs: list[str] = []
    n_in = 1

    def new_input(args: list[str]) -> int:
        nonlocal n_in
        extra_inputs.extend(args)
        n_in += 1
        return n_in - 1

    sfx_events: list[tuple[str, float, float]] = []  # (name, time, volume)
    want_sfx = bool(_opt(project, clip, "sfx", False))

    # ---- B-roll cutaways (output time)
    for k, b in enumerate(fx.get("broll", [])):
        path = effects.fetch_broll(b["query"], float(b["duration"]), log=log)
        if not path:
            continue
        t0 = rm(float(b["t"]))
        d = min(float(b["duration"]), max(0.0, out_dur - t0 - 0.3))
        if d < 1.0:
            continue
        rh = OH - cam_h if layout == "facecam" else OH
        ry = cam_h if layout == "facecam" else 0
        idx = new_input(["-stream_loop", "-1", "-t", f"{d + 0.2:.2f}", "-i", str(path)])
        fgraph += (f";[{idx}:v]trim=duration={d:.3f},setpts=PTS-STARTPTS,scale={OW}:{rh}:force_original_aspect_ratio="
                   f"increase:flags=bicubic,crop={OW}:{rh},setsar=1,fps={fps:g},format=yuva420p,"
                   f"fade=t=in:st=0:d=0.18:alpha=1,fade=t=out:st={max(0.0, d - 0.2):.3f}:d=0.2:alpha=1,"
                   f"setpts=PTS+{t0:.3f}/TB[br{k}];[{label}][br{k}]overlay=0:{ry}:eof_action=pass[vbr{k}]")
        label = f"vbr{k}"
        if want_sfx:
            sfx_events.append(("whoosh", max(0.0, t0 - 0.15), 0.55))

    # ---- emoji pop-ups (output time)
    cy = caption_y(layout, OH, cam_h, clip.get("caption_position") or project.get("caption_position")
                   or r.get("caption_position", "auto"))
    for k, e in enumerate(fx.get("emojis", [])):
        f = effects.emoji_file(str(e.get("emoji", "")))
        if not f:
            continue
        t0 = rm(float(e["t"]))
        d = min(1.6, max(0.0, out_dur - t0 - 0.1))
        if d < 0.5:
            continue
        idx = new_input(["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{d:.2f}", "-i", str(f)])
        ex = OW // 2 - 75 + (120 if k % 2 else -120)
        ey = int(cy - 230)
        fgraph += (f";[{idx}:v]scale=150:150,format=rgba,fade=t=in:st=0:d=0.12:alpha=1,"
                   f"fade=t=out:st={d - 0.25:.2f}:d=0.25:alpha=1,setpts=PTS+{t0:.3f}/TB[em{k}];"
                   f"[{label}][em{k}]overlay=x={ex}:y='{ey}+40*max(0,1-(t-{t0:.3f})/0.2)':eval=frame:eof_action=pass[vem{k}]")
        label = f"vem{k}"
        if want_sfx:
            sfx_events.append(("pop", t0, 0.45))

    # ---- captions, hook, motion graphics
    captions_on = _opt(project, clip, "captions", True) is not False
    style = clip.get("caption_style") or (project.get("caption_style") if captions_on else "none") or r.get("caption_style", "mozi")
    if not captions_on and not clip.get("caption_style"):
        style = "none"
    hook_on = clip.get("show_hook")
    if hook_on is None:
        hook_on = bool(opts.get("hook", r.get("hook_title", True)))
    hook = clip.get("hook_text", "") if hook_on else ""
    hook_style = captions.hook_key(clip.get("hook_style") or opts.get("hook_style"))
    hook_y = 120 if layout == "facecam" else int(OH * 0.14)
    hook_secs = float(r.get("hook_seconds", 3.0))
    hook_center = False
    if info.get("bar_h"):  # title bar: the hook sits in the band for the whole clip
        hook_style = "bar_light" if info["bar"] == "FFFFFF" else "bar_dark"
        hook_y = cam_h + info["bar_h"] // 2
        hook_secs = out_dur
        hook_center = True
        if hook and hook.upper() == hook:  # the AI writes caps headlines; the bar reads better in sentence case
            hook = hook[:1].upper() + hook[1:].lower()
    gfx = []
    for g in fx.get("graphics", []):
        t0 = rm(float(g["t"]))
        if t0 < out_dur - 0.8:
            gy = cam_h + info.get("bar_h", 0) + 220 if layout.startswith("facecam") else int(OH * 0.33)
            gfx.append({"t": t0, "text": g["text"], "duration": min(1.5, out_dur - t0), "y": gy})
            if want_sfx:
                sfx_events.append(("ding", t0, 0.35))
    if want_sfx:
        for t in fx.get("zooms", []):
            sfx_events.append(("boom", rm(float(t)), 0.30))
    cap_words = [w for w in rel if w["w"].strip()]  # words blanked in the editor are hidden from captions only
    ass = captions.build_ass(cap_words, style, cy, clip.get("keywords"), hook, hook_secs,
                             hook_y, OW, OH, clip_dur=out_dur, hook_style=hook_style, graphics=gfx, hook_center=hook_center)
    ass_file = workdir / "captions.ass"
    ass_file.write_text(ass, encoding="utf-8")
    from .ffmpeg_utils import CAPTIONS_FIX, captions_supported
    if not captions_supported():
        raise RuntimeError(CAPTIONS_FIX)
    fonts_rel = _rel(config.FONTS)
    fgraph += f";[{label}]ass=filename={_rel(ass_file)}:fontsdir={fonts_rel}[vcap]"
    label = "vcap"

    # ---- brand logo
    brand = cfg.get("brand") or {}
    from . import profiles as _profiles
    logo = _profiles.logo_for_project(project)
    if logo and logo.exists() and opts.get("brand", True) is not False and clip.get("brand", True) is not False:
        lw = _even(OW * float(brand.get("size", 0.16)))
        op = max(0.05, min(1.0, float(brand.get("opacity", 0.9))))
        m = 40
        posn = brand.get("position", "top-right")
        x = f"{m}" if "left" in posn else f"W-w-{m}"
        y = f"{m}" if "top" in posn else f"H-h-{m}"
        idx = new_input(["-i", str(logo)])
        fgraph += (f";[{idx}:v]scale={lw}:-1:flags=lanczos,format=rgba,colorchannelmixer=aa={op:.2f}[lg];"
                   f"[{label}][lg]overlay={x}:{y}:eof_action=repeat[vlogo]")
        label = "vlogo"

    # ---- audio
    track = int(r.get("audio_track", 0))
    meta = project.get("meta") or {}
    has_audio = meta.get("audio_tracks", 1) > 0
    amap = []
    if has_audio:
        af = []
        if keep:
            af += [f"aselect='{_between_expr(keep, fps, False)}'", "asetpts=N/SR/TB"]
        if _opt(project, clip, "enhance_audio", False):
            af += ["highpass=f=80", "afftdn=nf=-25", "acompressor=threshold=-20dB:ratio=3:attack=5:release=120:makeup=2"]
        af += ["aresample=48000"]
        nt = max(1, meta.get("audio_tracks", 1))
        fgraph += f";[0:a:{min(track, nt - 1)}]{','.join(af)}[amain]"
        alabel = "amain"
        sfx_events = [(n, t, v) for n, t, v in sfx_events if 0 <= t < out_dur and (effects.SFX_DIR / f"{n}.wav").exists()]
        if sfx_events:
            names = sorted({n for n, _, _ in sfx_events})
            mix = [f"[{alabel}]"]
            for name in names:
                evs = [(t, v) for n, t, v in sfx_events if n == name]
                idx = new_input(["-i", str(effects.SFX_DIR / f"{name}.wav")])
                outs = "".join(f"[{name}{j}]" for j in range(len(evs)))
                fgraph += f";[{idx}:a]aresample=48000,asplit={len(evs)}{outs}" if len(evs) > 1 else \
                          f";[{idx}:a]aresample=48000[{name}0]"
                for j, (t, v) in enumerate(evs):
                    ms = int(t * 1000)
                    fgraph += f";[{name}{j}]adelay={ms}|{ms},volume={v:.2f}[{name}d{j}]"
                    mix.append(f"[{name}d{j}]")
            fgraph += f";{''.join(mix)}amix=inputs={len(mix)}:normalize=0:duration=first[amixed]"
            alabel = "amixed"
        tail = ["loudnorm=I=-14:TP=-1.5:LRA=11", "aresample=48000"] if r.get("loudnorm", True) else ["anull"]
        fgraph += f";[{alabel}]{','.join(tail)}[aout]"
        amap = ["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"]

    out = workdir / "clip.mp4"
    tmp = workdir / "clip.tmp.mp4"
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
           *hw_decode_args(), "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", project["source"], *extra_inputs,
           "-filter_complex", fgraph, "-map", f"[{label}]", *amap,
           *video_encoder_args(cfg), "-t", f"{out_dur:.3f}", "-movflags", "+faststart", str(tmp)]
    (workdir / "ffmpeg_cmd.txt").write_text(" ".join(cmd), encoding="utf-8")

    def prog(p):
        if on_progress:
            on_progress(0.15 + 0.83 * p)

    run_with_progress(cmd, out_dur, prog, cwd=str(config.ROOT))
    tmp.replace(out)
    thumb = grab_frame(out, min(1.0, out_dur / 2), width=360)
    if thumb:
        (workdir / "thumb.jpg").write_bytes(thumb)
    if on_progress:
        on_progress(1.0)
    log(f"Rendered {out.name}")
    return {"path": str(out), "layout": layout, "caption_style": style, "duration": round(out_dur, 2), "fx": fx}
