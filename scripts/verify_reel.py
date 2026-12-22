"""Pre-review verifier for 9:16 and 16:9 MP4 files plus pre-render TTS audio gating."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from pronounce import load_script_text, run_tts_gate
from video_critic import DEFAULT_CRITIC_MODEL, critique_video
from visual_gate import build_contact_sheet, detect_static_holds


def run_cmd(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True)


def measure_loudness(mp4_path: Path) -> tuple[float | None, float | None]:
    """Measure integrated LUFS and true peak (dBTP) using ffmpeg loudnorm analysis."""
    proc = run_cmd([
        "ffmpeg", "-i", str(mp4_path),
        "-af", "loudnorm=I=-14:TP=-1:LRA=11:print_format=json",
        "-f", "null", "-",
    ])
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr, re.DOTALL)
    if not m:
        return None, None
    data = json.loads(m.group(0))
    lufs = float(data["input_i"]) if data.get("input_i") is not None else None
    tp = float(data["input_tp"]) if data.get("input_tp") is not None else None
    return lufs, tp


def _check_resolution(w: int, h: int, aspect: str) -> tuple[str | None, str | None]:
    if aspect == "9:16":
        if (w, h) != (1080, 1920):
            return None, f"Expected 1080x1920 (9:16), got {w}x{h}"
        return "9:16", None
    if aspect == "16:9":
        if (w, h) != (1920, 1080):
            return None, f"Expected 1920x1080 (16:9), got {w}x{h}"
        return "16:9", None
    if (w, h) == (1080, 1920):
        return "9:16", None
    if (w, h) == (1920, 1080):
        return "16:9", None
    return None, f"Expected 1080x1920 (9:16) or 1920x1080 (16:9), got {w}x{h}"


def _default_max_dur(aspect_used: str | None) -> float:
    if aspect_used == "16:9":
        return 3600.0
    if aspect_used == "9:16":
        return 180.0
    return 90.0


def verify_mp4(
    mp4_path: Path,
    min_dur: float = 8.0,
    max_dur: float | None = None,
    check_loudness: bool = False,
    aspect: str = "auto",
    check_visual: bool = False,
    max_static_sec: float = 3.0,
    end_screen_sec: float = 0.0,
    contact_sheet_path: Path | None = None,
    check_tts: bool = False,
    script_path: Path | None = None,
    max_tail_db: float = -45.0,
    max_wer: float = 0.18,
    run_critic: bool = False,
    critic_model: str = DEFAULT_CRITIC_MODEL,
) -> dict:
    mp4_path = Path(mp4_path)
    if not mp4_path.exists():
        raise FileNotFoundError(f"Missing video: {mp4_path}")

    probe = run_cmd([
        "ffprobe", "-v", "error", "-show_streams", "-show_format",
        "-of", "json", str(mp4_path),
    ])
    if probe.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {probe.stderr}")

    info = json.loads(probe.stdout)
    streams = info.get("streams", [])
    v_streams = [s for s in streams if s.get("codec_type") == "video"]
    a_streams = [s for s in streams if s.get("codec_type") == "audio"]

    errors: list[str] = []
    detected_aspect: str | None = None
    resolution: str | None = None

    if not v_streams:
        errors.append("No video stream found")
    else:
        vs = v_streams[0]
        w, h = int(vs.get("width", 0)), int(vs.get("height", 0))
        resolution = f"{w}x{h}"
        detected_aspect, res_err = _check_resolution(w, h, aspect)
        if res_err:
            errors.append(res_err)
        if vs.get("codec_name") != "h264":
            errors.append(f"Expected h264 codec, got {vs.get('codec_name')}")
        if vs.get("pix_fmt") != "yuv420p":
            errors.append(f"Expected yuv420p pixel format, got {vs.get('pix_fmt')}")

    dur = float(info.get("format", {}).get("duration", 0))
    eff_max_dur = max_dur if max_dur is not None else (
        90.0 if aspect == "9:16" else _default_max_dur(detected_aspect)
    )
    if not (min_dur <= dur <= eff_max_dur):
        errors.append(f"Duration {dur:.1f}s outside [{min_dur}, {eff_max_dur}]s")

    mean_vol = None
    integrated_lufs = None
    true_peak_dbtp = None
    if not a_streams:
        errors.append("No audio stream found (silent video)")
    else:
        vol = run_cmd([
            "ffmpeg", "-i", str(mp4_path), "-af", "volumedetect", "-f", "null", "-",
        ])
        m = re.search(r"mean_volume:\s*([-\d.]+)\s*dB", vol.stderr)
        if m:
            mean_vol = float(m.group(1))
            if mean_vol < -60.0:
                errors.append(f"Audio stream is effectively silent ({mean_vol} dB)")
        integrated_lufs, true_peak_dbtp = measure_loudness(mp4_path)
        if check_loudness:
            if integrated_lufs is None or true_peak_dbtp is None:
                errors.append("Could not measure integrated LUFS or true peak")
            else:
                if not (-15.5 <= integrated_lufs <= -12.5):
                    errors.append(f"Integrated loudness {integrated_lufs:.2f} LUFS outside [-15.5, -12.5]")
                if true_peak_dbtp > -1.0:
                    errors.append(f"True peak {true_peak_dbtp:.2f} dBTP exceeds -1.0 dBTP")

    script_text: str | None = None
    pronounce_overrides: dict[str, str] | None = None
    if script_path is not None:
        script_text, pronounce_overrides = load_script_text(Path(script_path))

    tts_result: dict | None = None
    if check_tts and a_streams:
        tts_result = run_tts_gate(
            mp4_path,
            expected_text=script_text,
            max_tail_db=max_tail_db,
            max_wer=max_wer,
            pronounce_overrides=pronounce_overrides,
        )
        errors.extend(tts_result["errors"])

    visual_result: dict | None = None
    if check_visual and v_streams:
        holds_res = detect_static_holds(
            mp4_path,
            max_static_sec=max_static_sec,
            end_screen_sec=end_screen_sec,
        )
        errors.extend(holds_res["errors"])
        visual_result = {"static_holds": holds_res}
        if contact_sheet_path is not None:
            sheet_res = build_contact_sheet(mp4_path, Path(contact_sheet_path))
            errors.extend(sheet_res["errors"])
            visual_result["contact_sheet"] = sheet_res
    elif contact_sheet_path is not None and v_streams:
        sheet_res = build_contact_sheet(mp4_path, Path(contact_sheet_path))
        errors.extend(sheet_res["errors"])
        visual_result = {"contact_sheet": sheet_res}

    critic_result: dict | None = None
    if run_critic and v_streams:
        critic_result = critique_video(mp4_path, script_text=script_text, model=critic_model)
        errors.extend(critic_result["errors"])

    result: dict = {
        "file": str(mp4_path),
        "ok": len(errors) == 0,
        "aspect": detected_aspect or aspect,
        "resolution": resolution,
        "duration": round(dur, 2),
        "mean_volume_db": mean_vol,
        "integrated_lufs": round(integrated_lufs, 2) if integrated_lufs is not None else None,
        "true_peak_dbtp": round(true_peak_dbtp, 2) if true_peak_dbtp is not None else None,
        "errors": errors,
    }
    if tts_result is not None:
        result["tts_gate"] = tts_result
    if visual_result is not None:
        result["visual_gate"] = visual_result
    if critic_result is not None:
        result["critic"] = critic_result
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Pre-review verifier for 9:16 and 16:9 videos plus TTS audio.")
    parser.add_argument("videos", nargs="*", help="MP4 file paths or globs")
    parser.add_argument("--aspect", default="auto", choices=["auto", "9:16", "16:9"])
    parser.add_argument("--min-dur", type=float, default=8.0)
    parser.add_argument("--max-dur", type=float, default=None)
    parser.add_argument("--check-loudness", action="store_true", help="Enforce -14 LUFS (+/-1.5) and <= -1.0 dBTP")
    parser.add_argument("--check-visual", action="store_true", help="Run static-hold detection (>3s) and flash checks")
    parser.add_argument("--max-static-sec", type=float, default=3.0)
    parser.add_argument("--end-screen-sec", type=float, default=0.0, help="Ignore static hold in final N seconds")
    parser.add_argument("--contact-sheet", type=Path, default=None, help="Output PNG path for scene-boundary contact sheet")
    parser.add_argument("--check-tts", action="store_true", help="Run tail-RMS and optional faster-whisper ASR word-diff gate")
    parser.add_argument("--tts-audio", type=Path, default=None, help="Standalone pre-render audio file (.mp3/.wav) to gate at $0 render cost")
    parser.add_argument("--script", type=Path, default=None, help="Script file (.json/.srt/.txt/.md) for TTS diff and critic")
    parser.add_argument("--max-tail-db", type=float, default=-45.0)
    parser.add_argument("--max-wer", type=float, default=0.18)
    parser.add_argument("--critic", action="store_true", help="Run Gemini multimodal cold-viewer critic")
    parser.add_argument("--critic-model", default=DEFAULT_CRITIC_MODEL)
    parser.add_argument("--all-gates", action="store_true", help="Enable --check-loudness, --check-visual, and --check-tts")
    args = parser.parse_args()

    if args.all_gates:
        args.check_loudness = True
        args.check_visual = True
        args.check_tts = True

    if args.tts_audio is not None:
        script_text: str | None = None
        pron_overrides: dict[str, str] | None = None
        if args.script is not None:
            script_text, pron_overrides = load_script_text(args.script)
        res = run_tts_gate(
            args.tts_audio,
            expected_text=script_text,
            max_tail_db=args.max_tail_db,
            max_wer=args.max_wer,
            pronounce_overrides=pron_overrides,
        )
        res["file"] = str(args.tts_audio)
        print(json.dumps(res, indent=2))
        sys.exit(0 if res["ok"] else 1)

    if not args.videos:
        parser.error("Provide one or more MP4 paths (or use --tts-audio for pre-render audio gating).")

    paths: list[Path] = []
    for pat in args.videos:
        p = Path(pat)
        if p.exists():
            paths.append(p)
        else:
            paths.extend(sorted(Path(".").glob(pat)))

    if not paths:
        raise SystemExit("No MP4 files matched.")

    all_ok = True
    results = []
    for path in paths:
        sheet_out = args.contact_sheet
        if sheet_out is not None and len(paths) > 1:
            sheet_out = sheet_out.with_name(f"{path.stem}_{sheet_out.name}")
        res = verify_mp4(
            path,
            min_dur=args.min_dur,
            max_dur=args.max_dur,
            check_loudness=args.check_loudness,
            aspect=args.aspect,
            check_visual=args.check_visual,
            max_static_sec=args.max_static_sec,
            end_screen_sec=args.end_screen_sec,
            contact_sheet_path=sheet_out,
            check_tts=args.check_tts,
            script_path=args.script,
            max_tail_db=args.max_tail_db,
            max_wer=args.max_wer,
            run_critic=args.critic,
            critic_model=args.critic_model,
        )
        results.append(res)
        if not res["ok"]:
            all_ok = False

    print(json.dumps(results, indent=2))
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
