"""Loudness analysis: finds hype moments (yelling, big reactions, explosions)."""
from __future__ import annotations

import wave

import numpy as np


def loudness_profile(wav_path: str, window: float = 0.5, offset: float = 0.0) -> dict:
    """RMS level in dBFS per window plus a 'hype' flag where it jumps well above the local baseline."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n = int(sr * window)
        levels = []
        while True:
            raw = wf.readframes(n)
            if not raw:
                break
            a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(a * a))) if a.size else 0.0
            levels.append(20 * np.log10(rms + 1e-6))
    db = np.array(levels, dtype=np.float32)
    if db.size == 0:
        return {"window": window, "offset": offset, "db": [], "hype": []}
    # local baseline = rolling median over ~60s
    k = max(1, int(60 / window))
    pad = np.pad(db, (k // 2, k // 2), mode="edge")
    # rolling median via strided percentile on a decimated grid (fast enough for multi-hour VODs)
    step = max(1, k // 8)
    centers = np.arange(0, db.size, step)
    med = np.array([np.median(pad[c:c + k]) for c in centers], dtype=np.float32)
    baseline = np.interp(np.arange(db.size), centers, med)
    hype = (db > baseline + 9.0) & (db > -28.0)
    return {"window": window, "offset": offset, "db": [round(float(x), 1) for x in db], "hype": hype.astype(int).tolist()}


def hype_in_range(profile: dict, start: float, end: float) -> int:
    """Number of hype windows between start and end."""
    if not profile or not profile.get("hype"):
        return 0
    w = profile["window"]
    off = float(profile.get("offset", 0.0))
    a, b = max(0, int((start - off) / w)), max(0, int((end - off) / w) + 1)
    return int(sum(profile["hype"][a:b]))
