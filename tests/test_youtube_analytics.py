"""Offline tests for scripts/youtube_analytics.py and publish_youtube OAuth guards."""

from __future__ import annotations

import csv
import io
import json
import sys
import time
import urllib.error
from pathlib import Path
from unittest.mock import Mock

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import publish_youtube  # noqa: E402
import youtube_analytics  # noqa: E402


def test_analyze_retention_curve_long_and_short():
    # 100s long-form: 30s mark is ratio 0.30 -> interpolated 0.65 (65.0%)
    rows_long = [
        [0.0, 1.0, 0.5],
        [0.2, 0.8, 0.5],
        [0.4, 0.5, 0.5],
        [0.6, 0.45, 0.5],
        [0.8, 0.3, 0.5],
        [1.0, 0.25, 0.5],
    ]
    res = youtube_analytics.analyze_retention_curve(rows_long, 100.0)
    assert res["hold_mark_sec"] == 30.0
    assert res["retained_pct"] == 65.0
    assert res["top_drops"][0]["timestamp"] == "00:40"
    assert res["top_drops"][0]["drop_pct"] == 30.0

    # 20s Short: uses 3s hold mark (ratio 0.15)
    rows_short = [
        [0.0, 1.0, 0.5],
        [0.3, 0.6, 0.5],
        [1.0, 0.4, 0.5],
    ]
    res_s = youtube_analytics.analyze_retention_curve(rows_short, 20.0)
    assert res_s["hold_mark_sec"] == 3.0
    assert res_s["retained_pct"] == 80.0


def test_upsert_measurement_csv_preserves_manual_studio_fields(tmp_path):
    csv_path = tmp_path / "MEASUREMENT.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=youtube_analytics.MEASUREMENT_COLUMNS)
        w.writeheader()
        w.writerow({
            "as_of": "2026-12-16",
            "window": "7d",
            "format": "long",
            "episode": "4",
            "variant": "test",
            "views": "10",
            "impressions": "500",
            "ctr_pct": "4.2",
            "cash_usd": "12.50",
            "source_or_note": "manual vid=HiA9N6-L9X4",
        })

    # Dry run does not mutate disk
    dry = youtube_analytics.upsert_measurement_csv(
        csv_path,
        [{"as_of": "2026-12-22", "window": "7d", "format": "long", "episode": "HiA9N6-L9X4", "video_id": "HiA9N6-L9X4", "views": "42", "impressions": "999", "retained_30s_pct": "61.5", "net_subs": "3", "source_or_note": "YT Analytics API"}],
        dry_run=True,
    )
    assert dry["updated"] == 1 and dry["appended"] == 0
    assert "42" not in csv_path.read_text(encoding="utf-8")

    res = youtube_analytics.upsert_measurement_csv(
        csv_path,
        [
            {"as_of": "2026-12-22", "window": "7d", "format": "long", "episode": "HiA9N6-L9X4", "video_id": "HiA9N6-L9X4", "views": "42", "impressions": "999", "retained_30s_pct": "61.5", "net_subs": "3", "source_or_note": "YT Analytics API 2026-12-22 | drops: 00:40 (-12.0%)"},
            {"as_of": "2026-12-22", "window": "48h", "format": "long", "episode": "HiA9N6-L9X4", "video_id": "HiA9N6-L9X4", "views": "25", "retained_30s_pct": "64.0", "net_subs": "1", "source_or_note": "YT Analytics API 2026-12-22"},
        ],
    )
    assert res["updated"] == 1 and res["appended"] == 1
    rows = list(csv.DictReader(csv_path.open("r", encoding="utf-8")))
    row_7d = next(r for r in rows if r["window"] == "7d")
    assert row_7d["views"] == "42"
    assert row_7d["retained_30s_pct"] == "61.5"
    # Manual Studio columns preserved!
    assert row_7d["impressions"] == "500"
    assert row_7d["ctr_pct"] == "4.2"
    assert row_7d["cash_usd"] == "12.50"


def test_inspect_channel_tokens_never_leaks_secrets(tmp_path):
    secret_marker = "SUPER_SECRET_TOKEN_MARKER_12345"
    (tmp_path / "valid.json").write_text(json.dumps({
        "access_token": secret_marker,
        "refresh_token": secret_marker,
        "expires_at": time.time() + 3600,
        "scope": f"https://www.googleapis.com/auth/youtube.readonly {publish_youtube.ANALYTICS_SCOPE}",
    }), encoding="utf-8")
    (tmp_path / "noscope.json").write_text(json.dumps({
        "access_token": secret_marker,
        "refresh_token": secret_marker,
        "expires_at": time.time() + 3600,
        "scope": "https://www.googleapis.com/auth/youtube.upload",
    }), encoding="utf-8")
    (tmp_path / "expired_ref.json").write_text(json.dumps({
        "access_token": secret_marker,
        "refresh_token": secret_marker,
        "expires_at": time.time() - 3600,
        "scope": publish_youtube.ANALYTICS_SCOPE,
    }), encoding="utf-8")
    (tmp_path / "expired_ref.expired.json").write_text("{}", encoding="utf-8")

    cfg = {
        "a": {"handle": "@A", "token": "valid.json"},
        "b": {"handle": "@B", "token": "noscope.json"},
        "c": {"handle": "@C", "token": "expired_ref.json"},
        "d": {"handle": "@D", "token": "missing.json"},
    }
    statuses = {s["channel"]: s for s in youtube_analytics.inspect_channel_tokens(tmp_path, cfg)}
    assert statuses["a"]["status"] == "valid"
    assert statuses["b"]["status"] == "missing_analytics_scope"
    assert statuses["c"]["status"] == "expired_refreshable"
    assert statuses["c"]["has_expired_sibling"] is True
    assert statuses["d"]["status"] == "missing"
    assert secret_marker not in json.dumps(statuses)


def test_get_access_token_non_interactive_and_invalid_grant(tmp_path, monkeypatch):
    secrets = tmp_path / "client.json"
    secrets.write_text(json.dumps({
        "installed": {"client_id": "cid", "client_secret": "csec", "token_uri": "https://example.invalid/tok", "auth_uri": "https://example.invalid/auth"}
    }), encoding="utf-8")

    missing = tmp_path / "missing.json"
    with pytest.raises(RuntimeError, match="missing.json"):
        publish_youtube.get_access_token(secrets, missing, allow_interactive=False)

    expired = tmp_path / "expired.json"
    expired.write_text(json.dumps({"access_token": "old", "refresh_token": "secret-rt", "expires_at": 1}), encoding="utf-8")
    err = urllib.error.HTTPError("https://example.invalid/tok", 400, "Bad Request", {}, io.BytesIO(b'{"error":"invalid_grant"}'))
    monkeypatch.setattr(publish_youtube.urllib.request, "urlopen", Mock(side_effect=err))
    with pytest.raises(RuntimeError, match="expired.json.*invalid_grant") as exc:
        publish_youtube.get_access_token(secrets, expired, allow_interactive=False)
    assert "secret-rt" not in str(exc.value)
