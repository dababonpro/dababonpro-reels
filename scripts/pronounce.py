"""Shared cross-channel pronunciation dictionary, script hygiene, tail-RMS, and ASR word-diff gate."""

from __future__ import annotations

import difflib
import json
import math
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import numpy as np

DEFAULT_DICT_PATH = Path(__file__).resolve().parents[1] / "config" / "pronounce_dict.json"

_TONE_TAG_RE = re.compile(r"\[[^\]]{1,40}\]")
_TRAILING_CUT_RE = re.compile(r"(?:\.{3}|…)\s*(?:\[pause\]\s*)?$|\[pause\]\s*$", re.IGNORECASE)
_SRT_TIME_RE = re.compile(r"^\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,.]\d{3}")
_WORD_RE = re.compile(r"[a-z0-9]+")


def load_pronounce_dict(
    path: Path | None = None,
    overrides: dict[str, str] | None = None,
    *,
    allow_protected: bool = False,
) -> tuple[dict[str, str], set[str]]:
    """Load shared replacements and protected brand names, validating overrides."""
    dict_path = Path(path) if path is not None else DEFAULT_DICT_PATH
    data = json.loads(dict_path.read_text(encoding="utf-8")) if dict_path.is_file() else {}
    replacements: dict[str, str] = {str(k): str(v) for k, v in (data.get("replacements") or {}).items()}
    protected: set[str] = {str(name).strip().lower() for name in (data.get("do_not_override") or []) if str(name).strip()}

    if overrides:
        for k, v in overrides.items():
            key_s = str(k)
            if not allow_protected and key_s.strip().lower() in protected:
                raise ValueError(
                    f"Refusing phonetic override for natively pronounced brand {key_s!r} "
                    f"(listed in do_not_override in {dict_path.name})."
                )
            replacements[key_s] = str(v)
    return replacements, protected


def apply_pronounce(text: str, pronounce: dict[str, str]) -> str:
    """Apply longest-key-first pronunciation rewrites using word boundaries for alphanumeric keys."""
    out = text
    for written in sorted(pronounce, key=len, reverse=True):
        spoken = pronounce[written]
        if re.fullmatch(r"[A-Za-z0-9_]+", written):
            out = re.sub(rf"\b{re.escape(written)}\b", spoken, out)
        else:
            out = out.replace(written, spoken)
    return out


def check_script_hygiene(
    text: str,
    pronounce_overrides: dict[str, str] | None = None,
    dict_path: Path | None = None,
) -> list[str]:
    """Flag TTS-breaking script patterns (trailing ellipses / [pause], protected brand overrides)."""
    errors: list[str] = []
    if pronounce_overrides:
        try:
            load_pronounce_dict(dict_path, pronounce_overrides)
        except ValueError as exc:
            errors.append(str(exc))

    for idx, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        if _TRAILING_CUT_RE.search(stripped):
            errors.append(
                f"Line {idx} ends with trailing ellipsis or [pause] ({stripped[-40:]!r}); "
                "use a clean declarative period and FFmpeg apad=pad_dur=0.35 instead."
            )
    return errors


def load_script_text(path: Path) -> tuple[str, dict[str, str]]:
    """Load spoken text (and optional pronounce dict) from .json, .srt, .txt, or .md."""
    p = Path(path)
    raw = p.read_text(encoding="utf-8")
    if p.suffix.lower() == ".json":
        data = json.loads(raw)
        beats = data.get("beats") or []
        parts = [str(b.get("text") or b.get("say") or "").strip() for b in beats if isinstance(b, dict)]
        pron = {str(k): str(v) for k, v in (data.get("pronounce") or {}).items()}
        return "\n".join(part for part in parts if part), pron
    if p.suffix.lower() == ".srt":
        lines = []
        for line in raw.splitlines():
            s = line.strip()
            if not s or s.isdigit() or _SRT_TIME_RE.match(s):
                continue
            lines.append(s)
        return "\n".join(lines), {}
    return raw.strip(), {}


