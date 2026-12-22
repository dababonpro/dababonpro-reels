"""Unified config-driven runner: tts -> mix -> render -> verify."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pipeline.mix import mix_audio_manifest
from pipeline.render import render_panel_video, render_remotion_video
from pipeline.tts import synth_manifest_beats
from verify_reel import verify_mp4


def run_manifest(
    manifest_path: Path,
    *,
    stages: list[str],
    dry_run: bool = False,
    out_mp4: Path | None = None,
    check_loudness: bool = False,
    check_visual: bool = False,
    check_tts: bool = False,
    run_critic: bool = False,
) -> dict[str, Any]:
    manifest_path = Path(manifest_path).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    base_dir = manifest_path.parent
    repo_root = Path(__file__).resolve().parents[1]

    meta = manifest.get("meta") or {}
    slug = str(meta.get("id") or manifest_path.stem)
    work_dir = Path(meta.get("work_dir") or (base_dir / f"work_{slug}"))
    if not work_dir.is_absolute():
        work_dir = base_dir / work_dir
    cache_dir = Path(meta.get("tts_cache_dir") or (repo_root / "private" / "tts_cache"))
    if not cache_dir.is_absolute():
        cache_dir = repo_root / cache_dir
    audio_wav = work_dir / f"{slug}.wav"
    final_mp4 = Path(out_mp4) if out_mp4 is not None else Path(meta.get("out_mp4") or (work_dir / f"{slug}.mp4"))
    if not final_mp4.is_absolute():
        final_mp4 = base_dir / final_mp4

    summary: dict[str, Any] = {"manifest": str(manifest_path), "stages": {}, "ok": True}

    if "tts" in stages:
        res = synth_manifest_beats(manifest, work_dir / "audio", cache_dir=cache_dir, dry_run=dry_run)
        summary["stages"]["tts"] = res
        if not res["ok"]:
            summary["ok"] = False
            return summary

    if dry_run:
        return summary

    if "mix" in stages:
        audio_dir = Path(manifest.get("mix", {}).get("audio_dir") or (work_dir / "audio"))
        if not audio_dir.is_absolute():
            audio_dir = base_dir / audio_dir
        res = mix_audio_manifest(manifest, audio_dir, audio_wav)
        summary["stages"]["mix"] = res

    if "render" in stages:
        engine = str((manifest.get("render") or {}).get("engine") or "panel")
        if engine == "remotion":
            res = render_remotion_video(manifest, base_dir, final_mp4)
        else:
            res = render_panel_video(manifest, base_dir, audio_wav, final_mp4)
        summary["stages"]["render"] = res

    if "verify" in stages:
        v_cfg = manifest.get("verify") or {}
        res = verify_mp4(
            final_mp4,
            min_dur=float(v_cfg.get("min_dur", 8.0)),
            max_dur=float(v_cfg["max_dur"]) if v_cfg.get("max_dur") is not None else None,
            check_loudness=check_loudness or bool(v_cfg.get("check_loudness", True)),
            aspect=str(v_cfg.get("aspect") or (manifest.get("render") or {}).get("aspect") or "auto"),
            check_visual=check_visual or bool(v_cfg.get("check_visual", False)),
            max_static_sec=float(v_cfg.get("max_static_sec", 3.0)),
            end_screen_sec=float(v_cfg.get("end_screen_sec", 0.0)),
            contact_sheet_path=work_dir / f"{slug}_contact_sheet.png" if (check_visual or v_cfg.get("check_visual")) else None,
            check_tts=check_tts or bool(v_cfg.get("check_tts", False)),
            script_path=Path(v_cfg["script"]) if v_cfg.get("script") else None,
            run_critic=run_critic or bool(v_cfg.get("run_critic", False)),
        )
        summary["stages"]["verify"] = res
        if not res["ok"]:
            summary["ok"] = False

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a config-driven video manifest (tts, mix, render, verify).")
    parser.add_argument("manifest", type=Path, help="Path to episode/scene manifest JSON")
    parser.add_argument("--stages", default="tts,mix,render,verify", help="Comma-separated stages")
    parser.add_argument("--dry-run", action="store_true", help="Check TTS cache/hygiene without spending credits or rendering")
    parser.add_argument("--out", type=Path, default=None, help="Override output MP4 path")
    parser.add_argument("--check-loudness", action="store_true")
    parser.add_argument("--check-visual", action="store_true")
    parser.add_argument("--check-tts", action="store_true")
    parser.add_argument("--critic", action="store_true")
    args = parser.parse_args()

    stages = [s.strip() for s in args.stages.split(",") if s.strip()]
    summary = run_manifest(
        args.manifest,
        stages=stages,
        dry_run=args.dry_run,
        out_mp4=args.out,
        check_loudness=args.check_loudness,
        check_visual=args.check_visual,
        check_tts=args.check_tts,
        run_critic=args.critic,
    )
    print(json.dumps(summary, indent=2))
    sys.exit(0 if summary["ok"] else 1)


if __name__ == "__main__":
    main()
