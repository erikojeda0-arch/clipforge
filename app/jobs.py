"""Background job queue: processing VODs, rendering clips, posting. One heavy job at a time."""
from __future__ import annotations

import json
import queue
import threading
import time
import traceback
import uuid

from . import audio, config, presets, render, select_clips, store, transcribe
from .ffmpeg_utils import extract_audio, probe

_q: "queue.Queue[dict]" = queue.Queue()
_jobs: dict[str, dict] = {}
_lock = threading.Lock()
_light = threading.Semaphore(3)  # uploads run beside the heavy queue


def list_jobs() -> list[dict]:
    with _lock:
        js = sorted(_jobs.values(), key=lambda j: j["created"], reverse=True)[:60]
        return [{k: v for k, v in j.items() if not k.startswith("_")} for j in js]


def _new(kind: str, pid: str, label: str, **kw) -> dict:
    j = {"id": uuid.uuid4().hex[:10], "kind": kind, "project_id": pid, "label": label, "status": "queued",
         "progress": 0.0, "message": "", "error": "", "created": time.time(), **kw}
    with _lock:
        _jobs[j["id"]] = j
    return j


def _set(j: dict, **kw):
    with _lock:
        j.update(kw)


def enqueue_process(pid: str, from_stage: str = "all") -> dict:
    p = store.load(pid)
    j = _new("process", pid, f"Process {p['name']}", from_stage=from_stage)
    store.update(pid, lambda pr: pr.update(status="queued", error=""))
    _q.put(j)
    return j


def enqueue_render(pid: str, cid: str) -> dict:
    p = store.load(pid)
    c = store.find_clip(p, cid)
    j = _new("render", pid, f"Render: {(c or {}).get('title', cid)}", clip_id=cid)

    def mark(pr):
        cc = store.find_clip(pr, cid)
        if cc:
            cc["status"] = "queued"
            cc["error"] = ""
    store.update(pid, mark)
    _q.put(j)
    return j


def enqueue_publish(pid: str, cid: str, platforms: list[str], meta: dict) -> dict:
    from . import publish
    j = _new("publish", pid, f"Post to {', '.join(platforms)}", clip_id=cid)

    def run():
        with _light:
            _set(j, status="running")
            try:
                results = publish.publish_clip(pid, cid, platforms, meta,
                                               on_progress=lambda x: _set(j, progress=x),
                                               log=lambda m: (_set(j, message=m), store.add_log(pid, m)))
                errs = [f"{k}: {v['error']}" for k, v in results.items() if v.get("error")]
                _set(j, status="error" if errs and len(errs) == len(results) else "done", progress=1.0,
                     error="; ".join(errs), result=results)
            except Exception as e:
                traceback.print_exc()
                _set(j, status="error", error=str(e))
    threading.Thread(target=run, daemon=True).start()
    return j


# ------------------------------------------------------------------ workers

