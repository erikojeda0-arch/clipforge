"""Speech to text with word timestamps (faster-whisper, GPU when available)."""
from __future__ import annotations

import json
import os
import site
import sys
from pathlib import Path

from . import config

_dll_done = False


def _setup_cuda_dlls() -> None:
    """On Windows, make the pip-installed cuBLAS/cuDNN DLLs visible to CTranslate2."""
    global _dll_done
    if _dll_done or os.name != "nt":
        return
    _dll_done = True
    roots = set()
    try:
        roots.update(site.getsitepackages())
    except Exception:
        pass
    roots.add(str(Path(sys.prefix) / "Lib" / "site-packages"))
    found = []
    for r in roots:
        nv = Path(r) / "nvidia"
        if not nv.is_dir():
            continue
        for sub in nv.iterdir():
            b = sub / "bin"
            if b.is_dir():
                found.append(str(b))
    for p in found:
        try:
            os.add_dll_directory(p)
        except Exception:
            pass
    if found:
        os.environ["PATH"] = os.pathsep.join(found + [os.environ.get("PATH", "")])


def cuda_available() -> bool:
    _setup_cuda_dlls()
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def _load_model(name: str, device: str, compute_type: str):
    from faster_whisper import WhisperModel
    extra = {"cpu_threads": max(1, (os.cpu_count() or 4))} if device == "cpu" else {}
    return WhisperModel(name, device=device, compute_type=compute_type,
                        download_root=str(config.MODELS / "whisper"), **extra)


def transcribe(audio_path: str | Path, out_json: str | Path, duration: float, on_progress=None, log=print,
               language: str | None = None, offset: float = 0.0) -> dict:
    cfg = dict(config.load()["transcribe"])
    if language:
        cfg["language"] = language
    _setup_cuda_dlls()
    want = cfg.get("device", "auto")
    device = "cuda" if (want == "cuda" or (want == "auto" and cuda_available())) else "cpu"
    attempts = [device] if device == "cpu" else ["cuda", "cpu"]
    last_err = None
    for dev in attempts:
        ct = cfg.get("compute_type", "auto")
        if ct == "auto":
            ct = "float16" if dev == "cuda" else "int8"
        try:
            log(f"Loading Whisper {cfg['model']} on {dev} ({ct})")
            result = _run(audio_path, duration, cfg, dev, ct, on_progress, log)
            if offset:
                for seg in result["segments"]:
                    seg["start"] = round(seg["start"] + offset, 3)
                    seg["end"] = round(seg["end"] + offset, 3)
                    for w in seg["words"]:
                        w["s"] = round(w["s"] + offset, 3)
                        w["e"] = round(w["e"] + offset, 3)
            result["offset"] = offset
            with open(out_json, "w", encoding="utf-8") as f:
                json.dump(result, f, ensure_ascii=False)
            return result
        except Exception as e:  # GPU libs missing, out of memory, etc.
            last_err = e
            log(f"Transcription on {dev} failed: {e}")
            if dev == "cuda":
                log("Falling back to CPU (slower). Delete the .venv folder and start ClipForge again to fix GPU support.")
    raise RuntimeError(f"Transcription failed: {last_err}")


def load_wav(path) -> "np.ndarray":
    """16 kHz mono WAV -> float32 array. We hand Whisper the samples directly so it never
    calls PyAV's decoder (newer PyAV versions broke faster-whisper's decode_audio)."""
    import wave
    import numpy as np
    with wave.open(str(path), "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2 or wf.getframerate() != 16000:
            raise RuntimeError("Unexpected audio format from ffmpeg")
        n = wf.getnframes()
        out = np.empty(n, dtype=np.float32)
        pos, step = 0, 16000 * 60
        while pos < n:
            chunk = np.frombuffer(wf.readframes(step), dtype=np.int16)
            if chunk.size == 0:
                break
            out[pos:pos + chunk.size] = chunk.astype(np.float32) / 32768.0
            pos += chunk.size
    return out[:pos]


def _run(audio_path, duration, cfg, device, compute_type, on_progress, log) -> dict:
    audio = load_wav(audio_path)
    model = _load_model(cfg["model"], device, compute_type)
    lang = cfg.get("language") or None
    common = dict(language=lang, word_timestamps=True, vad_filter=True, beam_size=int(cfg.get("beam_size", 5)))
    try:
        from faster_whisper import BatchedInferencePipeline
        pipe = BatchedInferencePipeline(model=model)
        segments, info = pipe.transcribe(audio, batch_size=int(cfg.get("batch_size", 16)), **common)
    except Exception as e:
        log(f"Batched mode unavailable ({e}); using standard mode")
        segments, info = model.transcribe(audio, condition_on_previous_text=False, **common)

    out = {"language": info.language, "duration": duration, "segments": []}
    for seg in segments:
        words = []
        for w in (seg.words or []):
            txt = (w.word or "").strip()
            if not txt:
                continue
            words.append({"w": txt, "s": round(float(w.start), 3), "e": round(float(w.end), 3),
                          "p": round(float(getattr(w, "probability", 1.0)), 3)})
        text = (seg.text or "").strip()
        if not text:
            continue
        out["segments"].append({"start": round(float(seg.start), 3), "end": round(float(seg.end), 3),
                                "text": text, "words": words})
        if on_progress and duration > 0:
            on_progress(min(1.0, float(seg.end) / duration))
    out["segments"].sort(key=lambda s: s["start"])
    log(f"Transcribed {len(out['segments'])} segments, language={out['language']}")
    return out


def all_words(transcript: dict) -> list[dict]:
    words = []
    for seg in transcript.get("segments", []):
        if seg.get("words"):
            words.extend(seg["words"])
        else:  # no word timing: spread evenly
            toks = seg["text"].split()
            if not toks:
                continue
            step = (seg["end"] - seg["start"]) / len(toks)
            for i, t in enumerate(toks):
                words.append({"w": t, "s": seg["start"] + i * step, "e": seg["start"] + (i + 1) * step, "p": 1.0})
    words.sort(key=lambda w: w["s"])
    return words