def measure_tail_rms_db(audio_path: Path, tail_sec: float = 0.15) -> float:
    """Measure RMS level (dBFS) over the final tail_sec seconds of any ffmpeg-readable media file."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(audio_path),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    if samples.size == 0:
        return -120.0
    n_tail = max(1, int(tail_sec * 16000))
    tail = samples[-n_tail:]
    rms = float(np.sqrt(np.mean(tail * tail)))
    return round(20.0 * math.log10(max(rms, 1e-6)), 2)


def _collapse_spaced_letters(tokens: list[str]) -> list[str]:
    """Collapse sequences like ['a', 'p', 'i'] -> ['api'] for fair ASR diffing."""
    out: list[str] = []
    i = 0
    while i < len(tokens):
        if len(tokens[i]) == 1 and tokens[i].isalpha():
            j = i
            while j < len(tokens) and len(tokens[j]) == 1 and tokens[j].isalpha():
                j += 1
            if j - i >= 2:
                out.append("".join(tokens[i:j]))
                i = j
                continue
        out.append(tokens[i])
        i += 1
    return out


def normalize_for_asr_diff(text: str, pronounce: dict[str, str] | None = None) -> list[str]:
    """Normalize written or spoken text so valid phonetic forms match the script cleanly."""
    cleaned = _TONE_TAG_RE.sub(" ", text).lower()
    if pronounce:
        # Fold phonetic spellings back to their written canonical token so diffs stay honest.
        for written, spoken in sorted(pronounce.items(), key=lambda kv: len(kv[1]), reverse=True):
            sp_low = spoken.lower().strip()
            wr_low = written.lower().strip()
            if sp_low and sp_low != wr_low:
                cleaned = re.sub(rf"(?<!\w){re.escape(sp_low)}(?!\w)", wr_low, cleaned)
    # Common phonetic fallbacks even when no custom override is passed.
    for sp_form, canon in (
        ("eye oh yous", "ious"),
        ("eye-oh-yous", "ious"),
        ("eye oh you", "iou"),
        ("eye-oh-you", "iou"),
        ("en-scale", "nscale"),
        ("en scale", "nscale"),
    ):
        cleaned = cleaned.replace(sp_form, canon)
    tokens = _WORD_RE.findall(cleaned)
    return _collapse_spaced_letters(tokens)


def compute_word_diff(
    expected_text: str,
    heard_text: str,
    pronounce: dict[str, str] | None = None,
) -> dict:
    """Compute word error rate and concrete mismatch spans between script and ASR transcript."""
    exp_toks = normalize_for_asr_diff(expected_text, pronounce)
    hrd_toks = normalize_for_asr_diff(heard_text, pronounce)
    sm = difflib.SequenceMatcher(None, exp_toks, hrd_toks, autojunk=False)
    mismatches: list[dict] = []
    edits = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        edits += max(i2 - i1, j2 - j1)
        mismatches.append({
            "op": tag,
            "expected": " ".join(exp_toks[i1:i2]),
            "heard": " ".join(hrd_toks[j1:j2]),
        })
    denom = max(1, len(exp_toks))
    return {
        "wer": round(edits / denom, 4),
        "expected_words": len(exp_toks),
        "heard_words": len(hrd_toks),
        "mismatches": mismatches,
    }


def transcribe_audio_faster_whisper(
    audio_path: Path,
    model_name: str = "base.en",
    initial_prompt: str | None = None,
) -> str:
    """Transcribe audio with local faster-whisper using an ffmpeg pipe (no temp files)."""
    from faster_whisper import WhisperModel

    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(audio_path),
            "-ar",
            "16000",
            "-ac",
            "1",
            "-f",
            "s16le",
            "-",
        ],
        capture_output=True,
        check=True,
    )
    audio_np = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(audio_np, word_timestamps=False, initial_prompt=initial_prompt or None)
    return " ".join(seg.text.strip() for seg in segments if seg.text.strip())


def run_tts_gate(
    audio_path: Path,
    expected_text: str | None = None,
    *,
    max_tail_db: float = -45.0,
    max_wer: float = 0.18,
    whisper_model: str = "base.en",
    pronounce_overrides: dict[str, str] | None = None,
    dict_path: Path | None = None,
    transcribe_fn: Callable[[Path], str] | None = None,
) -> dict:
    """Run tail-RMS, script hygiene, and optional faster-whisper word-diff checks."""
    errors: list[str] = []
    tail_db = measure_tail_rms_db(audio_path)
    if tail_db > max_tail_db:
        errors.append(
            f"Tail RMS {tail_db:.1f} dBFS exceeds {max_tail_db:.1f} dBFS "
            "(audio may end abruptly; pad with apad=pad_dur=0.35)."
        )

    wer: float | None = None
    mismatches: list[dict] = []
    heard: str | None = None

    if expected_text is not None and expected_text.strip():
        hygiene_errors = check_script_hygiene(expected_text, pronounce_overrides, dict_path)
        errors.extend(hygiene_errors)

        pron_map, _ = load_pronounce_dict(dict_path, pronounce_overrides, allow_protected=True)
        if transcribe_fn is None:
            heard = transcribe_audio_faster_whisper(audio_path, model_name=whisper_model)
        else:
            heard = transcribe_fn(audio_path)
        diff = compute_word_diff(expected_text, heard, pron_map)
        wer = diff["wer"]
        mismatches = diff["mismatches"]
        if wer > max_wer:
            preview = "; ".join(f"{m['expected']!r} -> {m['heard']!r}" for m in mismatches[:5])
            errors.append(f"ASR word-error rate {wer:.1%} exceeds {max_wer:.1%}: {preview}")

    return {
        "ok": len(errors) == 0,
        "tail_rms_db": tail_db,
        "wer": wer,
        "mismatches": mismatches,
        "heard_preview": (heard[:240] if heard else None),
        "errors": errors,
    }
