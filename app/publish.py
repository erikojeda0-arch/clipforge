"""Posting to YouTube Shorts, TikTok and Instagram Reels with your own developer apps.

Platform rules (as of late 2026):
- YouTube: uploads from an API project that hasn't passed YouTube's audit are locked to private.
- TikTok: "inbox" mode drops the video into your TikTok app to finish posting (best for personal use).
  "direct" mode posts privately until your TikTok app passes their audit.
- Instagram: needs a Professional (creator/business) account; posts publicly.
"""
from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path

import requests

from . import accounts, config, store

TOKENS = config.SECRETS


def _tok_path(name: str) -> Path:
    return TOKENS / f"{name}_token.json"


def status() -> dict:
    cfg = config.load()["publish"]
    yt_secret = config.ROOT / cfg["youtube"]["client_secret_file"]
    accs = accounts.public()
    has = lambda pl: any(a["platform"] == pl and a["connected"] for a in accs)  # noqa: E731
    return {
        "accounts": accs,
        "youtube": {"configured": yt_secret.exists(), "connected": has("youtube")},
        "tiktok": {"configured": bool(cfg["tiktok"]["client_key"] and cfg["tiktok"]["client_secret"]),
                   "connected": has("tiktok"), "mode": cfg["tiktok"]["mode"]},
        "instagram": {"configured": has("instagram"), "connected": has("instagram")},
    }


# ------------------------------------------------------------------ YouTube

YT_SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]