def _process(j: dict):
    pid = j["project_id"]
    pd = store.pdir(pid)
    log = lambda m: (store.add_log(pid, m), _set(j, message=m))

    def stage(name, lo, hi):
        def cb(x):
            v = lo + (hi - lo) * x
            _set(j, progress=v)
            store.update(pid, lambda p: p.update(progress=round(v, 3), stage=name))
        store.update(pid, lambda p: p.update(status="processing", stage=name))
        _set(j, message=name)
        cb(0)
        return cb

    p = store.load(pid)
    src = p["source"]
    from_stage = j.get("from_stage", "all")
    opts = presets.clean(p.get("options") or {})
    wav = pd / "audio.wav"
    tjson = pd / "transcript.json"
    ljson = pd / "loudness.json"

    if from_stage == "all" or not p.get("meta"):
        stage("Reading video", 0, 0.02)
        meta = probe(src)
        store.update(pid, lambda pr: pr.update(meta=meta))
        log(f"Video: {meta['width']}x{meta['height']} {meta['fps']}fps, {meta['duration']/60:.1f} min, {meta['audio_tracks']} audio track(s)")
    p = store.load(pid)
    meta = p["meta"]
    r0, r1 = (opts["range"] or [0.0, meta["duration"]])
    r0, r1 = max(0.0, r0), min(meta["duration"], r1)
    if r1 - r0 < 1:
        r0, r1 = 0.0, meta["duration"]
    span = r1 - r0
    needs_words = opts["clipping"] or opts["captions"] or opts["cut_pauses"] or opts["remove_fillers"]
    has_audio = meta.get("audio_tracks", 0) > 0

    if needs_words and has_audio and (from_stage == "all" or not tjson.exists()):
        cb = stage("Extracting audio", 0.02, 0.06)
        track = int(config.load()["render"].get("audio_track", 0))
        extract_audio(src, wav, track=min(track, max(0, meta.get("audio_tracks", 1) - 1)),
                      start=r0, duration=span)
        cb(1)
        cb = stage("Transcribing (Whisper)", 0.06, 0.6)
        transcribe.transcribe(wav, tjson, span, on_progress=cb, log=log,
                              language=opts.get("language") or None, offset=r0)
        cb = stage("Measuring loudness", 0.6, 0.63)
        prof = audio.loudness_profile(str(wav), offset=r0)
        ljson.write_text(json.dumps(prof))
        cb(1)
        try:
            wav.unlink()
        except Exception:
            pass
    elif not tjson.exists():
        tjson.write_text(json.dumps({"language": None, "segments": [], "offset": r0}))

    if from_stage in ("all", "analyze") or not p.get("analysis"):
        cb = stage("Detecting layout", 0.63, 0.68)
        from . import analyze
        an = analyze.analyze_video(src, meta, log=log, start=r0, end=r1)
        def setan(pr):
            pr["analysis"] = an
            if not pr.get("facecam_rect"):
                pr["facecam_rect"] = config.load()["render"].get("facecam_preset") or an.get("facecam_rect")
            pr["detected_type"] = {"facecam": "gaming", "track": "irl", "podcast": "podcast",
                                   "gameplay": "gameplay"}.get(an["layout"], "auto")
        store.update(pid, setan)
        cb(1)

    if from_stage in ("all", "analyze", "select"):
        p = store.load(pid)
        if not opts["clipping"]:
            stage("Preparing clip", 0.68, 0.98)
            clips = [{"id": uuid.uuid4().hex[:10], "start": round(r0, 2), "end": round(r1, 2),
                      "title": p.get("name", "Clip"), "hook_text": "", "description": "", "hashtags": [],
                      "keywords": [], "hook": 0, "flow": 0, "value": 0, "trend": 0, "score": 0,
                      "reason": "Whole video (clipping turned off)", "status": "candidate", "whole": True}]
        else:
            cb = stage("AI picking clips", 0.68, 0.98)
            tr = store.transcript(pid)
            prof = json.loads(ljson.read_text()) if ljson.exists() else {}
            ctype = opts.get("content_type", "auto")
            if ctype == "auto":
                ctype = p.get("detected_type", "auto")
            mn, mx = presets.clip_bounds(opts)
            clips = select_clips.select(tr, prof, meta["duration"], ctype, opts.get("focus", ""), on_progress=cb,
                                        log=log, start=r0, end=r1, min_s=mn, max_s=mx,
                                        target=int(opts.get("ai_picks") or 0), length_rule=presets.length_rule(opts))
            if not clips:
                clips = _hype_fallback(prof, meta["duration"], r0, r1, mn)
                if clips:
                    log(f"No speech-based clips - using {len(clips)} loudest moments instead")
        def setclips(pr):
            keep = [c for c in pr.get("clips", []) if c.get("status") == "rendered" or c.get("manual")]
            pr["clips"] = keep + clips
        store.update(pid, setclips)

    store.update(pid, lambda pr: pr.update(status="ready", progress=1.0, stage="Done"))
    _set(j, progress=1.0)
    log("Ready")
    n = int(opts.get("auto_render") or 0)
    if n > 0 and from_stage in ("all", "analyze", "select"):
        p = store.load(pid)
        best = [c for c in sorted(p["clips"], key=lambda c: -c.get("score", 0)) if c.get("status") != "rendered"][:n]
        for c in best:
            enqueue_render(pid, c["id"])


