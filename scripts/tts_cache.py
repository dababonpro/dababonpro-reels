"""Content-hash staleness helper for cached TTS beats (inspired by AIComicBuilder staleness.ts)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def beat_hash(text: str, voice_id: str, engine: str = "", speed: float = 1.0) -> str:
    payload = f"{engine}|{voice_id}|{speed:.3f}|{text.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def load_fresh_beat(
    audio_path: Path,
    meta_path: Path,
    text: str,
    voice_id: str,
    engine: str = "",
    speed: float = 1.0,
) -> dict[str, Any] | None:
    """Return cached metadata if audio exists AND its content hash matches; otherwise None (stale)."""
    if not audio_path.exists() or not meta_path.exists():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    expected = beat_hash(text, voice_id, engine, speed)
    if meta.get("hash") != expected:
        return None
    return meta


def save_beat_meta(
    meta_path: Path,
    text: str,
    voice_id: str,
    engine: str = "",
    speed: float = 1.0,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "hash": beat_hash(text, voice_id, engine, speed),
        "engine": engine,
        "voice_id": voice_id,
        "speed": speed,
        "text": text,
    }
    if extra:
        data.update(extra)
    meta_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data
