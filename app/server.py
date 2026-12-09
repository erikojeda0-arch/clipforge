"""Local web server. Run: python -m app.server  (then open http://127.0.0.1:8765)"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import re
import uuid
import webbrowser
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, accounts, captions, config, effects, jobs, links, live, presets, profiles, publish, render, schedule, store
from .ffmpeg_utils import grab_frame

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".flv", ".webm", ".ts", ".m4v", ".avi"}
STATIC = config.ROOT / "static"

app = FastAPI(title="ClipForge", version=__version__)
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
app.mount("/fonts", StaticFiles(directory=str(config.FONTS)), name="fonts")
app.mount("/assets", StaticFiles(directory=str(config.ROOT / "assets")), name="assets")


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ system

@app.get("/api/system")
def system():
    from . import ffmpeg_utils, transcribe
    out = {"version": __version__}
    try:
        out["ffmpeg"] = ffmpeg_utils.ffmpeg_bin()
        out["nvenc"] = ffmpeg_utils.nvenc_available()
        out["hw_encoder"] = ffmpeg_utils.hw_encoder_name()
        out["captions_ok"] = ffmpeg_utils.captions_supported()
        out["captions_fix"] = ffmpeg_utils.CAPTIONS_FIX
    except Exception as e:
        out["ffmpeg"] = None
        out["ffmpeg_error"] = str(e)
    out["cuda"] = transcribe.cuda_available()
    out["platform"] = sys.platform
    cfg = config.load()
    try:
        from .select_clips import _claude_exe
        exe = _claude_exe(cfg)
        v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20,
                           creationflags=0x08000000 if os.name == "nt" else 0)
        out["claude_code"] = (v.stdout or v.stderr).strip()[:80]
    except Exception as e:
        out["claude_code"] = None
    out["api_key"] = bool(cfg["ai"].get("anthropic_api_key") or os.environ.get("ANTHROPIC_API_KEY"))
    from .select_clips import ai_mode
    out["ai_mode"] = ai_mode(cfg)
    out["languages"] = presets.LANGUAGES
    out["clip_lengths"] = {k: v[0] for k, v in presets.CLIP_LENGTHS.items()}
    out["clip_length_auto"] = "Auto (0m-3m)"
    out["hook_styles"] = {k: v["label"] for k, v in captions.HOOK_STYLES.items() if not v.get("hidden")}
    out["broll_ready"] = bool((cfg.get("broll") or {}).get("pexels_api_key"))
    from . import previews
    out["preview_keys"] = {k: previews._key(k) for k in captions.STYLES if k != "none"}
    out["brand"] = {**(cfg.get("brand") or {}), "has_logo": bool((cfg.get("brand") or {}).get("logo_file")
                                                             and (config.ROOT / cfg["brand"]["logo_file"]).exists())}
    out["publish"] = publish.status()
    out["layouts"] = render.LAYOUTS
    out["caption_styles"] = {k: v["label"] for k, v in captions.STYLES.items()}
    return out


@app.get("/api/config")
def get_config():
    return config.public_view(config.load())


@app.post("/api/config")
def set_config(data: dict = Body(...)):
    # don't overwrite secrets with their masked display value
    def strip_masked(d):
        if isinstance(d, dict):
            return {k: strip_masked(v) for k, v in d.items()
                    if not (isinstance(v, str) and v.startswith("********"))}
        return d
    cfg = config.save(strip_masked(data))
    from . import ffmpeg_utils
    ffmpeg_utils.ffmpeg_bin.cache_clear()
    ffmpeg_utils.ffprobe_bin.cache_clear()
    return config.public_view(cfg)


@app.get("/api/jobs")
def get_jobs():
    return jobs.list_jobs()


# ------------------------------------------------------------------ library

def _library_folders(cfg) -> list[Path]:
    fs = [Path(os.path.expandvars(os.path.expanduser(f))) for f in (cfg.get("library_folders") or [])]
    fs = [f for f in fs if f.is_dir()]
    if not fs:  # default: Videos on Windows, Movies on Mac
        fs = [f for f in (Path.home() / "Videos", Path.home() / "Movies") if f.is_dir()]
    return fs


@app.get("/api/library")
def library():
    cfg = config.load()
    known = {p["source"] for p in store.list_all()}
    items = []
    for folder in _library_folders(cfg):
        try:
            for root, dirs, files in os.walk(folder):
                depth = Path(root).relative_to(folder).parts
                if len(depth) > 2:
                    dirs[:] = []
                    continue
                for fn in files:
                    p = Path(root) / fn
                    if p.suffix.lower() in VIDEO_EXT:
                        try:
                            st = p.stat()
                        except OSError:
                            continue
                        if st.st_size < 2_000_000:
                            continue
                        items.append({"path": str(p), "name": p.name, "size": st.st_size, "mtime": st.st_mtime,
                                      "folder": str(folder), "added": str(p) in known})
        except Exception:
            continue
    items.sort(key=lambda x: -x["mtime"])
    return {"folders": [str(f) for f in _library_folders(cfg)], "items": items[:300]}


# ------------------------------------------------------------------ projects

@app.get("/api/projects")
def projects():
    return store.list_all()


@app.post("/api/projects")
def create_project(data: dict = Body(...)):
    path = (data.get("path") or "").strip().strip('"')
    if not path or not Path(path).is_file():
        raise HTTPException(400, f"File not found: {path}")
    return _new_project(path, data.get("name", ""))


def _new_project(path: str, name: str = "") -> dict:
    from .ffmpeg_utils import probe
    try:
        meta = probe(path)
    except Exception as e:
        raise HTTPException(400, f"Can't read that video: {e}")
    p = store.create(path, name, status="setup", options=presets.resolve(None))
    store.update(p["id"], lambda pr: pr.update(meta=meta))
    return store.load(p["id"])


@app.post("/api/projects/{pid}/start")
def start_project(pid: str, data: dict = Body(...)):
    p = _get(pid)
    opts = presets.clean(data.get("options") or {})
    dur = (p.get("meta") or {}).get("duration") or 0
    if opts["range"] and (opts["range"][0] <= 0.5 and opts["range"][1] >= dur - 0.5):
        opts["range"] = None
    def fn(pr):
        pr["options"] = opts
        pr["preset_id"] = str(data.get("preset") or "clip_long")
        pr["profile_id"] = str(data.get("profile") or "") or None
        pr["content_type"] = opts["content_type"]
        pr["focus"] = opts["focus"]
        pr["layout"] = opts["layout"]
        pr["caption_style"] = opts["caption_style"] if opts["captions"] else "none"
        pr["caption_position"] = opts.get("caption_position", "auto")
        pr["status"] = "queued"
        pr["error"] = ""
        pr["clips"] = [c for c in pr.get("clips", []) if c.get("status") == "rendered"]
    store.update(pid, fn)
    return jobs.enqueue_process(pid, "all")


@app.get("/api/projects/{pid}/filmstrip")
def filmstrip(pid: str, n: int = 12):
    import cv2
    import numpy as np
    p = _get(pid)
    f = store.pdir(pid) / "filmstrip.jpg"
    if not f.exists():
        dur = (p.get("meta") or {}).get("duration") or 0
        tiles = []
        for i in range(n):
            jpg = grab_frame(p["source"], dur * (i + 0.5) / n, width=192)
            img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR) if jpg else None
            if img is None:
                img = np.zeros((108, 192, 3), np.uint8)
            tiles.append(cv2.resize(img, (192, 108)))
        cv2.imwrite(str(f), np.hstack(tiles), [cv2.IMWRITE_JPEG_QUALITY, 80])
    return FileResponse(f, media_type="image/jpeg")


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), content_type: str = Form("auto"), focus: str = Form(""),
                 caption_style: str = Form(""), layout: str = Form("")):
    safe = "".join(ch for ch in (file.filename or "video.mp4") if ch.isalnum() or ch in "._- ").strip() or "video.mp4"
    dest = config.UPLOADS / f"{uuid.uuid4().hex[:6]}_{safe}"
    with open(dest, "wb") as f:
        while True:
            chunk = await file.read(8 * 1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
    return _new_project(str(dest), Path(safe).stem)


@app.post("/api/link")
def link_start(data: dict = Body(...)):
    url = (data.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        raise HTTPException(400, "Paste a full link, like https://www.youtube.com/watch?v=...")
    try:
        rec = links.start(url)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)[-300:])
    return {k: v for k, v in rec.items() if k != "project"}


@app.get("/api/link/{did}")
def link_status(did: str):
    rec = links.DL.get(did)
    if not rec:
        raise HTTPException(404, "Unknown download")
    return rec


def _get(pid: str) -> dict:
    try:
        return store.load(pid)
    except FileNotFoundError:
        raise HTTPException(404, "Project not found")


@app.get("/api/projects/{pid}")
def project(pid: str):
    return _get(pid)


PROJECT_FIELDS = {"name", "layout", "caption_style", "caption_position", "facecam_rect", "gameplay_center",
                  "gameplay_zoom", "split_cam_ratio", "focus", "content_type"}


@app.patch("/api/projects/{pid}")
def patch_project(pid: str, data: dict = Body(...)):
    _get(pid)
    upd = {k: v for k, v in data.items() if k in PROJECT_FIELDS}
    p = store.update(pid, lambda pr: pr.update(upd))
    if data.get("save_as_default"):
        r = {}
        if "facecam_rect" in upd:
            r["facecam_preset"] = upd["facecam_rect"]
        if "gameplay_center" in upd:
            r["gameplay_center_preset"] = upd["gameplay_center"]
        if "split_cam_ratio" in upd:
            r["split_cam_ratio"] = upd["split_cam_ratio"]
        if r:
            config.save({"render": r})
    return p


@app.delete("/api/projects/{pid}")
def delete_project(pid: str, delete_upload: bool = True):
    p = _get(pid)
    store.delete(pid)
    src = Path(p["source"])
    if delete_upload and config.UPLOADS in src.parents:
        try:
            src.unlink()
        except Exception:
            pass
    return {"ok": True}


@app.post("/api/projects/{pid}/reprocess")
def reprocess(pid: str, data: dict = Body(default={})):
    _get(pid)
    upd = {k: data[k] for k in ("focus", "content_type") if k in data}
    if upd:
        def fn(pr):
            pr.update(upd)
            pr.setdefault("options", {}).update(upd)
        store.update(pid, fn)
    return jobs.enqueue_process(pid, data.get("stage", "select"))


@app.get("/api/projects/{pid}/frame")
def frame(pid: str, t: float = 0, w: int = 960):
    p = _get(pid)
    img = grab_frame(p["source"], t, width=w)
    if not img:
        raise HTTPException(500, "Could not read frame")
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


@app.get("/api/projects/{pid}/source")
def source(pid: str):
    p = _get(pid)
    return FileResponse(p["source"])


@app.get("/api/projects/{pid}/transcript")
def transcript(pid: str, start: float = 0, end: float = 1e9):
    tr = store.transcript(pid)
    segs = [s for s in tr.get("segments", []) if s["end"] >= start and s["start"] <= end]
    return {"language": tr.get("language"), "segments": segs}


# ------------------------------------------------------------------ clips

CLIP_FIELDS = {"start", "end", "title", "hook_text", "description", "hashtags", "keywords", "layout",
               "caption_style", "caption_position", "facecam_rect", "gameplay_center", "show_hook", "hook_style",
               "word_edits", "cuts", "captions", "game_fit", "emojis", "graphics", "zoom", "broll", "transitions", "color_fix", "sfx",
               "cut_pauses", "remove_fillers", "enhance_audio", "brand"}


@app.post("/api/projects/{pid}/clips")
def add_clip(pid: str, data: dict = Body(...)):
    _get(pid)
    c = {"id": uuid.uuid4().hex[:10], "start": float(data["start"]), "end": float(data["end"]),
         "title": data.get("title") or "Manual clip", "hook_text": data.get("hook_text", ""), "description": "",
         "hashtags": [], "keywords": [], "hook": 0, "flow": 0, "value": 0, "trend": 0, "score": 0,
         "reason": "Added by you", "status": "candidate", "manual": True}
    store.update(pid, lambda pr: pr["clips"].append(c))
    return c


@app.patch("/api/projects/{pid}/clips/{cid}")
def patch_clip(pid: str, cid: str, data: dict = Body(...)):
    upd = {k: v for k, v in data.items() if k in CLIP_FIELDS}
    if "start" in upd:
        upd["start"] = round(float(upd["start"]), 2)
    if "end" in upd:
        upd["end"] = round(float(upd["end"]), 2)

    def fn(pr):
        c = store.find_clip(pr, cid)
        if not c:
            raise HTTPException(404, "Clip not found")
        c.update(upd)
        if c.get("status") == "rendered" and data.get("mark_stale", True):
            c["stale"] = True
    p = store.update(pid, fn)
    return store.find_clip(p, cid)


# ------------------------------------------------------------------ live editor

@app.get("/api/live/catalog")
def live_catalog():
    return JSONResponse(live.style_catalog(), headers={"Cache-Control": "no-store"})


@app.get("/api/projects/{pid}/clips/{cid}/preview")
def live_preview(pid: str, cid: str, fx: int = 0, layout: str = ""):
    _get(pid)
    if layout and layout not in render.LAYOUTS:
        layout = ""
    return live.prepare(pid, cid, plan_fx=bool(fx), layout=layout, log=lambda m: store.add_log(pid, m))


@app.get("/api/projects/{pid}/clips/{cid}/proxy.mp4")
def live_proxy(pid: str, cid: str, f: str = ""):
    p = _get(pid)
    c = store.find_clip(p, cid)
    if not c:
        raise HTTPException(404, "Clip not found")
    d = store.pdir(pid) / "clips" / cid
    path = d / f if f and f.startswith("proxy_") and "/" not in f and "\\" not in f else live.proxy_file(p, c)
    if not path.exists():
        path = live.make_proxy(p, c)
    return FileResponse(path, media_type="video/mp4", headers={"Cache-Control": "max-age=86400"})


@app.get("/api/broll/{name}")
def broll_file(name: str):
    f = effects.BROLL_DIR / name
    if "/" in name or "\\" in name or not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="video/mp4", headers={"Cache-Control": "max-age=86400"})


@app.delete("/api/projects/{pid}/clips/{cid}")
def delete_clip(pid: str, cid: str):
    store.update(pid, lambda pr: pr.update(clips=[c for c in pr["clips"] if c["id"] != cid]))
    shutil.rmtree(store.pdir(pid) / "clips" / cid, ignore_errors=True)
    return {"ok": True}


@app.post("/api/projects/{pid}/clips/{cid}/render")
def render_one(pid: str, cid: str):
    store.update(pid, lambda pr: (store.find_clip(pr, cid) or {}).pop("stale", None))
    return jobs.enqueue_render(pid, cid)


@app.post("/api/projects/{pid}/render_all")
def render_all(pid: str, data: dict = Body(default={})):
    p = _get(pid)
    min_score = float(data.get("min_score", 0))
    top = int(data.get("top", 0) or 0)
    cands = [c for c in sorted(p["clips"], key=lambda c: -c.get("score", 0))
             if c.get("score", 0) >= min_score and c.get("status") not in ("rendered", "queued", "rendering")]
    if top:
        cands = cands[:top]
    return [jobs.enqueue_render(pid, c["id"]) for c in cands]


@app.get("/api/projects/{pid}/clips/{cid}/video")
def clip_video(pid: str, cid: str, download: int = 0):
    p = _get(pid)
    f = store.pdir(pid) / "clips" / cid / "clip.mp4"
    if not f.exists():
        raise HTTPException(404, "Not rendered yet")
    c = store.find_clip(p, cid) or {}
    name = "".join(ch for ch in (c.get("title") or cid) if ch.isalnum() or ch in " -_").strip()[:60] or cid
    if download:
        return FileResponse(f, media_type="video/mp4", filename=f"{name}.mp4")
    return FileResponse(f, media_type="video/mp4")


@app.get("/api/projects/{pid}/clips/{cid}/thumb")
def clip_thumb(pid: str, cid: str):
    f = store.pdir(pid) / "clips" / cid / "thumb.jpg"
    if f.exists():
        return FileResponse(f, media_type="image/jpeg")
    p = _get(pid)
    c = store.find_clip(p, cid)
    if not c:
        raise HTTPException(404)
    img = grab_frame(p["source"], (c["start"] + c["end"]) / 2, width=480)
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "max-age=600"})


@app.post("/api/projects/{pid}/clips/{cid}/open_folder")
def open_folder(pid: str, cid: str):
    f = store.pdir(pid) / "clips" / cid / "clip.mp4"
    if f.exists():
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", str(f)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(f)])
    return {"ok": True}


@app.post("/api/projects/{pid}/clips/{cid}/publish")
def publish_clip(pid: str, cid: str, data: dict = Body(...)):
    plats = _account_keys(data.get("platforms", []))
    if not plats:
        raise HTTPException(400, "Pick at least one account")
    at = data.get("at")
    if at:  # schedule for later instead of posting now
        try:
            ts = float(at) if isinstance(at, (int, float)) else __import__("datetime").datetime.fromisoformat(str(at)).timestamp()
        except Exception:
            raise HTTPException(400, "That date and time didn't make sense")
        if ts < time.time() - 60:
            raise HTTPException(400, "That time is in the past")
        meta = {k: v for k, v in data.items() if k not in ("platforms", "at")}
        return {"scheduled": schedule.add(pid, cid, plats, meta, ts)}
    return jobs.enqueue_publish(pid, cid, plats, data)


def _account_keys(keys) -> list[str]:
    out = []
    for k in keys or []:
        if k in accounts.PLATFORMS or accounts.get(str(k)):
            if k not in out:
                out.append(k)
    return out


# ------------------------------------------------------------------ profiles

@app.get("/api/profiles")
def profiles_list():
    return {"profiles": profiles.list_all()}


@app.post("/api/profiles")
def profiles_add(data: dict = Body(...)):
    if not str(data.get("name") or "").strip():
        raise HTTPException(400, "Give the profile a name")
    return profiles.add(data)


@app.patch("/api/profiles/{pfid}")
def profiles_update(pfid: str, data: dict = Body(...)):
    p = profiles.update(pfid, data)
    if not p:
        raise HTTPException(404, "Profile not found")
    return p


@app.delete("/api/profiles/{pfid}")
def profiles_remove(pfid: str):
    if not profiles.remove(pfid):
        raise HTTPException(404, "Profile not found")
    return {"ok": True}


@app.post("/api/profiles/{pfid}/logo")
async def profile_logo_upload(pfid: str, file: UploadFile = File(...)):
    if not profiles.get(pfid):
        raise HTTPException(404, "Profile not found")
    import cv2
    import numpy as np
    raw = await file.read()
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise HTTPException(400, "That file isn't an image. Use a PNG (transparent works best) or JPG.")
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    elif img.shape[2] == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    h, w = img.shape[:2]
    if w > 800:
        img = cv2.resize(img, (800, int(h * 800 / w)), interpolation=cv2.INTER_AREA)
    config.BRAND.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(profiles.logo_path(pfid)), img)
    return {"ok": True}


@app.get("/api/profiles/{pfid}/logo")
def profile_logo(pfid: str):
    f = profiles.logo_path(pfid)
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.delete("/api/profiles/{pfid}/logo")
def profile_logo_delete(pfid: str):
    f = profiles.logo_path(pfid)
    if f.exists():
        f.unlink()
    return {"ok": True}


# ------------------------------------------------------------------ posting accounts

@app.get("/api/accounts")
def accounts_list():
    return {"accounts": accounts.public()}


@app.post("/api/accounts/instagram")
def accounts_add_ig(data: dict = Body(...)):
    uid, tok = str(data.get("ig_user_id") or "").strip(), str(data.get("access_token") or "").strip()
    if not (uid and tok):
        raise HTTPException(400, "Instagram user ID and access token are both needed")
    acc = accounts.add("instagram", str(data.get("label") or "Instagram"), ig_user_id=uid, access_token=tok)
    return {"ok": True, "id": acc["id"]}


@app.patch("/api/accounts/{acc_id}")
def accounts_rename(acc_id: str, data: dict = Body(...)):
    if not accounts.update(acc_id, label=str(data.get("label") or "").strip()[:40] or None):
        raise HTTPException(404, "Account not found")
    return {"ok": True}


@app.delete("/api/accounts/{acc_id}")
def accounts_remove(acc_id: str):
    if not accounts.remove(acc_id):
        raise HTTPException(404, "Account not found")
    return {"ok": True}


@app.post("/api/schedule/plan")
def schedule_plan(data: dict = Body(...)):
    """Plan a batch: fill the chosen days and times with the best unposted exported clips."""
    keys = _account_keys(data.get("accounts", []))
    if not keys:
        raise HTTPException(400, "Pick at least one account")
    days = [int(d) for d in (data.get("days") or [0, 1, 2, 3, 4, 5, 6]) if 0 <= int(d) <= 6]
    times = []
    for t in (data.get("times") or ["18:00"]):
        try:
            hh, mm = [int(v) for v in str(t).split(":")[:2]]
            times.append((hh, mm))
        except Exception:
            pass
    if not days or not times:
        raise HTTPException(400, "Pick at least one day and one time")
    count = max(1, min(60, int(data.get("count") or 7)))
    only_pid = data.get("project_id") or None
    # pool: exported clips nobody posted or scheduled yet, best first
    pending = {(x["project_id"], x["clip_id"]) for x in schedule.list_all() if x["status"] == "scheduled"}
    pool = []
    for sm in store.list_all():
        if only_pid and sm["id"] != only_pid:
            continue
        pr = store.load(sm["id"])
        for c in pr.get("clips", []):
            if c.get("status") != "rendered" or c.get("posts") or (pr["id"], c["id"]) in pending:
                continue
            pool.append((pr, c))
    pool.sort(key=lambda pc: -(pc[1].get("score") or 0))
    pool = pool[:count]
    if not pool:
        raise HTTPException(400, "No exported clips are waiting to be posted")
    import datetime as _dt
    now = _dt.datetime.now()
    slots = []
    day = now.date()
    while len(slots) < len(pool) and (day - now.date()).days < 60:
        if day.weekday() in days:
            for hh, mm in sorted(times):
                t = _dt.datetime.combine(day, _dt.time(hh, mm))
                if t > now + _dt.timedelta(minutes=10):
                    slots.append(t.timestamp())
        day += _dt.timedelta(days=1)
    made = []
    for (pr, c), at in zip(pool, slots):
        meta = {"title": c.get("title", ""), "description": c.get("description", ""), "hashtags": c.get("hashtags") or [],
                "privacy": data.get("privacy") or "public"}
        made.append(schedule.add(pr["id"], c["id"], keys, meta, at, source="plan"))
    return {"ok": True, "scheduled": len(made), "items": made}


# ------------------------------------------------------------------ scheduled posts

@app.get("/api/schedule")
def schedule_list():
    return {"items": schedule.list_all(), "now": time.time()}


@app.delete("/api/schedule/{sid}")
def schedule_cancel(sid: str):
    if not schedule.cancel(sid):
        raise HTTPException(404, "Not found")
    return {"ok": True}


@app.patch("/api/schedule/{sid}")
def schedule_move(sid: str, data: dict = Body(...)):
    try:
        ts = __import__("datetime").datetime.fromisoformat(str(data.get("at"))).timestamp()
    except Exception:
        raise HTTPException(400, "That date and time didn't make sense")
    if not schedule.update_time(sid, ts):
        raise HTTPException(404, "Not found")
    return {"ok": True}


@app.post("/api/schedule/clear_done")
def schedule_clear():
    schedule.clear_done()
    return {"ok": True}


# ------------------------------------------------------------------ caption style previews

@app.get("/api/caption_preview/{style}.{kind}")
def caption_preview(style: str, kind: str):
    from . import previews
    if kind not in ("png", "mp4"):
        raise HTTPException(404)
    try:
        f = previews.preview(style, kind)
    except KeyError:
        raise HTTPException(404, "Unknown style")
    except RuntimeError as e:
        raise HTTPException(503, str(e))
    return FileResponse(f, media_type="image/png" if kind == "png" else "video/mp4",
                        headers={"Cache-Control": "max-age=86400"})


# ------------------------------------------------------------------ presets + brand kit

@app.get("/api/presets")
def get_presets():
    return {"presets": presets.all_presets(), "profiles": profiles.list_all(), "default": config.load().get("default_preset", "clip_long"),
            "defaults": presets.default_options()}


@app.post("/api/presets")
def save_preset(data: dict = Body(...)):
    entry = presets.save_user_preset(data.get("name", ""), data.get("options") or {}, data.get("id"))
    if data.get("make_default"):
        config.save({"default_preset": entry["id"]})
    return entry


@app.post("/api/presets/default")
def default_preset(data: dict = Body(...)):
    config.save({"default_preset": data.get("id", "clip_long")})
    return {"ok": True}


@app.delete("/api/presets/{preset_id}")
def delete_preset(preset_id: str):
    presets.delete_user_preset(preset_id)
    return {"ok": True}


@app.post("/api/brand/logo")
async def upload_logo(file: UploadFile = File(...)):
    import cv2
    import numpy as np
    raw = await file.read()
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
    if img is None:
        raise HTTPException(400, "That file isn't an image. Use a PNG (transparent works best) or JPG.")
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    elif img.shape[2] == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    h, w = img.shape[:2]
    if w > 800:
        img = cv2.resize(img, (800, int(h * 800 / w)), interpolation=cv2.INTER_AREA)
    out = config.BRAND / "logo.png"
    cv2.imwrite(str(out), img)
    config.save({"brand": {"logo_file": "brand/logo.png"}})
    return {"ok": True}


@app.get("/api/brand/logo")
def get_logo():
    f = config.BRAND / "logo.png"
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.delete("/api/brand/logo")
def delete_logo():
    f = config.BRAND / "logo.png"
    if f.exists():
        f.unlink()
    config.save({"brand": {"logo_file": ""}})
    return {"ok": True}


@app.get("/api/share/export")
def export_setup():
    """Presets, brand kit and look settings in one file to send to someone else. No keys or logins."""
    import base64
    cfg = config.load()
    r = cfg["render"]
    data = {
        "clipforge_setup": 1,
        "presets": cfg.get("presets") or [],
        "default_preset": cfg.get("default_preset", "clip_long"),
        "brand": {k: v for k, v in (cfg.get("brand") or {}).items() if k != "logo_file"},
        "render": {k: r.get(k) for k in ("caption_style", "default_layout", "hook_title", "hook_seconds",
                                          "split_cam_ratio", "facecam_preset", "gameplay_center_preset", "fps",
                                          "quality", "loudnorm")},
        "clips": cfg.get("clips"),
    }
    logo = config.BRAND / "logo.png"
    if logo.exists():
        data["logo_png_base64"] = base64.b64encode(logo.read_bytes()).decode()
    import json as _json
    return Response(_json.dumps(data, indent=1), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="clipforge-setup.json"'})


@app.post("/api/share/import")
async def import_setup(file: UploadFile = File(...)):
    import base64
    import json as _json
    try:
        data = _json.loads((await file.read()).decode("utf-8"))
    except Exception:
        raise HTTPException(400, "That isn't a ClipForge setup file.")
    if not isinstance(data, dict) or not data.get("clipforge_setup"):
        raise HTTPException(400, "That isn't a ClipForge setup file.")
    upd = {}
    if isinstance(data.get("presets"), list):
        mine = config.load().get("presets") or []
        theirs = [p for p in data["presets"] if isinstance(p, dict) and p.get("id")]
        ids = {p["id"] for p in theirs}
        upd["presets"] = [p for p in mine if p.get("id") not in ids] + \
                         [{"id": p["id"], "name": str(p.get("name", "Preset"))[:60], "description": "Imported",
                           "options": presets.clean(p.get("options") or {})} for p in theirs]
    if data.get("default_preset"):
        upd["default_preset"] = str(data["default_preset"])
    if isinstance(data.get("brand"), dict):
        upd["brand"] = {k: data["brand"][k] for k in ("position", "size", "opacity") if k in data["brand"]}
    if isinstance(data.get("render"), dict):
        upd["render"] = {k: v for k, v in data["render"].items() if v is not None}
    if isinstance(data.get("clips"), dict):
        upd["clips"] = data["clips"]
    if data.get("logo_png_base64"):
        try:
            (config.BRAND / "logo.png").write_bytes(base64.b64decode(data["logo_png_base64"]))
            upd.setdefault("brand", {})["logo_file"] = "brand/logo.png"
        except Exception:
            pass
    config.save(upd)
    return {"ok": True, "presets": len(upd.get("presets", []))}


# ------------------------------------------------------------------ auth

@app.post("/api/auth/youtube/start")
def yt_start(data: dict = Body(default={})):
    label = str((data or {}).get("label") or "YouTube")

    def run():
        try:
            publish.youtube_connect(label)
        except Exception as e:
            print("YouTube connect failed:", e)
    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "message": "A Google sign-in tab is opening. Pick the channel, approve, then come back here."}


@app.get("/api/auth/tiktok/start")
def tt_start(label: str = "TikTok"):
    try:
        return RedirectResponse(publish.tiktok_auth_url(label[:40]))
    except Exception as e:
        return HTMLResponse(f"<p>{e}</p><p><a href='/'>Back</a></p>")


@app.get("/api/auth/tiktok/callback")
def tt_callback(code: str = "", state: str = "", error: str = "", error_description: str = ""):
    if error:
        return HTMLResponse(f"<p>TikTok said: {error} {error_description}</p><p><a href='/#settings'>Back</a></p>")
    try:
        publish.tiktok_callback(code, state)
        return RedirectResponse("/#settings")
    except Exception as e:
        return HTMLResponse(f"<p>{e}</p><p><a href='/#settings'>Back</a></p>")


@app.get("/api/auth/instagram/start")
def ig_start(label: str = "Instagram"):
    try:
        return RedirectResponse(publish.instagram_auth_url(label[:40]))
    except Exception as e:
        return HTMLResponse(f"<p>{e}</p><p><a href='/#settings'>Back</a></p>")


@app.get("/api/auth/instagram/callback")
def ig_callback(code: str = "", state: str = "", error: str = "", error_description: str = "", error_reason: str = ""):
    if error:
        return HTMLResponse(f"<p>Instagram said: {error} {error_reason} {error_description}</p><p><a href='/#settings'>Back</a></p>")
    try:
        publish.instagram_callback(code, state)
        return RedirectResponse("/#settings")
    except Exception as e:
        return HTMLResponse(f"<p>{e}</p><p><a href='/#settings'>Back</a></p>")


@app.post("/api/auth/{platform}/disconnect")
def disconnect(platform: str):
    # old single-account route: drops every account on that platform
    for a in accounts.list_all():
        if a["platform"] == platform:
            accounts.remove(a["id"])
    return {"ok": True}


@app.exception_handler(RuntimeError)
async def runtime_error(_: Request, exc: RuntimeError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


def _port_free(host: str, port: int) -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def main():
    import json as _json
    import urllib.request
    import uvicorn
    cfg = config.load()["server"]
    host, port = cfg["host"], int(cfg["port"])
    if not _port_free(host, port):
        # already running? just open it
        try:
            with urllib.request.urlopen(f"http://{host}:{port}/api/system", timeout=3) as r:
                if "version" in _json.loads(r.read()):
                    print(f"\n  ClipForge is already running at http://{host}:{port} - opening it.\n")
                    webbrowser.open(f"http://{host}:{port}")
                    return
        except Exception:
            pass
        for p in range(port + 1, port + 50):
            if _port_free(host, p):
                print(f"  Port {port} is taken by another app, using {p}.")
                port = p
                break
        cfg["port"] = port
    jobs.start()
    schedule.start()
    url = f"http://{host}:{port}"
    print(f"\n  ClipForge {__version__} running at {url}\n  Leave this window open while you use it. Ctrl+C to stop.\n")
    if cfg.get("open_browser", True):
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
