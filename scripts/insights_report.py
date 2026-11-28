"""Fetch live Facebook Page/Reels and YouTube Shorts performance insights."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from publish_reel import load_env, resolve_page_token
from publish_youtube import get_access_token


def get_json(url: str, headers: dict[str, str] | None = None) -> dict:
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"API error {exc.code}: {body}") from exc


def print_facebook_report(root: Path) -> None:
    load_env(root / ".env")
    page_id = os.environ["META_PAGE_ID"].strip()
    token = os.environ["META_PAGE_ACCESS_TOKEN"].strip()
    ver = os.environ.get("META_GRAPH_VERSION", "v21.0").strip()
    page_token = resolve_page_token(page_id, token, ver)

    page = get_json(
        f"https://graph.facebook.com/{ver}/{page_id}"
        f"?fields=name,followers_count,fan_count&access_token={urllib.parse.quote(page_token)}"
    )
    print(f"=== Facebook: {page.get('name')} ({page.get('followers_count', 0)} followers) ===")

    reels = get_json(
        f"https://graph.facebook.com/{ver}/{page_id}/video_reels"
        f"?fields=id,description,views,length,status,created_time&limit=25"
        f"&access_token={urllib.parse.quote(page_token)}"
    ).get("data", [])

    published_reels = [
        r for r in reels if r.get("status", {}).get("publishing_phase", {}).get("publish_status") == "published"
    ]
    scheduled_reels = [
        r for r in reels if r.get("status", {}).get("publishing_phase", {}).get("publish_status") != "published"
    ]
    print(f"Reels: {len(published_reels)} published, {len(scheduled_reels)} scheduled")
    for r in published_reels:
        title = (r.get("description") or "").splitlines()[0][:60]
        print(f"  [views={r.get('views', 0):>4}] {title}")

    posts = get_json(
        f"https://graph.facebook.com/{ver}/{page_id}/posts"
        f"?fields=id,created_time,message,reactions.summary(true),comments.summary(true),shares&limit=15"
        f"&access_token={urllib.parse.quote(page_token)}"
    ).get("data", [])
    print("Recent feed engagement:")
    for p in posts[:10]:
        react = p.get("reactions", {}).get("summary", {}).get("total_count", 0)
        cmt = p.get("comments", {}).get("summary", {}).get("total_count", 0)
        shares = p.get("shares", {}).get("count", 0)
        msg = (p.get("message") or "").splitlines()[0][:55]
        print(f"  [react={react} cmt={cmt} share={shares}] {msg}")


def print_youtube_report(root: Path) -> None:
    yt_token = get_access_token(root / "yt_client_secrets.json", root / "youtube_token.json")
    headers = {"Authorization": f"Bearer {yt_token}"}

    ch = get_json(
        "https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics&mine=true",
        headers,
    )["items"][0]
    stats = ch.get("statistics", {})
    print(
        f"\n=== YouTube: {ch['snippet'].get('title')} "
        f"({stats.get('subscriberCount', 0)} subs, {stats.get('videoCount', 0)} public videos) ==="
    )

    search = get_json(
        "https://www.googleapis.com/youtube/v3/search?part=id&forMine=true&type=video&maxResults=50",
        headers,
    )
    vids = [it["id"]["videoId"] for it in search.get("items", [])]
    if not vids:
        print("  No videos found.")
        return

    items = get_json(
        f"https://www.googleapis.com/youtube/v3/videos?part=snippet,statistics,status&id={','.join(vids)}",
        headers,
    ).get("items", [])

    pub = [v for v in items if v["status"].get("privacyStatus") == "public"]
    sched = [v for v in items if v["status"].get("privacyStatus") != "public"]
    total_views = sum(int(v.get("statistics", {}).get("viewCount", 0)) for v in pub)
    print(f"Videos: {len(pub)} public ({total_views} total views), {len(sched)} scheduled/private")
    for v in sorted(pub, key=lambda x: int(x.get("statistics", {}).get("viewCount", 0)), reverse=True):
        st = v.get("statistics", {})
        print(
            f"  [views={int(st.get('viewCount', 0)):>4} likes={st.get('likeCount', 0)} cmt={st.get('commentCount', 0)}] "
            f"{v['snippet'].get('title', '')[:60]}"
        )
    for v in sorted(sched, key=lambda x: x["status"].get("publishAt") or ""):
        print(f"  [scheduled {v['status'].get('publishAt', 'unscheduled')}] {v['snippet'].get('title', '')[:60]}")


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    print_facebook_report(root)
    print_youtube_report(root)


if __name__ == "__main__":
    main()
