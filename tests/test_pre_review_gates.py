"""Offline tests for pronounce.py, visual_gate.py, video_critic.py, and upgraded verify_reel.py."""

from __future__ import annotations

import json
import subprocess
import sys
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pronounce  # noqa: E402
import verify_reel  # noqa: E402
import video_critic  # noqa: E402
import visual_gate  # noqa: E402


def _write_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> None:
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _make_synthetic_mp4(
    out_path: Path,
    *,
    width: int = 1920,
    height: int = 1080,
    fps: int = 10,
    static_sec: float = 4.0,
    anim_sec: float = 4.5,
    flash_black_at_sec: float | None = None,
) -> Path:
    total = int(round((static_sec + anim_sec) * fps))
    static_n = int(round(static_sec * fps))
    cmd = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
        "-f", "lavfi", "-i", f"sine=frequency=440:duration={static_sec + anim_sec:.2f}",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", str(out_path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    # Create a tiny frame template and upsample quickly via numpy repeat/broadcast
    for i in range(total):
        t = i / fps
        if flash_black_at_sec is not None and abs(t - flash_black_at_sec) < (0.6 / fps):
            frame = np.zeros((height, width, 3), dtype=np.uint8)
        elif i < static_n:
            frame = np.full((height, width, 3), (40, 80, 120), dtype=np.uint8)
            frame[100:300, 100:300] = (220, 190, 60)
        else:
            phase = int(((i - static_n) * 40) % max(1, width - 260))
            frame = np.full((height, width, 3), (30, 50, 90), dtype=np.uint8)
            frame[200:500, phase : phase + 240] = (230, 90, 70)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    assert proc.wait() == 0
    return out_path


def test_pronounce_longest_first_and_protected_brands():
    pron, protected = pronounce.load_pronounce_dict()
    assert "nvidia" in protected
    text = "The IOUs and IOU depend on APIs, an API, and Nvidia in 2026."
    spoken = pronounce.apply_pronounce(text, pron)
    assert "eye-oh-yous" in spoken
    assert "eye-oh-you" in spoken
    assert "A P Is" in spoken
    assert "A P I" in spoken
    assert "Nvidia" in spoken
    assert "twenty twenty-six" in spoken

    with pytest.raises(ValueError, match="Nvidia"):
        pronounce.load_pronounce_dict(overrides={"Nvidia": "En-vid-ia"})


def test_script_hygiene_flags_trailing_ellipsis_and_pause():
    errs = pronounce.check_script_hygiene("This ends cleanly.\nThis trails off...\nAnd this too [pause]")
    assert len(errs) == 2
    assert any("Line 2" in e for e in errs)
    assert any("Line 3" in e for e in errs)


def test_tts_gate_catches_iou_mismatch_and_loud_tail(tmp_path):
    sr = 16000
    # Loud tail (no silence pad)
    loud = np.sin(2 * np.pi * 440 * np.arange(sr) / sr) * 0.5
    loud_wav = tmp_path / "loud.wav"
    _write_wav(loud_wav, loud, sr)
    bad = pronounce.run_tts_gate(
        loud_wav,
        expected_text="Oracle holds an IOU from OpenAI.",
        transcribe_fn=lambda _: "Oracle holds an e oh uh from Open A I.",
    )
    assert not bad["ok"]
    assert bad["tail_rms_db"] > -45.0
    assert any("Tail RMS" in e for e in bad["errors"])
    assert any("word-error rate" in e for e in bad["errors"])

    # Clean padded tail + phonetic match
    clean = np.concatenate([loud[: int(sr * 0.6)], np.zeros(int(sr * 0.4))])
    clean_wav = tmp_path / "clean.wav"
    _write_wav(clean_wav, clean, sr)
    good = pronounce.run_tts_gate(
        clean_wav,
        expected_text="Oracle holds an IOU from OpenAI.",
        transcribe_fn=lambda _: "Oracle holds an eye-oh-you from Open A. I.",
    )
    assert good["ok"], good["errors"]
    assert good["tail_rms_db"] < -45.0
    assert good["wer"] == 0.0