def _hype_fallback(prof: dict, duration: float, r0: float = 0.0, r1: float | None = None,
                   min_len: float = 20.0) -> list[dict]:
    """For gameplay with no talking: clip around the loudest spikes."""
    if not prof or not prof.get("hype"):
        return []
    w = prof["window"]
    off = float(prof.get("offset", 0.0))
    db = prof["db"]
    r1 = duration if r1 is None else r1
    length = max(float(min_len), 30.0)
    peaks = sorted([i for i, h in enumerate(prof["hype"]) if h], key=lambda i: -db[i])
    out = []
    for i in peaks:
        t = off + i * w
        s, e = max(r0, t - length * 0.6), min(r1, t + length * 0.4)
        if all(e <= c["start"] or s >= c["end"] for c in out):
            out.append({"id": uuid.uuid4().hex[:10], "start": round(s, 2), "end": round(e, 2),
                        "title": f"Hype moment at {int(t // 60)}:{int(t % 60):02d}", "hook_text": "",
                        "description": "", "hashtags": [], "keywords": [], "hook": 10, "flow": 10, "value": 10,
                        "trend": 10, "score": 40, "reason": "Loudness spike", "status": "candidate"})
        if len(out) >= 10:
            break
    return out


def _render(j: dict):
    pid, cid = j["project_id"], j["clip_id"]
    p = store.load(pid)
    c = store.find_clip(p, cid)
    if not c:
        raise RuntimeError("Clip not found")

    def setc(**kw):
        def fn(pr):
            cc = store.find_clip(pr, cid)
            if cc:
                cc.update(kw)
        store.update(pid, fn)

    setc(status="rendering", progress=0)
    last = [0.0]

    def prog(x):
        _set(j, progress=x)
        if x - last[0] > 0.05 or x >= 1:
            last[0] = x
            setc(progress=round(x, 3))
    res = render.render_clip(p, c, store.transcript(pid), on_progress=prog,
                             log=lambda m: (_set(j, message=m), store.add_log(pid, m)))
    setc(status="rendered", progress=1.0, rendered_at=time.time(), rendered_layout=res["layout"],
         rendered_style=res["caption_style"], render_ver=int(time.time()), fx=res.get("fx"))
    try:
        from . import schedule
        item = schedule.on_rendered(pid, cid)
        if item:
            store.add_log(pid, f"Auto post scheduled: {item['title']} at {time.strftime('%b %d %H:%M', time.localtime(item['at']))}")
    except Exception as e:  # noqa: BLE001
        store.add_log(pid, f"Auto post couldn't be scheduled: {e}")


def _worker():
    while True:
        j = _q.get()
        _set(j, status="running", started=time.time())
        try:
            if j["kind"] == "process":
                _process(j)
            elif j["kind"] == "render":
                _render(j)
            _set(j, status="done", progress=1.0, finished=time.time())
        except Exception as e:
            traceback.print_exc()
            msg = str(e)
            _set(j, status="error", error=msg, finished=time.time())
            pid = j["project_id"]
            store.add_log(pid, "ERROR: " + msg[:500])
            if j["kind"] == "process":
                store.update(pid, lambda p: p.update(status="error", error=msg[:800]))
            elif j["kind"] == "render":
                def fn(p):
                    c = store.find_clip(p, j["clip_id"])
                    if c:
                        c["status"] = "error"
                        c["error"] = msg[:800]
                store.update(pid, fn)
        finally:
            _q.task_done()


def start():
    threading.Thread(target=_worker, daemon=True).start()
    # projects interrupted by a restart go back to an actionable state
    for s in store.list_all():
        if s["status"] in ("queued", "processing"):
            store.update(s["id"], lambda p: p.update(status="error", error="Interrupted - click Reprocess."))
        p = store.load(s["id"])
        if any(c.get("status") in ("queued", "rendering") for c in p.get("clips", [])):
            def fn(pr):
                for c in pr["clips"]:
                    if c.get("status") in ("queued", "rendering"):
                        c["status"] = "candidate"
            store.update(s["id"], fn)
