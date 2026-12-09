"""Profiles: one per channel or brand (Gaming, Sports...). A profile bundles the accounts it posts to, a default
preset, its own logo and auto-post defaults, so a project picks a profile and everything else follows."""
from __future__ import annotations

import uuid
from pathlib import Path

from . import config


def _all() -> list[dict]:
    return [p for p in (config.load().get("profiles") or []) if isinstance(p, dict) and p.get("id")]


def logo_path(pid: str) -> Path:
    return config.BRAND / f"profile_{pid}.png"


def _public(p: dict) -> dict:
    return {**p, "has_logo": logo_path(p["id"]).exists()}


def list_all() -> list[dict]:
    return [_public(p) for p in _all()]


def get(pid: str | None) -> dict | None:
    for p in _all():
        if p["id"] == pid:
            return _public(p)
    return None


def _clean(data: dict, base: dict | None = None) -> dict:
    p = dict(base or {})
    if "name" in data:
        p["name"] = str(data.get("name") or "").strip()[:40] or p.get("name") or "Profile"
    if "accounts" in data:
        p["accounts"] = [str(a) for a in (data.get("accounts") or []) if str(a).strip()][:12]
    if "preset_id" in data:
        p["preset_id"] = str(data.get("preset_id") or "")
    if "hashtags" in data:
        p["hashtags"] = str(data.get("hashtags") or "").strip()[:300]
    if "auto_post" in data and isinstance(data.get("auto_post"), dict):
        ap = data["auto_post"]
        p["auto_post"] = {"enabled": bool(ap.get("enabled")), "top": max(1, min(60, int(ap.get("top") or 5))),
                          "every_hours": max(0.5, min(168, float(ap.get("every_hours") or 6))),
                          "time": str(ap.get("time") or "")[:5],
                          "privacy": ap.get("privacy") if ap.get("privacy") in ("private", "unlisted", "public") else "public"}
    p.setdefault("accounts", [])
    p.setdefault("preset_id", "")
    p.setdefault("hashtags", "")
    p.setdefault("auto_post", {"enabled": True, "top": 5, "every_hours": 6, "time": "", "privacy": "public"})
    return p


def add(data: dict) -> dict:
    p = _clean(data)
    p["id"] = "pf_" + uuid.uuid4().hex[:6]
    config.save({"profiles": _all() + [p]})
    return _public(p)


def update(pid: str, data: dict) -> dict | None:
    items = _all()
    for i, p in enumerate(items):
        if p["id"] == pid:
            items[i] = {**_clean(data, p), "id": pid}
            config.save({"profiles": items})
            return _public(items[i])
    return None


def remove(pid: str) -> bool:
    items = _all()
    keep = [p for p in items if p["id"] != pid]
    if len(keep) == len(items):
        return False
    config.save({"profiles": keep})
    lp = logo_path(pid)
    if lp.exists():
        lp.unlink()
    return True


def logo_for_project(project: dict) -> Path | None:
    """The profile's logo when the project has one, otherwise the global brand logo."""
    pf = get(project.get("profile_id"))
    if pf and pf["has_logo"]:
        return logo_path(pf["id"])
    brand = config.load().get("brand") or {}
    if brand.get("logo_file"):
        f = config.ROOT / brand["logo_file"]
        if f.exists():
            return f
    return None
