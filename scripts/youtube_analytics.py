"""Multi-channel YouTube Analytics API puller with retention drop-off logging and safe CSV upsert."""

from __future__ import annotations

import argparse
import csv
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from publish_youtube import (
    ANALYTICS_SCOPE,
    ANALYTICS_SCOPES,
    check_channel,
    get_access_token,
    load_client_secrets,
    run_browser_oauth,
)

DEFAULT_CHANNELS_PATH = Path(__file__).resolve().parents[1] / "config" / "channels.json"

MEASUREMENT_COLUMNS = [
    "as_of",
    "window",
    "format",
    "episode",
    "variant",
    "views",
    "impressions",
    "ctr_pct",
    "engaged_from_impressions",
    "watch_hours_from_impressions",
    "avg_seconds_from_impressions",
    "retained_30s_pct",
    "net_subs",
    "shorts_engaged",
    "shorts_stayed_pct",
    "end_screen_clicks",
    "end_screen_shown",
    "production_hours",
    "cash_usd",
    "watch_hours_all_sources",
    "source_or_note",
]

MANUAL_STUDIO_COLS = {
    "impressions",
    "ctr_pct",
    "engaged_from_impressions",
    "watch_hours_from_impressions",
    "avg_seconds_from_impressions",
    "shorts_stayed_pct",
    "end_screen_clicks",
    "end_screen_shown",
    "production_hours",
    "cash_usd",
}

WINDOW_DAYS = {"48h": 2, "7d": 7, "28d": 28}
_ISO_DUR_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")


def load_channels_config(path: Path | None = None) -> dict[str, dict]:
    cfg_path = Path(path) if path is not None else DEFAULT_CHANNELS_PATH
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def parse_iso_duration(value: str) -> float:
    m = _ISO_DUR_RE.match(value or "")
    if not m:
        return 0.0
    hours = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    secs = int(m.group(3) or 0)
    return float(hours * 3600 + mins * 60 + secs)


def _fmt_mmss(sec: float) -> str:
    s = max(0, int(round(sec)))
    return f"{s // 60:02d}:{s % 60:02d}"


def _token_has_scope(tok: dict, scope: str) -> bool:
    raw = str(tok.get("scope") or "")
    return scope in raw.split()


