"""Config-driven panel/shot renderer (9:16 + 16:9) and Remotion wrapper."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


def _fmt_srt_time(t: float) -> str:
    ms = max(0, int(round(t * 1000.0)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{millis:03d}"


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ["arialbd.ttf", "DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"]
        if bold
        else ["arial.ttf", "DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf"]
    )
    for cand in candidates:
        try:
            return ImageFont.truetype(cand, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _draw_centered(draw: ImageDraw.ImageDraw, cx: int, cy: int, text: str, font: Any, fill: str, stroke: int = 2) -> None:
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    draw.text((round(cx - (left + right) / 2), round(cy - (top + bottom) / 2)), text, font=font, fill=fill, stroke_width=stroke, stroke_fill="#090914")


def _build_stage(width: int, height: int, header: dict[str, Any]) -> np.ndarray:
    bg = np.full((height, width, 3), (12, 14, 24), dtype=np.uint8)
    img = Image.fromarray(bg)
    draw = ImageDraw.Draw(img)
    eyebrow = str(header.get("eyebrow") or "").strip()
    title = str(header.get("title") or "").strip()
    accent = str(header.get("accent") or "#ffda53")
    if height > width:
        if eyebrow:
            _draw_centered(draw, width // 2, 128, eyebrow.upper(), _load_font(36), "#ff938c", stroke=2)
        if title:
            _draw_centered(draw, width // 2, 224, title.upper(), _load_font(74), accent, stroke=4)
        draw.rectangle((0, 326, width, 329), fill="#d79f61")
        draw.rectangle((0, 1410, width, 1413), fill="#d79f61")
    else:
        if eyebrow:
            _draw_centered(draw, width // 2, 46, eyebrow.upper(), _load_font(28), "#ff938c", stroke=2)
        if title:
            _draw_centered(draw, width // 2, 92, title.upper(), _load_font(46), accent, stroke=3)
    return np.asarray(img)


def _write_srt(captions: list[dict[str, Any]], srt_path: Path) -> None:
    blocks = []
    for idx, cap in enumerate(captions, start=1):
        speaker = str(cap.get("speaker") or "").strip()
        txt = str(cap.get("text") or "").strip()
        line = f"{speaker.title()}: {txt}" if speaker else txt
        blocks.append(f"{idx}\n{_fmt_srt_time(float(cap['start']))} --> {_fmt_srt_time(float(cap['end']))}\n{line}\n")
    srt_path.write_text("\n".join(blocks), encoding="utf-8")


def render_panel_video(
    manifest: dict[str, Any],
    base_dir: Path,
    audio_wav: Path,
    out_mp4: Path,
) -> dict[str, Any]:
    """Render a shot-and-caption video atomically to MP4 with matching .srt and optional cover."""
    render_cfg = manifest.get("render") or {}
    aspect = str(render_cfg.get("aspect") or "9:16")
    if aspect == "16:9":
        width, height = 1920, 1080
        panel_box = (120, 130, 1680, 780)
    else:
        width, height = 1080, 1920
        panel_box = (0, 330, 1080, 1080)

    fps = int(render_cfg.get("fps", 30))
    dur_sec = float(render_cfg.get("duration_sec") or manifest.get("mix", {}).get("duration_sec") or 0.0)
    if dur_sec <= 0:
        raise ValueError("render.duration_sec (or mix.duration_sec) must be > 0")
    shots = sorted(render_cfg.get("shots") or [], key=lambda s: float(s["start"]))
    if not shots:
        raise ValueError("render.shots must contain at least one shot")
    captions = list(render_cfg.get("captions") or [])
    header = render_cfg.get("header") or {}
    speaker_colors = {
        "DAD": "#ffda53",
        "MOM": "#ff948a",
        "DAVION": "#70e2f3",
        "NARRATOR": "#ffda53",
        **(render_cfg.get("speaker_colors") or {}),
    }

    base_dir = Path(base_dir)
    img_cache: dict[str, np.ndarray] = {}
    for sh in shots:
        key = str(sh["image"])
        if key in img_cache:
            continue
        p = Path(key)
        if not p.is_absolute():
            p = base_dir / p
        arr = cv2.imread(str(p))
        if arr is None:
            raise FileNotFoundError(f"Shot image missing or unreadable: {p}")
        img_cache[key] = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)

    stage = _build_stage(width, height, header)
    px, py, pw, ph = panel_box
    cap_font = _load_font(62 if height > width else 46)
    badge_font = _load_font(30 if height > width else 26)
    speaker_font = _load_font(28 if height > width else 24)

    def render_frame(t: float) -> np.ndarray:
        frame = stage.copy()
        s_idx = 0
        for i, sh in enumerate(shots):
            if float(sh["start"]) <= t:
                s_idx = i
        sh = shots[s_idx]
        t0 = float(sh["start"])
        t1 = float(shots[s_idx + 1]["start"]) if s_idx + 1 < len(shots) else dur_sec
        q = max(0.0, min(1.0, (t - t0) / max(0.05, t1 - t0)))
        z0 = float(sh.get("zoom_start", 1.0))
        z1 = float(sh.get("zoom_end", 1.06))
        zoom = z0 + (z1 - z0) * (1.0 - (1.0 - q) ** 1.6)
        fx = float(sh.get("anchor_x", 0.5))
        fy = float(sh.get("anchor_y", 0.5))

        src = img_cache[str(sh["image"])]
        sh_h, sh_w = src.shape[:2]
        crop_w = sh_w / max(0.1, zoom)
        crop_h = crop_w * (ph / pw)
        if crop_h > sh_h:
            crop_h = sh_h / max(0.1, zoom)
            crop_w = crop_h * (pw / ph)
        x = (sh_w - crop_w) * fx
        y = (sh_h - crop_h) * fy
        if sh.get("shake"):
            dt = t - t0
            x += 24.0 * math.exp(-dt * 9.0) * math.sin(95.0 * dt)
            y += 20.0 * math.exp(-dt * 10.0) * math.sin(75.0 * dt)
        M = np.float32([[crop_w / pw, 0.0, x], [0.0, crop_h / ph, y]])
        panel = cv2.warpAffine(src, M, (pw, ph), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT)

        if sh.get("badge"):
            p_img = Image.fromarray(panel)
            d = ImageDraw.Draw(p_img)
            btxt = str(sh["badge"]).upper()
            d.rounded_rectangle((32, 32, 32 + 28 * len(btxt), 96), radius=12, fill="#121220", outline="#ffda53", width=3)
            _draw_centered(d, 32 + 14 * len(btxt), 64, btxt, badge_font, "#ffda53", stroke=1)
            panel = np.asarray(p_img)

        frame[py : py + ph, px : px + pw] = panel

        for cap in captions:
            c0, c1 = float(cap["start"]), float(cap["end"])
            if c0 <= t < c1:
                pil_f = Image.fromarray(frame)
                d = ImageDraw.Draw(pil_f)
                speaker = str(cap.get("speaker") or "").upper()
                accent = speaker_colors.get(speaker, "#ffda53")
                cy_base = 1525 if height > width else 985
                if speaker:
                    pill_w = max(90, len(speaker) * 18 + 38)
                    d.rounded_rectangle((width // 2 - pill_w // 2, cy_base - 72, width // 2 + pill_w // 2, cy_base - 24), radius=24, fill=accent)
                    _draw_centered(d, width // 2, cy_base - 48, speaker, speaker_font, "#111321", stroke=0)
                text = str(cap.get("text") or "").upper()
                words = text.split()
                offsets = cap.get("word_offsets")
                if offsets and len(offsets) == len(words):
                    active = max(i for i, off in enumerate(offsets) if t >= c0 + float(off)) if any(t >= c0 + float(off) for off in offsets) else 0
                    space = cap_font.getlength(" ")
                    total_w = sum(cap_font.getlength(w) for w in words) + space * max(0, len(words) - 1)
                    lx = width / 2.0 - total_w / 2.0
                    for wi, w in enumerate(words):
                        col = accent if wi == active else "#fffaf0"
                        d.text((round(lx), cy_base - 10), w, font=cap_font, fill=col, stroke_width=3, stroke_fill="#090914")
                        lx += cap_font.getlength(w) + space
                else:
                    _draw_centered(d, width // 2, cy_base + 14, text, cap_font, "#fffaf0", stroke=3)
                frame = np.asarray(pil_f)
                break
        return frame

    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_mp4.with_name(out_mp4.stem + ".tmp.mp4")
    total_frames = max(1, int(round(dur_sec * fps)))

    cmd = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(fps),
        "-i",
        "-",
        "-i",
        str(audio_wav),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-vf",
        "scale=out_color_matrix=bt709,format=yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-shortest",
        "-movflags",
        "+faststart",
        str(tmp_mp4),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        assert proc.stdin is not None
        for i in range(total_frames):
            proc.stdin.write(render_frame(i / fps).tobytes())
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg render exited with code {rc}")
        tmp_mp4.replace(out_mp4)
    except Exception:
        if tmp_mp4.exists():
            tmp_mp4.unlink()
        raise

    srt_path = out_mp4.with_suffix(".srt")
    if captions:
        _write_srt(captions, srt_path)

    cover_path: Path | None = None
    if render_cfg.get("cover_time_sec") is not None:
        cover_path = out_mp4.with_name(f"{out_mp4.stem}_cover.jpg")
        Image.fromarray(render_frame(float(render_cfg["cover_time_sec"]))).save(cover_path, quality=95, subsampling=0)

    return {
        "out_mp4": str(out_mp4),
        "srt_path": str(srt_path) if captions else None,
        "cover_path": str(cover_path) if cover_path else None,
        "aspect": aspect,
        "frames": total_frames,
        "fps": fps,
    }


def render_remotion_video(manifest: dict[str, Any], base_dir: Path, out_mp4: Path) -> dict[str, Any]:
    """Invoke Remotion CLI with Windows ANGLE acceleration for Remotion-backed episodes."""
    render_cfg = manifest.get("render") or {}
    composition = str(render_cfg["composition"])
    proj_dir = Path(render_cfg.get("remotion_dir") or base_dir)
    if not proj_dir.is_absolute():
        proj_dir = base_dir / proj_dir
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["npx", "remotion", "render", composition, str(out_mp4), "--gl=angle"]
    subprocess.run(cmd, cwd=str(proj_dir), check=True)
    return {"out_mp4": str(out_mp4), "engine": "remotion", "composition": composition}
