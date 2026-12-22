"""Offline end-to-end tests for the shared config-driven pipeline (tts -> mix -> render -> verify)."""

from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

import numpy as np
from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from pipeline.mix import mix_audio_manifest  # noqa: E402
from pipeline.render import render_panel_video  # noqa: E402
from pipeline.tts import synth_manifest_beats  # noqa: E402
from verify_reel import verify_mp4  # noqa: E402


def _make_tone_wav(path: Path, dur_sec: float = 1.5, freq: float = 440.0, sr: int = 48000) -> None:
    t = np.arange(int(round(dur_sec * sr))) / sr
    samples = np.sin(2.0 * np.pi * freq * t) * 0.4
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def test_pipeline_tts_dry_run_and_cache_reuse(tmp_path):
    calls: list[dict] = []

    def fake_synth(*, text, out_mp3, api_key, voice_id, model_id, voice_settings, language_code):
        calls.append({"text": text, "language_code": language_code, "stability": voice_settings.get("stability")})
        _make_tone_wav(out_mp3.with_suffix(".tmp.wav"), dur_sec=0.4, sr=16000)
        import subprocess
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(out_mp3.with_suffix(".tmp.wav")), str(out_mp3)], check=True)
        out_mp3.with_suffix(".tmp.wav").unlink()
        return 0.4, []

    manifest = {
        "tts": {
            "model_id": "eleven_v3",
            "language_code": "en",
            "pad_sec": 0.35,
            "voice_id": "voice-abc",
            "voice_settings": {"stability": 0.5, "similarity_boost": 0.8},
            "beats": [
                {"id": "b01", "text": "Oracle signed an IOU with OpenAI."},
            ],
        }
    }
    cache_dir = tmp_path / "cache"
    work_dir = tmp_path / "work"

    dry = synth_manifest_beats(manifest, work_dir, cache_dir=cache_dir, dry_run=True, synth_fn=fake_synth)
    assert dry["ok"] and dry["cache_misses"] == 1 and dry["chars_to_spend"] > 0
    assert calls == []

    first = synth_manifest_beats(manifest, work_dir, cache_dir=cache_dir, synth_fn=fake_synth)
    assert first["ok"], first["errors"]
    assert len(calls) == 1
    assert calls[0]["language_code"] == "en"
    assert "eye-oh-you" in calls[0]["text"]
    assert first["beats"][0]["tail_rms_db"] < -45.0

    # Second run hits cache at $0 spend
    second = synth_manifest_beats(manifest, work_dir, cache_dir=cache_dir, synth_fn=fake_synth)
    assert second["ok"] and second["cache_hits"] == 1 and second["chars_to_spend"] == 0
    assert len(calls) == 1

    # Low stability on eleven_v3 is rejected
    bad_manifest = json.loads(json.dumps(manifest))
    bad_manifest["tts"]["voice_settings"]["stability"] = 0.0
    bad = synth_manifest_beats(bad_manifest, work_dir, cache_dir=cache_dir, dry_run=True, synth_fn=fake_synth)
    assert not bad["ok"]
    assert any("stability" in e for e in bad["errors"])


def test_pipeline_mix_quiet_span_render_and_verify_end_to_end(tmp_path):
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    _make_tone_wav(audio_dir / "b01.wav", dur_sec=8.2, freq=330.0)

    # Two distinct synthetic panels
    p1 = tmp_path / "p1.png"
    p2 = tmp_path / "p2.png"
    Image.new("RGB", (1080, 1080), (40, 90, 150)).save(p1)
    Image.new("RGB", (1080, 1080), (160, 65, 60)).save(p2)

    manifest = {
        "mix": {
            "sample_rate": 48000,
            "duration_sec": 8.4,
            "target_lufs": -14.0,
            "target_tp": -1.5,
            "dialogue": [{"file": "b01.wav", "start": 0.0, "gain": 1.0}],
            "ambience": [{"start": 0.0, "duration": 8.4, "lo_hz": 100, "hi_hz": 380, "gain": 0.001}],
            "quiet_spans": [{"start": 3.0, "end": 5.0, "fade_in": 0.08, "fade_out": 0.08, "room_gain": 0.001}],
        },
        "render": {
            "engine": "panel",
            "aspect": "9:16",
            "fps": 12,
            "duration_sec": 8.4,
            "cover_time_sec": 1.0,
            "header": {"eyebrow": "TEST SERIES", "title": "QUIET SPAN"},
            "shots": [
                {"start": 0.0, "image": str(p1), "zoom_start": 1.0, "zoom_end": 1.15},
                {"start": 4.2, "image": str(p2), "zoom_start": 1.0, "zoom_end": 1.15, "shake": True, "badge": "LATER"},
            ],
            "captions": [
                {"start": 0.2, "end": 2.8, "speaker": "DAD", "text": "Hold my popcorn", "word_offsets": [0.0, 0.5, 1.0]},
                {"start": 5.2, "end": 8.0, "speaker": "MOM", "text": "You ate the chips", "word_offsets": [0.0, 0.4, 0.8, 1.2]},
            ],
        },
    }

    mixed_wav = tmp_path / "mix.wav"
    mix_res = mix_audio_manifest(manifest, audio_dir, mixed_wav)
    assert mixed_wav.is_file() and mix_res["quiet_spans_applied"] == 1

    # Confirm quiet_span actually attenuated RMS in 3.3s..4.7s compared to 0.5s..2.0s
    import subprocess
    f32 = np.frombuffer(
        subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-i", str(mixed_wav), "-ac", "1", "-ar", "48000", "-f", "f32le", "-"]),
        dtype="<f4",
    )
    rms_loud = float(np.sqrt(np.mean(f32[int(0.5 * 48000) : int(2.0 * 48000)] ** 2)))
    rms_quiet = float(np.sqrt(np.mean(f32[int(3.3 * 48000) : int(4.7 * 48000)] ** 2)))
    assert rms_quiet < rms_loud * 0.1

    out_mp4 = tmp_path / "scene.mp4"
    ren_res = render_panel_video(manifest, tmp_path, mixed_wav, out_mp4)
    assert out_mp4.is_file()
    assert Path(ren_res["srt_path"]).is_file()
    assert Path(ren_res["cover_path"]).is_file()

    check = verify_mp4(out_mp4, aspect="9:16", check_loudness=True)
    assert check["ok"], check["errors"]
