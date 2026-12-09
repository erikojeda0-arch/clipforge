"""Vision: face detection, auto layout detection, facecam finding, face tracks per clip."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import config
from .ffmpeg_utils import NO_WINDOW, ffmpeg_bin, hw_decode_args

AW = 768  # analysis width
_detector = None


def detector(w: int, h: int):
    global _detector
    model = str(config.MODELS / "face_detection_yunet_2023mar.onnx")
    if _detector is None:
        _detector = cv2.FaceDetectorYN.create(model, "", (w, h), 0.6, 0.3, 50)
    _detector.setInputSize((w, h))
    return _detector


def detect_faces(frame: np.ndarray) -> list[dict]:
    """Faces as normalized dicts: x,y,w,h (box), cx,cy, mouth (x1,y1,x2,y2 px), score."""
    h, w = frame.shape[:2]
    _, faces = detector(w, h).detect(frame)
    out = []
    if faces is None:
        return out
    for f in faces:
        x, y, fw, fh = [float(v) for v in f[:4]]
        if fw < 8 or fh < 8:
            continue
        rmx, rmy, lmx, lmy = [float(v) for v in f[10:14]]
        out.append({"x": x / w, "y": y / h, "w": fw / w, "h": fh / h,
                    "cx": (x + fw / 2) / w, "cy": (y + fh / 2) / h,
                    "mouth": (rmx, rmy, lmx, lmy), "score": float(f[14])})
    return out


def _frame_at(src: str, t: float, src_w: int, src_h: int) -> np.ndarray | None:
    ah = int(round(AW * src_h / src_w / 2) * 2)
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", src, "-frames:v", "1",
           "-vf", f"scale={AW}:{ah}", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"]
    p = subprocess.run(cmd, capture_output=True, creationflags=NO_WINDOW, timeout=60)
    if len(p.stdout) < AW * ah * 3:
        return None
    return np.frombuffer(p.stdout[:AW * ah * 3], np.uint8).reshape(ah, AW, 3).copy()


def frames_between(src: str, start: float, dur: float, fps: float, src_w: int, src_h: int):
    """Yield (t_rel, frame) at `fps` for a clip range, decoded and downscaled by ffmpeg."""
    ah = int(round(AW * src_h / src_w / 2) * 2)
    size = AW * ah * 3
    cmd = [ffmpeg_bin(), "-hide_banner", "-loglevel", "error", *hw_decode_args(), "-ss", f"{start:.3f}", "-t",
           f"{dur:.3f}", "-i", src, "-vf", f"fps={fps},scale={AW}:{ah}", "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    i = 0
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield i / fps, np.frombuffer(buf, np.uint8).reshape(ah, AW, 3)
            i += 1
    finally:
        proc.stdout.close()
        proc.wait()


# ---------------------------------------------------------------- whole-video analysis

def analyze_video(src: str, meta: dict, n: int = 36, log=print, start: float = 0.0, end: float | None = None) -> dict:
    """Sample frames across the video (or a range), guess the layout and the facecam rectangle."""
    W, H = meta["width"], meta["height"]
    end = meta["duration"] if end is None else end
    span = max(0.5, end - start)
    n = max(8, min(n, int(span / 1.5)))
    times = [start + span * (i + 0.5) / n for i in range(n)]
    samples, frames = [], []
    for t in times:
        fr = _frame_at(src, t, W, H)
        if fr is None:
            continue
        frames.append(fr)
        samples.append(detect_faces(fr))
    if not samples:
        return {"layout": "gameplay", "facecam_rect": None, "confidence": 0}
    nf = len(samples)
    with_face = sum(1 for s in samples if s) / nf
    multi = sum(1 for s in samples if len([f for f in s if f["h"] > 0.12]) >= 2) / nf
    sizes = [max(f["h"] for f in s) for s in samples if s]
    centers = np.array([[max(s, key=lambda f: f["h"])["cx"], max(s, key=lambda f: f["h"])["cy"]] for s in samples if s]) if sizes else np.zeros((0, 2))
    med_size = float(np.median(sizes)) if sizes else 0
    spread = float(np.mean(np.std(centers, axis=0))) if len(centers) > 2 else 1.0
    vertical = H > W
    result = {"face_ratio": round(with_face, 2), "multi_ratio": round(multi, 2), "median_face_h": round(med_size, 3),
              "spread": round(spread, 3), "facecam_rect": None}
    if with_face < 0.3:
        layout = "gameplay"
    elif multi >= 0.35:
        layout = "podcast"
    elif med_size < 0.22 and spread < 0.06 and not vertical:
        layout = "facecam"
    else:
        layout = "track"
    result["layout"] = layout
    if layout == "facecam":
        result["facecam_rect"] = guess_facecam_rect(frames, samples)
    log(f"Auto layout: {layout} (faces in {with_face:.0%} of frames, face size {med_size:.2f}, spread {spread:.3f})")
    return result


def guess_facecam_rect(frames: list[np.ndarray], samples: list[list[dict]]) -> list[float]:
    """Find the webcam overlay box. Uses persistent edges (overlay borders) when present,
    otherwise expands around the face cluster. Returns normalized [x, y, w, h]."""
    h, w = frames[0].shape[:2]
    faces = [max(s, key=lambda f: f["h"]) for s in samples if s]
    fcx = float(np.median([f["cx"] for f in faces])) * w
    fcy = float(np.median([f["cy"] for f in faces])) * h
    fh = float(np.median([f["h"] for f in faces])) * h
    # fallback box: webcam is usually 16:9 with the face ~ 1/3 of its height
    bh = min(h, fh * 3.0)
    bw = min(w, bh * 16 / 9)
    x0, y0 = fcx - bw / 2, fcy - bh * 0.45
    fallback = [x0, y0, bw, bh]
    # persistent edges
    acc = np.zeros((h, w), np.float32)
    for fr in frames:
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        acc += (cv2.Canny(g, 60, 160) > 0).astype(np.float32)
    P = acc / len(frames)
    P = cv2.dilate(P, np.ones((3, 3), np.uint8))
    strong = (P > 0.7).astype(np.float32)
    span_y = (int(max(0, fcy - fh)), int(min(h, fcy + fh)))
    span_x = (int(max(0, fcx - fh)), int(min(w, fcx + fh)))
    min_off = fh * 0.8

    def find(axis, direction):
        if axis == "x":
            col = strong[span_y[0]:span_y[1], :].mean(axis=0)
            rng = range(int(fcx - min_off), -1, -1) if direction < 0 else range(int(fcx + min_off), w)
        else:
            col = strong[:, span_x[0]:span_x[1]].mean(axis=1)
            rng = range(int(fcy - min_off), -1, -1) if direction < 0 else range(int(fcy + min_off), h)
        for i in rng:
            if 0 <= i < len(col) and col[i] > 0.75:
                return i
        return None

    L, R, T, B = find("x", -1), find("x", 1), find("y", -1), find("y", 1)
    # frame edges count as borders when the cam is in a corner
    if L is None and fcx - fallback[2] / 2 < w * 0.05:
        L = 0
    if R is None and fcx + fallback[2] / 2 > w * 0.95:
        R = w
    if T is None and fcy - fallback[3] / 2 < h * 0.05:
        T = 0
    if B is None and fcy + fallback[3] / 2 > h * 0.95:
        B = h
    box = list(fallback)
    if L is not None and R is not None and (R - L) > fh * 1.5 and (R - L) < w * 0.7:
        box[0], box[2] = L, R - L
    if T is not None and B is not None and (B - T) > fh * 1.5 and (B - T) < h * 0.8:
        box[1], box[3] = T, B - T
    x, y, bw, bh = box
    x, y = max(0, x), max(0, y)
    bw, bh = min(bw, w - x), min(bh, h - y)
    return [round(x / w, 4), round(y / h, 4), round(bw / w, 4), round(bh / h, 4)]


# ---------------------------------------------------------------- per-clip tracking

@dataclass
class Track:
    id: int
    pts: list = field(default_factory=list)  # (t, face)
    last_t: float = -1
    last_patch: np.ndarray | None = None
    activity: list = field(default_factory=list)  # (t, motion)


def _mouth_patch(gray: np.ndarray, f: dict) -> np.ndarray | None:
    rmx, rmy, lmx, lmy = f["mouth"]
    mw = max(4.0, abs(lmx - rmx))
    cx, cy = (rmx + lmx) / 2, (rmy + lmy) / 2
    x1, x2 = int(cx - mw * 0.9), int(cx + mw * 0.9)
    y1, y2 = int(cy - mw * 0.45), int(cy + mw * 0.65)
    h, w = gray.shape
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if x2 - x1 < 4 or y2 - y1 < 4:
        return None
    p = cv2.resize(gray[y1:y2, x1:x2], (32, 20), interpolation=cv2.INTER_AREA).astype(np.float32)
    return (p - p.mean()) / (p.std() + 1e-3)


def track_faces(src: str, start: float, dur: float, meta: dict, fps: float = 8.0) -> dict:
    tracks: list[Track] = []
    n = 0
    times = []
    for t, fr in frames_between(src, start, dur, fps, meta["width"], meta["height"]):
        n += 1
        times.append(t)
        gray = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        faces = [f for f in detect_faces(fr) if f["h"] > 0.05]
        used = set()
        for f in sorted(faces, key=lambda f: -f["h"]):
            best, bd = None, 1e9
            for tr in tracks:
                if tr.id in used or t - tr.last_t > 2.0:
                    continue
                lf = tr.pts[-1][1]
                d = abs(lf["cx"] - f["cx"]) + abs(lf["cy"] - f["cy"])
                if d < max(0.12, lf["w"] * 1.2) and d < bd:
                    best, bd = tr, d
            if best is None:
                best = Track(id=len(tracks))
                tracks.append(best)
            used.add(best.id)
            patch = _mouth_patch(gray, f)
            if patch is not None and best.last_patch is not None and t - best.last_t < 0.5:
                best.activity.append((t, float(np.mean(np.abs(patch - best.last_patch)))))
            best.last_patch = patch
            best.pts.append((t, f))
            best.last_t = t
    out = []
    for tr in tracks:
        if not tr.pts:
            continue
        out.append({"id": tr.id, "presence": len(tr.pts) / max(1, n),
                    "size": float(np.median([p[1]["h"] for p in tr.pts])),
                    "cx": float(np.median([p[1]["cx"] for p in tr.pts])),
                    "cy": float(np.median([p[1]["cy"] for p in tr.pts])),
                    "w": float(np.median([p[1]["w"] for p in tr.pts])),
                    "pts": [(round(t, 3), round(f["cx"], 4), round(f["cy"], 4), round(f["h"], 4)) for t, f in tr.pts],
                    "activity": [(round(t, 3), round(a, 4)) for t, a in tr.activity]})
    return {"fps": fps, "frames": n, "duration": dur, "tracks": out}


# ---------------------------------------------------------------- camera paths

def _smooth_path(times: np.ndarray, xs: np.ndarray, out_t: np.ndarray, deadzone: float, max_speed: float) -> np.ndarray:
    """Cinematic follow: hold still inside a dead zone, then ease toward the subject with capped speed."""
    target = np.interp(out_t, times, xs)
    # median filter target to kill detector jitter
    k = 7
    padded = np.pad(target, (k // 2, k // 2), mode="edge")
    target = np.array([np.median(padded[i:i + k]) for i in range(len(target))])
    cam = np.empty_like(target)
    cam[0] = target[0]
    vel = 0.0
    dt = float(out_t[1] - out_t[0]) if len(out_t) > 1 else 1 / 30
    for i in range(1, len(target)):
        err = target[i] - cam[i - 1]
        if abs(err) <= deadzone:
            desired = 0.0
        else:
            desired = (err - np.sign(err) * deadzone) * 4.0  # proportional follow
        desired = float(np.clip(desired, -max_speed, max_speed))
        vel = vel + (desired - vel) * 0.25  # ease in/out
        cam[i] = cam[i - 1] + vel * dt
    return cam


def follow_path(trk: dict, W: int, H: int, crop_w: int, out_fps: float) -> list[tuple[float, int]]:
    """Single subject: follow the most prominent face. Returns [(t, crop_x_px)]."""
    dur = trk["duration"]
    out_t = np.arange(0, dur, 1 / out_fps)
    if len(out_t) == 0:
        out_t = np.array([0.0])
    cands = [t for t in trk["tracks"] if t["presence"] > 0.15]
    if not cands:
        return [(0.0, int((W - crop_w) / 2))]
    main = max(cands, key=lambda t: t["presence"] * t["size"])
    times = np.array([p[0] for p in main["pts"]])
    xs = np.array([p[1] * W for p in main["pts"]])
    if len(times) == 1:
        times, xs = np.array([0.0, dur]), np.array([xs[0], xs[0]])
    cam = _smooth_path(times, xs, out_t, deadzone=crop_w * 0.12, max_speed=W * 0.6)
    xs_px = np.clip(cam - crop_w / 2, 0, W - crop_w)
    return [(float(t), int(round(x))) for t, x in zip(out_t, xs_px)]


def speaker_shots(trk: dict, W: int, crop_w: int, words: list[dict] | None = None,
                  min_shot: float = 2.0) -> tuple[list[tuple[float, int]], list[dict]]:
    """Podcast: cut to whoever is talking (mouth motion). Returns step keyframes [(t, x)] and speakers."""
    dur = trk["duration"]
    speakers = [t for t in trk["tracks"] if t["presence"] > 0.25]
    speakers.sort(key=lambda t: t["cx"])
    if not speakers:
        return [(0.0, int((W - crop_w) / 2))], []
    if len(speakers) == 1:
        x = int(np.clip(speakers[0]["cx"] * W - crop_w / 2, 0, W - crop_w))
        return [(0.0, x)], speakers
    bins = np.arange(0, dur + 1e-6, 1.0)
    act = np.zeros((len(speakers), len(bins)))
    for i, sp in enumerate(speakers):
        for t, a in sp["activity"]:
            b = min(len(bins) - 1, int(t))
            act[i, b] += a
        # normalize per speaker so a naturally "moving" face doesn't always win
        m = np.median(act[i][act[i] > 0]) if np.any(act[i] > 0) else 1.0
        act[i] /= (m + 1e-6)
    talking = np.ones(len(bins), bool)
    if words:
        talking[:] = False
        for w in words:
            for b in range(int(w["s"]), min(len(bins), int(w["e"]) + 1)):
                if 0 <= b < len(bins):
                    talking[b] = True
    choice = np.zeros(len(bins), int)
    cur = 0
    for b in range(len(bins)):
        col = act[:, b]
        if talking[b] and col.max() > 0:
            order = np.argsort(col)[::-1]
            if col[order[0]] > 1.15 * (col[order[1]] if len(order) > 1 else 0):
                cur = int(order[0])
        choice[b] = cur
    # debounce: merge shots shorter than min_shot into the previous shot
    shots = []
    for b, c in enumerate(choice):
        if not shots or shots[-1][1] != c:
            shots.append([float(bins[b]), int(c)])
    merged = []
    for i, (t, c) in enumerate(shots):
        nxt = shots[i + 1][0] if i + 1 < len(shots) else dur
        if merged and (nxt - t) < min_shot:
            continue
        if merged and merged[-1][1] == c:
            continue
        merged.append([t, c])
    if merged:
        merged[0][0] = 0.0
    keys = []
    for t, c in merged:
        x = int(np.clip(speakers[c]["cx"] * W - crop_w / 2, 0, W - crop_w))
        keys.append((t, x))
    return keys, speakers
