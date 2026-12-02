"""Format C, animated — build a data explainer as a HyperFrames project.

Reads the same episode JSON and brand JSON as generate_data_explainer.py and writes a
HyperFrames project (index.html + assets). Every element moves on one GSAP timeline:
photos drop in as tilted prints, plain figures count up on a tag, statuses land as a
stamp, underlines and arrows draw themselves, chart bars grow.

Usage:
  python scripts/build_data_explainer_hyperframes.py --episode content/examples/sample-data-explainer.json \
      --brand content/examples/brand.example.json --project out/hyperframes/sample_data_explainer [--max-beats N] [--final]
  npx -y hyperframes lint out/hyperframes/sample_data_explainer
  npx -y hyperframes render out/hyperframes/sample_data_explainer --fps 30 --output out/sample_data_explainer_animated.mp4

Rendering is slow: between two and a half and five times the video's length at 1080p
in the runs measured so far. Build a short section first with --max-beats and look at
frames before a full render.
"""

from __future__ import annotations

import argparse
import html as html_lib
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from generate_data_explainer import TAIL, Brand, Ctx, caption_cues, voice_clip, write_srt  # noqa: E402

TILTS = [-3.2, 2.6, -2.2, 3.4, -1.6, 2.0]


def esc(s: str) -> str:
    return html_lib.escape(str(s), quote=True)


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("command failed\n" + proc.stderr[-1500:])


def build_audio(ep: dict, beats: list[dict], brand: Brand, proj: Path) -> list[tuple[float, float]]:
    """Voice each beat, join the clips, add the music bed. Returns (start, speech) per beat."""
    work = proj / "audio_work"
    work.mkdir(parents=True, exist_ok=True)
    times, t, lines = [], 0.0, []
    for i, beat in enumerate(beats):
        mp3, speech = voice_clip(ep, beat, work, i + 1)
        wav = work / f"beat_{i:02d}.wav"
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-af", "aresample=48000,apad",
             "-t", f"{speech + TAIL:.3f}", "-ac", "2", str(wav)])
        lines.append(f"file '{wav.as_posix()}'\n")
        times.append((t, speech))
        t += speech + TAIL
    listing = work / "concat.txt"
    listing.write_text("".join(lines), encoding="utf-8")
    voice = work / "voice.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(voice)])
    master = proj / "assets" / "master_audio.wav"
    if brand.music:
        mix = f"[1:a]volume={brand.music_volume}[m];[0:a][m]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11[a]"
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(voice), "-stream_loop", "-1", "-i", str(brand.music),
             "-filter_complex", mix, "-map", "[a]", "-ar", "48000", "-ac", "2", str(master)])
    else:
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(voice), "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
             "-ar", "48000", "-ac", "2", str(master)])
    return times


def stage_photo(ctx: Ctx, proj: Path, key: str, name: str) -> str | None:
    """Copy an item's photo to its own file (HyperFrames wants one file per <img>)."""
    src = ctx.path(ctx.ep["items"][key].get("image"))
    if src is None:
        return None
    im = Image.open(src).convert("RGB")
    if im.width / im.height > 1.3:
        side = im.height
        left = (im.width - side) // 2
        im = im.crop((left, 0, left + side, side))
    im.thumbnail((1100, 1100))
    im.save(proj / "assets" / f"{name}.jpg", quality=90)
    return f"assets/{name}.jpg"


def plain_figure(label: str) -> tuple[str, int, str] | None:
    """Split '$13,500' or '1,200 km' into prefix, whole number and suffix. None if it is not one number."""
    m = re.fullmatch(r"(\D*?)([\d,]+)(\D*)", label.strip())
    if not m or not m.group(2).replace(",", ""):
        return None
    return m.group(1), int(m.group(2).replace(",", "")), m.group(3)


class Scene:
    def __init__(self, i: int, t0: float, speech: float) -> None:
        self.i, self.t0, self.speech = i, t0, speech
        self.html: list[str] = []
        self.js: list[str] = []

    def at(self, frac: float) -> float:
        return round(self.t0 + self.speech * frac, 3)

    def off(self, sec: float) -> float:
        return round(self.t0 + sec, 3)

    def el(self, name: str) -> str:
        return f"s{self.i}-{name}"

    def call(self, fn: str, name: str, *args) -> None:
        self.js.append(f'{fn}("#{self.el(name)}", {", ".join(json.dumps(a) for a in args)});')