def inspect_channel_tokens(root: Path, channels_cfg: dict[str, dict]) -> list[dict]:
    """Inspect per-channel YouTube OAuth token health offline without exposing secrets."""
    root = Path(root)
    now = time.time()
    results: list[dict] = []
    for slug, cfg in channels_cfg.items():
        tok_path = root / cfg["token"]
        expired_sibling = tok_path.with_name(tok_path.stem + ".expired.json")
        info: dict = {
            "channel": slug,
            "handle": cfg.get("handle", ""),
            "token_file": cfg["token"],
            "measurement_csv": cfg.get("measurement_csv", ""),
            "has_expired_sibling": expired_sibling.exists(),
            "has_refresh_token": False,
            "has_analytics_scope": False,
            "status": "missing",
            "hint": "",
        }
        if not tok_path.is_file():
            info["hint"] = f"Run: python scripts/youtube_analytics.py --auth {slug}"
            results.append(info)
            continue
        try:
            tok = json.loads(tok_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            info["status"] = "invalid_json"
            info["hint"] = f"Corrupt token file; re-run --auth {slug}"
            results.append(info)
            continue

        has_refresh = bool(tok.get("refresh_token"))
        has_scope = _token_has_scope(tok, ANALYTICS_SCOPE)
        expires_at = float(tok.get("expires_at") or 0.0)
        info["has_refresh_token"] = has_refresh
        info["has_analytics_scope"] = has_scope

        if not has_scope:
            info["status"] = "missing_analytics_scope"
            info["hint"] = f"Re-auth with Analytics scope: python scripts/youtube_analytics.py --auth {slug}"
        elif expires_at > now:
            info["status"] = "valid"
        elif has_refresh:
            info["status"] = "expired_refreshable"
            if info["has_expired_sibling"]:
                info["hint"] = "Publish GCP OAuth consent screen (Testing -> Production) to stop 7-day expiry."
        else:
            info["status"] = "expired_no_refresh"
            info["hint"] = f"Run: python scripts/youtube_analytics.py --auth {slug}"
        results.append(info)
    return results


def analyze_retention_curve(rows: list[list[float]], duration_sec: float) -> dict:
    """Extract hold percentage (30s for long-form, 3s for short clips) and top 3 steepest drop-offs."""
    if not rows or duration_sec <= 0:
        return {"hold_mark_sec": 30.0 if duration_sec >= 30 else 3.0, "retained_pct": None, "top_drops": []}

    pts = sorted(
        [(float(r[0]), float(r[1])) for r in rows if len(r) >= 2],
        key=lambda item: item[0],
    )
    hold_sec = 30.0 if duration_sec >= 30.0 else min(3.0, duration_sec)
    target_ratio = min(1.0, max(0.0, hold_sec / duration_sec))

    # Linear interpolation of audienceWatchRatio at target_ratio
    retained_ratio = pts[-1][1]
    if target_ratio <= pts[0][0]:
        retained_ratio = pts[0][1]
    else:
        for (r0, w0), (r1, w1) in zip(pts, pts[1:], strict=False):
            if r0 <= target_ratio <= r1:
                span = r1 - r0
                frac = (target_ratio - r0) / span if span > 0 else 0.0
                retained_ratio = w0 + (w1 - w0) * frac
                break

    # Detect steepest drops, merging adjacent candidates within 3s
    raw_drops: list[dict] = []
    for (_r0, w0), (r1, w1) in zip(pts, pts[1:], strict=False):
        drop = (w0 - w1) * 100.0
        if drop > 0.0:
            sec = r1 * duration_sec
            raw_drops.append({
                "timestamp": _fmt_mmss(sec),
                "sec": int(round(sec)),
                "drop_pct": round(drop, 1),
                "remaining_pct": round(w1 * 100.0, 1),
            })
    raw_drops.sort(key=lambda d: d["drop_pct"], reverse=True)
    merged: list[dict] = []
    for item in raw_drops:
        if all(abs(item["sec"] - prev["sec"]) > 3 for prev in merged):
            merged.append(item)
        if len(merged) >= 3:
            break

    return {
        "hold_mark_sec": hold_sec,
        "retained_pct": round(retained_ratio * 100.0, 1),
        "top_drops": merged,
    }


def _api_get(url: str, access_token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"YouTube API error {exc.code} for {url.split('?')[0]}") from None


def fetch_channel_videos(access_token: str, max_videos: int = 10) -> list[dict]:
    ch_data = _api_get(
        "https://www.googleapis.com/youtube/v3/channels?part=snippet,contentDetails,statistics&mine=true",
        access_token,
    )
    items = ch_data.get("items") or []
    if not items:
        return []
    uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    pl = _api_get(
        "https://www.googleapis.com/youtube/v3/playlistItems?"
        + urllib.parse.urlencode({"part": "contentDetails", "playlistId": uploads_id, "maxResults": min(50, max_videos)}),
        access_token,
    )
    vids = [it["contentDetails"]["videoId"] for it in pl.get("items") or []]
    if not vids:
        return []
    v_data = _api_get(
        "https://www.googleapis.com/youtube/v3/videos?"
        + urllib.parse.urlencode({"part": "snippet,contentDetails,statistics,status", "id": ",".join(vids)}),
        access_token,
    )
    out = []
    for v in v_data.get("items") or []:
        if v.get("status", {}).get("privacyStatus") != "public":
            continue
        dur = parse_iso_duration(v.get("contentDetails", {}).get("duration", ""))
        title = v.get("snippet", {}).get("title", "")
        is_short = dur <= 180 and ("#shorts" in title.lower() or dur <= 65)
        out.append({
            "video_id": v["id"],
            "title": title,
            "published_at": v.get("snippet", {}).get("publishedAt", "")[:10],
            "duration_sec": dur,
            "format": "shorts" if is_short else "long",
            "views": int(v.get("statistics", {}).get("viewCount", 0) or 0),
        })
    return out


def fetch_video_window_metrics(
    access_token: str,
    video_id: str,
    start_date: str,
    end_date: str,
) -> dict:
    params = urllib.parse.urlencode({
        "ids": "channel==MINE",
        "startDate": start_date,
        "endDate": end_date,
        "metrics": "views,estimatedMinutesWatched,averageViewDuration,subscribersGained,subscribersLost",
        "filters": f"video=={video_id}",
    })
    data = _api_get(f"https://youtubeanalytics.googleapis.com/v2/reports?{params}", access_token)
    rows = data.get("rows") or []
    if not rows:
        return {"views": 0, "watch_hours_all_sources": 0.0, "avg_seconds": 0.0, "net_subs": 0}
    views, est_min, avg_dur, subs_gained, subs_lost = rows[0][:5]
    return {
        "views": int(views or 0),
        "watch_hours_all_sources": round(float(est_min or 0.0) / 60.0, 2),
        "avg_seconds": round(float(avg_dur or 0.0), 1),
        "net_subs": int((subs_gained or 0) - (subs_lost or 0)),
    }


def fetch_video_retention(
    access_token: str,
    video_id: str,
    duration_sec: float,
    start_date: str,
    end_date: str,
) -> dict:
    params = urllib.parse.urlencode({
        "ids": "channel==MINE",
        "startDate": start_date,
        "endDate": end_date,
        "dimensions": "elapsedVideoTimeRatio",
        "metrics": "audienceWatchRatio,relativeRetentionPerformance",
        "filters": f"video=={video_id}",
    })
    data = _api_get(f"https://youtubeanalytics.googleapis.com/v2/reports?{params}", access_token)
    return analyze_retention_curve(data.get("rows") or [], duration_sec)


def _format_drops_note(as_of: str, video_id: str, top_drops: list[dict], hold_sec: float) -> str:
    parts = [f"YT Analytics API {as_of} (vid={video_id})"]
    if hold_sec != 30.0:
        parts.append(f"hold@{int(hold_sec)}s")
    if top_drops:
        drop_txt = ", ".join(f"{d['timestamp']} (-{d['drop_pct']:.1f}%)" for d in top_drops)
        parts.append(f"drops: {drop_txt}")
    return " | ".join(parts)


def upsert_measurement_csv(csv_path: Path, updates: list[dict], *, dry_run: bool = False) -> dict:
    """Safely upsert API rows into MEASUREMENT.csv without clobbering manual Studio columns."""
    csv_path = Path(csv_path)
    rows: list[dict[str, str]] = []
    fieldnames = list(MEASUREMENT_COLUMNS)

    if csv_path.is_file():
        with csv_path.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames:
                fieldnames = list(reader.fieldnames)
                for col in MEASUREMENT_COLUMNS:
                    if col not in fieldnames:
                        fieldnames.append(col)
            for r in reader:
                rows.append({col: str(r.get(col) or "") for col in fieldnames})

    updated_count = 0
    appended_count = 0

    for upd in updates:
        win = str(upd.get("window") or "")
        ep = str(upd.get("episode") or "")
        vid = str(upd.get("video_id") or "")
        match_idx: int | None = None
        for idx, row in enumerate(rows):
            if row.get("window") != win:
                continue
            if row.get("episode") == ep and ep:
                match_idx = idx
                break
            if vid and (vid in row.get("source_or_note", "") or vid in row.get("variant", "")):
                match_idx = idx
                break

        if match_idx is not None:
            target = rows[match_idx]
            for col, val in upd.items():
                if col not in fieldnames or val is None or val == "":
                    continue
                # Never overwrite non-empty manual Studio columns with API pulls.
                if col in MANUAL_STUDIO_COLS and target.get(col):
                    continue
                target[col] = str(val)
            updated_count += 1
        else:
            new_row = {col: "" for col in fieldnames}
            for col, val in upd.items():
                if col in fieldnames and val is not None:
                    new_row[col] = str(val)
            rows.append(new_row)
            appended_count += 1

    if not dry_run:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

    return {
        "csv_path": str(csv_path),
        "updated": updated_count,
        "appended": appended_count,
        "total_rows": len(rows),
        "dry_run": dry_run,
    }


def pull_channel(
    root: Path,
    slug: str,
    cfg: dict,
    *,
    windows: list[str],
    max_videos: int = 10,
    dry_run: bool = False,
    today: str | None = None,
) -> dict:
    secrets_path = root / "yt_client_secrets.json"
    token_path = root / cfg["token"]
    as_of = today or date.today().isoformat()
    end_d = date.fromisoformat(as_of)

    token = get_access_token(secrets_path, token_path, scopes=ANALYTICS_SCOPES, allow_interactive=False)
    videos = fetch_channel_videos(token, max_videos=max_videos)
    updates: list[dict] = []

    for v in videos:
        pub_s = v["published_at"]
        try:
            pub_d = date.fromisoformat(pub_s)
        except ValueError:
            pub_d = end_d - timedelta(days=28)
        for win in windows:
            days = WINDOW_DAYS[win]
            w_start = max(pub_d, end_d - timedelta(days=days)).isoformat()
            w_end = end_d.isoformat()
            metrics = fetch_video_window_metrics(token, v["video_id"], w_start, w_end)
            ret = fetch_video_retention(token, v["video_id"], v["duration_sec"], w_start, w_end)
            updates.append({
                "as_of": as_of,
                "window": win,
                "format": v["format"],
                "episode": v["video_id"],
                "video_id": v["video_id"],
                "variant": "api",
                "views": metrics["views"],
                "retained_30s_pct": "" if ret["retained_pct"] is None else ret["retained_pct"],
                "net_subs": metrics["net_subs"],
                "watch_hours_all_sources": metrics["watch_hours_all_sources"],
                "source_or_note": _format_drops_note(as_of, v["video_id"], ret["top_drops"], ret["hold_mark_sec"]),
            })

    csv_res = upsert_measurement_csv(root / cfg["measurement_csv"], updates, dry_run=dry_run)
    return {
        "channel": slug,
        "handle": cfg.get("handle", ""),
        "videos_fetched": len(videos),
        **csv_res,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-channel YouTube Analytics puller and token health checker.")
    parser.add_argument("--status", action="store_true", help="Inspect token health across all channels (offline).")
    parser.add_argument("--auth", help="Run interactive browser OAuth with Analytics scope for a channel slug.")
    parser.add_argument("--channel", help="Channel slug or 'all' to pull metrics for.")
    parser.add_argument("--windows", default="48h,7d,28d", help="Comma-separated windows: 48h,7d,28d")
    parser.add_argument("--max-videos", type=int, default=10, help="Max public videos per channel")
    parser.add_argument("--dry-run", action="store_true", help="Do not modify MEASUREMENT.csv")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument("--channels-config", type=Path, default=DEFAULT_CHANNELS_PATH)
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    channels = load_channels_config(args.channels_config)

    if args.status:
        statuses = inspect_channel_tokens(root, channels)
        if args.json:
            print(json.dumps(statuses, indent=2))
        else:
            for s in statuses:
                line = f"[{s['status']:<23}] {s['channel']:<15} {s['handle']:<20} ({s['token_file']})"
                if s["hint"]:
                    line += f"  -- {s['hint']}"
                print(line)
        return

    if args.auth:
        if args.auth not in channels:
            raise SystemExit(f"Unknown channel {args.auth!r}. Choices: {', '.join(channels)}")
        secrets_path = root / "yt_client_secrets.json"
        if not secrets_path.is_file():
            raise SystemExit(f"Missing {secrets_path}")
        client = load_client_secrets(secrets_path)
        tok = run_browser_oauth(client, scopes=ANALYTICS_SCOPES)
        token_path = root / channels[args.auth]["token"]
        token_path.write_text(json.dumps(tok, indent=2), encoding="utf-8")
        info = check_channel(tok["access_token"])
        title = info["items"][0]["snippet"]["title"] if info.get("items") else "unknown"
        print(f"Authenticated {args.auth} -> {title} (saved {token_path.name})")
        return

    if args.channel:
        windows = [w.strip() for w in args.windows.split(",") if w.strip()]
        for w in windows:
            if w not in WINDOW_DAYS:
                raise SystemExit(f"Invalid window {w!r}. Choices: {', '.join(WINDOW_DAYS)}")
        targets = list(channels.keys()) if args.channel == "all" else [args.channel]
        report = []
        for slug in targets:
            if slug not in channels:
                raise SystemExit(f"Unknown channel {slug!r}. Choices: {', '.join(channels)}")
            try:
                res = pull_channel(
                    root,
                    slug,
                    channels[slug],
                    windows=windows,
                    max_videos=args.max_videos,
                    dry_run=args.dry_run,
                    today=datetime.now(UTC).date().isoformat(),
                )
                report.append({"ok": True, **res})
            except RuntimeError as exc:
                report.append({"ok": False, "channel": slug, "error": str(exc)})
        print(json.dumps(report, indent=2))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
