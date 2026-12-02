# End-to-End Setup & Automation Guide

This guide documents the complete setup for running **DababonPro** across Facebook Reels, YouTube Shorts, and TikTok from a single local repository.

## 1. Prerequisites

- Python 3.11+ with `playwright` and `pillow`
- `ffmpeg` on `PATH`

## 2. Brand Assets (`assets/`)

Run `python scripts/generate_brand_assets.py` to generate cohesive dark-mode (`#0b0f17` + `#388bfd`) assets:
- `profile.png` (`1024x1024`) — Facebook, YouTube, TikTok avatar
- `cover.png` (`1640x624`) — Facebook Page cover (mobile safe-zone centered)
- `youtube_banner.png` (`2560x1440`) — YouTube Studio banner (`1546x423` safe-zone centered)
- `youtube_watermark.png` (`150x150`) — YouTube desktop video watermark

## 3. Meta Graph API Setup (Facebook Reels)

1. In `developers.facebook.com`, create an app with the **Manage everything on your Page** use case and enable `pages_manage_posts`, `pages_read_engagement`, and `pages_show_list`.
2. In `business.facebook.com/latest/settings`, create an **Admin System User**, assign both **Pages → DababonPro (Full control)** and **Accounts → Apps → DababonPro (Full control)**, then generate a token with those 3 permissions.
3. Save `META_PAGE_ID` and `META_PAGE_ACCESS_TOKEN` in `.env` and verify with:
   ```powershell
   python scripts/publish_reel.py --check
   ```

## 4. YouTube Data API v3 Setup (Shorts)

1. In `console.cloud.google.com`, enable **YouTube Data API v3**, configure the OAuth consent screen (External, add your email as a Test User), and create a **Desktop app** OAuth Client ID.
2. Save the downloaded JSON as `yt_client_secrets.json` in the repo root.
3. Run 1-time auth in an interactive terminal (select the Brand Channel, not personal):
   ```powershell
   python scripts/publish_youtube.py --auth-only
   ```

## 5. TikTok Setup

TikTok's Content Posting API requires app review for public posts and does not support API scheduling. Upload the same unwatermarked `.mp4` files via `tiktok.com/tiktokstudio/upload` with **Location** blank and **High-quality uploads** enabled.

## 6. Data Explainers (Format C, 16:9)

A data explainer needs two files.

**The brand file** (`content/examples/brand.example.json`) holds what belongs to the channel:

| Key | What it is |
|---|---|
| `name`, `logo` | Shown in the header. Leave `logo` empty to show the name as text |
| `colors` | `background`, `surface`, `panel`, `accent`, `primary`, `text`, `muted`, `header_bg`, `header_text`; the animated build also reads `paper` and `ink` |
| `fonts` | Paths to a bold and a regular font. Leave empty to use a system font |
| `music`, `music_volume` | A loop to play quietly under the voice. Leave `music` empty for none |
| `draft_label` | The text of the tag shown on every frame until `--final` is passed |

**The episode file** (`content/examples/sample-data-explainer.json`) holds the content:

- `header_note`: a short line for the header, such as the date the figures were checked.
- `items`: each has `name`, `subtitle`, `value` (a number, for the chart), `label` (the figure as shown), `source`, and optionally `status`, `specs`, `image`, `group`, `tag` and `footage` (`clip`, `start`, `credit`).
- `beats`: each has a `card`, the spoken text `say` (numbers as words) and the caption text `cap` (digits).

Card types:

| Type | Shows | Builds up |
|---|---|---|
| `title` | A headline and a subtitle | Subtitle second |
| `chapter` | A number, a heading and a subtitle | No |
| `text` | A heading and lines | One line at a time |
| `item` | One item's photo or footage, name, figure, status and source | Footage: bar slides up after one second |
| `compare` | Two figures side by side, with an optional footer | Right side, then footer. Set `at` to time them |
| `ladder` | A bar chart of items, sorted as listed | One bar at a time |
| `end` | A closing line and notes | One note at a time |

`at` on a card is a list of fractions of that beat's narration, for example `[0.4, 0.8]`, so the second figure appears when the voice reaches it.

Outputs: the MP4, an external `.srt`, and a cache under `out/cache/` so an unchanged beat is not rendered or voiced twice.

**Requirements for the animated build:** Node.js with `npx`, and network access during the render for the web fonts and the animation library the page loads.