def figure_tag(s: Scene, name: str, label: str, t: float, size: int = 150, cls: str = "") -> str:
    """An accent-coloured tag. A plain number counts up from zero."""
    fig = plain_figure(label)
    s.call("pop", name, t, -2.0)
    if fig:
        s.call("count", name + "-n", fig[1], round(t + 0.15, 3), fig[0], fig[2])
    start = esc(fig[0] + "0" + fig[2]) if fig else esc(label)
    return (f'<div class="tag h {cls}" id="{s.el(name)}" style="font-size:{size}px">'
            f'<span class="hole"></span><span id="{s.el(name + "-n")}">{start}</span></div>')


def print_html(s: Scene, name: str, photo: str | None, caption: str, style: str) -> str:
    inner = f'<img src="{photo}" alt="" />' if photo else f'<div class="noimg">{esc(caption)}</div>'
    cap = f'<div class="cap">{esc(caption)}</div>' if photo and caption else ""
    return f'<div class="print h" id="{s.el(name)}" style="{style}">{inner}{cap}</div>'


def scene_item(ctx: Ctx, proj: Path, s: Scene, card: dict) -> None:
    r = ctx.ep["items"][card["item"]]
    photo = stage_photo(ctx, proj, card["item"], f"s{s.i}_photo")
    s.html.append(print_html(s, "print", photo, r["name"], "left:120px;top:170px;width:760px;height:800px"))
    s.call("drop", "print", s.off(0.10), TILTS[s.i % len(TILTS)])
    right = ['<div class="col" style="left:960px;top:190px;width:880px">']
    if card.get("kicker"):
        right.append(f'<div class="kicker h" id="{s.el("kick")}">{esc(card["kicker"])}</div>')
        s.call("fade", "kick", s.off(0.25))
    right.append(f'<div class="name h" id="{s.el("name")}">{esc(r["name"])}</div>')
    s.call("slide", "name", s.off(0.40), 90, 0)
    if r.get("subtitle"):
        right.append(f'<div class="maker h" id="{s.el("maker")}">{esc(r["subtitle"])}</div>')
        s.call("fade", "maker", s.off(0.65))
    right.append(figure_tag(s, "fig", r["label"], s.off(0.95)))
    if r.get("status"):
        right.append(f'<div class="stamp h" id="{s.el("stamp")}">{esc(r["status"])}</div>')
        s.call("stamp", "stamp", s.at(0.48), -2.5 if s.i % 2 else 2.0)
    if r.get("specs"):
        right.append(f'<div class="specs h" id="{s.el("specs")}">{esc(r["specs"])}</div>')
        s.call("slide", "specs", s.at(0.62), 0, 30)
    right.append("</div>")
    s.html.append("".join(right))
    if r.get("source"):
        s.html.append(f'<div class="source h" id="{s.el("src")}" style="left:960px;top:960px">Source: {esc(r["source"])}</div>')
        s.call("fade", "src", s.off(1.9))


def heading_html(s: Scene, text: str, style: str) -> str:
    s.call("slide", "head", s.off(0.05), -60, 0)
    s.call("draw", "ul", s.off(0.45), 0.6)
    return (f'<div class="heading h" id="{s.el("head")}" style="{style}">{esc(text)}'
            f'<svg class="ul" viewBox="0 0 600 24"><path id="{s.el("ul")}" d="M4 14 Q 150 2 300 12 T 596 10" /></svg></div>')


