"""Project storage: one folder + project.json per source video."""
from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from pathlib import Path

from . import config

_lock = threading.RLock()


def pdir(pid: str) -> Path:
    return config.PROJECTS / pid


def _pfile(pid: str) -> Path:
    return pdir(pid) / "project.json"


def create(source: str, name: str = "", content_type: str = "auto", focus: str = "", status: str = "queued",
           options: dict | None = None) -> dict:
    pid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    d = pdir(pid)
    (d / "clips").mkdir(parents=True, exist_ok=True)
    cfg = config.load()
    proj = {
        "id": pid,
        "name": name or Path(source).stem,
        "source": str(source),
        "created": time.time(),
        "status": status,
        "progress": 0.0,
        "options": options or {},
        "stage": "",
        "error": "",
        "content_type": content_type,
        "focus": focus,
        "meta": {},
        "analysis": {},
        "layout": cfg["render"].get("default_layout", "auto"),
        "caption_style": cfg["render"].get("caption_style", "mozi"),
        "facecam_rect": None,
        "gameplay_center": cfg["render"].get("gameplay_center_preset", 0.5),
        "clips": [],
        "log": [],
    }
    save(proj)
    return proj


def _modernize(p: dict) -> dict:
    """Older projects used different caption/hook style keys."""
    from . import captions
    if p.get("caption_style") and p["caption_style"] != "none":
        p["caption_style"] = captions.style_key(p["caption_style"])
    o = p.get("options") or {}
    if o.get("caption_style") and o["caption_style"] != "none":
        o["caption_style"] = captions.style_key(o["caption_style"])
    if o.get("hook_style"):
        o["hook_style"] = captions.hook_key(o["hook_style"])
    for c in p.get("clips", []):
        if c.get("caption_style") and c["caption_style"] != "none":
            c["caption_style"] = captions.style_key(c["caption_style"])
        if c.get("hook_style"):
            c["hook_style"] = captions.hook_key(c["hook_style"])
    return p


def load(pid: str) -> dict:
    with _lock:
        with open(_pfile(pid), "r", encoding="utf-8") as f:
            return _modernize(json.load(f))


def save(proj: dict) -> None:
    with _lock:
        p = _pfile(proj["id"])
        tmp = p.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(proj, f, ensure_ascii=False, indent=1)
        tmp.replace(p)


def update(pid: str, fn) -> dict:
    """Atomic read-modify-write."""
    with _lock:
        proj = load(pid)
        fn(proj)
        save(proj)
        return proj


def list_all() -> list[dict]:
    out = []
    for d in sorted(config.PROJECTS.iterdir(), reverse=True):
        f = d / "project.json"
        if f.exists():
            try:
                p = load(d.name)
                out.append({k: p.get(k) for k in ("id", "name", "source", "created", "status", "progress", "stage", "error")}
                           | {"clip_count": len(p.get("clips", [])),
                              "rendered": sum(1 for c in p.get("clips", []) if c.get("status") == "rendered"),
                              "duration": (p.get("meta") or {}).get("duration")})
            except Exception:
                continue
    return out


def delete(pid: str) -> None:
    with _lock:
        shutil.rmtree(pdir(pid), ignore_errors=True)


def transcript(pid: str) -> dict:
    f = pdir(pid) / "transcript.json"
    if f.exists():
        with open(f, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return {"segments": []}


def find_clip(proj: dict, cid: str) -> dict | None:
    return next((c for c in proj.get("clips", []) if c["id"] == cid), None)


def add_log(pid: str, msg: str) -> None:
    def fn(p):
        p.setdefault("log", []).append(time.strftime("%H:%M:%S ") + msg)
        p["log"] = p["log"][-200:]
    try:
        update(pid, fn)
    except Exception:
        pass
