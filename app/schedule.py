"""Scheduled posts: a small queue on disk, checked every 30 seconds, posted through jobs.enqueue_publish.
Also drives auto-posting: projects can drip their top clips out on a spacing you set."""
from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timedelta

from . import config, store

FILE = config.DATA / "schedule.json"
_lock = threading.RLock()


def _load() -> list[dict]:
    if not FILE.exists():
        return []
    try:
        with open(FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=1)
    tmp.replace(FILE)


def list_all() -> list[dict]:
    with _lock:
        items = _load()
    items.sort(key=lambda x: x.get("at", 0))
    return items


def add(pid: str, cid: str, platforms: list[str], meta: dict, at: float, source: str = "manual") -> dict:
    p = store.load(pid)
    c = store.find_clip(p, cid)
    item = {"id": uuid.uuid4().hex[:8], "project_id": pid, "clip_id": cid, "project": p["name"],
            "title": (meta.get("title") or (c or {}).get("title") or "Clip"), "platforms": platforms, "meta": meta,
            "at": float(at), "status": "scheduled", "source": source, "created": time.time(), "error": ""}
    with _lock:
        items = _load()
        # one scheduled post per clip+platform set; a new one replaces an old pending one
        items = [x for x in items if not (x["clip_id"] == cid and x["status"] == "scheduled" and set(x["platforms"]) == set(platforms))]
        items.append(item)
        _save(items)
    return item


def cancel(sid: str) -> bool:
    with _lock:
        items = _load()
        keep = [x for x in items if x["id"] != sid]
        changed = len(keep) != len(items)
        if changed:
            _save(keep)
    return changed


def update_time(sid: str, at: float) -> bool:
    with _lock:
        items = _load()
        for x in items:
            if x["id"] == sid and x["status"] == "scheduled":
                x["at"] = float(at)
                _save(items)
                return True
    return False


def clear_done() -> None:
    with _lock:
        _save([x for x in _load() if x["status"] == "scheduled"])


def _mark(sid: str, **kw) -> None:
    with _lock:
        items = _load()
        for x in items:
            if x["id"] == sid:
                x.update(kw)
        _save(items)


def _tick() -> None:
    from . import jobs
    now = time.time()
    due = [x for x in list_all() if x["status"] == "scheduled" and x["at"] <= now]
    for x in due:
        p = store.load(x["project_id"])
        c = store.find_clip(p, x["clip_id"]) if p else None
        if not c:
            _mark(x["id"], status="error", error="Clip was deleted")
            continue
        if c.get("status") != "rendered":
            if c.get("status") in ("queued", "rendering"):
                continue  # wait for the export to finish; checked again next tick
            _mark(x["id"], status="error", error="Clip isn't exported")
            continue
        _mark(x["id"], status="posting", started=now)
        j = jobs.enqueue_publish(x["project_id"], x["clip_id"], x["platforms"], x["meta"])

        def watch(job=j, sid=x["id"]):
            while job["status"] in ("queued", "running"):
                time.sleep(2)
            _mark(sid, status="done" if job["status"] == "done" else "error", error=job.get("error", ""),
                  finished=time.time())
        threading.Thread(target=watch, daemon=True).start()


def start() -> None:
    def loop():
        while True:
            try:
                _tick()
            except Exception:
                import traceback
                traceback.print_exc()
            time.sleep(30)
    threading.Thread(target=loop, daemon=True).start()


# ---------------------------------------------------------------- auto post

def next_slot(project: dict, ap: dict) -> float:
    """When the next auto post for this project should go out: the first slot after now, spaced by every_hours."""
    every = max(0.5, float(ap.get("every_hours") or 6))
    start_at = float(project.get("auto_post_start") or 0)
    n = int(project.get("auto_post_count") or 0)
    if not start_at:
        start_at = _first_slot(ap)
    at = start_at + n * every * 3600
    while at < time.time() + 60:
        at += every * 3600
    return at


def _first_slot(ap: dict) -> float:
    """Next occurrence of the preferred posting time (local), or an hour from now."""
    tod = str(ap.get("time") or "").strip()
    if tod:
        try:
            hh, mm = [int(v) for v in tod.split(":")[:2]]
            now = datetime.now()
            cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if cand <= now:
                cand += timedelta(days=1)
            return cand.timestamp()
        except Exception:
            pass
    return time.time() + 3600


def on_rendered(pid: str, cid: str) -> dict | None:
    """Called when a clip finishes exporting. Schedules it if the project auto-posts and the clip ranks high enough."""
    p = store.load(pid)
    ap = (p.get("options") or {}).get("auto_post") or {}
    if not ap.get("enabled") or not ap.get("platforms"):
        return None
    c = store.find_clip(p, cid)
    if not c or c.get("auto_posted"):
        return None
    ranked = sorted(p["clips"], key=lambda x: -(x.get("score") or 0))
    top = int(ap.get("top") or 5)
    if c not in ranked[:top]:
        return None
    at = next_slot(p, ap)
    meta = {"title": c.get("title", ""), "description": c.get("description", ""), "hashtags": c.get("hashtags") or [],
            "privacy": ap.get("privacy") or config.load()["publish"]["youtube"].get("privacy", "private")}
    item = add(pid, cid, list(ap["platforms"]), meta, at, source="auto")

    def fn(pr):
        cc = store.find_clip(pr, cid)
        if cc:
            cc["auto_posted"] = item["id"]
        pr["auto_post_start"] = pr.get("auto_post_start") or at
        pr["auto_post_count"] = int(pr.get("auto_post_count") or 0) + 1
    store.update(pid, fn)
    return item