def scene_compare(ctx: Ctx, proj: Path, s: Scene, card: dict) -> None:
    at = card.get("at") or [0.4, 0.85]
    s.html.append(heading_html(s, card["heading"], "left:120px;top:150px"))
    if card.get("image_item"):
        photo = stage_photo(ctx, proj, card["image_item"], f"s{s.i}_photo")
        s.html.append(print_html(s, "print", photo, ctx.ep["items"][card["image_item"]]["name"],
                                 "left:110px;top:330px;width:430px;height:560px"))
        s.call("drop", "print", s.off(0.15), -3.0)
    for side, name, x, t, rot in ((card["left"], "l", 610, s.off(0.45), -1.5), (card["right"], "r", 1260, s.at(at[0]), 1.5)):
        n = len(side["value"])
        tag = figure_tag(s, name + "p", side["value"], round(t + 0.3, 3), 80 if n < 9 else (52 if n < 15 else 36), "small")
        s.html.append(f'<div class="slip h {"hot" if name == "r" else ""}" id="{s.el(name)}" style="left:{x}px;top:330px">'
                      f'<div class="slip-label">{esc(side["label"])}</div>{tag}'
                      f'<div class="slip-note">{esc(side.get("note", ""))}</div></div>')
        s.call("pop", name, t, rot)
    s.html.append(f'<svg class="arrow" style="left:1130px;top:500px" width="200" height="120" viewBox="0 0 200 120">'
                  f'<path id="{s.el("arr")}" d="M10 70 Q 90 10 180 60 M150 34 L182 61 L142 80" /></svg>')
    s.call("draw", "arr", round(s.at(at[0]) - 0.35, 3), 0.5)
    if card.get("footer") and len(at) > 1:
        s.html.append(f'<div class="footer h" id="{s.el("foot")}" style="left:120px;top:925px">{esc(card["footer"])}</div>')
        s.call("slide", "foot", s.at(at[1]), 0, 40)


def scene_title(ctx: Ctx, proj: Path, s: Scene, card: dict) -> None:
    words = card["heading"].split()
    spans = "".join(f'<span class="w h" id="{s.el("w%d" % k)}">{esc(w)}</span> ' for k, w in enumerate(words))
    s.html.append(f'<div class="bigtitle" style="left:160px;top:270px;width:1600px">{spans}</div>')
    for k in range(len(words)):
        s.call("slide", f"w{k}", s.off(0.10 + 0.11 * k), 0, 50)
    if card.get("sub"):
        s.html.append(f'<div class="sub h" id="{s.el("sub")}" style="left:160px;top:720px">{esc(card["sub"])}'
                      f'<svg class="ul" viewBox="0 0 600 24"><path id="{s.el("ul")}" d="M4 14 Q 150 2 300 12 T 596 10" /></svg></div>')
        s.call("slide", "sub", s.at(0.42), -60, 0)
        s.call("draw", "ul", round(s.at(0.42) + 0.4, 3), 0.6)


def scene_chapter(ctx: Ctx, proj: Path, s: Scene, card: dict) -> None:
    s.html.append(f'<div class="chapnum h" id="{s.el("num")}" style="left:220px;top:300px">{esc(card.get("number", ""))}</div>')
    col = ['<div class="col" style="left:700px;top:330px;width:1120px">',
           f'<div class="chaphead h" id="{s.el("head")}">{esc(card["heading"])}</div>']
    s.call("pop", "num", s.off(0.05), -6)
    s.call("slide", "head", s.off(0.35), 120, 0)
    if card.get("sub"):
        col.append(f'<div class="sub h" id="{s.el("sub")}" style="margin-top:18px">{esc(card["sub"])}</div>')
        s.call("slide", "sub", s.off(0.75), 0, 30)
    s.html.append("".join(col) + "</div>")


def scene_text(ctx: Ctx, proj: Path, s: Scene, card: dict) -> None:
    s.html.append(heading_html(s, card["heading"], "left:160px;top:170px"))
    n = len(card["lines"])
    rows = []
    for k, line in enumerate(card["lines"]):
        rows.append(f'<div class="note h" id="{s.el("n%d" % k)}"><span class="dot"></span>{esc(line)}</div>')
        t = s.off(0.6) if k == 0 else s.at(0.85 * k / (n - 1))
        s.call("slide", f"n{k}", t, -70, 0)
    s.html.append(f'<div class="notes" style="left:170px;top:360px;width:1580px">{"".join(rows)}</div>')