def youtube_connect(label: str = "YouTube") -> dict:
    """Opens the Google sign-in page in your browser (blocking until you approve). Pick the channel there."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    cfg = config.load()["publish"]["youtube"]
    secret = config.ROOT / cfg["client_secret_file"]
    if not secret.exists():
        raise RuntimeError(f"Put your Google OAuth client file at {secret}")
    flow = InstalledAppFlow.from_client_secrets_file(str(secret), YT_SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True, prompt="consent")
    acc = accounts.add("youtube", label)
    accounts.token_path(acc["id"]).write_text(creds.to_json())
    return acc


def youtube_upload(path: str, title: str, description: str, tags: list[str], privacy: str | None,
                   on_progress=None, account: dict | None = None) -> dict:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    cfg = config.load()["publish"]["youtube"]
    account = account or accounts.resolve("youtube")
    tp = accounts.token_path(account["id"]) if account else _tok_path("youtube")
    if not tp.exists():
        raise RuntimeError("YouTube not connected. Connect it in Settings.")
    creds = Credentials.from_authorized_user_file(str(tp), YT_SCOPES)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        tp.write_text(creds.to_json())
    yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
    if cfg.get("add_shorts_tag", True) and "#shorts" not in (title + description).lower():
        description = (description + "\n\n#Shorts").strip()
    body = {
        "snippet": {"title": title[:100], "description": description[:4900],
                    "tags": [t.lstrip("#") for t in tags][:15], "categoryId": str(cfg.get("category_id", "20"))},
        "status": {"privacyStatus": privacy or cfg.get("privacy", "private"), "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(path, mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media, notifySubscribers=False)
    resp = None
    while resp is None:
        st, resp = req.next_chunk()
        if st and on_progress:
            on_progress(st.progress())
    vid = resp["id"]
    return {"id": vid, "url": f"https://youtube.com/shorts/{vid}", "privacy": resp.get("status", {}).get("privacyStatus")}


# ------------------------------------------------------------------ TikTok

TT_AUTH = "https://www.tiktok.com/v2/auth/authorize/"
TT_TOKEN = "https://open.tiktokapis.com/v2/oauth/token/"
TT_API = "https://open.tiktokapis.com/v2"
_tt_state: dict = {}  # state -> label of the account being connected


def tiktok_redirect_uri() -> str:
    s = config.load()["server"]
    return f"http://localhost:{s['port']}/api/auth/tiktok/callback"


def tiktok_auth_url(label: str = "TikTok") -> str:
    cfg = config.load()["publish"]["tiktok"]
    if not cfg["client_key"]:
        raise RuntimeError("Add your TikTok client key and secret in Settings first.")
    state = secrets.token_urlsafe(16)
    _tt_state.clear()
    _tt_state[state] = label
    scope = "user.info.basic,video.upload" if cfg.get("mode") == "inbox" else "user.info.basic,video.upload,video.publish"
    from urllib.parse import urlencode
    q = urlencode({"client_key": cfg["client_key"], "scope": scope, "response_type": "code",
                   "redirect_uri": tiktok_redirect_uri(), "state": state})
    return f"{TT_AUTH}?{q}"


def tiktok_callback(code: str, state: str) -> dict:
    if not state or state not in _tt_state:
        raise RuntimeError("TikTok sign-in state mismatch - try connecting again.")
    label = _tt_state.pop(state)
    cfg = config.load()["publish"]["tiktok"]
    r = requests.post(TT_TOKEN, data={"client_key": cfg["client_key"], "client_secret": cfg["client_secret"],
                                      "code": code, "grant_type": "authorization_code",
                                      "redirect_uri": tiktok_redirect_uri()},
                      headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
    data = r.json()
    if "access_token" not in data:
        raise RuntimeError(f"TikTok token error: {data}")
    data["obtained_at"] = time.time()
    acc = accounts.add("tiktok", label)
    accounts.token_path(acc["id"]).write_text(json.dumps(data))
    return acc


def _tiktok_token(account: dict | None = None) -> str:
    account = account or accounts.resolve("tiktok")
    tp = accounts.token_path(account["id"]) if account else _tok_path("tiktok")
    if not tp.exists():
        raise RuntimeError("TikTok not connected. Connect it in Settings.")
    tok = json.loads(tp.read_text())
    if time.time() > tok.get("obtained_at", 0) + int(tok.get("expires_in", 86400)) - 300:
        cfg = config.load()["publish"]["tiktok"]
        r = requests.post(TT_TOKEN, data={"client_key": cfg["client_key"], "client_secret": cfg["client_secret"],
                                          "grant_type": "refresh_token", "refresh_token": tok["refresh_token"]},
                          headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
        new = r.json()
        if "access_token" not in new:
            raise RuntimeError(f"TikTok token refresh failed - reconnect in Settings. {new}")
        new["obtained_at"] = time.time()
        tp.write_text(json.dumps(new))
        tok = new
    return tok["access_token"]


def tiktok_upload(path: str, caption: str, on_progress=None, account: dict | None = None) -> dict:
    cfg = config.load()["publish"]["tiktok"]
    token = _tiktok_token(account)
    H = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"}
    size = os.path.getsize(path)
    if size <= 64 * 1024 * 1024:
        chunk, count = size, 1
    else:
        chunk = 10 * 1024 * 1024
        count = size // chunk
    src = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk, "total_chunk_count": count}
    if cfg.get("mode") == "direct":
        body = {"post_info": {"title": caption[:2200], "privacy_level": cfg.get("privacy_level", "SELF_ONLY"),
                              "disable_duet": False, "disable_comment": False, "disable_stitch": False},
                "source_info": src}
        url = f"{TT_API}/post/publish/video/init/"
    else:
        body = {"source_info": src}
        url = f"{TT_API}/post/publish/inbox/video/init/"
    r = requests.post(url, headers=H, json=body, timeout=60)
    d = r.json()
    if d.get("error", {}).get("code") not in (None, "ok"):
        raise RuntimeError(f"TikTok init failed: {d['error']}")
    up, pub = d["data"]["upload_url"], d["data"]["publish_id"]
    with open(path, "rb") as f:
        for i in range(count):
            a = i * chunk
            b = size - 1 if i == count - 1 else a + chunk - 1
            f.seek(a)
            data = f.read(b - a + 1)
            rr = requests.put(up, data=data, timeout=300, headers={
                "Content-Type": "video/mp4", "Content-Length": str(len(data)), "Content-Range": f"bytes {a}-{b}/{size}"})
            if rr.status_code not in (200, 201, 206):
                raise RuntimeError(f"TikTok upload chunk failed: {rr.status_code} {rr.text[:300]}")
            if on_progress:
                on_progress((i + 1) / count * 0.9)
    status = None
    for _ in range(40):
        s = requests.post(f"{TT_API}/post/publish/status/fetch/", headers=H, json={"publish_id": pub}, timeout=30).json()
        status = (s.get("data") or {}).get("status")
        if status in ("SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"):
            break
        if status == "FAILED":
            raise RuntimeError(f"TikTok processing failed: {s}")
        time.sleep(3)
    if on_progress:
        on_progress(1.0)
    note = "Open TikTok and check your inbox notification to finish posting." if cfg.get("mode") != "direct" else ""
    return {"id": pub, "status": status, "note": note}


# ------------------------------------------------------------------ Instagram

IG_AUTH = "https://www.instagram.com/oauth/authorize"
IG_TOKEN = "https://api.instagram.com/oauth/access_token"
IG_GRAPH = "https://graph.instagram.com"
_ig_state: dict = {}


def instagram_redirect_uri() -> str:
    s = config.load()["server"]
    return f"http://localhost:{s['port']}/api/auth/instagram/callback"


def instagram_auth_url(label: str = "Instagram") -> str:
    """Instagram Login (no Facebook Page needed): the Professional account signs in on instagram.com."""
    cfg = config.load()["publish"]["instagram"]
    if not cfg.get("app_id"):
        raise RuntimeError("Add your Instagram app ID and secret in Settings first.")
    state = secrets.token_urlsafe(16)
    _ig_state.clear()
    _ig_state[state] = label
    from urllib.parse import urlencode
    q = urlencode({"client_id": cfg["app_id"], "redirect_uri": instagram_redirect_uri(), "response_type": "code",
                   "scope": "instagram_business_basic,instagram_business_content_publish", "state": state,
                   "enable_fb_login": "0", "force_authentication": "1"})
    return f"{IG_AUTH}?{q}"


def instagram_callback(code: str, state: str) -> dict:
    if not state or state not in _ig_state:
        raise RuntimeError("Instagram sign-in state mismatch - try connecting again.")
    label = _ig_state.pop(state)
    cfg = config.load()["publish"]["instagram"]
    r = requests.post(IG_TOKEN, data={"client_id": cfg["app_id"], "client_secret": cfg["app_secret"],
                                      "grant_type": "authorization_code", "redirect_uri": instagram_redirect_uri(),
                                      "code": code.split("#")[0]}, timeout=30).json()
    if "access_token" not in r:
        raise RuntimeError(f"Instagram token error: {r}")
    short = r["access_token"]
    ll = requests.get(f"{IG_GRAPH}/access_token", params={"grant_type": "ig_exchange_token",
                                                          "client_secret": cfg["app_secret"], "access_token": short},
                      timeout=30).json()
    token = ll.get("access_token") or short
    me = requests.get(f"{IG_GRAPH}/{cfg.get('graph_version', 'v23.0')}/me",
                      params={"fields": "user_id,username", "access_token": token}, timeout=30).json()
    uid = str(me.get("user_id") or r.get("user_id") or "")
    if not uid:
        raise RuntimeError(f"Couldn't read the Instagram account: {me}")
    name = me.get("username") or label
    acc = accounts.add("instagram", label if label != "Instagram" else f"@{name}", ig_user_id=uid, access_token=token,
                       username=name, login="instagram", obtained_at=time.time())
    return acc


def _ig_fresh_token(account: dict) -> str:
    """Instagram Login tokens last 60 days and can be refreshed after 24h; do it when older than 30 days."""
    tok = account.get("access_token", "")
    if account.get("login") == "instagram" and time.time() - float(account.get("obtained_at") or 0) > 30 * 86400:
        r = requests.get(f"{IG_GRAPH}/refresh_access_token",
                         params={"grant_type": "ig_refresh_token", "access_token": tok}, timeout=30).json()
        if r.get("access_token"):
            tok = r["access_token"]
            accounts.update(account["id"], access_token=tok, obtained_at=time.time())
    return tok


def instagram_upload(path: str, caption: str, on_progress=None, account: dict | None = None) -> dict:
    cfg = config.load()["publish"]["instagram"]
    account = account or accounts.resolve("instagram") or {}
    uid, v = account.get("ig_user_id"), cfg.get("graph_version", "v23.0")
    token = _ig_fresh_token(account) if account else ""
    if not (uid and token):
        raise RuntimeError("Instagram not set up. Add an Instagram account in Settings.")
    host = IG_GRAPH if account.get("login") == "instagram" else "https://graph.facebook.com"
    g = f"{host}/{v}"
    r = requests.post(f"{g}/{uid}/media", data={"media_type": "REELS", "upload_type": "resumable",
                                                 "caption": caption[:2200],
                                                 "share_to_feed": "true" if cfg.get("share_to_feed", True) else "false",
                                                 "access_token": token}, timeout=60).json()
    if "id" not in r:
        raise RuntimeError(f"Instagram container failed: {r.get('error', r)}")
    cid = r["id"]
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        up = requests.post(f"https://rupload.facebook.com/ig-api-upload/{v}/{cid}", data=f, timeout=600,
                           headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size)})
    if up.status_code >= 300:
        raise RuntimeError(f"Instagram upload failed: {up.status_code} {up.text[:300]}")
    if on_progress:
        on_progress(0.6)
    for _ in range(90):
        s = requests.get(f"{g}/{cid}", params={"fields": "status_code,status", "access_token": token}, timeout=30).json()
        code = s.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram processing failed: {s.get('status')}")
        time.sleep(4)
    pub = requests.post(f"{g}/{uid}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=60).json()
    if "id" not in pub:
        raise RuntimeError(f"Instagram publish failed: {pub.get('error', pub)}")
    link = requests.get(f"{g}/{pub['id']}", params={"fields": "permalink", "access_token": token}, timeout=30).json()
    if on_progress:
        on_progress(1.0)
    return {"id": pub["id"], "url": link.get("permalink", "")}


# ------------------------------------------------------------------ dispatcher

def publish_clip(pid: str, cid: str, platforms: list[str], meta: dict, on_progress=None, log=print) -> dict:
    p = store.load(pid)
    c = store.find_clip(p, cid)
    if not c or c.get("status") != "rendered":
        raise RuntimeError("Render the clip first.")
    path = str(store.pdir(pid) / "clips" / cid / "clip.mp4")
    title = meta.get("title") or c.get("title", "")
    desc = meta.get("description") if meta.get("description") is not None else c.get("description", "")
    tags = list(meta.get("hashtags") if meta.get("hashtags") is not None else c.get("hashtags", []))
    from . import profiles
    pf = profiles.get(p.get("profile_id"))
    for t in (pf or {}).get("hashtags", "").split():  # the profile's standing hashtags
        t = t if t.startswith("#") else "#" + t
        if t.lower() not in [x.lower() for x in tags]:
            tags.append(t)
    caption = (desc + "\n\n" + " ".join(tags)).strip()
    results = {}
    n = len(platforms)
    for i, key in enumerate(platforms):
        sub = (lambda x, i=i: on_progress((i + x) / n)) if on_progress else None
        acc = accounts.resolve(key)
        name = f"{acc['label']} ({acc['platform']})" if acc and key not in accounts.PLATFORMS else key
        try:
            if not acc:
                raise RuntimeError(f"No connected {key} account. Connect one in Settings.")
            plat = acc["platform"]
            log(f"Posting to {name}...")
            if plat == "youtube":
                res = youtube_upload(path, title, (desc + "\n\n" + " ".join(tags)).strip(), tags,
                                     meta.get("privacy"), sub, account=acc)
            elif plat == "tiktok":
                res = tiktok_upload(path, (title + " " + " ".join(tags)).strip(), sub, account=acc)
            elif plat == "instagram":
                res = instagram_upload(path, caption, sub, account=acc)
            else:
                raise RuntimeError("Unknown platform")
            res["at"] = time.time()
            res["account"] = acc["label"]
            results[key] = res
            log(f"{name}: done {res.get('url') or res.get('status') or ''}")
        except Exception as e:
            results[key] = {"error": str(e), "account": acc["label"] if acc else key}
            log(f"{name}: {e}")

    def save(pr):
        cc = store.find_clip(pr, cid)
        if cc:
            cc.setdefault("posts", {}).update(results)
    store.update(pid, save)
    return results
