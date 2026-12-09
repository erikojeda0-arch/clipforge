"""Connected posting accounts: as many as you want per platform.

Each account is {id, platform, label, ...}. Instagram keeps its user id and token on the record; YouTube and
TikTok keep an OAuth token file at secrets/<id>_token.json. Older single-account setups migrate on first load."""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

from . import config

FILE = config.SECRETS / "accounts.json"
_lock = threading.RLock()
PLATFORMS = ("youtube", "tiktok", "instagram")
LABELS = {"youtube": "YouTube Shorts", "tiktok": "TikTok", "instagram": "Instagram Reels"}


def token_path(acc_id: str) -> Path:
    return config.SECRETS / f"{acc_id}_token.json"


def _load() -> list[dict]:
    if FILE.exists():
        try:
            return json.loads(FILE.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def _save(items: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(items, indent=1), encoding="utf-8")


def _migrate(items: list[dict]) -> list[dict]:
    """Pick up accounts connected before multi-account existed."""
    changed = False
    cfg = config.load()["publish"]
    if not any(a["platform"] == "youtube" for a in items):
        old = config.SECRETS / "youtube_token.json"
        if old.exists():
            acc = {"id": "yt_" + uuid.uuid4().hex[:6], "platform": "youtube", "label": "YouTube", "created": time.time()}
            old.replace(token_path(acc["id"]))
            items.append(acc)
            changed = True
    if not any(a["platform"] == "tiktok" for a in items):
        old = config.SECRETS / "tiktok_token.json"
        if old.exists():
            acc = {"id": "tt_" + uuid.uuid4().hex[:6], "platform": "tiktok", "label": "TikTok", "created": time.time()}
            old.replace(token_path(acc["id"]))
            items.append(acc)
            changed = True
    if not any(a["platform"] == "instagram" for a in items):
        ig = cfg.get("instagram") or {}
        if ig.get("ig_user_id") and ig.get("access_token"):
            items.append({"id": "ig_" + uuid.uuid4().hex[:6], "platform": "instagram", "label": "Instagram",
                          "ig_user_id": ig["ig_user_id"], "access_token": ig["access_token"], "created": time.time()})
            config.save({"publish": {"instagram": {"ig_user_id": "", "access_token": ""}}})
            changed = True
    if changed:
        _save(items)
    return items


def list_all() -> list[dict]:
    with _lock:
        return _migrate(_load())


def connected(acc: dict) -> bool:
    if acc["platform"] == "instagram":
        return bool(acc.get("ig_user_id") and acc.get("access_token"))
    return token_path(acc["id"]).exists()


def public() -> list[dict]:
    out = []
    for a in list_all():
        out.append({"id": a["id"], "platform": a["platform"], "label": a.get("label") or LABELS[a["platform"]],
                    "connected": connected(a), "ig_user_id": a.get("ig_user_id", "") if a["platform"] == "instagram" else None})
    return out


def get(acc_id: str) -> dict | None:
    for a in list_all():
        if a["id"] == acc_id:
            return a
    return None


def resolve(key: str) -> dict | None:
    """An account id, or a platform name meaning 'the first connected account on that platform'."""
    if key in PLATFORMS:
        for a in list_all():
            if a["platform"] == key and connected(a):
                return a
        return None
    return get(key)


def add(platform: str, label: str, **fields) -> dict:
    if platform not in PLATFORMS:
        raise RuntimeError("Unknown platform")
    prefix = {"youtube": "yt", "tiktok": "tt", "instagram": "ig"}[platform]
    acc = {"id": f"{prefix}_{uuid.uuid4().hex[:6]}", "platform": platform,
           "label": (label or LABELS[platform]).strip()[:40], "created": time.time(), **fields}
    with _lock:
        items = _migrate(_load())
        items.append(acc)
        _save(items)
    return acc


def update(acc_id: str, **fields) -> dict | None:
    with _lock:
        items = _migrate(_load())
        for a in items:
            if a["id"] == acc_id:
                a.update({k: v for k, v in fields.items() if v is not None})
                _save(items)
                return a
    return None


def remove(acc_id: str) -> bool:
    with _lock:
        items = _migrate(_load())
        keep = [a for a in items if a["id"] != acc_id]
        if len(keep) == len(items):
            return False
        _save(keep)
    tp = token_path(acc_id)
    if tp.exists():
        tp.unlink()
    return True
