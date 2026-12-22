"""Declarative multi-track audio mixer replacing per-cut scene*_mix.py scripts."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal
from scipy.io import wavfile


def _decode_mono_f32(path: Path, sr: int, *, speed: float = 1.0, pitch_ratio: float = 1.0, highpass_hz: float = 90.0) -> np.ndarray:
    filters = [f"aresample={sr}"]
    if highpass_hz > 0:
        filters.append(f"highpass=f={highpass_hz:.1f}")
    if abs(pitch_ratio - 1.0) > 1e-4:
        pitched_sr = int(round(sr * pitch_ratio))
        inv = 1.0 / pitch_ratio
        filters.append(f"asetrate={pitched_sr},aresample={sr},atempo={inv:.6f}")
    if abs(speed - 1.0) > 1e-4:
        filters.append(f"atempo={speed:.4f}")
    raw = subprocess.check_output([
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-af",
        ",".join(filters),
        "-ar",
        str(sr),
        "-ac",
        "1",
        "-f",
        "f32le",
        "-",
    ])
    return np.frombuffer(raw, dtype="<f4").astype(np.float64)


def _band_noise(n: int, sr: int, lo_hz: float, hi_hz: float, rng: np.random.Generator) -> np.ndarray:
    if n <= 0:
        return np.zeros(0, dtype=np.float64)
    nyq = sr * 0.49
    lo = max(20.0, min(lo_hz, nyq - 10.0))
    hi = max(lo + 10.0, min(hi_hz, nyq))
    sos = signal.butter(2, [lo, hi], fs=sr, btype="bandpass", output="sos")
    y = signal.sosfilt(sos, rng.standard_normal(n))
    std = float(y.std())
    return y / std if std > 1e-9 else y


def _place(bus: np.ndarray, start_sec: float, sr: int, x: np.ndarray, pan: float = 0.0) -> None:
    if x.size == 0:
        return
    i0 = max(0, int(round(start_sec * sr)))
    if i0 >= bus.shape[0]:
        return
    seg = x[: bus.shape[0] - i0]
    p = max(-1.0, min(1.0, pan))
    gains = np.sqrt([1.0 - p, 1.0 + p])
    bus[i0 : i0 + seg.size] += seg[:, None] * gains


def mix_audio_manifest(manifest: dict[str, Any], audio_dir: Path, out_wav: Path) -> dict[str, Any]:
    """Mix dialogue, ambience, and quiet_spans with 2-pass FFmpeg loudnorm."""
    cfg = manifest.get("mix") or {}
    sr = int(cfg.get("sample_rate", 48000))
    dur_sec = float(cfg.get("duration_sec", 0.0))
    if dur_sec <= 0:
        raise ValueError("mix.duration_sec must be > 0")
    target_lufs = float(cfg.get("target_lufs", -14.0))
    target_tp = float(cfg.get("target_tp", -1.5))
    target_lra = float(cfg.get("target_lra", 9.0))
    rng = np.random.default_rng(int(cfg.get("seed", 42)))

    n_total = int(round(dur_sec * sr))
    bus = np.zeros((n_total, 2), dtype=np.float64)
    audio_dir = Path(audio_dir)

    # 1. Dialogue clips
    placed_clips = 0
    for clip in cfg.get("dialogue") or []:
        clip_path = Path(clip["file"])
        if not clip_path.is_absolute():
            clip_path = audio_dir / clip_path
        x = _decode_mono_f32(
            clip_path,
            sr,
            speed=float(clip.get("speed", 1.0)),
            pitch_ratio=float(clip.get("pitch_ratio", 1.0)),
            highpass_hz=float(clip.get("highpass_hz", 90.0)),
        )
        if clip.get("trim_sec") is not None:
            x = x[: int(round(float(clip["trim_sec"]) * sr))]
        fade_n = min(len(x), int(round(float(clip.get("fade_out_sec", 0.015)) * sr)))
        if fade_n > 1:
            x = x.copy()
            x[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
        if clip.get("normalize", True) and x.size > 0:
            peak = float(np.max(np.abs(x)))
            if peak > 1e-6:
                x = 0.48 * np.tanh((x / max(peak, 1e-4)) * 0.85)
        gain = float(clip.get("gain", 1.0))
        pan = float(clip.get("pan", 0.0))
        _place(bus, float(clip.get("start", 0.0)), sr, x * gain, pan=pan)
        placed_clips += 1

    # 2. Ambience beds
    for amb in cfg.get("ambience") or []:
        start = float(amb.get("start", 0.0))
        a_dur = float(amb.get("duration", dur_sec - start))
        n = int(round(max(0.0, a_dur) * sr))
        lo = float(amb.get("lo_hz", 100.0))
        hi = float(amb.get("hi_hz", 420.0))
        gain = float(amb.get("gain", 0.002))
        pan = float(amb.get("pan", 0.0))
        bed = _band_noise(n, sr, lo, hi, rng) * gain
        _place(bus, start, sr, bed, pan=pan)

    # 3. Declarative quiet_spans (replaces one-off scripts like scene31_v5_quiet.py)
    quiet_applied = 0
    for span in cfg.get("quiet_spans") or []:
        i0 = max(0, int(round(float(span["start"]) * sr)))
        i1 = min(n_total, int(round(float(span["end"]) * sr)))
        if i1 <= i0:
            continue
        n = i1 - i0
        room_gain = float(span.get("room_gain", 0.0018))
        room = np.stack([
            _band_noise(n, sr, 100.0, 380.0, rng),
            _band_noise(n, sr, 100.0, 380.0, rng),
        ], axis=-1) * room_gain
        w = np.ones(n, dtype=np.float64)
        fi = min(n // 2, int(round(float(span.get("fade_in", 0.075)) * sr)))
        fo = min(n // 2, int(round(float(span.get("fade_out", 0.095)) * sr)))
        if fi > 1:
            w[:fi] = np.sin(np.linspace(0.0, np.pi / 2.0, fi)) ** 2
        if fo > 1:
            w[-fo:] = np.cos(np.linspace(0.0, np.pi / 2.0, fo)) ** 2
        bus[i0:i1] = bus[i0:i1] * (1.0 - w[:, None]) + room * w[:, None]
        quiet_applied += 1

    # Edge fades to prevent clicks
    edge_in = min(n_total, int(round(0.01 * sr)))
    edge_out = min(n_total, int(round(0.08 * sr)))
    if edge_in > 1:
        bus[:edge_in] *= np.linspace(0.0, 1.0, edge_in)[:, None]
    if edge_out > 1:
        bus[-edge_out:] *= np.linspace(1.0, 0.0, edge_out)[:, None]

    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    raw_wav = out_wav.with_name(out_wav.stem + "_raw.wav")
    wavfile.write(raw_wav, sr, bus.astype(np.float32))

    # 2-pass loudnorm (atomic rename)
    tmp_wav = out_wav.with_name(out_wav.stem + ".tmp.wav")
    try:
        norm = f"loudnorm=I={target_lufs:.1f}:TP={target_tp:.1f}:LRA={target_lra:.1f}"
        pass1 = subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-y", "-i", str(raw_wav), "-af", f"{norm}:print_format=json", "-f", "null", "-"],
            capture_output=True,
            text=True,
            check=True,
        )
        txt = pass1.stderr
        m = json.loads(txt[txt.rindex("{") : txt.rindex("}") + 1])
        measured = (
            f"{norm}:measured_I={m['input_i']}:measured_TP={m['input_tp']}"
            f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}"
            f":offset={m['target_offset']}:linear=true"
        )
        subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw_wav),
             "-af", measured, "-ar", str(sr), "-c:a", "pcm_s24le", str(tmp_wav)],
            check=True,
        )
        tmp_wav.replace(out_wav)
    finally:
        if raw_wav.exists():
            raw_wav.unlink()
        if tmp_wav.exists():
            tmp_wav.unlink()

    return {
        "out_wav": str(out_wav),
        "duration_sec": dur_sec,
        "dialogue_clips": placed_clips,
        "quiet_spans_applied": quiet_applied,
        "target_lufs": target_lufs,
    }
