"""Zero-dependency HeyGen standalone Text-to-Speech client for custom My Voices."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

HEYGEN_VOICE_DAD = "c84b15481f464905b467437ba9813c8d"   # DababonPro
HEYGEN_VOICE_MOM = "aa1583ec07c9497f9f54c7a5be179db7"   # Recel Samson


def synth_heygen_tts(
    text: str,
    out_path: Path,
    api_key: str,
    voice_id: str,
    language: str = "en",
    speed: float = 1.0,
) -> dict:
    """Synthesize speech using HeyGen standalone TTS (tries v1/audio/text_to_speech, then v3/models/audio/tts)."""
    endpoints = [
        (
            "https://api.heygen.com/v1/audio/text_to_speech",
            {"text": text, "voice_id": voice_id, "speed": speed},
        ),
        (
            "https://api.heygen.com/v3/models/audio/tts",
            {"language": language, "text": text, "voice_id": voice_id},
        ),
    ]
    last_err = None
    res = None
    used_ep = None
    for url, payload in endpoints:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "X-Api-Key": api_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                if "audio/" in ctype or "octet-stream" in ctype:
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_bytes(raw)
                    return {"endpoint": url, "saved": str(out_path), "bytes": len(raw)}
                res = json.loads(raw.decode("utf-8"))
                used_ep = url
                break
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            last_err = f"{url} -> HTTP {exc.code}: {err_body}"
            continue

    if res is None:
        raise RuntimeError(f"HeyGen TTS failed. Last error: {last_err}")

    data = res.get("data") or res
    audio_url = data.get("audio_url") or data.get("url") or (data.get("output") or {}).get("audio_url")
    if not audio_url:
        raise RuntimeError(f"Unexpected HeyGen TTS response from {used_ep}: {json.dumps(res)[:500]}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(audio_url, out_path)
    raw_ts = data.get("word_timestamps") or []
    words = [
        {"text": w["word"], "start": float(w["start"]), "end": float(w["end"])}
        for w in raw_ts
        if w.get("word") not in ("<start>", "<end>", "", None)
    ]
    return {
        "endpoint": used_ep,
        "saved": str(out_path),
        "audio_url": audio_url,
        "duration": float(data.get("duration") or 0.0),
        "words": words,
    }


if __name__ == "__main__":
    ROOT = Path(r"C:\Github_Personal\dababonpro-reels")
    OUT = ROOT / "out" / "tts_ab_test"
    env = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")

    key = env["HEYGEN_API_KEY"]
    dad_line = (
        "Alright son, shoes on! We're leaving on time! "
        "Wait—did she just say five minutes? "
        "Oh no, five minutes usually means I have enough time to build a website and make friends with a spider."
    )
    mom_line = "Almost done! Give me five minutes! Okay, I'm ready! Why aren't you guys in the car yet?!"

    r1 = synth_heygen_tts(dad_line, OUT / "heygen_dad_dababonpro.wav", key, HEYGEN_VOICE_DAD)
    print("DAD:", json.dumps(r1, indent=2), flush=True)
    r2 = synth_heygen_tts(mom_line, OUT / "heygen_mom_recel.wav", key, HEYGEN_VOICE_MOM)
    print("MOM:", json.dumps(r2, indent=2), flush=True)
