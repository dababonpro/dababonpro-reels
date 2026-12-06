---
name: dababonpro-reels
description: End-to-end workflow for generating 9:16 AI/dev educational Reels and 16:9 data explainers (prices, counts, rankings from one data file), brand assets, and publishing/scheduling to Facebook Reels, YouTube Shorts, and TikTok.
---

# DababonPro Faceless Reels Pipeline

Use this skill to research topics, generate 9:16 vertical videos, and publish or schedule them across **Facebook Reels**, **YouTube Shorts**, and **TikTok**.

## Repository Layout

- `scripts/generate_brand_assets.py` — Generates `profile.png` (`1024x1024`), `cover.png` (`1640x624`), `youtube_banner.png` (`2560x1440`), and `youtube_watermark.png` (`150x150`).
- `scripts/generate_repo_reel.py` — Captures dark-mode GitHub repos via Playwright (with HTTP 404 guard), composites a 1080x1920 macOS frame, and pipes frames to FFmpeg.
- `scripts/generate_synth_beat.py` — Generates a royalty-free lo-fi/synthwave loop (`assets/audio/synth_tech_loop.mp3`).
- `scripts/publish_reel.py` — Publishes or schedules Reels to a Facebook Page via Meta Graph API (auto-exchanges System User token for Page-scoped token).
- `scripts/publish_youtube.py` — Uploads/schedules YouTube Shorts via YouTube Data API v3 (zero-dependency OAuth2).
- `scripts/generate_data_explainer.py` — Format C: a 16:9 data explainer from one episode JSON plus a brand JSON (cards, lower-third over footage, step-by-step builds, bar chart, `.srt`).
- `scripts/build_data_explainer_hyperframes.py` — Format C, animated: the same episode as a HyperFrames project (prints, counting figures, stamps, growing bars).
- `content/examples/sample-data-explainer.json` and `content/examples/brand.example.json` — a fictional sample episode and a brand file to copy.
- `STRATEGY.md` — 2026 short-form length, hook, pacing, audio, and KPI targets.

## Procedure

1. **Draft & Review Scripts First (Before Rendering)**
   - For explainer or story series, draft all scripts in a single Markdown doc inside `private/` first (e.g., `private/content/SERIES_SCRIPTS.md`, gitignored) before generating TTS or MP4s to save render/token cost.
   - Use simple everyday analogies, a consistent mental model (model generates text; tools/instructions let an assistant search or act), and one short spoken CTA + on-screen series badge.
   - **Editorial accuracy gate:** Remove absolute claims (*"always"*, *"every time"*, *"stops all errors"*), qualify limits honestly, and check 25–30s spoken pacing before converting to storyboards.
2. **Pick & Validate Repos (for Repo Spotlights)**
   - Verify each GitHub URL returns HTTP 200 before rendering (`generate_repo_reel.py` enforces this automatically).
   - Write a `< 60` char hook focused on a frustration or concrete utility (*"Stop fighting..."* / *"Turn any X into Y"*).
3. **Render 9:16 Videos**
   - Single video:
     ```powershell
     python scripts/generate_repo_reel.py --repo <url> --tag "<Category • Open Source>" --hook "<Hook>" --audio assets/audio/synth_tech_loop.mp3 --out out/<slug>.mp4
     ```
   - Batch:
     ```powershell
     python scripts/generate_repo_reel.py --batch content/examples/sample-repo-batch.json --audio assets/audio/synth_tech_loop.mp3
     ```