def test_visual_gate_detects_static_hold_and_contact_sheet_flash(tmp_path):
    mp4 = _make_synthetic_mp4(tmp_path / "anim_static.mp4", width=1920, height=1080, static_sec=4.0, anim_sec=4.5, flash_black_at_sec=6.0)
    holds = visual_gate.detect_static_holds(mp4, max_static_sec=3.0)
    assert not holds["ok"]
    assert holds["max_hold_sec"] >= 3.5

    sheet_path = tmp_path / "sheet.png"
    sheet = visual_gate.build_contact_sheet(mp4, sheet_path, max_frames=12)
    assert sheet_path.is_file()
    with Image.open(sheet_path) as im:
        assert im.width > 400 and im.height > 200
    assert sheet["frame_count"] >= 4

    # Intentional end-screen hold ignored when end_screen_sec covers the tail freeze
    tail_freeze = _make_synthetic_mp4(tmp_path / "tail.mp4", width=1920, height=1080, static_sec=0.5, anim_sec=4.0)
    ok_holds = visual_gate.detect_static_holds(tail_freeze, max_static_sec=3.0, end_screen_sec=1.0)
    assert ok_holds["ok"]


def test_video_critic_parses_blocking_issues_and_always_deletes_remote_file(tmp_path):
    fake_mp4 = tmp_path / "fake.mp4"
    fake_mp4.write_bytes(b"mp4")

    uploaded_obj = SimpleNamespace(name="files/abc123", state=SimpleNamespace(name="PROCESSING"))
    active_obj = SimpleNamespace(name="files/abc123", state=SimpleNamespace(name="ACTIVE"))
    payload = {
        "verdict": "NEEDS_FIX",
        "summary": "Beat 45 card disagrees with narration.",
        "card_narration_mismatches": [{"timestamp": "08:38", "severity": "blocking", "detail": "Shows EP 2 while saying Episode 3."}],
        "muted_comprehension_gaps": [],
        "continuity_breaks": [{"timestamp": "00:08", "severity": "warning", "detail": "Minor sleeve shift."}],
        "audio_issues": [],
        "pacing_issues": [],
    }

    mock_client = Mock()
    mock_client.files.upload.return_value = uploaded_obj
    mock_client.files.get.return_value = active_obj
    mock_client.models.generate_content.return_value = SimpleNamespace(text=json.dumps(payload))

    res = video_critic.critique_video(fake_mp4, client=mock_client, poll_interval_sec=0.01)
    assert not res["ok"]
    assert res["blocking_count"] == 1
    assert any("EP 2" in e for e in res["errors"])
    mock_client.files.delete.assert_called_once_with(name="files/abc123")

    # Even if generate_content raises, remote file must be deleted.
    mock_client.reset_mock()
    mock_client.files.upload.return_value = active_obj
    mock_client.models.generate_content.side_effect = RuntimeError("boom")
    with pytest.raises(RuntimeError, match="boom"):
        video_critic.critique_video(fake_mp4, client=mock_client, poll_interval_sec=0.01)
    mock_client.files.delete.assert_called_once_with(name="files/abc123")


def test_verify_reel_supports_16x9_and_auto_aspect_and_tts_cli(tmp_path):
    mp4_16x9 = _make_synthetic_mp4(tmp_path / "wide.mp4", width=1920, height=1080, static_sec=0.2, anim_sec=8.2)
    res_auto = verify_reel.verify_mp4(mp4_16x9, aspect="auto", check_loudness=True, check_visual=True)
    assert res_auto["ok"], res_auto["errors"]
    assert res_auto["aspect"] == "16:9"
    assert res_auto["resolution"] == "1920x1080"

    res_wrong = verify_reel.verify_mp4(mp4_16x9, aspect="9:16")
    assert not res_wrong["ok"]
    assert any("9:16" in e for e in res_wrong["errors"])

    # Standalone --tts-audio CLI check (tail silence only, no whisper load)
    sr = 16000
    clean_wav = tmp_path / "beat.wav"
    _write_wav(clean_wav, np.zeros(sr // 2), sr)
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "verify_reel.py"), "--tts-audio", str(clean_wav)],
        capture_output=True, text=True, check=True,
    )
    out = json.loads(proc.stdout)
    assert out["ok"] is True
    assert out["tail_rms_db"] < -45.0