def scene_ladder(ctx: Ctx, proj: Path, s: Scene, card: dict) -> None:
    s.html.append(f'<div class="heading h" id="{s.el("head")}" style="left:100px;top:130px;font-size:64px">{esc(card["heading"])}</div>')
    s.call("slide", "head", s.off(0.05), -60, 0)
    keys = card.get("items") or ctx.ep.get("ladder") or list(ctx.ep["items"])
    values = [float(ctx.ep["items"][k]["value"]) for k in keys]
    lo, hi = min(values), max(values)
    log = card.get("scale", "log") == "log" and lo > 0
    group = card.get("highlight_group")
    row_h = min(66, 720 // max(1, len(keys)))
    rows = []
    for k, key in enumerate(keys):
        r = ctx.ep["items"][key]
        v = float(r["value"])
        frac = (math.log10(v) - math.log10(lo * 0.8)) / (math.log10(hi * 1.05) - math.log10(lo * 0.8)) if log else (v / hi if hi else 0)
        w = int(700 * max(0.04, frac))
        hot = group is not None and r.get("group") == group
        y = 236 + k * row_h
        rows.append(f'<div class="lrow h" id="{s.el("row%d" % k)}" style="top:{y}px">'
                    f'<span class="lname {"b" if hot else ""}">{esc(r["name"])}</span><span class="ltag">{esc(r.get("tag", ""))}</span></div>'
                    f'<div class="lbar {"hot" if hot else ""}" id="{s.el("bar%d" % k)}" style="top:{y + 10}px;width:{w}px"></div>'
                    f'<div class="lfig h" id="{s.el("lp%d" % k)}" style="top:{y}px;left:{790 + w}px">{esc(r["label"])}</div>')
        t = s.at(0.05 + 0.55 * k / max(1, len(keys) - 1))
        s.call("fade", f"row{k}", t)
        s.call("grow", f"bar{k}", t)
        s.call("pop", f"lp{k}", round(t + 0.3, 3), 0)
    s.html.append("".join(rows))
    if card.get("legend"):
        parts = "".join(f'<span class="sw {"hot" if j == 0 else ""}"></span>{esc(text)} &nbsp;&nbsp; ' for j, text in enumerate(card["legend"][:2]))
        s.html.append(f'<div class="legend h" id="{s.el("leg")}" style="left:100px;top:{250 + len(keys) * row_h}px">{parts}</div>')
        s.call("fade", "leg", s.at(0.7))


def scene_end(ctx: Ctx, proj: Path, s: Scene, card: dict) -> None:
    s.html.append(f'<div class="endurl h" id="{s.el("url")}">{esc(card["heading"])}</div>')
    s.call("pop", "url", s.off(0.1), 0)
    s.html.append(f'<svg class="ul endul" viewBox="0 0 600 24"><path id="{s.el("ul")}" d="M4 14 Q 150 2 300 12 T 596 10" /></svg>')
    s.call("draw", "ul", s.off(0.6), 0.6)
    lines = card.get("lines", [])
    for k, line in enumerate(lines):
        s.html.append(f'<div class="endline h {"first" if k == 0 else ""}" id="{s.el("e%d" % k)}" style="top:{560 + k * 78}px">{esc(line)}</div>')
        s.call("slide", f"e{k}", s.at(0.15 + 0.6 * k / max(1, len(lines) - 1)), 0, 30)


BUILDERS = {"item": scene_item, "compare": scene_compare, "title": scene_title, "chapter": scene_chapter,
            "text": scene_text, "ladder": scene_ladder, "end": scene_end}

TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>__TITLE__</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@500;700;900&family=Patrick+Hand&display=swap" rel="stylesheet" />
  <script src="https://cdn.jsdelivr.net/npm/gsap@3/dist/gsap.min.js"></script>
  <style>
    :root { --paper: __PAPER__; --ink: __INK__; --accent: __ACCENT__; --primary: __PRIMARY__; }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    html, body { width: 1920px; height: 1080px; overflow: hidden; background: var(--paper); font-family: "Inter", "Segoe UI", sans-serif; color: var(--ink); }
    #root { position: relative; width: 1920px; height: 1080px; overflow: hidden; background-color: var(--paper);
      background-image: linear-gradient(color-mix(in srgb, var(--ink) 6%, transparent) 2px, transparent 2px), linear-gradient(90deg, color-mix(in srgb, var(--ink) 6%, transparent) 2px, transparent 2px);
      background-size: 60px 60px; }
    .h { visibility: hidden; opacity: 0; }
    .scene { position: absolute; inset: 0; visibility: hidden; opacity: 0; }
    .cam { position: absolute; inset: 0; transform-origin: 50% 55%; }
    .cam > * { position: absolute; }
    #hdr { position: absolute; left: 0; top: 0; width: 1920px; height: 104px; z-index: 50; }
    #hdr img { position: absolute; left: 60px; top: 14px; height: 76px; }
    #hdr .brand { position: absolute; left: 66px; top: 22px; font-weight: 900; font-size: 44px; color: var(--ink); }
    #hdr .chk { position: absolute; right: 70px; top: 26px; font-family: "Patrick Hand", sans-serif; font-size: 40px; color: var(--ink); }
    #hdr .draft { position: absolute; left: 50%; top: 24px; transform: translateX(-50%); background: #AA2828; color: #fff; font-weight: 700; font-size: 26px; padding: 8px 24px; border-radius: 10px; }
    #hdr .rule { position: absolute; left: 60px; right: 60px; top: 98px; height: 6px; background: var(--accent); border-radius: 3px; }
    #prog { position: absolute; left: 0; bottom: 0; height: 10px; width: 1920px; background: var(--primary); transform-origin: left center; z-index: 50; }
    .print { background: #fff; padding: 22px 22px 86px; border: 3px solid var(--ink); border-radius: 10px; box-shadow: 14px 16px 0 color-mix(in srgb, var(--ink) 22%, transparent); }
    .print img { width: 100%; height: 100%; object-fit: contain; display: block; background: #fff; }
    .print .noimg { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; text-align: center; font-weight: 900; font-size: 60px; color: var(--ink); background: color-mix(in srgb, var(--primary) 12%, #fff); }
    .print .cap { position: absolute; left: 0; right: 0; bottom: 16px; text-align: center; font-family: "Patrick Hand", sans-serif; font-size: 46px; color: var(--ink); }
    .col > * { position: relative; }
    .col > .tag, .col > .stamp { display: table; }
    .kicker { font-weight: 900; font-size: 30px; letter-spacing: 3px; color: var(--accent); margin-bottom: 10px; }
    .name { font-weight: 900; font-size: 86px; line-height: 1.02; }
    .maker { font-size: 38px; font-weight: 500; opacity: 0.8; margin-top: 12px; }
    .tag { display: inline-block; position: relative; margin-top: 34px; background: var(--accent); color: #fff; font-weight: 900; line-height: 1;
      padding: 26px 54px 30px 92px; border: 4px solid var(--ink); border-radius: 18px; box-shadow: 10px 12px 0 color-mix(in srgb, var(--ink) 25%, transparent); white-space: nowrap; font-variant-numeric: tabular-nums; }
    .tag .hole { position: absolute; left: 30px; top: 50%; width: 30px; height: 30px; margin-top: -15px; border-radius: 50%; background: var(--paper); border: 4px solid var(--ink); }
    .tag.small { margin-top: 26px; padding: 18px 34px 22px 70px; border-radius: 14px; }
    .tag.small .hole { left: 22px; width: 24px; height: 24px; margin-top: -12px; }
    .stamp { display: inline-block; margin-top: 44px; padding: 12px 26px; border: 5px solid var(--primary); color: var(--primary); border-radius: 10px;
      font-weight: 900; font-size: 38px; text-transform: uppercase; letter-spacing: 1px; background: color-mix(in srgb, var(--primary) 6%, transparent); max-width: 860px; }
    .specs { margin-top: 34px; font-family: "Patrick Hand", sans-serif; font-size: 50px; }
    .source { font-size: 27px; font-weight: 500; opacity: 0.8; }
    .heading { font-weight: 900; font-size: 84px; }
    .ul { display: block; width: 420px; height: 20px; margin-top: 6px; overflow: visible; }
    .ul path, .arrow path { fill: none; stroke: var(--accent); stroke-width: 9; stroke-linecap: round; stroke-linejoin: round; }
    .arrow path { stroke: var(--ink); stroke-width: 8; }
    .slip { width: 600px; min-height: 520px; background: #fff; border: 3px solid var(--ink); border-radius: 16px; padding: 44px 36px; box-shadow: 12px 14px 0 color-mix(in srgb, var(--ink) 20%, transparent); }
    .slip.hot { border-color: var(--accent); border-width: 5px; }
    .slip-label { font-weight: 900; font-size: 48px; }
    .slip-note { margin-top: 34px; font-family: "Patrick Hand", sans-serif; font-size: 42px; opacity: 0.8; line-height: 1.15; }
    .footer { white-space: nowrap; font-weight: 900; font-size: 42px; background: color-mix(in srgb, var(--accent) 28%, #fff); padding: 8px 22px; border-radius: 10px; }
    .bigtitle { font-weight: 900; font-size: 118px; line-height: 1.08; }
    .bigtitle .w { display: inline-block; }
    .sub { font-family: "Patrick Hand", sans-serif; font-size: 62px; color: var(--primary); }
    .chapnum { width: 380px; height: 380px; border-radius: 50%; background: var(--accent); border: 6px solid var(--ink); color: #fff; font-weight: 900; font-size: 260px;
      line-height: 360px; text-align: center; box-shadow: 14px 16px 0 color-mix(in srgb, var(--ink) 22%, transparent); }
    .chaphead { font-weight: 900; font-size: 108px; line-height: 1.05; }
    .notes .note { position: relative; font-size: 56px; font-weight: 700; margin-bottom: 40px; padding-left: 70px; line-height: 1.18; }
    .note .dot { position: absolute; left: 6px; top: 20px; width: 30px; height: 30px; border-radius: 50%; background: var(--accent); border: 4px solid var(--ink); }
    .lrow { left: 100px; width: 660px; font-size: 36px; height: 56px; }
    .lname { position: absolute; left: 0; top: 4px; font-weight: 500; }
    .lname.b { font-weight: 900; }
    .ltag { position: absolute; left: 480px; top: 6px; font-family: "Patrick Hand", sans-serif; font-size: 36px; opacity: 0.8; }
    .lbar { left: 770px; height: 40px; background: var(--primary); border: 3px solid var(--ink); border-radius: 8px; transform-origin: left center; }
    .lbar.hot { background: var(--accent); }
    .lfig { font-weight: 900; font-size: 36px; white-space: nowrap; }
    .legend { font-size: 30px; font-weight: 500; opacity: 0.85; }
    .sw { display: inline-block; width: 30px; height: 30px; background: var(--primary); border: 3px solid var(--ink); border-radius: 6px; vertical-align: -5px; margin-right: 10px; }
    .sw.hot { background: var(--accent); }
    .endurl { left: 0; width: 1920px; top: 250px; text-align: center; font-weight: 900; font-size: 140px; }
    .endul { left: 750px; top: 440px; }
    .endline { left: 0; width: 1920px; text-align: center; font-family: "Patrick Hand", sans-serif; font-size: 50px; opacity: 0.85; }
    .endline.first { font-family: "Inter", sans-serif; font-weight: 900; font-size: 52px; opacity: 1; }
  </style>
</head>
<body>
  <div id="root" data-composition-id="__COMP__" data-start="0" data-duration="__DUR__" data-width="1920" data-height="1080">
    <audio id="voice" src="assets/master_audio.wav" data-start="0" data-duration="__DUR__"></audio>
__SCENES__
    <div id="hdr">__LOGO__<div class="chk">__NOTE__</div>__DRAFT__<div class="rule"></div></div>
    <div id="prog"></div>
  </div>
  <script>
    const tl = gsap.timeline({ paused: true });
    function pop(sel, t, rot) { tl.fromTo(sel, { autoAlpha: 0, scale: 0.55, rotation: rot - 8 }, { autoAlpha: 1, scale: 1, rotation: rot, duration: 0.5, ease: "back.out(1.9)" }, t); }
    function drop(sel, t, rot) { tl.fromTo(sel, { autoAlpha: 0, y: -160, rotation: rot + 9, scale: 1.08 }, { autoAlpha: 1, y: 0, rotation: rot, scale: 1, duration: 0.6, ease: "back.out(1.4)" }, t); }
    function slide(sel, t, dx, dy) { tl.fromTo(sel, { autoAlpha: 0, x: dx, y: dy }, { autoAlpha: 1, x: 0, y: 0, duration: 0.5, ease: "power3.out" }, t); }
    function fade(sel, t) { tl.fromTo(sel, { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.4, ease: "power1.out" }, t); }
    function stamp(sel, t, rot) { tl.fromTo(sel, { autoAlpha: 0, scale: 2.4, rotation: rot - 10 }, { autoAlpha: 1, scale: 1, rotation: rot, duration: 0.28, ease: "power4.in" }, t);
      tl.fromTo(sel, { x: 0 }, { x: 5, duration: 0.05, yoyo: true, repeat: 3, ease: "none" }, t + 0.28); }
    function grow(sel, t) { tl.fromTo(sel, { scaleX: 0 }, { scaleX: 1, duration: 0.55, ease: "power2.out" }, t); }
    function count(sel, to, t, prefix, suffix) { const el = document.querySelector(sel); const o = { v: 0 };
      tl.to(o, { v: to, duration: 0.9, ease: "power2.out", onUpdate: () => { el.textContent = prefix + Math.round(o.v).toLocaleString("en-US") + suffix; } }, t); }
    function draw(sel, t, dur) { const p = document.querySelector(sel); const len = p.getTotalLength();
      gsap.set(p, { strokeDasharray: len, strokeDashoffset: len });
      tl.to(p, { strokeDashoffset: 0, duration: dur, ease: "power2.inOut" }, t); }
    function scene(id, t0, t1, last) {
      tl.fromTo("#" + id, { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.25, ease: "none" }, t0);
      tl.fromTo("#" + id + " .cam", { scale: 1, x: 0 }, { scale: 1.045, x: -12, duration: t1 - t0, ease: "none" }, t0);
      if (!last) tl.set("#" + id, { autoAlpha: 0 }, t1);
    }
    gsap.set(".lbar", { scaleX: 0 });
__JS__
    tl.fromTo("#prog", { scaleX: 0 }, { scaleX: 1, duration: __DUR__, ease: "none" }, 0);
    window.__timelines = window.__timelines || {};
    window.__timelines["__COMP__"] = tl;
  </script>
</body>
</html>
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--brand", default="")
    ap.add_argument("--project", required=True, help="Folder to write the HyperFrames project into")
    ap.add_argument("--max-beats", type=int, default=0)
    ap.add_argument("--final", action="store_true", help="Leave the draft tag off")
    args = ap.parse_args()
    ep_path = Path(args.episode).resolve()
    ep = json.loads(ep_path.read_text(encoding="utf-8"))
    brand = Brand(Path(args.brand).resolve() if args.brand else None)
    ctx = Ctx(ep, ep_path.parent, brand, not args.final)
    proj = Path(args.project).resolve()
    (proj / "assets").mkdir(parents=True, exist_ok=True)
    beats = ep["beats"][: args.max_beats] if args.max_beats else ep["beats"]
    times = build_audio(ep, beats, brand, proj)
    total = round(times[-1][0] + times[-1][1] + TAIL, 3)
    comp = re.sub(r"[^a-z0-9]+", "-", proj.name.lower()).strip("-") or "data-explainer"
    scenes_html, js, cues = [], [], []
    for i, (beat, (t0, speech)) in enumerate(zip(beats, times)):
        s = Scene(i, t0, speech)
        BUILDERS[beat["card"]["type"]](ctx, proj, s, beat["card"])
        t1 = round(t0 + speech + TAIL, 3)
        scenes_html.append(f'    <div class="scene" id="s{i}"><div class="cam">\n      ' + "\n      ".join(s.html) + "\n    </div></div>")
        js.append(f'    scene("s{i}", {round(t0, 3)}, {t1}, {"true" if i == len(beats) - 1 else "false"});')
        js += ["    " + line for line in s.js]
        cues += caption_cues(beat, t0, speech)
    if brand.logo:
        shutil.copyfile(brand.logo, proj / "assets" / ("logo" + brand.logo.suffix.lower()))
        logo = f'<img src="assets/logo{brand.logo.suffix.lower()}" alt="" />'
    else:
        logo = f'<div class="brand">{esc(brand.name)}</div>'
    colors = brand.hex
    html = (TEMPLATE.replace("__COMP__", comp).replace("__DUR__", f"{total:.3f}")
            .replace("__TITLE__", esc(ep.get("title", "Data explainer")))
            .replace("__PAPER__", colors.get("paper", "#f4f7fa")).replace("__INK__", colors.get("ink", colors["header_text"]))
            .replace("__ACCENT__", colors["accent"]).replace("__PRIMARY__", colors["primary"])
            .replace("__LOGO__", logo).replace("__NOTE__", esc(ep.get("header_note", "")))
            .replace("__DRAFT__", "" if args.final else f'<div class="draft">{esc(brand.draft_label)}</div>')
            .replace("__SCENES__", "\n".join(scenes_html)).replace("__JS__", "\n".join(js)))
    (proj / "index.html").write_text(html, encoding="utf-8")
    write_srt(proj / "captions.srt", cues)
    print(f"built {proj} | {len(beats)} scenes | {total:.2f}s | captions.srt ({len(cues)} cues)")


if __name__ == "__main__":
    main()
