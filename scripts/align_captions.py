"""Align exact script words to local faster-whisper word timestamps so brand/tech spellings never drift."""

from __future__ import annotations

import difflib
import re
import subprocess
import wave
from pathlib import Path
import numpy as np
from faster_whisper import WhisperModel


def _norm(w: str) -> str:
    return re.sub(r"[^a-z0-9]", "", w.lower())


def extract_aligned_captions(
    master_wav: Path,
    scenes: list[dict],
    work_dir: Path,
    chunk_size: int = 3,
) -> list[dict]:
    """Run faster-whisper with initial_prompt=full_script, then map Whisper timings back onto exact script words."""
    full_script = " ".join(s["narration"] for s in scenes)
    script_words = [w for w in full_script.split() if w.strip()]

    wav_16k = work_dir / "master_16k_mono.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-i", str(master_wav), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_16k)],
        check=True, capture_output=True,
    )
    with wave.open(str(wav_16k), "rb") as wf:
        audio_np = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

    wmodel = WhisperModel("base.en", device="cpu", compute_type="int8")
    w_segs, _ = wmodel.transcribe(audio_np, word_timestamps=True, initial_prompt=full_script)
    asr_words = [
        {"text": w.word.strip(), "start": float(w.start), "end": float(w.end)}
        for ws in w_segs
        for w in (ws.words or [])
        if w.word.strip()
    ]
    if not asr_words:
        return []

    # Map exact script words onto Whisper timestamps via SequenceMatcher
    a_norm = [_norm(w) for w in script_words]
    b_norm = [_norm(w["text"]) for w in asr_words]
    sm = difflib.SequenceMatcher(None, a_norm, b_norm, autojunk=False)

    aligned: list[dict] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if i1 == i2:
            continue
        if tag == "equal":
            for k in range(i2 - i1):
                w = asr_words[j1 + k]
                aligned.append({"text": script_words[i1 + k].upper(), "start": round(w["start"], 3), "end": round(w["end"], 3)})
        else:
            # Interpolate exact script words cleanly across the matched Whisper span
            t_start = asr_words[j1]["start"] if j1 < len(asr_words) else (aligned[-1]["end"] if aligned else 0.0)
            t_end = asr_words[j2 - 1]["end"] if j2 > j1 else (asr_words[min(j1, len(asr_words) - 1)]["end"])
            n = i2 - i1
            step = max(0.08, (t_end - t_start) / n)
            for k in range(n):
                aligned.append({
                    "text": script_words[i1 + k].upper(),
                    "start": round(t_start + k * step, 3),
                    "end": round(t_start + (k + 1) * step, 3),
                })

    chunks = []
    for i in range(0, len(aligned), chunk_size):
        ch = aligned[i:i + chunk_size]
        if ch:
            chunks.append({
                "start": ch[0]["start"],
                "end": round(ch[-1]["end"] + 0.14, 3),
                "words": ch,
            })
    return chunks
