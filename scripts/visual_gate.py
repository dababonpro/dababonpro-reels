"""Visual pre-review gate: static-hold detector and scene-boundary contact sheets."""

from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

_PTS_TIME_RE = re.compile(r"pts_time:([\d.]+)")


def _fmt_ts(sec: float) -> str:
    sec = max(0.0, sec)
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{s:04.1f}"


def detect_static_holds(
    mp4_path: Path,
    *,
    max_static_sec: float = 3.0,
    sample_fps: float = 2.0,
    diff_threshold: float = 1.5,
    end_screen_sec: float = 0.0,
) -> dict:
    """Detect contiguous spans where downscaled grayscale frames barely change."""
    cap = cv2.VideoCapture(str(mp4_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video for visual gate: {mp4_path}")

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        dur = total_frames / fps if fps > 0 and total_frames > 0 else 0.0
        cutoff_sec = max(0.0, dur - max(0.0, end_screen_sec)) if dur > 0 else float("inf")
        step = max(1, int(round(fps / max(0.5, sample_fps))))

        prev_gray: np.ndarray | None = None
        hold_start: float | None = None
        last_t = 0.0
        holds: list[dict] = []
        max_hold = 0.0
        idx = 0

        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if idx % step == 0:
                t = idx / fps if fps > 0 else 0.0
                if t > cutoff_sec:
                    break
                small = cv2.resize(frame, (320, 180), interpolation=cv2.INTER_AREA)
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                if prev_gray is not None:
                    mad = float(np.mean(cv2.absdiff(gray, prev_gray)))
                    if mad < diff_threshold:
                        if hold_start is None:
                            hold_start = last_t
                    else:
                        if hold_start is not None:
                            span = t - hold_start
                            max_hold = max(max_hold, span)
                            if span > max_static_sec:
                                holds.append({
                                    "start_sec": round(hold_start, 2),
                                    "end_sec": round(last_t, 2),
                                    "duration_sec": round(span, 2),
                                })
                            hold_start = None
                prev_gray = gray
                last_t = t
            idx += 1

        if hold_start is not None:
            span = last_t - hold_start
            max_hold = max(max_hold, span)
            if span > max_static_sec:
                holds.append({
                    "start_sec": round(hold_start, 2),
                    "end_sec": round(last_t, 2),
                    "duration_sec": round(span, 2),
                })
    finally:
        cap.release()

    errors = [
        f"Static hold {_fmt_ts(h['start_sec'])}–{_fmt_ts(h['end_sec'])} ({h['duration_sec']:.1f}s > {max_static_sec:.1f}s)"
        for h in holds
    ]
    return {
        "ok": len(holds) == 0,
        "max_hold_sec": round(max_hold, 2),
        "holds": holds,
        "errors": errors,
    }


def _scene_timestamps(mp4_path: Path, duration_sec: float, scene_threshold: float, max_frames: int) -> list[float]:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(mp4_path),
            "-vf",
            f"select='gt(scene,{scene_threshold:.3f})',showinfo",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    )
    raw_ts = [float(m.group(1)) for m in _PTS_TIME_RE.finditer(proc.stderr)]
    ts: list[float] = [min(0.1, max(0.0, duration_sec - 0.1))]
    for t in raw_ts:
        if 0.0 <= t < duration_sec and all(abs(t - prev) >= 0.4 for prev in ts):
            ts.append(t)
    end_t = max(0.0, duration_sec - 0.2)
    if all(abs(end_t - prev) >= 0.4 for prev in ts):
        ts.append(end_t)

    min_target = min(12, max(6, int(duration_sec / 3))) if duration_sec >= 2.0 else max(1, int(duration_sec))
    if len(ts) < min_target and duration_sec > 0.5:
        even = np.linspace(0.1, end_t, num=min_target)
        for val in even:
            v = float(val)
            if all(abs(v - prev) >= 0.3 for prev in ts):
                ts.append(v)

    ts.sort()
    if len(ts) > max_frames:
        picks = np.linspace(0, len(ts) - 1, num=max_frames, dtype=int)
        ts = [ts[int(i)] for i in picks]
    return [round(t, 2) for t in ts]


def build_contact_sheet(
    mp4_path: Path,
    out_path: Path,
    *,
    cols: int = 4,
    max_frames: int = 24,
    scene_threshold: float = 0.28,
    thumb_width: int = 480,
) -> dict:
    """Build a labeled scene-boundary PNG contact sheet and flag black/white flash frames."""
    cap = cv2.VideoCapture(str(mp4_path))
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video for contact sheet: {mp4_path}")

    tiles: list[Image.Image] = []
    flash_frames: list[dict] = []
    timestamps: list[float] = []
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
        dur = total_frames / fps if fps > 0 and total_frames > 0 else 0.0
        timestamps = _scene_timestamps(mp4_path, dur, scene_threshold, max_frames)
        thumb_h = max(90, int(round(thumb_width * height / max(1, width))))

        for idx, t in enumerate(timestamps, start=1):
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
            ok, frame = cap.read()
            if not ok:
                continue
            gray_mean = float(np.mean(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)))
            if gray_mean < 6.0:
                flash_frames.append({"timestamp_sec": t, "kind": "black", "luma_mean": round(gray_mean, 1)})
            elif gray_mean > 249.0:
                flash_frames.append({"timestamp_sec": t, "kind": "white", "luma_mean": round(gray_mean, 1)})

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img = Image.fromarray(rgb).resize((thumb_width, thumb_h), Image.Resampling.LANCZOS)
            draw = ImageDraw.Draw(img)
            label = f"#{idx:02d}  {_fmt_ts(t)}"
            box_w = 138
            draw.rectangle((6, 6, 6 + box_w, 30), fill=(12, 14, 20))
            draw.text((14, 12), label, fill=(255, 232, 120))
            if gray_mean < 6.0 or gray_mean > 249.0:
                draw.rectangle((0, 0, thumb_width - 1, thumb_h - 1), outline=(230, 57, 70), width=4)
            tiles.append(img)
    finally:
        cap.release()

    if not tiles:
        raise RuntimeError(f"Could not extract any frames for contact sheet: {mp4_path}")

    tw, th = tiles[0].size
    n_cols = max(1, min(cols, len(tiles)))
    n_rows = math.ceil(len(tiles) / n_cols)
    pad = 8
    sheet = Image.new("RGB", (n_cols * tw + (n_cols + 1) * pad, n_rows * th + (n_rows + 1) * pad), (18, 20, 26))
    for i, tile in enumerate(tiles):
        r, c = divmod(i, n_cols)
        sheet.paste(tile, (pad + c * (tw + pad), pad + r * (th + pad)))

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG")

    errors = [
        f"Flash frame ({f['kind']}, luma={f['luma_mean']}) at {_fmt_ts(f['timestamp_sec'])}"
        for f in flash_frames
    ]
    return {
        "ok": len(flash_frames) == 0,
        "contact_sheet": str(out_path),
        "frame_count": len(tiles),
        "timestamps": timestamps,
        "flash_frames": flash_frames,
        "errors": errors,
    }
