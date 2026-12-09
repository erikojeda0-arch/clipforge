"""Settings: defaults merged with config.yaml next to the app."""
from __future__ import annotations

import copy
import threading
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PROJECTS = DATA / "projects"
UPLOADS = DATA / "uploads"
SECRETS = ROOT / "secrets"
FONTS = ROOT / "fonts"
MODELS = ROOT / "models"
BRAND = ROOT / "brand"
CONFIG_FILE = ROOT / "config.yaml"

for _d in (DATA, PROJECTS, UPLOADS, SECRETS, MODELS, BRAND):
    _d.mkdir(parents=True, exist_ok=True)

DEFAULTS: dict = {
    "server": {"host": "127.0.0.1", "port": 8765, "open_browser": True},
    # Folders scanned for videos in the Library tab (your OBS recordings folder, etc).
    # Empty = your Windows Videos folder.
    "library_folders": [],
    "ffmpeg_path": "",
    "transcribe": {
        "model": "large-v3-turbo",   # large-v3 = slightly more accurate, slower
        "device": "auto",            # auto | cuda | cpu
        "compute_type": "auto",      # auto = float16 on GPU, int8 on CPU
        "language": None,            # None = auto-detect, or "en", "es", ...
        "batch_size": 16,
        "beam_size": 5,
    },
    "ai": {
        "backend": "auto",           # auto | claude_code (uses your Claude plan) | api (Anthropic API key)
        "claude_code_path": "",      # leave empty to find `claude` on PATH
        "claude_code_model": "opus",
        "api_model": "claude-opus-5-5",
        "anthropic_api_key": "",
        "chunk_minutes": 12,          # the AI reviews the video in sections this long (more sections = more clips)
        "overlap_minutes": 1,
        "parallel": 4,
    },
    "clips": {
        "min_seconds": 15,
        "max_seconds": 90,
        "per_hour": 12,              # how many candidates to ask for per hour of video
        "auto_render_top": 0,        # auto-render the N best clips after processing (0 = off)
        "auto_render_min_score": 70,
    },
    "render": {
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "encoder": "auto",           # auto | nvenc | x264
        "quality": 21,               # lower = better quality, bigger file (CQ for NVENC / CRF for x264)
        "loudnorm": True,
        "audio_track": 0,
        "default_layout": "auto",
        "caption_style": "mozi",
        "caption_position": "auto",  # auto | top | middle | bottom
        "hook_title": True,
        "hook_seconds": 3.0,
        "split_cam_ratio": 0.38,     # share of the frame the facecam gets in the split layout
        "facecam_preset": None,      # saved facecam rectangle [x, y, w, h] normalized 0-1
        "gameplay_center_preset": 0.5,
    },
    # Brand kit: logo stamped on every clip
    "brand": {
        "logo_file": "",             # set by uploading a logo in Settings
        "position": "top-right",     # top-left | top-right | bottom-left | bottom-right
        "size": 0.16,                # logo width as share of the clip width
        "opacity": 0.9,
    },
    # Auto B-roll: free key from pexels.com/api
    "broll": {"pexels_api_key": ""},
    # Saved presets from the setup screen (built-in ones live in presets.py)
    "presets": [],
    "profiles": [],              # channels/brands: accounts + preset + logo bundles
    "default_preset": "clip_long",
    "publish": {
        "youtube": {
            "client_secret_file": "secrets/youtube_client_secret.json",
            "privacy": "private",
            "category_id": "20",
            "add_shorts_tag": True,
        },
        "tiktok": {
            "client_key": "",
            "client_secret": "",
            "mode": "inbox",          # inbox = lands in your TikTok app to post | direct = posts (private until audited)
            "privacy_level": "SELF_ONLY",
        },
        "instagram": {
            "app_id": "",               # Meta app with "Instagram API with Instagram Login" (no Facebook Page needed)
            "app_secret": "",
            "ig_user_id": "",
            "access_token": "",
            "graph_version": "v23.0",
            "share_to_feed": True,
        },
    },
}

_lock = threading.Lock()


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    user = {}
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            user = yaml.safe_load(f) or {}
    if user and user.get("_rev", 0) < 2:  # 1.4: better clip picks need the Opus-class models
        ai = user.setdefault("ai", {}) if isinstance(user.get("ai"), dict) else user.setdefault("ai", {})
        if ai.get("claude_code_model") in (None, "sonnet", "haiku"):
            ai["claude_code_model"] = "opus"
        if str(ai.get("api_model", "")).startswith(("claude-sonnet", "claude-haiku")):
            ai["api_model"] = "claude-opus-5-5"
        if ai.get("chunk_minutes") in (None, 5):
            ai["chunk_minutes"] = 12
        user["_rev"] = 2
        save(user)
    return _deep_merge(DEFAULTS, user)


def save(new_cfg: dict) -> dict:
    """Merge new values into config.yaml and return the full config."""
    with _lock:
        current = {}
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                current = yaml.safe_load(f) or {}
        merged = _deep_merge(current, new_cfg)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            yaml.safe_dump(merged, f, sort_keys=False, allow_unicode=True)
    return load()


def public_view(cfg: dict) -> dict:
    """Config for the browser, with secrets masked."""
    c = copy.deepcopy(cfg)
    def mask(d, key):
        if d.get(key):
            d[key] = "********" + str(d[key])[-4:]
    mask(c["ai"], "anthropic_api_key")
    mask(c["publish"]["tiktok"], "client_secret")
    mask(c["publish"]["instagram"], "access_token")
    mask(c["publish"]["instagram"], "app_secret")
    mask(c.setdefault("broll", {}), "pexels_api_key")
    return c
