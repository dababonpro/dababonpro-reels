"""Multimodal cold-viewer critic using Gemini (google-genai) to inspect video + audio together."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from publish_reel import load_env

DEFAULT_CRITIC_MODEL = "gemini-2.5-flash"

CRITIC_PROMPT = """You are a skeptical cold viewer watching this video for the first time with both audio and visuals.
Inspect the ENTIRE video critically and return ONLY valid JSON matching this exact schema:
{
  "verdict": "PASS" | "NEEDS_FIX",
  "summary": "one or two plain sentences summarizing the biggest issue or why it passes",
  "card_narration_mismatches": [{"timestamp": "MM:SS", "severity": "blocking|warning", "detail": "..."}],
  "muted_comprehension_gaps": [{"timestamp": "MM:SS", "severity": "blocking|warning", "detail": "..."}],
  "continuity_breaks": [{"timestamp": "MM:SS", "severity": "blocking|warning", "detail": "..."}],
  "audio_issues": [{"timestamp": "MM:SS", "severity": "blocking|warning", "detail": "..."}],
  "pacing_issues": [{"timestamp": "MM:SS", "severity": "blocking|warning", "detail": "..."}]
}
Check specifically for:
1. Card/narration mismatches (e.g., screen shows Episode 2 or a stale headline while voice talks about Episode 3 or another topic).
2. Muted comprehension gaps (can a viewer understand the hook and physical action in seconds 0-5 and across reveals without sound?).
3. Continuity breaks (sleeves, outfits, props, crowd, lighting, or eyelines changing across adjacent shots).
4. Audio issues (mispronounced acronyms/brands like "IOU" as "E Oh Uh", accent drift, abrupt/trailing sentence cuts, jarring or synthetic SFX, unbalanced mix).
5. Pacing issues (static holds >3s, repetitive filler slides, slow warm-ups).
Mark an issue "blocking" only if a viewer would notice it as a defect or it breaks comprehension/trust. Set verdict="NEEDS_FIX" if any blocking issue exists.
"""

ISSUE_KEYS = (
    "card_narration_mismatches",
    "muted_comprehension_gaps",
    "continuity_breaks",
    "audio_issues",
    "pacing_issues",
)


def resolve_gemini_api_key(explicit_key: str | None = None, root: Path | None = None) -> str:
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API"):
        val = os.environ.get(var, "").strip()
        if val:
            return val
    env_file = (Path(root) if root is not None else Path(__file__).resolve().parents[1]) / ".env"
    if env_file.is_file():
        load_env(env_file)
        for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API"):
            val = os.environ.get(var, "").strip()
            if val:
                return val
    raise RuntimeError(
        "Missing Gemini API key. Set GEMINI_API_KEY (or GEMINI_API in dababonpro-reels/.env) before running --critic."
    )


def _extract_state_name(file_obj: Any) -> str:
    state = getattr(file_obj, "state", None)
    if state is None:
        return "ACTIVE"
    name = getattr(state, "name", None)
    if name:
        return str(name).upper()
    return str(state).upper()


def critique_video(
    mp4_path: Path,
    *,
    script_text: str | None = None,
    model: str = DEFAULT_CRITIC_MODEL,
    api_key: str | None = None,
    client: Any | None = None,
    poll_interval_sec: float = 2.0,
    timeout_sec: float = 120.0,
) -> dict:
    """Upload MP4 to Gemini, run the cold-viewer rubric, parse strict JSON, and always delete the remote file."""
    mp4_path = Path(mp4_path)
    if not mp4_path.is_file():
        raise FileNotFoundError(f"Missing video for critic: {mp4_path}")

    from google import genai
    from google.genai import types

    owned_client = client is None
    if owned_client:
        key = resolve_gemini_api_key(api_key)
        client = genai.Client(api_key=key)

    prompt = CRITIC_PROMPT
    if script_text and script_text.strip():
        prompt += "\nReference script (verify spoken delivery and on-screen cards against this):\n" + script_text.strip()[:8000]

    uploaded = None
    try:
        uploaded = client.files.upload(file=str(mp4_path))
        deadline = time.monotonic() + timeout_sec
        while True:
            state = _extract_state_name(uploaded)
            if state == "ACTIVE":
                break
            if state == "FAILED":
                raise RuntimeError(f"Gemini file processing failed for {mp4_path.name}.")
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Timed out waiting for Gemini file processing ({timeout_sec:.0f}s).")
            time.sleep(poll_interval_sec)
            uploaded = client.files.get(name=uploaded.name)

        resp = client.models.generate_content(
            model=model,
            contents=[uploaded, prompt],
            config=types.GenerateContentConfig(response_mime_type="application/json"),
        )
        raw_text = (getattr(resp, "text", None) or "").strip()
        if not raw_text:
            raise RuntimeError("Gemini critic returned an empty response.")
        parsed = json.loads(raw_text)
    finally:
        if uploaded is not None:
            try:
                client.files.delete(name=uploaded.name)
            except Exception:
                pass

    blocking_count = 0
    errors: list[str] = []
    normalized: dict[str, Any] = {
        "verdict": str(parsed.get("verdict") or "NEEDS_FIX").upper(),
        "summary": str(parsed.get("summary") or "").strip(),
    }
    for key in ISSUE_KEYS:
        items = parsed.get(key) or []
        clean_items = []
        for it in items:
            if not isinstance(it, dict):
                continue
            sev = str(it.get("severity") or "warning").lower()
            entry = {
                "timestamp": str(it.get("timestamp") or "00:00"),
                "severity": sev,
                "detail": str(it.get("detail") or "").strip(),
            }
            clean_items.append(entry)
            if sev == "blocking":
                blocking_count += 1
                errors.append(f"[{key} @ {entry['timestamp']}] {entry['detail']}")
        normalized[key] = clean_items

    normalized["blocking_count"] = blocking_count
    normalized["ok"] = normalized["verdict"] == "PASS" and blocking_count == 0
    normalized["errors"] = errors
    return normalized