4. **Verify Before Publishing (Required Gate)**
   - Run `python scripts/verify_reel.py out/<reel>.mp4` to confirm `1080x1920`, `h264`/`yuv420p`, duration `8–90s` (the script's range; keep Reels at 60s or under, per STRATEGY.md), and non-silent audio (`> -60 dB`).
   - This gate is for 9:16 Reels only. A 16:9 data explainer fails it by design; check those as described under Data Explainers below.
5. **Publish / Schedule**
   - **Facebook:** `python scripts/publish_reel.py --video <mp4> --caption "<caption>" [--schedule <unix_ts>]`
   - **YouTube Shorts:** `python scripts/publish_youtube.py --video <mp4> --title "<Title> #Shorts" --description "<desc>" --privacy public` (or `--privacy private --publish-at <ISO-UTC>`)
   - **TikTok:** Upload manually via `tiktok.com/tiktokstudio/upload` (leave Location blank, keep High-quality uploads ON, AI-generated content OFF for real repo captures).
6. **Measure & Iterate**
   - Review **Viewed vs. Swiped Away %** (`> 65%`), **Avg % Viewed** (`> 85%`), and **Saves / Likes** (`> 2x`) per [STRATEGY.md](../../STRATEGY.md).

## Data Explainers (Format C, 16:9)

Use this for a video built on figures: prices, counts, rankings. One episode JSON holds the items, the narration and the cards, so a number is typed once and appears the same in the voice, on screen and in the chart.

1. **Check every figure at its source first.** Put the source and the checked date on the item, and show both on screen. Re-check on the day of the render; figures a few weeks old do go stale.
2. **Write the narration with numbers as words** (`say`) and the captions with digits (`cap`). The voice reads words more reliably, and viewers read digits faster.
3. **Add a spoken and on-screen note near the start and on the end card** saying when the figures were checked and that they change. Do not promise live updates the site cannot keep.
4. **Render a draft, look at frames, then decide the style:**
   ```powershell
   python scripts/generate_data_explainer.py --episode content/examples/sample-data-explainer.json --brand content/examples/brand.example.json --out out/sample_data_explainer.mp4
   python scripts/build_data_explainer_hyperframes.py --episode content/examples/sample-data-explainer.json --brand content/examples/brand.example.json --project out/hyperframes/sample_data_explainer
   npx -y hyperframes lint out/hyperframes/sample_data_explainer
   npx -y hyperframes render out/hyperframes/sample_data_explainer --fps 30 --output out/sample_data_explainer_animated.mp4
   ```
5. **Check the render yourself, since `verify_reel.py` does not cover 16:9:** confirm `1920x1080` and the duration with `ffprobe`, read a sheet of frames from across the video, and confirm the loudness is near `-16 LUFS`.
6. **Keep the draft tag on** (the default) until the script, the figures and the rights to every photo and clip are cleared. Pass `--final` only then.

## Production Lessons

- **One still card per beat reads as a slideshow.** Viewers call it boring. Use footage with a lower third, or the animated build, and let cards build up step by step in time with the narration.
- **Never put the figure panel over the subject.** Use a bar along the bottom (a lower third) and let the footage play alone for a second before the bar slides in.
- **Use only photos and footage you have the right to publish.** A clip that is fine for an internal draft is not cleared for upload. Credit the owner on screen.
- **Free voice:** if the voice fails with `NoAudioReceived`, switch from a "Multilingual" voice to its standard variant and retry with a pause. Seen once with one voice; the standard variant answered every time.
- **Cache the voice separately from the visuals,** keyed on the spoken text. A layout fix should never re-voice a beat.
- **Look at frames before sending a render.** Pull six to sixteen frames into one sheet and read them. This catches text that overflows a card, a heading that wraps onto its subtitle, and a wrong photo.
- **Animated renders are slow and uneven.** Measured at 1080p: about two and a half times the video's length on a five-minute video, and about five times on a fifty-second one. Build a short section with `--max-beats` and check it before a full render.
- **Take brand colours and the logo from the brand's own stylesheet and files,** and keep them in a brand JSON. Do not hard-code a brand into a renderer.
- **Check that the picture is the right product.** Catalogue and promo images are sometimes of an older model.
- **YouTube links:** links in Shorts descriptions and comments are not clickable, and long-form description links need the channel's advanced features. Plan the route from a Short to a long video to the site, and say the address aloud.
