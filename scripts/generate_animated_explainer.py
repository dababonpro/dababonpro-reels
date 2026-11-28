"""Render an animated 9:16 explainer Reel synced to neural TTS + kinetic captions."""

from __future__ import annotations

import asyncio
import math
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from generate_story_reel import (
    ACCENT,
    BG_COLOR,
    BORDER_COLOR,
    CARD_BG,
    CARD_H,
    CARD_W,
    CARD_X,
    CARD_Y,
    GREEN,
    HEIGHT,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TITLEBAR_BG,
    WIDTH,
    draw_kinetic_caption,
    load_font,
    synth_scene_tts,
    wrap_text,
)

YELLOW = (250, 204, 21)
RED = (248, 81, 73)


def base_card(tag: str, headline: str, window_title: str) -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), BG_COLOR)
    draw = ImageDraw.Draw(img)
    font_tag = load_font(24, bold=True)
    font_head = load_font(44, bold=True)
    font_title = load_font(24, bold=True)
    font_footer = load_font(24, bold=True)

    tw = draw.textbbox((0, 0), tag, font=font_tag)[2] + 44
    tx = (WIDTH - tw) // 2
    draw.rounded_rectangle([tx, 130, tx + tw, 178], radius=24, fill=(18, 36, 62), outline=(31, 111, 235), width=2)
    draw.text((WIDTH // 2, 154), tag, font=font_tag, fill=(147, 197, 253), anchor="mm")

    y = 215
    for line in wrap_text(draw, headline, font_head, WIDTH - 140)[:3]:
        draw.text((WIDTH // 2, y), line, font=font_head, fill=TEXT_PRIMARY, anchor="mt")
        y += 56

    draw.rounded_rectangle([CARD_X - 2, CARD_Y - 2, CARD_X + CARD_W + 2, CARD_Y + CARD_H + 2], radius=22, fill=CARD_BG, outline=BORDER_COLOR, width=2)
    draw.rounded_rectangle([CARD_X, CARD_Y, CARD_X + CARD_W, CARD_Y + 54], radius=20, fill=TITLEBAR_BG)
    draw.rectangle([CARD_X, CARD_Y + 34, CARD_X + CARD_W, CARD_Y + 54], fill=TITLEBAR_BG)
    for idx, col in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        cx = CARD_X + 26 + idx * 24
        draw.ellipse([cx - 7, CARD_Y + 20, cx + 7, CARD_Y + 34], fill=col)
    draw.text((CARD_X + CARD_W // 2, CARD_Y + 27), window_title, font=font_title, fill=TEXT_MUTED, anchor="mm")
    draw.text((WIDTH // 2, HEIGHT - 110), "DababonPro  •  AI Explained Simply", font=font_footer, fill=TEXT_MUTED, anchor="mm")
    return img


def anim_autocomplete(img: Image.Image, p: float) -> None:
    """Scene 1: Phone typing 'The cat sat on the...' + autocomplete 'mat'."""
    draw = ImageDraw.Draw(img)
    cx, cy = WIDTH // 2, CARD_Y + 520
    # Phone body
    pw, ph = 520, 680
    px, py = cx - pw // 2, cy - ph // 2
    draw.rounded_rectangle([px, py, px + pw, py + ph], radius=44, fill=(18, 24, 36), outline=(56, 139, 253), width=3)
    draw.rounded_rectangle([cx - 60, py + 22, cx + 60, py + 34], radius=6, fill=(48, 54, 61))

    font_msg = load_font(34, bold=True)
    font_chip = load_font(28, bold=True)
    full_text = "The cat sat on the "
    typed_len = min(len(full_text), int(len(full_text) * min(1.0, p / 0.55)))
    shown = full_text[:typed_len] + ("mat." if p > 0.78 else ("|" if int(p * 10) % 2 == 0 else ""))

    # Chat bubble
    draw.rounded_rectangle([px + 36, py + 110, px + pw - 36, py + 250], radius=24, fill=(24, 38, 64), outline=ACCENT, width=2)
    draw.text((px + 60, py + 162), shown, font=font_msg, fill=TEXT_PRIMARY)

    # Autocomplete suggestion bar
    if p > 0.45:
        chips = [("mat", "91%", True), ("rug", "6%", False), ("floor", "3%", False)]
        bx = px + 36
        by = py + 310
        for word, pct, win in chips:
            cw = 138
            is_chosen = win and p > 0.68
            fill = YELLOW if is_chosen else (28, 36, 50)
            fg = BG_COLOR if is_chosen else TEXT_PRIMARY
            draw.rounded_rectangle([bx, by, bx + cw, by + 94], radius=16, fill=fill, outline=ACCENT if win else BORDER_COLOR, width=2)
            draw.text((bx + cw // 2, by + 32), word, font=font_chip, fill=fg, anchor="mm")
            draw.text((bx + cw // 2, by + 68), pct, font=load_font(20), fill=fg if is_chosen else TEXT_MUTED, anchor="mm")
            bx += cw + 17


def anim_model_vs_assistant(img: Image.Image, p: float) -> None:
    """Scene 2: LLM core emitting chunks + Tools/Instructions connecting."""
    draw = ImageDraw.Draw(img)
    cx, cy = WIDTH // 2, CARD_Y + 460
    pulse = 10 * math.sin(p * math.pi * 6)

    # Central LLM node
    r = int(115 + pulse * 0.4)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(20, 42, 74), outline=ACCENT, width=4)
    draw.text((cx, cy - 10), "LLM", font=load_font(46, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.text((cx, cy + 32), "Generates text", font=load_font(20), fill=ACCENT, anchor="mm")

    # Emitted token blocks moving down
    for idx, tok in enumerate(["[tok 1]", "[tok 2]", "[tok 3]"]):
        appear = max(0.0, min(1.0, (p - idx * 0.12) / 0.25))
        if appear > 0:
            tx = cx - 190 + idx * 190
            ty = cy + 205 + int((1.0 - appear) * -30)
            draw.rounded_rectangle([tx - 72, ty - 28, tx + 72, ty + 28], radius=12, fill=(24, 34, 48), outline=GREEN, width=2)
            draw.text((tx, ty), tok, font=load_font(24, mono=True), fill=GREEN, anchor="mm")

    # Tools & Instructions slide in after p > 0.35
    slide = max(0.0, min(1.0, (p - 0.35) / 0.35))
    if slide > 0:
        lx = int(CARD_X + 185 - (1.0 - slide) * 120)
        rx = int(CARD_X + CARD_W - 185 + (1.0 - slide) * 120)
        ny = CARD_Y + 210
        draw.line([(lx, ny + 48), (cx - 75, cy - 75)], fill=YELLOW, width=4)
        draw.line([(rx, ny + 48), (cx + 75, cy - 75)], fill=YELLOW, width=4)
        for nx, label, sub in [(lx, "TOOLS", "Search / APIs"), (rx, "RULES", "Instructions")]:
            draw.rounded_rectangle([nx - 115, ny - 48, nx + 115, ny + 48], radius=18, fill=(38, 32, 16), outline=YELLOW, width=3)
            draw.text((nx, ny - 12), label, font=load_font(26, bold=True), fill=YELLOW, anchor="mm")
            draw.text((nx, ny + 20), sub, font=load_font(20), fill=TEXT_PRIMARY, anchor="mm")


def anim_limits(img: Image.Image, p: float) -> None:
    """Scene 3: Standalone model blocked from private files & live news."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    items = [
        ("Training Cutoff", "No today's news", 0.05),
        ("Private Files", "Locked without tools", 0.30),
        ("When Unsure", "May guess an answer", 0.55),
    ]
    y = CARD_Y + 230
    for title, sub, start in items:
        t = max(0.0, min(1.0, (p - start) / 0.22))
        if t > 0:
            offset = int((1.0 - t) * 60)
            draw.rounded_rectangle([CARD_X + 70 + offset, y, CARD_X + CARD_W - 70 + offset, y + 145], radius=20, fill=(38, 18, 22), outline=RED, width=3)
            draw.text((CARD_X + 110 + offset, y + 48), f"[!]  {title}", font=load_font(34, bold=True), fill=TEXT_PRIMARY, anchor="lm")
            draw.text((CARD_X + 110 + offset, y + 100), sub, font=load_font(26), fill=TEXT_MUTED, anchor="lm")
        y += 195


def anim_cta(img: Image.Image, p: float, label: str = "Part 1 of 11  •  LLMs") -> None:
    """Scene 4: Series checklist + Save CTA."""
    draw = ImageDraw.Draw(img)
    cx, cy = WIDTH // 2, CARD_Y + 470
    scale = 0.92 + 0.08 * math.sin(p * math.pi)
    bw, bh = int(660 * scale), int(260 * scale)
    draw.rounded_rectangle([cx - bw // 2, cy - bh // 2, cx + bw // 2, cy + bh // 2], radius=28, fill=(18, 36, 62), outline=YELLOW, width=4)
    draw.text((cx, cy - 42), label, font=load_font(30, bold=True), fill=YELLOW, anchor="mm")
    draw.text((cx, cy + 20), "Save this for later", font=load_font(44, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.text((cx, cy + 78), "Follow @DababonPro", font=load_font(28, bold=True), fill=ACCENT, anchor="mm")


def anim_rag_open_book(img: Image.Image, p: float) -> None:
    """Part 2 Scene 1: Closed-Book Test vs Open-Book Test."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    # Top card: Closed-book
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 140, CARD_X + CARD_W - 70, CARD_Y + 370], radius=22, fill=(38, 18, 22), outline=RED, width=3)
    draw.text((cx, CARD_Y + 215), "Closed-Book Test (LLM Only)", font=load_font(32, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.text((cx, CARD_Y + 280), "Guesses from memory when unsure", font=load_font(26), fill=RED, anchor="mm")

    # Bottom card: Open-book slides/lights up
    t = max(0.0, min(1.0, (p - 0.35) / 0.35))
    if t > 0:
        oy = int((1.0 - t) * 50)
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 450 + oy, CARD_X + CARD_W - 70, CARD_Y + 700 + oy], radius=22, fill=(16, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 530 + oy), "Open-Book Test (RAG)", font=load_font(34, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 600 + oy), "Looks up real pages before answering", font=load_font(26), fill=GREEN, anchor="mm")


def anim_rag_search(img: Image.Image, p: float) -> None:
    """Part 2 Scene 2: Question -> Search Folder -> Pull Pages -> LLM."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    steps = [
        ("1. Your Question", "Ask about your own data", ACCENT, 0.0),
        ("2. Search Folder", "Finds matching doc pages", YELLOW, 0.28),
        ("3. Read & Answer", "LLM reads pulled pages first", GREEN, 0.56),
    ]
    y = CARD_Y + 160
    for idx, (title, sub, col, start) in enumerate(steps):
        t = max(0.0, min(1.0, (p - start) / 0.22))
        if t > 0:
            draw.rounded_rectangle([CARD_X + 90, y, CARD_X + CARD_W - 90, y + 145], radius=20, fill=(20, 28, 42), outline=col, width=3)
            draw.text((cx, y + 48), title, font=load_font(34, bold=True), fill=col, anchor="mm")
            draw.text((cx, y + 100), sub, font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")
            if idx < 2 and p > start + 0.18:
                draw.line([(cx, y + 148), (cx, y + 205)], fill=col, width=4)
        y += 210


def anim_rag_limits(img: Image.Image, p: float) -> None:
    """Part 2 Scene 3: Cited source + Check important facts."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 180, CARD_X + CARD_W - 70, CARD_Y + 460], radius=22, fill=(18, 36, 62), outline=ACCENT, width=3)
    draw.text((cx, CARD_Y + 260), "Answer with Retrieved Sources", font=load_font(32, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.rounded_rectangle([cx - 180, CARD_Y + 325, cx + 180, CARD_Y + 390], radius=14, fill=(22, 46, 36), outline=GREEN, width=2)
    draw.text((cx, CARD_Y + 357), "Source: handbook.pdf p.4", font=load_font(24, mono=True), fill=GREEN, anchor="mm")

    if p > 0.42:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 530, CARD_X + CARD_W - 70, CARD_Y + 720], radius=22, fill=(42, 32, 16), outline=YELLOW, width=3)
        draw.text((cx, CARD_Y + 595), "[!]  Search can still miss things", font=load_font(30, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 655), "Always verify important facts", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_mcp_mess(img: Image.Image, p: float) -> None:
    """Part 3 Scene 1: AI App tangled with custom wiring to each tool."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    # Left box: AI App
    ax, ay = CARD_X + 180, CARD_Y + 460
    draw.rounded_rectangle([ax - 110, ay - 70, ax + 110, ay + 70], radius=20, fill=(24, 38, 64), outline=ACCENT, width=3)
    draw.text((ax, ay), "AI App", font=load_font(32, bold=True), fill=TEXT_PRIMARY, anchor="mm")

    tools = [("Calendar", CARD_Y + 230), ("Folder", CARD_Y + 460), ("Database", CARD_Y + 690)]
    tx = CARD_X + CARD_W - 190
    for idx, (name, ty) in enumerate(tools):
        appear = max(0.0, min(1.0, (p - idx * 0.18) / 0.25))
        if appear > 0:
            # Tangled custom wire
            mid_x = (ax + 110 + tx - 115) // 2
            jitter = int(35 * math.sin(p * 8 + idx * 2))
            draw.line([(ax + 110, ay), (mid_x, ty + jitter), (tx - 115, ty)], fill=RED, width=4)
            draw.text((mid_x, ty + jitter - 24), "custom", font=load_font(20, mono=True), fill=RED, anchor="mm")
            draw.rounded_rectangle([tx - 115, ty - 50, tx + 115, ty + 50], radius=18, fill=(38, 22, 24), outline=RED, width=3)
            draw.text((tx, ty), name, font=load_font(28, bold=True), fill=TEXT_PRIMARY, anchor="mm")


def anim_mcp_usbc(img: Image.Image, p: float) -> None:
    """Part 3 Scene 2: One central MCP USB-C hub bridging AI Apps to Tools."""
    draw = ImageDraw.Draw(img)
    cx, cy = WIDTH // 2, CARD_Y + 460

    # Left: AI App, Right: Tools & Data
    lx, rx = CARD_X + 165, CARD_X + CARD_W - 165
    draw.rounded_rectangle([lx - 105, cy - 65, lx + 105, cy + 65], radius=20, fill=(20, 36, 60), outline=ACCENT, width=3)
    draw.text((lx, cy), "AI App", font=load_font(30, bold=True), fill=TEXT_PRIMARY, anchor="mm")

    draw.rounded_rectangle([rx - 105, cy - 65, rx + 105, cy + 65], radius=20, fill=(18, 42, 34), outline=GREEN, width=3)
    draw.text((rx, cy - 12), "Tools", font=load_font(28, bold=True), fill=GREEN, anchor="mm")
    draw.text((rx, cy + 20), "& Data", font=load_font(24), fill=TEXT_PRIMARY, anchor="mm")

    # Connection lines snap in
    snap = max(0.0, min(1.0, p / 0.45))
    draw.line([(lx + 105, cy), (cx - 110, cy)], fill=YELLOW, width=5)
    draw.line([(cx + 110, cy), (rx - 105, cy)], fill=YELLOW, width=5)

    # Central MCP USB-C hub
    r = int(95 + 15 * snap)
    draw.rounded_rectangle([cx - r, cy - 75, cx + r, cy + 75], radius=24, fill=(38, 32, 16), outline=YELLOW, width=4)
    draw.text((cx, cy - 16), "MCP", font=load_font(42, bold=True), fill=YELLOW, anchor="mm")
    draw.text((cx, cy + 28), "USB-C Standard", font=load_font(20, bold=True), fill=TEXT_PRIMARY, anchor="mm")


def anim_mcp_reuse(img: Image.Image, p: float) -> None:
    """Part 3 Scene 3: Build 1 MCP connector -> compatible clients discover tools."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    by = CARD_Y + 670
    draw.rounded_rectangle([cx - 210, by - 55, cx + 210, by + 55], radius=20, fill=(38, 32, 16), outline=YELLOW, width=4)
    draw.text((cx, by - 10), "1 MCP Connector", font=load_font(30, bold=True), fill=YELLOW, anchor="mm")
    draw.text((cx, by + 24), "Built once", font=load_font(22), fill=TEXT_PRIMARY, anchor="mm")

    clients = [("Client A", CARD_X + 185), ("Client B", cx), ("Client C", CARD_X + CARD_W - 185)]
    ty = CARD_Y + 260
    for idx, (label, tx) in enumerate(clients):
        t = max(0.0, min(1.0, (p - idx * 0.16) / 0.25))
        if t > 0:
            draw.line([(cx, by - 55), (tx, ty + 55)], fill=GREEN, width=4)
            draw.rounded_rectangle([tx - 105, ty - 50, tx + 105, ty + 50], radius=18, fill=(18, 42, 34), outline=GREEN, width=3)
            draw.text((tx, ty), label, font=load_font(26, bold=True), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.55:
        draw.text((cx, CARD_Y + 460), "Discover tools without rewriting", font=load_font(28, bold=True), fill=ACCENT, anchor="mm")


def anim_skills_recipe(img: Image.Image, p: float) -> None:
    """Part 4 Scene 1: Repeating instructions vs Saved Recipe Card."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    # Top: repeated prompts
    draw.rounded_rectangle([CARD_X + 80, CARD_Y + 140, CARD_X + CARD_W - 80, CARD_Y + 370], radius=22, fill=(38, 18, 22), outline=RED, width=3)
    draw.text((cx, CARD_Y + 210), "Re-typing Instructions Daily", font=load_font(32, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.text((cx, CARD_Y + 275), "\"Use this format, tone, rules...\"", font=load_font(24, mono=True), fill=RED, anchor="mm")

    t = max(0.0, min(1.0, (p - 0.35) / 0.35))
    if t > 0:
        oy = int((1.0 - t) * 50)
        draw.rounded_rectangle([CARD_X + 80, CARD_Y + 450 + oy, CARD_X + CARD_W - 80, CARD_Y + 700 + oy], radius=22, fill=(38, 32, 16), outline=YELLOW, width=4)
        draw.text((cx, CARD_Y + 530 + oy), "AI Skill = Saved Recipe Card", font=load_font(34, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 600 + oy), "Write once, load when needed", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_skills_bundle(img: Image.Image, p: float) -> None:
    """Part 4 Scene 2: SKILL.md bundles Format, Tone, Steps -> Assistant."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([cx - 220, CARD_Y + 150, cx + 220, CARD_Y + 260], radius=20, fill=(24, 38, 64), outline=ACCENT, width=3)
    draw.text((cx, CARD_Y + 205), "SKILL.md", font=load_font(34, mono=True, bold=True), fill=ACCENT, anchor="mm")

    pills = [("Format", CARD_X + 190), ("Tone", cx), ("Steps", CARD_X + CARD_W - 190)]
    py = CARD_Y + 380
    for idx, (label, px) in enumerate(pills):
        if p > idx * 0.15:
            draw.line([(cx, CARD_Y + 260), (px, py - 45)], fill=YELLOW, width=3)
            draw.rounded_rectangle([px - 105, py - 45, px + 105, py + 45], radius=16, fill=(38, 32, 16), outline=YELLOW, width=3)
            draw.text((px, py), label, font=load_font(28, bold=True), fill=YELLOW, anchor="mm")

    if p > 0.5:
        draw.line([(cx, py + 55), (cx, CARD_Y + 585)], fill=GREEN, width=4)
        draw.rounded_rectangle([cx - 210, CARD_Y + 585, cx + 210, CARD_Y + 700], radius=22, fill=(18, 42, 34), outline=GREEN, width=3)
        draw.text((cx, CARD_Y + 642), "Loaded by Assistant", font=load_font(30, bold=True), fill=GREEN, anchor="mm")


def anim_skills_limits(img: Image.Image, p: float) -> None:
    """Part 4 Scene 3: Consistent guide + Clear checks still matter."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 200, CARD_X + CARD_W - 70, CARD_Y + 420], radius=22, fill=(18, 42, 34), outline=GREEN, width=3)
    draw.text((cx, CARD_Y + 280), "[ok] Guides Assistant Consistently", font=load_font(32, bold=True), fill=GREEN, anchor="mm")
    draw.text((cx, CARD_Y + 345), "Repeatable structure & tone", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.42:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 500, CARD_X + CARD_W - 70, CARD_Y + 720], radius=22, fill=(42, 32, 16), outline=YELLOW, width=3)
        draw.text((cx, CARD_Y + 580), "[!] Not a 100% Guarantee", font=load_font(32, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 645), "Clear checks still matter", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_ctx_backpack(img: Image.Image, p: float) -> None:
    """Part 5 Scene 1: Doctor visit analogy — 'I feel sick' vs Symptoms + History."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 140, CARD_X + CARD_W - 70, CARD_Y + 370], radius=22, fill=(38, 18, 22), outline=RED, width=3)
    draw.text((cx, CARD_Y + 210), "\"Doctor, I feel sick.\"", font=load_font(34, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.text((cx, CARD_Y + 280), "No symptoms or history -> Doctor must guess", font=load_font(24), fill=RED, anchor="mm")

    t = max(0.0, min(1.0, (p - 0.35) / 0.35))
    if t > 0:
        oy = int((1.0 - t) * 50)
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 450 + oy, CARD_X + CARD_W - 70, CARD_Y + 710 + oy], radius=22, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 520 + oy), "With Clear Context:", font=load_font(32, bold=True), fill=GREEN, anchor="mm")
        draw.text((cx, CARD_Y + 580 + oy), "39C fever • 2 days • Allergy list", font=load_font(26, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 640 + oy), "Fast, accurate diagnosis", font=load_font(24), fill=TEXT_PRIMARY, anchor="mm")


def anim_ctx_pack(img: Image.Image, p: float) -> None:
    """Part 5 Scene 2: Actual usage — Rules, Relevant File, Exact Error."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    items = [
        ("1. Key Rules", "Constraints & goal", ACCENT, 0.0),
        ("2. Relevant File", "Only lines that matter", YELLOW, 0.28),
        ("3. Exact Error", "Actual traceback", GREEN, 0.56),
    ]
    y = CARD_Y + 170
    for title, sub, col, start in items:
        t = max(0.0, min(1.0, (p - start) / 0.22))
        if t > 0:
            ox = int((1.0 - t) * 50)
            draw.rounded_rectangle([CARD_X + 85 + ox, y, CARD_X + CARD_W - 85 + ox, y + 150], radius=20, fill=(18, 34, 48), outline=col, width=3)
            draw.text((cx + ox, y + 50), title, font=load_font(34, bold=True), fill=col, anchor="mm")
            draw.text((cx + ox, y + 105), sub, font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")
        y += 205


def anim_ctx_payoff(img: Image.Image, p: float) -> None:
    """Part 5 Scene 3: Concrete bug-fix example (50 files vs auth.py L40-65)."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 170, CARD_X + CARD_W - 70, CARD_Y + 390], radius=22, fill=(38, 18, 22), outline=RED, width=3)
    draw.text((cx, CARD_Y + 245), "Before: \"Fix login\" + 50 files", font=load_font(30, bold=True), fill=RED, anchor="mm")
    draw.text((cx, CARD_Y + 315), "Model gets lost in noise", font=load_font(25), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.35:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 470, CARD_X + CARD_W - 70, CARD_Y + 730], radius=22, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 540), "After: Curated Context", font=load_font(32, bold=True), fill=GREEN, anchor="mm")
        draw.text((cx, CARD_Y + 605), "auth.py #L40-65 + TokenExpiredError", font=load_font(24, mono=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 665), "[ok] Clean 3-line fix", font=load_font(26, bold=True), fill=TEXT_PRIMARY, anchor="mm")


def anim_harness_bike(img: Image.Image, p: float) -> None:
    """Part 6 Scene 1: Fast Engine (LLM) + Brakes & Helmet (Harness)."""
    draw = ImageDraw.Draw(img)
    cx, cy = WIDTH // 2, CARD_Y + 460
    # Outer protective harness ring
    if p > 0.35:
        draw.rounded_rectangle([cx - 260, cy - 210, cx + 260, cy + 210], radius=36, fill=(24, 34, 24), outline=YELLOW, width=5)
        draw.text((cx, cy - 160), "HARNESS (Brakes + Helmet)", font=load_font(28, bold=True), fill=YELLOW, anchor="mm")
    # Inner fast engine
    draw.rounded_rectangle([cx - 190, cy - 85, cx + 190, cy + 125], radius=24, fill=(20, 36, 62), outline=ACCENT, width=3)
    draw.text((cx, cy + 5), "LLM Engine", font=load_font(36, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.text((cx, cy + 55), "Raw speed & generation", font=load_font(24), fill=ACCENT, anchor="mm")


def anim_harness_usage(img: Image.Image, p: float) -> None:
    """Part 6 Scene 2: Tool Permissions, Sandbox, Automated Checks."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    layers = [
        ("1. Tool Permissions", "Approve risky actions first", ACCENT, 0.0),
        ("2. Isolated Sandbox", "Keep edits contained", YELLOW, 0.28),
        ("3. Automated Checks", "Run tests before finishing", GREEN, 0.56),
    ]
    y = CARD_Y + 170
    for title, sub, col, start in layers:
        if p > start:
            draw.rounded_rectangle([CARD_X + 85, y, CARD_X + CARD_W - 85, y + 150], radius=20, fill=(18, 30, 44), outline=col, width=3)
            draw.text((cx, y + 50), title, font=load_font(34, bold=True), fill=col, anchor="mm")
            draw.text((cx, y + 105), sub, font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")
        y += 205


def anim_harness_example(img: Image.Image, p: float) -> None:
    """Part 6 Scene 3: Real example — verify_reel.py catching bad renders."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 180, CARD_X + CARD_W - 70, CARD_Y + 340], radius=20, fill=(22, 27, 34), outline=ACCENT, width=3)
    draw.text((cx, CARD_Y + 260), "$ python scripts/verify_reel.py", font=load_font(28, mono=True, bold=True), fill=ACCENT, anchor="mm")

    checks = [
        ("[ok] Resolution: 1080x1920 h264", GREEN, 0.30),
        ("[ok] Audio: -28.1 dB (non-silent)", GREEN, 0.55),
        ("[!]  Blocks silent/broken MP4s", YELLOW, 0.78),
    ]
    y = CARD_Y + 410
    for text, col, start in checks:
        if p > start:
            draw.rounded_rectangle([CARD_X + 70, y, CARD_X + CARD_W - 70, y + 95], radius=16, fill=(18, 32, 34), outline=col, width=2)
            draw.text((cx, y + 47), text, font=load_font(26, mono=True, bold=True), fill=col, anchor="mm")
        y += 120


def anim_harness_limits(img: Image.Image, p: float) -> None:
    """Part 6 Scene 4: Honest limit."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 210, CARD_X + CARD_W - 70, CARD_Y + 430], radius=22, fill=(42, 32, 16), outline=YELLOW, width=3)
    draw.text((cx, CARD_Y + 290), "[!] Not 100% Foolproof", font=load_font(34, bold=True), fill=YELLOW, anchor="mm")
    draw.text((cx, CARD_Y + 355), "Can't prevent every mistake", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.38:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 500, CARD_X + CARD_W - 70, CARD_Y + 710], radius=22, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 575), "[ok] Catches Risky Errors Early", font=load_font(32, bold=True), fill=GREEN, anchor="mm")
        draw.text((cx, CARD_Y + 640), "Before anything ships to prod", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_graph_corkboard(img: Image.Image, p: float) -> None:
    """Part 7 Scene 1: Separate index cards only (matching narration)."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.text((cx, CARD_Y + 210), "Normal Search: Separate Index Cards", font=load_font(30, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    cards = [
        (cx - 250, CARD_Y + 370, "Note 1", "\"budget\""),
        (cx, CARD_Y + 370, "Note 2", "\"budget\""),
        (cx + 250, CARD_Y + 370, "Note 3", "\"budget\""),
    ]
    for idx, (x, y, title, word) in enumerate(cards):
        if p > idx * 0.16:
            draw.rounded_rectangle([x - 105, y - 80, x + 105, y + 80], radius=16, fill=(28, 34, 46), outline=BORDER_COLOR, width=3)
            draw.text((x, y - 22), title, font=load_font(28, bold=True), fill=TEXT_PRIMARY, anchor="mm")
            draw.text((x, y + 24), word, font=load_font(22, mono=True), fill=YELLOW, anchor="mm")

    if p > 0.55:
        draw.rounded_rectangle([CARD_X + 90, CARD_Y + 560, CARD_X + CARD_W - 90, CARD_Y + 710], radius=20, fill=(38, 18, 22), outline=RED, width=3)
        draw.text((cx, CARD_Y + 615), "Finds matching words...", font=load_font(28, bold=True), fill=TEXT_PRIMARY, anchor="mm")
        draw.text((cx, CARD_Y + 665), "Misses how they connect", font=load_font(26, bold=True), fill=RED, anchor="mm")


def anim_graph_usage(img: Image.Image, p: float) -> None:
    """Part 7 Scene 2: Detective's Corkboard linking People, Files, Tasks with red string."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    bx0, by0, bx1, by1 = CARD_X + 70, CARD_Y + 150, CARD_X + CARD_W - 70, CARD_Y + 760
    draw.rounded_rectangle([bx0, by0, bx1, by1], radius=24, fill=(58, 42, 28), outline=(168, 124, 79), width=5)
    draw.text((cx, by0 + 48), "Detective's Corkboard", font=load_font(30, bold=True), fill=YELLOW, anchor="mm")

    pins = [
        (cx - 210, by0 + 185, "People"),
        (cx + 210, by0 + 185, "Tasks"),
        (cx - 210, by0 + 445, "Files"),
        (cx + 210, by0 + 445, "Reports"),
    ]
    if p > 0.35:
        edges = [
            (pins[0], pins[1], "owns"),
            (pins[0], pins[2], "edits"),
            (pins[1], pins[3], "updates"),
            (pins[2], pins[3], "feeds"),
        ]
        for (x1, y1, _), (x2, y2, _), lbl in edges:
            draw.line([(x1, y1), (x2, y2)], fill=RED, width=5)
            mx, my = (x1 + x2) // 2, (y1 + y2) // 2
            draw.rounded_rectangle([mx - 58, my - 18, mx + 58, my + 18], radius=10, fill=(38, 18, 22), outline=RED, width=2)
            draw.text((mx, my), lbl, font=load_font(20, bold=True), fill=YELLOW, anchor="mm")
    for px, py, label in pins:
        draw.rounded_rectangle([px - 105, py - 44, px + 105, py + 44], radius=10, fill=(245, 240, 225), outline=(120, 90, 60), width=2)
        draw.ellipse([px - 9, py - 52, px + 9, py - 34], fill=RED)
        draw.text((px, py + 4), label, font=load_font(28, bold=True), fill=(25, 25, 25), anchor="mm")


def anim_graph_example(img: Image.Image, p: float) -> None:
    """Part 7 Scene 3: Real example — changing a billing rule traces dependent reports."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    steps = [
        ("Edit: Billing Rule / File", ACCENT, 0.0),
        ("feeds into -> Monthly Report", YELLOW, 0.30),
        ("shows on -> Customer Page", GREEN, 0.58),
    ]
    y = CARD_Y + 190
    for idx, (label, col, start) in enumerate(steps):
        if p > start:
            draw.rounded_rectangle([CARD_X + 80, y, CARD_X + CARD_W - 80, y + 120], radius=18, fill=(20, 28, 40), outline=col, width=3)
            draw.text((cx, y + 60), label, font=load_font(28, bold=True), fill=col, anchor="mm")
            if idx < 2:
                draw.line([(cx, y + 122), (cx, y + 185)], fill=col, width=4)
        y += 190


def anim_graph_limits(img: Image.Image, p: float) -> None:
    """Part 7 Scene 4: Honest limit."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 210, CARD_X + CARD_W - 70, CARD_Y + 430], radius=22, fill=(18, 42, 34), outline=GREEN, width=3)
    draw.text((cx, CARD_Y + 290), "[ok] Traces Known Dependencies", font=load_font(31, bold=True), fill=GREEN, anchor="mm")
    draw.text((cx, CARD_Y + 355), "Spots possible impact fast", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.38:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 500, CARD_X + CARD_W - 70, CARD_Y + 710], radius=22, fill=(42, 32, 16), outline=YELLOW, width=3)
        draw.text((cx, CARD_Y + 575), "[!] Only Knows What's Mapped", font=load_font(31, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 640), "Unmapped links stay hidden", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_prompt_notes(img: Image.Image, p: float) -> None:
    """Part 8 Scene 1: Vague sticky note vs Clear teammate note."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 75, CARD_Y + 145, CARD_X + CARD_W - 75, CARD_Y + 365], radius=20, fill=(38, 18, 22), outline=RED, width=3)
    draw.text((cx, CARD_Y + 215), "Note: \"Fix the report\"", font=load_font(34, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.text((cx, CARD_Y + 285), "Teammate has to guess what you want", font=load_font(25), fill=RED, anchor="mm")

    t = max(0.0, min(1.0, (p - 0.35) / 0.35))
    if t > 0:
        oy = int((1.0 - t) * 50)
        draw.rounded_rectangle([CARD_X + 75, CARD_Y + 450 + oy, CARD_X + CARD_W - 75, CARD_Y + 710 + oy], radius=20, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 520 + oy), "Clear Note:", font=load_font(32, bold=True), fill=GREEN, anchor="mm")
        draw.text((cx, CARD_Y + 585 + oy), "For: Sales • 3 bullets • Brief", font=load_font(26, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 645 + oy), "[ok] Closer on try one", font=load_font(25), fill=TEXT_PRIMARY, anchor="mm")


def anim_prompt_blocks(img: Image.Image, p: float) -> None:
    """Part 8 Scene 2: Audience, Goal, Limits, Example."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    blocks = [
        ("1. Audience", "Who is this for?", ACCENT, 0.0),
        ("2. Clear Goal", "What do you want?", YELLOW, 0.22),
        ("3. Limits", "Length, tone, what to avoid", GREEN, 0.44),
        ("4. Example", "What good looks like", ACCENT, 0.66),
    ]
    y = CARD_Y + 130
    for title, sub, col, start in blocks:
        if p > start:
            draw.rounded_rectangle([CARD_X + 85, y, CARD_X + CARD_W - 85, y + 130], radius=18, fill=(20, 28, 42), outline=col, width=3)
            draw.text((cx, y + 45), title, font=load_font(32, bold=True), fill=col, anchor="mm")
            draw.text((cx, y + 92), sub, font=load_font(24), fill=TEXT_PRIMARY, anchor="mm")
        y += 168


def anim_prompt_example(img: Image.Image, p: float) -> None:
    """Part 8 Scene 3: Before ('Write an update email') vs After (3 bullets, <80w, no jargon)."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 165, CARD_X + CARD_W - 70, CARD_Y + 385], radius=22, fill=(38, 18, 22), outline=RED, width=3)
    draw.text((cx, CARD_Y + 240), "Before: \"Write an update email\"", font=load_font(30, bold=True), fill=RED, anchor="mm")
    draw.text((cx, CARD_Y + 310), "Generic, long wall of text", font=load_font(25), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.35:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 465, CARD_X + CARD_W - 70, CARD_Y + 725], radius=22, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 535), "After: Specific Request", font=load_font(32, bold=True), fill=GREEN, anchor="mm")
        draw.text((cx, CARD_Y + 600), "3-bullet Friday client update", font=load_font(26, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 660), "Under 80 words • No jargon", font=load_font(25), fill=TEXT_PRIMARY, anchor="mm")


def anim_prompt_limits(img: Image.Image, p: float) -> None:
    """Part 8 Scene 4: Honest limit."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 210, CARD_X + CARD_W - 70, CARD_Y + 430], radius=22, fill=(42, 32, 16), outline=YELLOW, width=3)
    draw.text((cx, CARD_Y + 290), "[!] Not 100% Exact Control", font=load_font(32, bold=True), fill=YELLOW, anchor="mm")
    draw.text((cx, CARD_Y + 355), "Models still vary per run", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.38:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 500, CARD_X + CARD_W - 70, CARD_Y + 710], radius=22, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 575), "[ok] Raises First-Try Odds", font=load_font(32, bold=True), fill=GREEN, anchor="mm")
        draw.text((cx, CARD_Y + 640), "Clarity beats vague wishes", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_hooks_assembly(img: Image.Image, p: float) -> None:
    """Part 9 Scene 1: Assembly line item passing Checkpoint 1 and Checkpoint 2."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    by = CARD_Y + 520
    # Conveyor track
    draw.line([(CARD_X + 70, by), (CARD_X + CARD_W - 70, by)], fill=BORDER_COLOR, width=8)
    # Checkpoints
    for cp_x, label, threshold in [(CARD_X + 260, "Check 1", 0.32), (CARD_X + CARD_W - 260, "Check 2", 0.70)]:
        col = GREEN if p > threshold else ACCENT
        draw.rounded_rectangle([cp_x - 85, by - 190, cp_x + 85, by - 40], radius=16, fill=(18, 34, 48), outline=col, width=3)
        draw.text((cp_x, by - 130), label, font=load_font(26, bold=True), fill=col, anchor="mm")
        draw.text((cp_x, by - 85), "[ok]" if p > threshold else "wait", font=load_font(22, mono=True), fill=col, anchor="mm")
        draw.line([(cp_x, by - 40), (cp_x, by)], fill=col, width=3)

    # Moving box along belt
    bx = int((CARD_X + 120) + (CARD_W - 240) * p)
    draw.rounded_rectangle([bx - 48, by - 76, bx + 48, by - 6], radius=12, fill=YELLOW)
    draw.text((bx, by - 41), "TASK", font=load_font(22, bold=True), fill=BG_COLOR, anchor="mm")


def anim_hooks_triggers(img: Image.Image, p: float) -> None:
    """Part 9 Scene 2: Pre-Hook -> AI Action -> Post-Hook."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    steps = [
        ("Pre-Hook (Before)", "Block unapproved commands", YELLOW, 0.0),
        ("AI Action", "Edits file or runs tool", ACCENT, 0.28),
        ("Post-Hook (After)", "Run check & log change", GREEN, 0.56),
    ]
    y = CARD_Y + 170
    for idx, (title, sub, col, start) in enumerate(steps):
        if p > start:
            draw.rounded_rectangle([CARD_X + 85, y, CARD_X + CARD_W - 85, y + 145], radius=20, fill=(18, 30, 44), outline=col, width=3)
            draw.text((cx, y + 50), title, font=load_font(32, bold=True), fill=col, anchor="mm")
            draw.text((cx, y + 100), sub, font=load_font(25), fill=TEXT_PRIMARY, anchor="mm")
            if idx < 2:
                draw.line([(cx, y + 148), (cx, y + 205)], fill=col, width=4)
        y += 205


def anim_hooks_example(img: Image.Image, p: float) -> None:
    """Part 9 Scene 3: Real example — Pre-save hook blocks overwriting .env."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 75, CARD_Y + 185, CARD_X + CARD_W - 75, CARD_Y + 370], radius=20, fill=(24, 34, 52), outline=ACCENT, width=3)
    draw.text((cx, CARD_Y + 250), "AI tries: Write .env secrets", font=load_font(30, mono=True, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.text((cx, CARD_Y + 315), "Before saving to disk...", font=load_font(24), fill=TEXT_MUTED, anchor="mm")

    if p > 0.35:
        draw.line([(cx, CARD_Y + 375), (cx, CARD_Y + 465)], fill=RED, width=5)
        draw.rounded_rectangle([CARD_X + 75, CARD_Y + 470, CARD_X + CARD_W - 75, CARD_Y + 710], radius=22, fill=(38, 18, 22), outline=RED, width=4)
        draw.text((cx, CARD_Y + 550), "[!] Pre-Hook Blocked!", font=load_font(34, bold=True), fill=RED, anchor="mm")
        draw.text((cx, CARD_Y + 625), "Private .env file stayed untouched", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_hooks_limits(img: Image.Image, p: float) -> None:
    """Part 9 Scene 4: Honest limit."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 210, CARD_X + CARD_W - 70, CARD_Y + 430], radius=22, fill=(18, 42, 34), outline=GREEN, width=3)
    draw.text((cx, CARD_Y + 290), "[ok] Catches Configured Rules", font=load_font(31, bold=True), fill=GREEN, anchor="mm")
    draw.text((cx, CARD_Y + 355), "Automatic guardrail & audit log", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.38:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 500, CARD_X + CARD_W - 70, CARD_Y + 710], radius=22, fill=(42, 32, 16), outline=YELLOW, width=3)
        draw.text((cx, CARD_Y + 575), "[!] Not Magic Security", font=load_font(32, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 640), "Only checks what you configure", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_loop_game(img: Image.Image, p: float) -> None:
    """Part 10 Scene 1: Video game Try #1 (Missed) -> Adjust -> Try #2 (Cleared)."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 80, CARD_Y + 155, CARD_X + CARD_W - 80, CARD_Y + 355], radius=20, fill=(38, 18, 22), outline=RED, width=3)
    draw.text((cx, CARD_Y + 220), "Try #1: Blind Attempt", font=load_font(32, bold=True), fill=TEXT_PRIMARY, anchor="mm")
    draw.text((cx, CARD_Y + 285), "[x] Missed jump — see what failed", font=load_font(25), fill=RED, anchor="mm")

    if p > 0.35:
        draw.line([(cx, CARD_Y + 360), (cx, CARD_Y + 455)], fill=YELLOW, width=5)
        draw.rounded_rectangle([CARD_X + 80, CARD_Y + 460, CARD_X + CARD_W - 80, CARD_Y + 700], radius=22, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 535), "Adjust & Try Again", font=load_font(34, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 615), "[ok] Level Cleared!", font=load_font(30, bold=True), fill=GREEN, anchor="mm")


def anim_loop_cycle(img: Image.Image, p: float) -> None:
    """Part 10 Scene 2: 4-node cycle Try -> Check -> Read Error -> Retry."""
    draw = ImageDraw.Draw(img)
    cx, cy = WIDTH // 2, CARD_Y + 450
    nodes = [
        (cx - 200, cy - 170, "1. Try"),
        (cx + 200, cy - 170, "2. Check"),
        (cx + 200, cy + 170, "3. Read Error"),
        (cx - 200, cy + 170, "4. Retry"),
    ]
    active = int(p * 8) % 4
    draw.line([nodes[0][:2], nodes[1][:2], nodes[2][:2], nodes[3][:2], nodes[0][:2]], fill=BORDER_COLOR, width=5)
    for idx, (nx, ny, label) in enumerate(nodes):
        is_on = idx == active
        fill = (38, 32, 16) if is_on else (20, 28, 42)
        col = YELLOW if is_on else ACCENT
        draw.rounded_rectangle([nx - 125, ny - 55, nx + 125, ny + 55], radius=18, fill=fill, outline=col, width=4 if is_on else 2)
        draw.text((nx, ny), label, font=load_font(28, bold=True), fill=col, anchor="mm")


def anim_loop_example(img: Image.Image, p: float) -> None:
    """Part 10 Scene 3: Run #1 404 -> Fix -> Run #2 Verified."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 75, CARD_Y + 175, CARD_X + CARD_W - 75, CARD_Y + 385], radius=20, fill=(38, 18, 22), outline=RED, width=3)
    draw.text((cx, CARD_Y + 245), "Run #1: [!] 404 / Bad Glyph", font=load_font(30, mono=True, bold=True), fill=RED, anchor="mm")
    draw.text((cx, CARD_Y + 315), "Verifier caught the failure", font=load_font(25), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.38:
        draw.line([(cx, CARD_Y + 390), (cx, CARD_Y + 470)], fill=GREEN, width=5)
        draw.rounded_rectangle([CARD_X + 75, CARD_Y + 475, CARD_X + CARD_W - 75, CARD_Y + 715], radius=22, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 555), "Fix Code -> Re-verify", font=load_font(32, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 630), "Run #2: [ok] Passed!", font=load_font(30, mono=True, bold=True), fill=GREEN, anchor="mm")


def anim_loop_limits(img: Image.Image, p: float) -> None:
    """Part 10 Scene 4: Honest limit."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 210, CARD_X + CARD_W - 70, CARD_Y + 430], radius=22, fill=(42, 32, 16), outline=YELLOW, width=3)
    draw.text((cx, CARD_Y + 290), "[!] Passing != Perfection", font=load_font(32, bold=True), fill=YELLOW, anchor="mm")
    draw.text((cx, CARD_Y + 355), "Checks only test what you wrote", font=load_font(25), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.38:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 500, CARD_X + CARD_W - 70, CARD_Y + 710], radius=22, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 575), "[ok] Stops for Human Review", font=load_font(31, bold=True), fill=GREEN, anchor="mm")
        draw.text((cx, CARD_Y + 640), "When stuck or unclear", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_aad_aug(img: Image.Image, p: float) -> None:
    """Part 11 Scene 1: Level 1 Augmentation — Human + AI Study Buddy."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 80, CARD_Y + 170, CARD_X + CARD_W - 80, CARD_Y + 340], radius=20, fill=(20, 36, 62), outline=ACCENT, width=3)
    draw.text((cx, CARD_Y + 230), "Level 1: Augmentation", font=load_font(34, bold=True), fill=ACCENT, anchor="mm")
    draw.text((cx, CARD_Y + 288), "AI = Super-smart study buddy", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.35:
        draw.line([(cx, CARD_Y + 345), (cx, CARD_Y + 455)], fill=YELLOW, width=5)
        draw.rounded_rectangle([CARD_X + 80, CARD_Y + 460, CARD_X + CARD_W - 80, CARD_Y + 690], radius=22, fill=(18, 42, 34), outline=GREEN, width=4)
        draw.text((cx, CARD_Y + 540), "You stay in the driver's seat", font=load_font(32, bold=True), fill=GREEN, anchor="mm")
        draw.text((cx, CARD_Y + 615), "Write, code & brainstorm faster", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


def anim_aad_auto(img: Image.Image, p: float) -> None:
    """Part 11 Scene 2: Level 2 Automation — Scheduled Chores."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 80, CARD_Y + 165, CARD_X + CARD_W - 80, CARD_Y + 320], radius=20, fill=(38, 32, 16), outline=YELLOW, width=3)
    draw.text((cx, CARD_Y + 225), "Level 2: Automation", font=load_font(34, bold=True), fill=YELLOW, anchor="mm")
    draw.text((cx, CARD_Y + 278), "Repeatable chores on a schedule", font=load_font(25), fill=TEXT_PRIMARY, anchor="mm")

    tasks = [("09:00 • Sort daily notes", 0.25), ("10:00 • Build morning brief", 0.48), ("18:00 • Publish queued Reels", 0.70)]
    y = CARD_Y + 370
    for txt, start in tasks:
        if p > start:
            draw.rounded_rectangle([CARD_X + 95, y, CARD_X + CARD_W - 95, y + 95], radius=16, fill=(18, 34, 48), outline=GREEN, width=2)
            draw.text((cx, y + 47), f"[ok]  {txt}", font=load_font(26, mono=True, bold=True), fill=GREEN, anchor="mm")
        y += 120


def anim_aad_diff(img: Image.Image, p: float) -> None:
    """Part 11 Scene 3: Level 3 Differentiation — Data + Skills + Workflows."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    pills = [("Your Data", CARD_X + 190), ("Your Skills", cx), ("Workflows", CARD_X + CARD_W - 190)]
    py = CARD_Y + 270
    for idx, (lbl, px) in enumerate(pills):
        if p > idx * 0.16:
            draw.rounded_rectangle([px - 105, py - 50, px + 105, py + 50], radius=16, fill=(20, 36, 62), outline=ACCENT, width=3)
            draw.text((px, py), lbl, font=load_font(26, bold=True), fill=ACCENT, anchor="mm")
            draw.line([(px, py + 52), (cx, CARD_Y + 495)], fill=YELLOW, width=3)

    if p > 0.45:
        draw.rounded_rectangle([CARD_X + 75, CARD_Y + 495, CARD_X + CARD_W - 75, CARD_Y + 725], radius=24, fill=(38, 32, 16), outline=YELLOW, width=4)
        draw.text((cx, CARD_Y + 565), "Level 3: Differentiation", font=load_font(34, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 635), "An advantage that's harder to copy", font=load_font(26, bold=True), fill=TEXT_PRIMARY, anchor="mm")


def anim_aad_limits(img: Image.Image, p: float) -> None:
    """Part 11 Scene 4: Honest limit."""
    draw = ImageDraw.Draw(img)
    cx = WIDTH // 2
    draw.rounded_rectangle([CARD_X + 70, CARD_Y + 210, CARD_X + CARD_W - 70, CARD_Y + 430], radius=22, fill=(18, 42, 34), outline=GREEN, width=3)
    draw.text((cx, CARD_Y + 290), "[ok] Start at Level 1", font=load_font(34, bold=True), fill=GREEN, anchor="mm")
    draw.text((cx, CARD_Y + 355), "Automate what repeats", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")

    if p > 0.38:
        draw.rounded_rectangle([CARD_X + 70, CARD_Y + 500, CARD_X + CARD_W - 70, CARD_Y + 710], radius=22, fill=(42, 32, 16), outline=YELLOW, width=3)
        draw.text((cx, CARD_Y + 575), "[!] Keep a Human in the Loop", font=load_font(31, bold=True), fill=YELLOW, anchor="mm")
        draw.text((cx, CARD_Y + 640), "Judgment stays yours", font=load_font(26), fill=TEXT_PRIMARY, anchor="mm")


ANIMATORS = {
    "autocomplete": anim_autocomplete,
    "model_vs_assistant": anim_model_vs_assistant,
    "limits": anim_limits,
    "cta": lambda img, p: anim_cta(img, p, "Part 1 of 11  •  LLMs"),
    "rag_open_book": anim_rag_open_book,
    "rag_search": anim_rag_search,
    "rag_limits": anim_rag_limits,
    "rag_cta": lambda img, p: anim_cta(img, p, "Part 2 of 11  •  RAG"),
    "mcp_mess": anim_mcp_mess,
    "mcp_usbc": anim_mcp_usbc,
    "mcp_reuse": anim_mcp_reuse,
    "mcp_cta": lambda img, p: anim_cta(img, p, "Part 3 of 11  •  MCP"),
    "skills_recipe": anim_skills_recipe,
    "skills_bundle": anim_skills_bundle,
    "skills_limits": anim_skills_limits,
    "skills_cta": lambda img, p: anim_cta(img, p, "Part 4 of 11  •  Skills"),
    "ctx_backpack": anim_ctx_backpack,
    "ctx_pack": anim_ctx_pack,
    "ctx_payoff": anim_ctx_payoff,
    "ctx_cta": lambda img, p: anim_cta(img, p, "Part 5 of 11  •  Context Eng."),
    "harness_bike": anim_harness_bike,
    "harness_usage": anim_harness_usage,
    "harness_example": anim_harness_example,
    "harness_limits": anim_harness_limits,
    "harness_cta": lambda img, p: anim_cta(img, p, "Part 6 of 11  •  Harness Eng."),
    "graph_corkboard": anim_graph_corkboard,
    "graph_usage": anim_graph_usage,
    "graph_example": anim_graph_example,
    "graph_limits": anim_graph_limits,
    "graph_cta": lambda img, p: anim_cta(img, p, "Part 7 of 11  •  Graph Eng."),
    "prompt_notes": anim_prompt_notes,
    "prompt_blocks": anim_prompt_blocks,
    "prompt_example": anim_prompt_example,
    "prompt_limits": anim_prompt_limits,
    "prompt_cta": lambda img, p: anim_cta(img, p, "Part 8 of 11  •  Prompt Eng."),
    "hooks_assembly": anim_hooks_assembly,
    "hooks_triggers": anim_hooks_triggers,
    "hooks_example": anim_hooks_example,
    "hooks_limits": anim_hooks_limits,
    "hooks_cta": lambda img, p: anim_cta(img, p, "Part 9 of 11  •  Hooks"),
    "loop_game": anim_loop_game,
    "loop_cycle": anim_loop_cycle,
    "loop_example": anim_loop_example,
    "loop_limits": anim_loop_limits,
    "loop_cta": lambda img, p: anim_cta(img, p, "Part 10 of 11  •  Loop Eng."),
    "aad_aug": anim_aad_aug,
    "aad_auto": anim_aad_auto,
    "aad_diff": anim_aad_diff,
    "aad_limits": anim_aad_limits,
    "aad_cta": lambda img, p: anim_cta(img, p, "Part 11 of 11  •  AAD Finale"),
}

SCENES = [
    {
        "tag": "Part 1 of 11 • LLMs",
        "headline": "How does an LLM actually work?",
        "window_title": "01 — autocomplete",
        "narration": "Think of your phone's autocomplete, except trained on huge amounts of text. Give it 'The cat sat on the', and it predicts 'mat.'",
        "anim": "autocomplete",
    },
    {
        "tag": "Part 1 of 11 • Mental Model",
        "headline": "Model generates; tools let it act",
        "window_title": "02 — model vs assistant",
        "narration": "An LLM generates small chunks of text one piece at a time. On its own, it only generates. It takes tools and instructions to turn it into an assistant.",
        "anim": "model_vs_assistant",
    },
    {
        "tag": "Part 1 of 11 • The Catch",
        "headline": "Why standalone models still guess",
        "window_title": "03 — limits",
        "narration": "A standalone model cannot see your private files or today's news unless the app connects tools, so it may guess when it does not know.",
        "anim": "limits",
    },
    {
        "tag": "Part 1 of 11 • Series",
        "headline": "Next up: RAG, MCP & Skills",
        "window_title": "04 — save this",
        "narration": "Save this for later, and follow DababonPro.",
        "anim": "cta",
    },
]


PARTS = {
    "1": ("11_llms_animated.mp4", SCENES),
    "2": (
        "12_rag_animated.mp4",
        [
            {
                "tag": "Part 2 of 11 • RAG",
                "headline": "Why standalone AI guesses",
                "window_title": "01 — open-book test",
                "narration": "Taking a hard test from memory forces you to guess when you forget. RAG turns it into an open-book test.",
                "anim": "rag_open_book",
            },
            {
                "tag": "Part 2 of 11 • How RAG Works",
                "headline": "Search your docs, then answer",
                "window_title": "02 — retrieve first",
                "narration": "Before answering, the assistant searches your docs or folder, pulls relevant pages, and reads them first.",
                "anim": "rag_search",
            },
            {
                "tag": "Part 2 of 11 • Honest Limit",
                "headline": "Retrieved sources still need checks",
                "window_title": "03 — verify facts",
                "narration": "It can answer using retrieved sources, though retrieval can still miss things, so you still need to check important facts.",
                "anim": "rag_limits",
            },
            {
                "tag": "Part 2 of 11 • Series",
                "headline": "Next up: MCP, USB-C for AI",
                "window_title": "04 — save this",
                "narration": "Save this for later, and follow DababonPro.",
                "anim": "rag_cta",
            },
        ],
    ),
    "3": (
        "13_mcp_animated.mp4",
        [
            {
                "tag": "Part 3 of 11 • MCP",
                "headline": "What is MCP? Think USB-C for AI",
                "window_title": "01 — before MCP",
                "narration": "Remember when every gadget needed its own charger? AI apps used to need custom wiring for every calendar, folder, or database.",
                "anim": "mcp_mess",
            },
            {
                "tag": "Part 3 of 11 • The Standard",
                "headline": "One common plug for tools and data",
                "window_title": "02 — universal plug",
                "narration": "MCP, or Model Context Protocol, is a common standard, like a USB-C plug, for connecting AI apps to tools and data.",
                "anim": "mcp_usbc",
            },
            {
                "tag": "Part 3 of 11 • Reuse",
                "headline": "Build once, reuse across AI clients",
                "window_title": "03 — build once",
                "narration": "Build an MCP connector once, and compatible AI clients can discover and use those tools without rewriting the integration from scratch.",
                "anim": "mcp_reuse",
            },
            {
                "tag": "Part 3 of 11 • Series",
                "headline": "Next up: AI Skills",
                "window_title": "04 — save this",
                "narration": "Save this for later, and follow DababonPro.",
                "anim": "mcp_cta",
            },
        ],
    ),
    "4": (
        "14_skills_animated.mp4",
        [
            {
                "tag": "Part 4 of 11 • Skills",
                "headline": "Stop re-typing the same instructions",
                "window_title": "01 — recipe card",
                "narration": "Imagine explaining your favorite recipe to a cook from scratch every morning. A Skill is a saved recipe card.",
                "anim": "skills_recipe",
            },
            {
                "tag": "Part 4 of 11 • How Skills Work",
                "headline": "Reusable format, tone, and steps",
                "window_title": "02 — SKILL.md",
                "narration": "It bundles reusable instructions, your format, tone, and steps, into a file the assistant loads when a matching task comes up.",
                "anim": "skills_bundle",
            },
            {
                "tag": "Part 4 of 11 • Honest Limit",
                "headline": "Consistent guide, not magic",
                "window_title": "03 — checks matter",
                "narration": "Skills guide the assistant consistently, though they do not guarantee perfection. Clear checks still matter.",
                "anim": "skills_limits",
            },
            {
                "tag": "Part 4 of 11 • Series",
                "headline": "Next up: Context Engineering",
                "window_title": "04 — save this",
                "narration": "Save this for later, and follow DababonPro.",
                "anim": "skills_cta",
            },
        ],
    ),
    "5": (
        "15_context_animated.mp4",
        [
            {
                "tag": "Part 5 of 11 • Context Eng.",
                "headline": "Why vague AI requests fail",
                "window_title": "01 — doctor analogy",
                "narration": "Imagine walking into a clinic and saying, Doctor, I feel sick. Without your symptoms, temperature, or allergy history, the doctor has to guess.",
                "anim": "ctx_backpack",
            },
            {
                "tag": "Part 5 of 11 • Actual Usage",
                "headline": "Pack only what the AI needs now",
                "window_title": "02 — curate context",
                "narration": "AI works the same way. Context engineering packs only the right facts for the task: your rules, the relevant file, and the exact error.",
                "anim": "ctx_pack",
            },
            {
                "tag": "Part 5 of 11 • Real Example",
                "headline": "Curated context solves bugs cleanly",
                "window_title": "03 — real bug fix",
                "narration": "Instead of dumping fifty files and saying fix login, you pass auth dot pie lines forty to sixty-five plus the token expired error, so the assistant spots the bug cleanly.",
                "anim": "ctx_payoff",
            },
            {
                "tag": "Part 5 of 11 • Series",
                "headline": "Next up: Harness Engineering",
                "window_title": "04 — save this",
                "narration": "Save this for later, and follow DababonPro.",
                "anim": "ctx_cta",
            },
        ],
    ),
    "6": (
        "16_harness_animated.mp4",
        [
            {
                "tag": "Part 6 of 11 • Harness Eng.",
                "headline": "Same AI model, safer results",
                "window_title": "01 — bike & helmet",
                "narration": "A fast bike still needs brakes, handlebars, and a helmet.",
                "anim": "harness_bike",
            },
            {
                "tag": "Part 6 of 11 • Actual Usage",
                "headline": "Wrap the model with guardrails",
                "window_title": "02 — wrapper layers",
                "narration": "The LLM is the engine. Harness engineering wraps it with tool permissions, sandboxes, and automated checks.",
                "anim": "harness_usage",
            },
            {
                "tag": "Part 6 of 11 • Real Example",
                "headline": "Catching broken Reels automatically",
                "window_title": "03 — verify_reel.py",
                "narration": "In our own Reels pipeline, the harness runs verify reel before posting, catching wrong dimensions or silent audio automatically.",
                "anim": "harness_example",
            },
            {
                "tag": "Part 6 of 11 • Honest Limit",
                "headline": "Reduces risk, not magic",
                "window_title": "04 — honest limit",
                "narration": "A harness cannot prevent every mistake, though it reduces risky errors before anything ships.",
                "anim": "harness_limits",
            },
            {
                "tag": "Part 6 of 11 • Series",
                "headline": "Next up: Graph Engineering",
                "window_title": "05 — save this",
                "narration": "Save this for later, and follow DababonPro.",
                "anim": "harness_cta",
            },
        ],
    ),
    "7": (
        "17_graph_animated.mp4",
        [
            {
                "tag": "Part 7 of 11 • Graph Eng.",
                "headline": "Normal search misses connections",
                "window_title": "01 — separate index cards",
                "narration": "Normal search is like separate index cards. It finds matching words, not how things connect.",
                "anim": "graph_corkboard",
            },
            {
                "tag": "Part 7 of 11 • Actual Usage",
                "headline": "The Detective's Corkboard",
                "window_title": "02 — detective's corkboard",
                "narration": "What we call Graph engineering builds a detective's corkboard, linking people, files, and tasks with clear relationship labels.",
                "anim": "graph_usage",
            },
            {
                "tag": "Part 7 of 11 • Real Example",
                "headline": "Spot what breaks before editing",
                "window_title": "03 — trace impact",
                "narration": "If you change one file or billing rule, the graph traces which reports and pages depend on it before you ship a surprise break.",
                "anim": "graph_example",
            },
            {
                "tag": "Part 7 of 11 • Honest Limit",
                "headline": "Only knows what has been mapped",
                "window_title": "04 — honest limit",
                "narration": "A graph helps trace known relationships and spot possible impacts, though it only knows what has been mapped.",
                "anim": "graph_limits",
            },
            {
                "tag": "Part 7 of 11 • Series",
                "headline": "Next up: Prompt Engineering",
                "window_title": "05 — save this",
                "narration": "Save this for later, and follow DababonPro.",
                "anim": "graph_cta",
            },
        ],
    ),
    "8": (
        "18_prompt_animated.mp4",
        [
            {
                "tag": "Part 8 of 11 • Prompt Eng.",
                "headline": "Why vague prompts give vague answers",
                "window_title": "01 — teammate note",
                "narration": "Telling a teammate fix the report leaves them guessing. Leaving a clear note with who it is for and what good looks like gets you closer on try one.",
                "anim": "prompt_notes",
            },
            {
                "tag": "Part 8 of 11 • Actual Usage",
                "headline": "The 4 parts of a clear request",
                "window_title": "02 — 4 building blocks",
                "narration": "Prompt engineering is writing clear requests: who it is for, your goal, your limits, and an example of a good answer.",
                "anim": "prompt_blocks",
            },
            {
                "tag": "Part 8 of 11 • Real Example",
                "headline": "Vague vs. specific client email",
                "window_title": "03 — email example",
                "narration": "Instead of typing write an update email, say write a three-bullet Friday update for clients, under eighty words, with no jargon.",
                "anim": "prompt_example",
            },
            {
                "tag": "Part 8 of 11 • Honest Limit",
                "headline": "Clarity raises your odds",
                "window_title": "04 — honest limit",
                "narration": "Prompts do not guarantee exact control, though clarity raises your odds dramatically.",
                "anim": "prompt_limits",
            },
            {
                "tag": "Part 8 of 11 • Series",
                "headline": "Next up: Hooks",
                "window_title": "05 — save this",
                "narration": "Save this for later, and follow DababonPro.",
                "anim": "prompt_cta",
            },
        ],
    ),
    "9": (
        "19_hooks_animated.mp4",
        [
            {
                "tag": "Part 9 of 11 • Hooks",
                "headline": "Automatic safety checkpoints for AI",
                "window_title": "01 — assembly line",
                "narration": "Instead of watching every move yourself, Hooks act like automatic checkpoints on an assembly line.",
                "anim": "hooks_assembly",
            },
            {
                "tag": "Part 9 of 11 • Actual Usage",
                "headline": "Run checks before or after actions",
                "window_title": "02 — pre & post hooks",
                "narration": "They trigger right before or after an AI action, like running a check, logging a change, or blocking an unapproved command.",
                "anim": "hooks_triggers",
            },
            {
                "tag": "Part 9 of 11 • Real Example",
                "headline": "Blocking edits to secret files",
                "window_title": "03 — protect .env",
                "narration": "For example, a pre-save hook can block an assistant from overwriting your private secrets file before it ever hits disk.",
                "anim": "hooks_example",
            },
            {
                "tag": "Part 9 of 11 • Honest Limit",
                "headline": "A guardrail, not magic security",
                "window_title": "04 — honest limit",
                "narration": "Hooks catch or log specific actions depending on how you configure them. They are a guardrail, not magic security.",
                "anim": "hooks_limits",
            },
            {
                "tag": "Part 9 of 11 • Series",
                "headline": "Next up: Loop Engineering",
                "window_title": "05 — save this",
                "narration": "Save this for later, and follow DababonPro.",
                "anim": "hooks_cta",
            },
        ],
    ),
    "10": (
        "20_loop_animated.mp4",
        [
            {
                "tag": "Part 10 of 11 • Loop Eng.",
                "headline": "Why AI agents don't stop at try #1",
                "window_title": "01 — video game level",
                "narration": "You do not beat a hard video game level on one blind try. You play, see what failed, adjust, and try again.",
                "anim": "loop_game",
            },
            {
                "tag": "Part 10 of 11 • Actual Usage",
                "headline": "Try, check, read error, retry",
                "window_title": "02 — feedback loop",
                "narration": "What we call Loop engineering lets an assistant run a real check, like a test or validator, read the error, and retry.",
                "anim": "loop_cycle",
            },
            {
                "tag": "Part 10 of 11 • Real Example",
                "headline": "Catching & fixing our own Reel bugs",
                "window_title": "03 — auto-repair",
                "narration": "When our Reel renderer hit a missing font glyph or four oh four link, the loop caught the error, fixed the code, and re-verified until it passed.",
                "anim": "loop_example",
            },
            {
                "tag": "Part 10 of 11 • Honest Limit",
                "headline": "Knows when to stop for humans",
                "window_title": "04 — honest limit",
                "narration": "Passing a check does not prove perfection. It keeps iterating until the check passes, or stops for human review when stuck.",
                "anim": "loop_limits",
            },
            {
                "tag": "Part 10 of 11 • Series",
                "headline": "Finale next: AAD Framework",
                "window_title": "05 — save this",
                "narration": "Save this for later, and follow DababonPro.",
                "anim": "loop_cta",
            },
        ],
    ),
    "11": (
        "21_aad_animated.mp4",
        [
            {
                "tag": "Part 11 of 11 • AAD",
                "headline": "Three ways to put AI to work",
                "window_title": "01 — augmentation",
                "narration": "Augmentation is a study buddy. AI helps you write, code, or brainstorm faster while you stay in the driver's seat.",
                "anim": "aad_aug",
            },
            {
                "tag": "Part 11 of 11 • Level 2",
                "headline": "Automate what repeats",
                "window_title": "02 — automation",
                "narration": "Automation handles repeatable chores, like sorting daily notes or scheduling social posts, on a schedule.",
                "anim": "aad_auto",
            },
            {
                "tag": "Part 11 of 11 • Level 3",
                "headline": "Build your own edge",
                "window_title": "03 — differentiation",
                "narration": "Differentiation combines your own data, skills, and workflows, like our verified three-platform Reels engine, to build an advantage that is harder to copy.",
                "anim": "aad_diff",
            },
            {
                "tag": "Part 11 of 11 • Honest Limit",
                "headline": "Start simple, stay in control",
                "window_title": "04 — honest limit",
                "narration": "You do not need level three on day one. Start with Augmentation, automate what repeats, and keep a human in the loop.",
                "anim": "aad_limits",
            },
            {
                "tag": "Part 11 of 11 • Series Finale",
                "headline": "All 11 AI building blocks",
                "window_title": "05 — save series",
                "narration": "Save this series for later, and follow DababonPro.",
                "anim": "aad_cta",
            },
        ],
    ),
}


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--part", default="1", choices=list(PARTS.keys()))
    args = parser.parse_args()

    out_name, active_scenes = PARTS[args.part]
    root = Path(__file__).resolve().parent.parent
    out_path = root / "out" / out_name
    out_path.parent.mkdir(parents=True, exist_ok=True)
    music_mp3 = root / "assets" / "audio" / "synth_tech_loop.mp3"
    fps = 30

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        concat_list = tmp / "audio_list.txt"
        scene_meta = []

        async def build_tts() -> None:
            lines = []
            for idx, sc in enumerate(active_scenes):
                mp3 = tmp / f"sc_{idx:02d}.mp3"
                dur, words = await synth_scene_tts(sc["narration"], mp3, "en-US-ChristopherNeural", "+5%", "-8Hz")
                pad = 0.25
                padded = tmp / f"sc_{idx:02d}_pad.mp3"
                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(mp3), "-af", f"apad=pad_dur={pad}", "-t", f"{dur + pad:.3f}", str(padded)],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                lines.append(f"file '{padded.as_posix()}'")
                scene_meta.append({
                    "dur": dur + pad,
                    "words": words,
                    "base": base_card(sc["tag"], sc["headline"], sc["window_title"]),
                    "anim_fn": ANIMATORS[sc["anim"]],
                })
            concat_list.write_text("\n".join(lines), encoding="utf-8")

        asyncio.run(build_tts())

        voice_mp3 = tmp / "voice.mp3"
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c:a", "libmp3lame", "-b:a", "192k", str(voice_mp3)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        total_dur = sum(m["dur"] for m in scene_meta)
        mixed_mp3 = tmp / "mixed.mp3"
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(voice_mp3), "-stream_loop", "-1", "-i", str(music_mp3),
                "-filter_complex", "[1:a]volume=-24dB[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2[out]",
                "-map", "[out]", "-t", f"{total_dur:.3f}", "-c:a", "libmp3lame", "-b:a", "192k", str(mixed_mp3),
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

        ffmpeg_log = tmp / "ffmpeg.log"
        cmd = [
            "ffmpeg", "-y", "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{WIDTH}x{HEIGHT}", "-r", str(fps), "-i", "-",
            "-i", str(mixed_mp3),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(out_path),
        ]
        with ffmpeg_log.open("w", encoding="utf-8") as log_f:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_f)
            assert proc.stdin is not None
            for meta in scene_meta:
                n_frames = max(1, int(round(meta["dur"] * fps)))
                for f_idx in range(n_frames):
                    local_t = f_idx / fps
                    p = f_idx / max(1, n_frames - 1)
                    frame = meta["base"].copy()
                    meta["anim_fn"](frame, p)
                    frame = draw_kinetic_caption(frame, meta["words"], local_t)
                    proc.stdin.write(frame.tobytes())
            proc.stdin.close()
            ret = proc.wait()
        if ret != 0:
            raise RuntimeError(ffmpeg_log.read_text(encoding="utf-8", errors="replace"))

    print(f"Done: {out_path} ({total_dur:.1f}s)")


if __name__ == "__main__":
    main()
