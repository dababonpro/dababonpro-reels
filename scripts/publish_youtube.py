"""Upload a 9:16 video as a YouTube Short via YouTube Data API v3 (zero external deps)."""

from __future__ import annotations

import argparse
import http.server
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"
ANALYTICS_SCOPES = [*SCOPES, ANALYTICS_SCOPE]


def load_client_secrets(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("installed") or data.get("web") or data


def exchange_code(client: dict, code: str, redirect_uri: str) -> dict:
    payload = urllib.parse.urlencode({
        "code": code,
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }).encode("utf-8")
    req = urllib.request.Request(client["token_uri"], data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        tok = json.loads(resp.read().decode("utf-8"))
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
    return tok


def refresh_token(client: dict, refresh_tok: str) -> dict:
    payload = urllib.parse.urlencode({
        "client_id": client["client_id"],
        "client_secret": client["client_secret"],
        "refresh_token": refresh_tok,
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request(client["token_uri"], data=payload, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            tok = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        if exc.code == 400 and "invalid_grant" in body:
            raise RuntimeError(
                "YouTube OAuth refresh token expired or was revoked (invalid_grant). "
                "Re-authenticate with `python scripts/youtube_analytics.py --auth <channel>` "
                "(and publish the GCP OAuth consent screen to Production to stop 7-day expiry)."
            ) from None
        raise RuntimeError(f"YouTube OAuth token refresh failed (HTTP {exc.code}).") from None
    tok["refresh_token"] = tok.get("refresh_token") or refresh_tok
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
    return tok


def run_browser_oauth(client: dict, scopes: list[str] | None = None) -> dict:
    code_holder: dict[str, str] = {}
    done_event = threading.Event()
    use_scopes = list(scopes) if scopes is not None else SCOPES

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in qs:
                code_holder["code"] = qs["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<h2>YouTube OAuth complete. You can close this tab.</h2>")
                done_event.set()
            else:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Missing code")
                done_event.set()

        def log_message(self, format: str, *args: object) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    auth_params = urllib.parse.urlencode({
        "client_id": client["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(use_scopes),
        "access_type": "offline",
        "prompt": "consent",
    })
    auth_url = f"{client['auth_uri']}?{auth_params}"
    print(f"Opening browser for YouTube OAuth:\n{auth_url}")
    webbrowser.open(auth_url)
    done_event.wait(timeout=180)
    server.shutdown()
    server.server_close()

    if "code" not in code_holder:
        raise RuntimeError("OAuth authorization timed out or failed.")
    return exchange_code(client, code_holder["code"], redirect_uri)


def get_access_token(
    secrets_path: Path,
    token_path: Path,
    scopes: list[str] | None = None,
    *,
    allow_interactive: bool = True,
) -> str:
    client = load_client_secrets(secrets_path)
    if token_path.exists():
        tok = json.loads(token_path.read_text(encoding="utf-8"))
        if tok.get("expires_at", 0) > time.time():
            return tok["access_token"]
        if tok.get("refresh_token"):
            try:
                tok = refresh_token(client, tok["refresh_token"])
            except RuntimeError as exc:
                raise RuntimeError(f"{token_path.name}: {exc}") from None
            token_path.write_text(json.dumps(tok, indent=2), encoding="utf-8")
            return tok["access_token"]

    if not allow_interactive:
        raise RuntimeError(
            f"No valid or refreshable token at {token_path.name}. "
            "Run `python scripts/youtube_analytics.py --auth <channel>` interactively."
        )
    tok = run_browser_oauth(client, scopes=scopes)
    token_path.write_text(json.dumps(tok, indent=2), encoding="utf-8")
    return tok["access_token"]


def check_channel(access_token: str) -> dict:
    url = "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def upload_short(
    access_token: str,
    video_path: Path,
    title: str,
    description: str,
    privacy: str = "private",
    publish_at: str | None = None,
    category_id: str = "28",
    default_language: str | None = None,
    default_audio_language: str | None = None,
    tags: list[str] | None = None,
    contains_synthetic_media: bool = False,
    has_paid_product_placement: bool = False,
) -> dict:
    video_bytes = video_path.read_bytes()
    snippet: dict = {
        "title": title[:100],
        "description": description,
        "categoryId": category_id,
    }
    if default_language:
        snippet["defaultLanguage"] = default_language
    if default_audio_language:
        snippet["defaultAudioLanguage"] = default_audio_language
    if tags:
        snippet["tags"] = tags
    metadata: dict = {
        "snippet": snippet,
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": bool(contains_synthetic_media),
        },
        "paidProductPlacementDetails": {
            "hasPaidProductPlacement": bool(has_paid_product_placement),
        },
    }
    if publish_at:
        metadata["status"]["privacyStatus"] = "private"
        metadata["status"]["publishAt"] = publish_at

    init_url = (
        "https://www.googleapis.com/upload/youtube/v3/videos"
        "?uploadType=resumable&part=snippet,status,paidProductPlacementDetails"
    )
    init_req = urllib.request.Request(
        init_url,
        data=json.dumps(metadata).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(len(video_bytes)),
            "X-Upload-Content-Type": "video/mp4",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(init_req, timeout=60) as resp:
            upload_url = resp.headers["Location"]
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"YouTube init error {exc.code}: {exc.read().decode('utf-8', errors='replace')}") from exc

    put_req = urllib.request.Request(
        upload_url,
        data=video_bytes,
        headers={
            "Content-Length": str(len(video_bytes)),
            "Content-Type": "video/mp4",
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(put_req, timeout=300) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"YouTube upload error {exc.code}: {exc.read().decode('utf-8', errors='replace')}") from exc


def set_disclosures(
    access_token: str,
    video_id: str,
    *,
    contains_synthetic_media: bool = False,
    has_paid_product_placement: bool = False,
) -> dict:
    """Update Paid promotion and AI / Altered content disclosures on an existing YouTube video."""
    get_url = (
        "https://www.googleapis.com/youtube/v3/videos?"
        + urllib.parse.urlencode({"part": "status,paidProductPlacementDetails", "id": video_id})
    )
    req = urllib.request.Request(get_url, headers={"Authorization": f"Bearer {access_token}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        items = json.loads(resp.read().decode("utf-8")).get("items", [])
    if not items:
        raise RuntimeError(f"Video not found: {video_id}")
    cur_status = items[0].get("status", {})
    status_keys = ("privacyStatus", "selfDeclaredMadeForKids", "embeddable", "license", "publicStatsViewable")
    new_status: dict = {k: cur_status[k] for k in status_keys if k in cur_status}
    if cur_status.get("publishAt") and cur_status.get("privacyStatus") != "public":
        new_status["publishAt"] = cur_status["publishAt"]
    new_status["containsSyntheticMedia"] = bool(contains_synthetic_media)

    body = {
        "id": video_id,
        "status": new_status,
        "paidProductPlacementDetails": {"hasPaidProductPlacement": bool(has_paid_product_placement)},
    }
    put_url = "https://www.googleapis.com/youtube/v3/videos?part=status,paidProductPlacementDetails"
    put_req = urllib.request.Request(
        put_url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        method="PUT",
    )
    try:
        with urllib.request.urlopen(put_req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"YouTube disclosure update error {exc.code}: {exc.read().decode('utf-8', errors='replace')}") from exc


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload a Short to YouTube.")
    parser.add_argument("--video", help="Path to 9:16 MP4")
    parser.add_argument("--title", help="Video title (include #Shorts)")
    parser.add_argument("--description", default="", help="Video description")
    parser.add_argument("--privacy", default="private", choices=["private", "unlisted", "public"])
    parser.add_argument("--publish-at", help="Optional ISO-8601 UTC timestamp (e.g. 2026-11-23T01:00:00Z)")
    parser.add_argument("--synthetic-media", action="store_true", help="Disclose altered/synthetic media (AI use)")
    parser.add_argument("--paid-promotion", action="store_true", help="Disclose paid promotion / sponsorship")
    parser.add_argument("--auth-only", action="store_true", help="Authenticate and print channel info")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    secrets_path = root / "yt_client_secrets.json"
    token_path = root / "youtube_token.json"
    if not secrets_path.exists():
        raise SystemExit(f"Missing {secrets_path}")

    token = get_access_token(secrets_path, token_path)
    if args.auth_only:
        print(json.dumps(check_channel(token), indent=2))
        return

    if not args.video or not args.title:
        parser.error("Provide --video and --title (or use --auth-only).")

    res = upload_short(
        access_token=token,
        video_path=Path(args.video),
        title=args.title,
        description=args.description,
        privacy=args.privacy,
        publish_at=args.publish_at,
        contains_synthetic_media=args.synthetic_media,
        has_paid_product_placement=args.paid_promotion,
    )
    print(json.dumps({"id": res.get("id"), "status": res.get("status")}, indent=2))


if __name__ == "__main__":
    main()
