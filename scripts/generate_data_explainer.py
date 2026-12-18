"""Format C — data explainer (16:9, 1920x1080).

One episode JSON drives everything: the narration, the on-screen cards and the chart.
Each item (a product, a company, a city...) carries its figure, where the figure comes
from and an optional photo or video clip. A separate brand JSON supplies colours, logo,
fonts and music, so the same episode can be rendered for any channel.

Card types: title, chapter, text, item, compare, ladder (bar chart), end.
 - item cards with a `footage` clip play it full-frame with a lower-third bar that
   slides up after one second, so the subject is never covered.
 - item cards without footage show the photo beside the figure.
 - text, compare, ladder and end cards build up step by step in time with the narration.

Free Edge TTS, per-beat caching (voice cached separately from visuals), an optional
music bed, a -16 LUFS mix and an external .srt.

Usage:
  python scripts/generate_data_explainer.py --episode content/examples/sample-data-explainer.json \
      --brand content/examples/brand.example.json --out out/sample_data_explainer.mp4 [--max-beats N] [--final]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from generate_story_reel import synth_scene_tts  # noqa: E402

W, H = 1920, 1080
RENDER_VERSION = "c1"
TAIL = 0.45
DEFAULT_COLORS = {
    "background": "#0b0f17", "surface": "#151c2b", "panel": "#f4f7fa", "accent": "#f59e0b",
    "primary": "#388bfd", "text": "#ffffff", "muted": "#c4cee0", "header_bg": "#ffffff", "header_text": "#0b0f17",
}
FONT_FALLBACKS = {
    "bold": ["C:/Windows/Fonts/segoeuib.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
             "/System/Library/Fonts/Supplemental/Arial Bold.ttf"],
    "regular": ["C:/Windows/Fonts/segoeui.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/System/Library/Fonts/Supplemental/Arial.ttf"],
}


def hex_rgb(value: str) -> tuple[int, int, int]:
    v = value.lstrip("#")
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


class Brand:
    """Colours, logo, fonts and music for one channel, read from a brand JSON."""

    def __init__(self, path: Path | None) -> None:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
        base = path.parent if path else ROOT
        colors = {**DEFAULT_COLORS, **(data.get("colors") or {})}
        self.hex = colors
        self.c = {k: hex_rgb(v) for k, v in colors.items()}
        self.name = data.get("name") or "Your Brand"
        self.draft_label = data.get("draft_label") or "DRAFT"
        self.logo = self._resolve(base, data.get("logo"))
        self.music = self._resolve(base, data.get("music"))
        self.music_volume = float(data.get("music_volume", 0.07))
        fonts = data.get("fonts") or {}
        self.font_paths = {kind: self._font(base, fonts.get(kind), kind) for kind in ("bold", "regular")}

    @staticmethod
    def _resolve(base: Path, value: str | None) -> Path | None:
        if not value:
            return None
        for cand in (Path(value), base / value, ROOT / value):
            if cand.exists():
                return cand.resolve()
        return None

    def _font(self, base: Path, value: str | None, kind: str) -> str | None:
        found = self._resolve(base, value)
        if found:
            return str(found)
        for cand in FONT_FALLBACKS[kind]:
            if Path(cand).exists():
                return cand
        return None

    def font(self, size: int, bold: bool = False):
        path = self.font_paths["bold" if bold else "regular"]
        return ImageFont.truetype(path, size) if path else ImageFont.load_default(size)


def wrap(draw, text: str, fnt, max_w: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if draw.textlength(trial, font=fnt) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def fit_font(draw, text: str, brand: Brand, start: int, max_w: int, min_size: int = 40):
    size = start
    while size > min_size and draw.textlength(text, font=brand.font(size, True)) > max_w:
        size -= 4
    return brand.font(size, True)


def draw_lines(draw, lines: list[str], xy: tuple[int, int], fnt, fill, gap: int = 14) -> int:
    x, y = xy
    for line in lines:
        draw.text((x, y), line, font=fnt, fill=fill)
        y += fnt.size + gap
    return y


def chrome(img, d, brand: Brand, draft: bool, note: str) -> None:
    """Header with the logo (or brand name), a short note and the draft tag. Shared by every frame."""
    d.rectangle([0, 0, W, 96], fill=brand.c["header_bg"] + (255,))
    d.rectangle([0, 96, W, 102], fill=brand.c["accent"] + (255,))
    drawn = False
    if brand.logo:
        try:
            logo = Image.open(brand.logo).convert("RGBA")
            logo = logo.resize((max(1, int(logo.width * 76 / logo.height)), 76), Image.LANCZOS)
            img.paste(logo, (60, 10), logo)
            drawn = True
        except Exception:
            drawn = False
    if not drawn:
        d.text((70, 24), brand.name, font=brand.font(40, True), fill=brand.c["header_text"])
    if note:
        f = brand.font(28, True)
        d.text((W - 80 - d.textlength(note, font=f), 32), note, font=f, fill=brand.c["header_text"])
    if draft:
        f = brand.font(26, True)
        tw = d.textlength(brand.draft_label, font=f)
        x0 = int((W - tw) // 2 - 25)
        d.rounded_rectangle([x0, 23, x0 + tw + 50, 73], radius=10, fill=(170, 40, 40, 255))
        d.text((x0 + 25, 30), brand.draft_label, font=f, fill=(255, 255, 255))


class Ctx:
    """Everything a card needs: the episode, the brand and where files live."""

    def __init__(self, ep: dict, ep_dir: Path, brand: Brand, draft: bool) -> None:
        self.ep, self.ep_dir, self.brand, self.draft = ep, ep_dir, brand, draft
        self.note = ep.get("header_note", "")

    def base(self):
        img = Image.new("RGB", (W, H), self.brand.c["background"])
        d = ImageDraw.Draw(img)
        chrome(img, d, self.brand, self.draft, self.note)
        return img, d

    def path(self, value: str | None) -> Path | None:
        if not value:
            return None
        for cand in (Path(value), self.ep_dir / value, ROOT / value):
            if cand.exists():
                return cand.resolve()
        return None

    def photo(self, item: dict):
        p = self.path(item.get("image"))
        if p is None:
            return None
        try:
            return Image.open(p).convert("RGB")
        except Exception as exc:
            print(f"  image unreadable for {item.get('name')}: {exc}")
            return None


def paste_photo(ctx: Ctx, img, d, photo, box, name: str) -> None:
    x0, y0, x1, y1 = box
    d.rounded_rectangle(box, radius=28, fill=ctx.brand.c["panel"])
    if photo is None:
        f = ctx.brand.font(44, True)
        lines = wrap(d, name, f, x1 - x0 - 80)
        draw_lines(d, lines, (x0 + 40, (y0 + y1) // 2 - 30 * len(lines)), f, ctx.brand.c["background"])
        return
    pad = 28
    bw, bh = x1 - x0 - 2 * pad, y1 - y0 - 2 * pad
    if photo.width / photo.height > 1.3:
        scale = max(bw / photo.width, bh / photo.height)
        big = photo.resize((max(1, int(photo.width * scale)), max(1, int(photo.height * scale))), Image.LANCZOS)
        left, top = (big.width - bw) // 2, (big.height - bh) // 2
        new = big.crop((left, top, left + bw, top + bh))
    else:
        scale = min(bw / photo.width, bh / photo.height)
        new = photo.resize((max(1, int(photo.width * scale)), max(1, int(photo.height * scale))), Image.LANCZOS)
    mask = Image.new("L", new.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, new.width, new.height], radius=18, fill=255)
    img.paste(new, (x0 + pad + (bw - new.width) // 2, y0 + pad + (bh - new.height) // 2), mask)


def item_text(ctx: Ctx, d, card: dict, r: dict, x: int, max_w: int, top: int, source_y: int) -> None:
    b = ctx.brand
    y = top
    if card.get("kicker"):
        d.text((x, y), card["kicker"], font=b.font(30, True), fill=b.c["accent"])
        y += 56
    nf = fit_font(d, r["name"], b, 76, max_w, 52)
    y = draw_lines(d, wrap(d, r["name"], nf, max_w), (x, y), nf, b.c["text"], 8)
    if r.get("subtitle"):
        d.text((x, y + 6), r["subtitle"], font=b.font(36), fill=b.c["muted"])
    y += 86
    pf = fit_font(d, r["label"], b, 150, max_w, 70)
    y = draw_lines(d, wrap(d, r["label"], pf, max_w), (x, y), pf, b.c["accent"], 6) + 34
    d.rectangle([x, y, x + 120, y + 4], fill=b.c["accent"])
    y += 30
    if r.get("status"):
        y = draw_lines(d, wrap(d, r["status"], b.font(40, True), max_w), (x, y), b.font(40, True), b.c["text"], 8) + 14
    if r.get("specs"):
        draw_lines(d, wrap(d, r["specs"], b.font(36), max_w), (x, y), b.font(36), b.c["muted"], 8)
    if r.get("source"):
        draw_lines(d, wrap(d, "Source: " + r["source"], b.font(28), max_w), (x, source_y), b.font(28), b.c["muted"], 6)


def stages_item(ctx: Ctx, card: dict):
    r = ctx.ep["items"][card["item"]]
    img, d = ctx.base()
    paste_photo(ctx, img, d, ctx.photo(r), (80, 150, 880, 990), r["name"])
    item_text(ctx, d, card, r, 960, 880, 170, 930)
    return [img]


def item_overlays(ctx: Ctx, card: dict):
    """Two transparent layers for footage beats: fixed chrome, and the lower-third bar that slides up."""
    b = ctx.brand
    r = ctx.ep["items"][card["item"]]
    top = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dt = ImageDraw.Draw(top)
    chrome(top, dt, b, ctx.draft, ctx.note)
    credit = (card.get("footage") or r.get("footage") or {}).get("credit")
    if credit:
        cw = dt.textlength(credit, font=b.font(24))
        dt.rounded_rectangle([W - 100 - cw, 116, W - 60, 156], radius=8, fill=(0, 0, 0, 120))
        dt.text((W - 80 - cw, 120), credit, font=b.font(24), fill=(255, 255, 255, 235))
    panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dp = ImageDraw.Draw(panel)
    y0, y1 = 812, 1046
    dp.rounded_rectangle([40, y0, W - 40, y1], radius=26, fill=b.c["background"] + (238,))
    dp.rounded_rectangle([40, y0, W - 40, y0 + 8], radius=4, fill=b.c["accent"] + (255,))
    y = y0 + 30
    if card.get("kicker"):
        dp.text((84, y), card["kicker"], font=b.font(24, True), fill=b.c["accent"])
        y += 34
    nf = fit_font(dp, r["name"], b, 54 if card.get("kicker") else 62, 640, 40)
    dp.text((84, y), r["name"], font=nf, fill=b.c["text"])
    if r.get("subtitle"):
        dp.text((84, y + nf.size + 14), r["subtitle"], font=b.font(30), fill=b.c["muted"])
    pf = fit_font(dp, r["label"], b, 112, 500, 56)
    dp.text((770, y0 + 34 + (112 - pf.size) // 2), r["label"], font=pf, fill=b.c["accent"])
    sy = y0 + 40
    if r.get("status"):
        sy = draw_lines(dp, wrap(dp, r["status"], b.font(32, True), 520)[:2], (1320, sy), b.font(32, True), b.c["text"], 6) + 8
    if r.get("specs"):
        draw_lines(dp, wrap(dp, r["specs"], b.font(27), 520)[:2], (1320, sy), b.font(27), b.c["muted"], 4)
    if r.get("source"):
        dp.text((84, y1 - 46), "Source: " + r["source"], font=b.font(23), fill=b.c["muted"])
    return top, panel


def stages_compare(ctx: Ctx, card: dict):
    b = ctx.brand
    out = []
    for stage in range(3 if card.get("footer") else 2):
        img, d = ctx.base()
        d.text((80, 140), card["heading"], font=b.font(68, True), fill=b.c["text"])
        if card.get("image_item"):
            item = ctx.ep["items"][card["image_item"]]
            paste_photo(ctx, img, d, ctx.photo(item), (80, 260, 560, 900), item["name"])
        sides = [(card["left"], (620, 260, 1200, 900), b.c["muted"])]
        if stage >= 1:
            sides.append((card["right"], (1260, 260, 1840, 900), b.c["accent"]))
        for side, box, accent in sides:
            x0, y0, x1, y1 = box
            d.rounded_rectangle(box, radius=28, fill=b.c["surface"], outline=accent, width=4)
            inner = x1 - x0 - 80
            y = draw_lines(d, wrap(d, side["label"], b.font(44, True), inner), (x0 + 40, y0 + 50), b.font(44, True), b.c["text"], 6)
            pf = fit_font(d, side["value"], b, 104, inner, 76)
            y = draw_lines(d, wrap(d, side["value"], pf, inner), (x0 + 40, y + 60), pf, accent, 10)
            draw_lines(d, wrap(d, side.get("note", ""), b.font(34), inner), (x0 + 40, y + 50), b.font(34), b.c["muted"], 8)
        if stage >= 2:
            d.text((620, 930), card["footer"], font=b.font(40, True), fill=b.c["text"])
        out.append(img)
    return out


def stages_title(ctx: Ctx, card: dict):
    b = ctx.brand
    out = []
    for stage in range(2 if card.get("sub") else 1):
        img, d = ctx.base()
        lines = wrap(d, card["heading"], b.font(104, True), 1560)
        y = draw_lines(d, lines, (180, 330 if len(lines) <= 2 else 250), b.font(104, True), b.c["text"], 18)
        d.rectangle([180, y + 20, 420, y + 26], fill=b.c["accent"])
        if stage >= 1:
            draw_lines(d, wrap(d, card["sub"], b.font(48), 1560), (180, y + 64), b.font(48), b.c["muted"], 10)
        out.append(img)
    return out


def stages_chapter(ctx: Ctx, card: dict):
    b = ctx.brand
    img, d = ctx.base()
    d.text((180, 250), str(card.get("number", "")), font=b.font(300, True), fill=b.c["accent"])
    hf = fit_font(d, card["heading"], b, 110, 1250, 64)
    y = draw_lines(d, wrap(d, card["heading"], hf, 1250), (520, 330), hf, b.c["text"], 16)
    if card.get("sub"):
        draw_lines(d, wrap(d, card["sub"], b.font(50), 1250), (520, y + 30), b.font(50), b.c["muted"], 10)
    return [img]


def stages_text(ctx: Ctx, card: dict):
    b = ctx.brand
    out = []
    for stage in range(len(card["lines"])):
        img, d = ctx.base()
        d.text((140, 170), card["heading"], font=b.font(84, True), fill=b.c["text"])
        d.rectangle([140, 290, 380, 296], fill=b.c["accent"])
        y = 350
        for line in card["lines"][: stage + 1]:
            d.ellipse([146, y + 22, 166, y + 42], fill=b.c["accent"])
            y = draw_lines(d, wrap(d, line, b.font(52), 1540), (200, y), b.font(52), b.c["text"], 10) + 34
        out.append(img)
    return out


def ladder_fraction(card: dict, values: list[float], v: float) -> float:
    lo, hi = min(values), max(values)
    if card.get("scale", "log") == "log" and lo > 0:
        a, z = math.log10(lo * 0.8), math.log10(hi * 1.05)
        return (math.log10(v) - a) / (z - a)
    return v / hi if hi else 0


def stages_ladder(ctx: Ctx, card: dict):
    b = ctx.brand
    keys = card.get("items") or ctx.ep.get("ladder") or list(ctx.ep["items"])
    values = [float(ctx.ep["items"][k]["value"]) for k in keys]
    top = 232
    row_h = min(68, 740 // max(1, len(keys)))
    group = card.get("highlight_group")
    out = []
    for stage in range(len(keys) + 1):
        img, d = ctx.base()
        d.text((80, 128), card["heading"], font=b.font(60, True), fill=b.c["text"])
        for i, key in enumerate(keys[: stage + 1]):
            r = ctx.ep["items"][key]
            y = top + i * row_h
            hot = group is not None and r.get("group") == group
            d.text((80, y + 8), r["name"], font=b.font(34, hot), fill=b.c["text"])
            if r.get("tag"):
                d.text((560, y + 10), r["tag"], font=b.font(30), fill=b.c["muted"])
            x1 = 760 + int(680 * max(0.04, ladder_fraction(card, values, float(r["value"]))))
            d.rounded_rectangle([760, y + 12, x1, y + 50], radius=8, fill=b.c["accent"] if hot else b.c["primary"])
            d.text((x1 + 20, y + 8), r["label"], font=b.font(34, True), fill=b.c["text"])
        if stage == len(keys) and card.get("legend"):
            y = top + len(keys) * row_h + 8
            x = 80
            for swatch, text in zip((b.c["accent"], b.c["primary"]), card["legend"], strict=False):
                d.rectangle([x, y + 14, x + 30, y + 44], fill=swatch)
                d.text((x + 44, y + 8), text, font=b.font(30), fill=b.c["muted"])
                x += 80 + int(d.textlength(text, font=b.font(30)))
        out.append(img)
    return out


def stages_end(ctx: Ctx, card: dict):
    b = ctx.brand
    out = []
    for stage in range(max(1, len(card.get("lines", [])))):
        img, d = ctx.base()
        f = fit_font(d, card["heading"], b, 140, 1700, 60)
        d.text(((W - d.textlength(card["heading"], font=f)) // 2, 260), card["heading"], font=f, fill=b.c["text"])
        d.rectangle([W // 2 - 140, 450, W // 2 + 140, 456], fill=b.c["accent"])
        y = 510
        for i, line in enumerate(card.get("lines", [])[: stage + 1]):
            fnt = b.font(46 if i == 0 else 38, i == 0)
            d.text(((W - d.textlength(line, font=fnt)) // 2, y), line, font=fnt, fill=b.c["text"] if i == 0 else b.c["muted"])
            y += fnt.size + 30
        out.append(img)
    return out


STAGES = {"item": stages_item, "compare": stages_compare, "title": stages_title, "chapter": stages_chapter,
          "text": stages_text, "ladder": stages_ladder, "end": stages_end}
ENC = ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-r", "30", "-pix_fmt", "yuv420p",
       "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000"]


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg failed\n" + proc.stderr[-1800:])


def stage_times(card: dict, n: int, speech: float) -> list[float]:
    """When each build step appears. `at` on a card overrides with fractions of the narration."""
    if n <= 1:
        return []
    if card.get("at"):
        return [speech * f for f in card["at"]][: n - 1]
    span = 0.55 if card["type"] == "ladder" else 0.85
    return [speech * span * k / (n - 1) for k in range(1, n)]


def clip_from_stills(pngs: list[Path], times: list[float], mp3: Path, total: float, clip: Path) -> None:
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for p in pngs:
        cmd += ["-loop", "1", "-framerate", "30", "-t", f"{total:.3f}", "-i", str(p)]
    cmd += ["-i", str(mp3)]
    chain, last = [], "0:v"
    for k, t in enumerate(times, 1):
        chain.append(f"[{last}][{k}:v]overlay=enable='gte(t,{t:.3f})'[s{k}]")
        last = f"s{k}"
    chain.append(f"[{last}]fade=t=in:st=0:d=0.3[v]")
    cmd += ["-filter_complex", ";".join(chain), "-map", "[v]", "-map", f"{len(pngs)}:a",
            "-af", "aresample=48000,apad", "-t", f"{total:.3f}"] + ENC + [str(clip)]
    run(cmd)


def clip_from_footage(src: Path, start: float, top: Path, panel: Path, mp3: Path, total: float, clip: Path) -> None:
    fc = ("[0:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,fps=30,setsar=1[bg];"
          "[bg][2:v]overlay=x=0:y='max(0,300-1100*(t-1.0))'[p];"
          "[p][1:v]overlay=0:0,fade=t=in:st=0:d=0.3[v]")
    run(["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-ss", f"{start:.2f}", "-i", str(src),
         "-loop", "1", "-framerate", "30", "-i", str(top), "-loop", "1", "-framerate", "30", "-i", str(panel),
         "-i", str(mp3), "-filter_complex", fc, "-map", "[v]", "-map", "3:a",
         "-af", "aresample=48000,apad", "-t", f"{total:.3f}"] + ENC + [str(clip)])


def _cached_metadata(media: Path) -> dict:
    try:
        if not media.is_file() or not media.stat().st_size:
            return {}
        record = json.loads(media.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def _store_cache(staged: Path, media: Path, record: dict) -> None:
    """Only expose a finished render. Move metadata last so interrupted writes are cache misses."""
    if not staged.is_file() or not staged.stat().st_size:
        raise ValueError("empty media")
    metadata = staged.with_suffix(".json")
    metadata.write_text(json.dumps(record), encoding="utf-8")
    staged.replace(media)
    metadata.replace(media.with_suffix(".json"))


def _valid_duration(value: object) -> bool:
    return type(value) in (int, float) and 0 < value < math.inf


def voice_clip(ep: dict, beat: dict, cache: Path, i: int) -> tuple[Path, float]:
    """Cache speech by text, voice and rate independently of visual changes."""
    voice, rate = ep.get("voice", "en-US-AndrewNeural"), ep.get("rate", "+0%")
    vkey = hashlib.sha1(json.dumps([beat["say"], voice, rate]).encode()).hexdigest()[:14]
    mp3 = cache / f"voice_{vkey}.mp3"
    speech = _cached_metadata(mp3).get("speech")
    if _valid_duration(speech):
        return mp3, speech
    for attempt in range(1, 6):
        with TemporaryDirectory(dir=cache) as folder:
            staged = Path(folder) / mp3.name
            try:
                dur, _ = asyncio.run(synth_scene_tts(beat["say"], staged, voice, rate, "+0Hz"))
                if not _valid_duration(dur) or not staged.is_file() or not staged.stat().st_size:
                    raise ValueError("invalid speech")
            except Exception as exc:  # the free voice service drops requests now and then
                print(f"  beat {i:02d} voice attempt {attempt} failed: {type(exc).__name__}")
                if attempt < 5:
                    time.sleep(4 * attempt)
                continue
            _store_cache(staged, mp3, {"speech": dur})
            return mp3, dur
    raise RuntimeError(f"voice failed five times on beat {i}; try a non-multilingual voice")


def caption_cues(beat: dict, start: float, speech: float) -> list[tuple[float, float, str]]:
    sentences = [s.strip() for s in re.split(r"(?<=[.?!])\s+", beat.get("cap") or beat["say"]) if s.strip()]
    chars = sum(len(s) for s in sentences) or 1
    cues, st = [], start
    for s in sentences:
        seg = speech * len(s) / chars
        cues.append((st, st + seg, s))
        st += seg
    return cues


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(path: Path, cues: list[tuple[float, float, str]]) -> None:
    path.write_text("".join(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n{s}\n\n" for n, (a, b, s) in enumerate(cues, 1)),
                    encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--brand", default="", help="Brand JSON (colours, logo, fonts, music)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-beats", type=int, default=0)
    ap.add_argument("--final", action="store_true", help="Leave the draft tag off")
    ap.add_argument("--no-music", action="store_true")
    args = ap.parse_args()
    ep_path = Path(args.episode).resolve()
    ep = json.loads(ep_path.read_text(encoding="utf-8"))
    brand_path = Path(args.brand).resolve() if args.brand else None
    brand = Brand(brand_path)
    ctx = Ctx(ep, ep_path.parent, brand, not args.final)
    cache = ROOT / "out" / "cache" / ("data_explainer_" + hashlib.sha1(str(ep_path).encode()).hexdigest()[:10])
    cache.mkdir(parents=True, exist_ok=True)
    beats = ep["beats"][: args.max_beats] if args.max_beats else ep["beats"]
    brand_sig = brand_path.read_text(encoding="utf-8") if brand_path else ""
    clips, cues, t = [], [], 0.0
    for i, beat in enumerate(beats, 1):
        card = beat["card"]
        mp3, speech = voice_clip(ep, beat, cache, i)
        total = speech + TAIL
        inputs = [RENDER_VERSION, beat, ep.get("header_note"), ctx.draft, ep.get("items"),
                  ep.get("ladder"), brand_sig, mp3.name, speech, TAIL]
        key = hashlib.sha1(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:14]
        clip = cache / f"{key}.mp4"
        kind = _cached_metadata(clip).get("kind")
        if not isinstance(kind, str) or not kind.strip():
            with TemporaryDirectory(dir=cache) as folder:
                staged = Path(folder) / clip.name
                foot = (card.get("footage") or ep["items"][card["item"]].get("footage")) if card["type"] == "item" else None
                src = ctx.path(foot.get("clip")) if foot else None
                if src is not None:
                    top, panel = item_overlays(ctx, card)
                    tp, pp = Path(folder) / f"{key}_top.png", Path(folder) / f"{key}_panel.png"
                    top.save(tp)
                    panel.save(pp)
                    clip_from_footage(src, float(foot.get("start", 0)), tp, pp, mp3, total, staged)
                    kind = "footage"
                else:
                    pngs = []
                    for s, im in enumerate(STAGES[card["type"]](ctx, card)):
                        p = Path(folder) / f"{key}_s{s}.png"
                        im.save(p)
                        pngs.append(p)
                    clip_from_stills(pngs, stage_times(card, len(pngs), speech), mp3, total, staged)
                    kind = f"{len(pngs)} step" + ("s" if len(pngs) != 1 else "")
                _store_cache(staged, clip, {"kind": kind})
        cues += caption_cues(beat, t, speech)
        print(f"  beat {i:02d} {card['type']:8s} {total:6.2f}s  at {t:7.2f}s  {kind}")
        t += total
        clips.append(clip)
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    listing = cache / "concat.txt"
    listing.write_text("".join(f"file '{c.as_posix()}'\n" for c in clips), encoding="utf-8")
    joined = cache / "joined.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined)])
    tail = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(out)]
    if brand.music and not args.no_music:
        mix = f"[1:a]volume={brand.music_volume}[m];[0:a][m]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11[a]"
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(joined), "-stream_loop", "-1", "-i", str(brand.music),
             "-filter_complex", mix, "-map", "0:v", "-map", "[a]", "-c:v", "copy"] + tail)
    else:
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(joined), "-c:v", "copy",
             "-af", "loudnorm=I=-16:TP=-1.5:LRA=11"] + tail)
    write_srt(out.with_suffix(".srt"), cues)
    print(f"wrote {out} ({t:.1f}s, {len(clips)} beats) and {out.with_suffix('.srt').name} ({len(cues)} cues)")


if __name__ == "__main__":
    main()
