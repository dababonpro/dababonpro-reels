"""Cached, pronunciation-safe, silence-padded TTS synthesis driven by a JSON manifest."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from elevenlabs_tts import synth_elevenlabs_tts
from pronounce import apply_pronounce, check_script_hygiene, load_pronounce_dict, measure_tail_rms_db


def _tts_cache_hash(
    *,
    model_id: str,
    voice_id: str,
    language_code: str,
    voice_settings: dict[str, Any],
    spoken_text: str,
) -> str:
    payload = json.dumps(
        {
            "model_id": model_id,
            "voice_id": voice_id,
            "language_code": language_code,
            "voice_settings": voice_settings,
            "text": spoken_text,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def _resolve_voice_id(raw_voice: str) -> str:
    if not raw_voice:
        return os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
    if raw_voice.startswith("env:"):
        env_key = raw_voice[4:].strip()
        return os.environ.get(env_key, "").strip()
    return raw_voice.strip()


def _pad_to_wav(src_audio: Path, dest_wav: Path, pad_sec: float = 0.35) -> None:
    dest_wav.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(src_audio),
            "-af",
            f"apad=pad_dur={pad_sec:.3f}",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(dest_wav),
        ],
        check=True,
    )


def synth_manifest_beats(
    manifest: dict[str, Any],
    work_dir: Path,
    *,
    cache_dir: Path,
    dry_run: bool = False,
    api_key: str | None = None,
    synth_fn: Callable[..., tuple[float, list[dict]]] | None = None,
    max_tail_db: float = -45.0,
) -> dict[str, Any]:
    """Synthesize every beat in manifest['tts']['beats'] with caching, hygiene, and silence padding."""
    tts_cfg = manifest.get("tts") or {}
    beats = tts_cfg.get("beats") or []
    if not beats:
        return {"beats": [], "cache_hits": 0, "cache_misses": 0, "chars_to_spend": 0, "errors": []}

    pron_overrides = manifest.get("pronounce") or {}
    pron_map, _ = load_pronounce_dict(overrides=pron_overrides)
    default_model = str(tts_cfg.get("model_id") or "eleven_v3")
    default_lang = str(tts_cfg.get("language_code") or "en")
    default_pad = float(tts_cfg.get("pad_sec", 0.35))
    default_voice = str(tts_cfg.get("voice_id") or "")
    default_settings = dict(tts_cfg.get("voice_settings") or {"stability": 0.5, "similarity_boost": 0.80})
    allow_low_stability = bool(tts_cfg.get("allow_low_stability", False))

    work_dir = Path(work_dir)
    cache_dir = Path(cache_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    synth = synth_fn or synth_elevenlabs_tts
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    cache_hits = 0
    cache_misses = 0
    chars_to_spend = 0

    for idx, beat in enumerate(beats, start=1):
        beat_id = str(beat.get("id") or f"b{idx:02d}")
        raw_text = str(beat.get("text") or "").strip()
        if not raw_text:
            errors.append(f"Beat {beat_id}: empty text")
            continue

        hygiene = check_script_hygiene(raw_text, pron_overrides)
        for err in hygiene:
            errors.append(f"Beat {beat_id}: {err}")

        model_id = str(beat.get("model_id") or default_model)
        language_code = str(beat.get("language_code") or default_lang)
        voice_settings = {**default_settings, **(beat.get("voice_settings") or {})}
        if model_id == "eleven_v3" and not allow_low_stability:
            stab = float(voice_settings.get("stability", 0.5))
            if stab < 0.5:
                errors.append(
                    f"Beat {beat_id}: eleven_v3 stability={stab} < 0.5 risks accent drift "
                    "(raise to >=0.5 or set allow_low_stability=true)."
                )

        voice_id = _resolve_voice_id(str(beat.get("voice_id") or default_voice))
        spoken_text = apply_pronounce(raw_text, pron_map)
        key = _tts_cache_hash(
            model_id=model_id,
            voice_id=voice_id,
            language_code=language_code,
            voice_settings=voice_settings,
            spoken_text=spoken_text,
        )
        c_mp3 = cache_dir / f"{key}.mp3"
        c_json = cache_dir / f"{key}.json"
        raw_mp3 = work_dir / f"{beat_id}.mp3"
        pad_wav = work_dir / f"{beat_id}.wav"
        pad_sec = float(beat.get("pad_sec", default_pad))

        is_hit = c_mp3.is_file() and c_json.is_file()
        if is_hit:
            cache_hits += 1
        else:
            cache_misses += 1
            chars_to_spend += len(spoken_text)

        entry: dict[str, Any] = {
            "id": beat_id,
            "cache_key": key,
            "cached": is_hit,
            "chars": 0 if is_hit else len(spoken_text),
            "spoken_text": spoken_text,
            "wav_path": str(pad_wav),
        }

        if not dry_run and not errors:
            if is_hit:
                shutil.copy2(c_mp3, raw_mp3)
                meta = json.loads(c_json.read_text(encoding="utf-8"))
                entry["words"] = meta.get("words") or []
            else:
                dur, words = synth(
                    text=spoken_text,
                    out_mp3=raw_mp3,
                    api_key=api_key,
                    voice_id=voice_id,
                    model_id=model_id,
                    voice_settings=voice_settings,
                    language_code=language_code,
                )
                shutil.copy2(raw_mp3, c_mp3)
                meta = {
                    "key": key,
                    "model_id": model_id,
                    "voice_id": voice_id,
                    "language_code": language_code,
                    "voice_settings": voice_settings,
                    "text": spoken_text,
                    "dur": dur,
                    "words": words,
                }
                c_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")
                entry["words"] = words

            _pad_to_wav(raw_mp3, pad_wav, pad_sec=pad_sec)
            tail_db = measure_tail_rms_db(pad_wav)
            entry["tail_rms_db"] = tail_db
            if tail_db > max_tail_db:
                errors.append(f"Beat {beat_id}: tail RMS {tail_db:.1f} dB exceeds {max_tail_db:.1f} dB")

        results.append(entry)

    return {
        "ok": len(errors) == 0,
        "dry_run": dry_run,
        "beats": results,
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "chars_to_spend": chars_to_spend,
        "errors": errors,
    }
