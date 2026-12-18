"""Offline cache and publishing checks with synthetic content."""
import http.client
import io
import json
import sys
import traceback
import urllib.error
from unittest.mock import Mock

import pytest

from scripts import generate_data_explainer as reels
from scripts import publish_reel as publish


@pytest.fixture
def run_episode(tmp_path, monkeypatch):
    episode = tmp_path / "episode.json"
    output = tmp_path / "result.mp4"
    monkeypatch.setattr(reels, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["render", "--episode", str(episode), "--out", str(output)])
    calls = []

    async def synth(text, path, voice, rate, pitch):
        calls.append("speak")
        path.write_bytes(b"audio")
        return 1.25, []

    def encode(pngs, times, mp3, total, clip):
        calls.append("render")
        clip.write_bytes(b"video")

    monkeypatch.setattr(reels, "synth_scene_tts", synth)
    monkeypatch.setattr(reels, "clip_from_stills", encode)
    monkeypatch.setattr(reels, "run", Mock())
    monkeypatch.setitem(reels.STAGES, "text", lambda *_: [Mock()])

    def run(**options):
        calls.clear()
        beat = {"say": "Sample.", "card": {"type": "text"}}
        episode.write_text(json.dumps({"beats": [beat], **options}), encoding="utf-8")
        reels.main()
        return list(calls)

    return run


def test_render_cache_follows_narration_and_timing(run_episode, monkeypatch, tmp_path):
    assert run_episode() == ["speak", "render"]
    assert run_episode() == []
    assert run_episode(voice="another") == ["speak", "render"]
    assert run_episode(rate="+5%") == ["speak", "render"]
    assert run_episode(header_note="change") == ["render"]
    assert run_episode() == []
    monkeypatch.setattr(reels, "TAIL", 0.95)
    assert run_episode() == ["render"]
    for meta in tmp_path.rglob("voice_*.json"):
        meta.write_text('{"speech": 1.4}', encoding="utf-8")
    assert run_episode() == ["render"]


@pytest.mark.parametrize("target,raw", [
    ("voice_*.mp3", b""),
    ("voice_*.json", b"not json"),
    ("voice_*.json", b'{"speech":-5}'),
    ("voice_*.json", b'{"speech":NaN}'),
    ("voice_*.json", b"[]"),
    ("*.mp4", b""),
    ("clip", b'{"kind":null}'),
    ("clip", b""),
])
def test_cache_recovers_from_bad_records(run_episode, target, raw, tmp_path):
    run_episode()
    path = next(tmp_path.rglob("*.mp4")).with_suffix(".json") if target == "clip" else next(tmp_path.rglob(target))
    path.write_bytes(raw)
    assert run_episode() == (["speak"] if target.startswith("voice") else ["render"])
    assert run_episode() == []


def test_failed_render_does_not_publish_a_partial_file(run_episode, monkeypatch, tmp_path):
    def interrupted(*args):
        args[-1].write_bytes(b"unfinished")
        raise RuntimeError("interrupted")

    monkeypatch.setattr(reels, "clip_from_stills", interrupted)
    with pytest.raises(RuntimeError, match="interrupted"):
        run_episode()
    assert not list(tmp_path.rglob("*.mp4"))


@pytest.mark.parametrize("operation", ["form", "upload", "photo", "check"])
def test_errors_show_status_without_response_or_url(operation, tmp_path, monkeypatch):
    token = "synthetic-marker"
    url = f"https://example.invalid/?access_token={token}"
    error = urllib.error.HTTPError(url, 403, token, {}, io.BytesIO(b"private-body"))
    monkeypatch.setattr(publish.urllib.request, "urlopen", Mock(side_effect=error))
    monkeypatch.setattr(publish, "resolve_page_token", Mock(return_value=token))
    media = tmp_path / "example.png"
    media.write_bytes(b"data")
    calls = {
        "form": lambda: publish.post_form(url, {"access_token": token}),
        "upload": lambda: publish.upload_video_binary(url, token, media),
        "photo": lambda: publish.publish_facebook_photo(media, "sample", "page", token),
        "check": lambda: publish.check_connection("page", token),
    }
    with pytest.raises(RuntimeError, match="403") as exc:
        calls[operation]()
    assert exc.value.__cause__ is None and exc.value.__context__ is None
    detail = "".join(traceback.format_exception(exc.value))
    assert not any(marker in detail for marker in (url, token, "private-body"))


def test_page_token_http_fallback_and_transport_error(monkeypatch):
    error = urllib.error.HTTPError("https://example.invalid", 403, "denied", {}, io.BytesIO())
    network = urllib.error.URLError("private endpoint")
    monkeypatch.setattr(publish.urllib.request, "urlopen", Mock(side_effect=[error, network]))
    assert publish.resolve_page_token("page", "original") == "original"
    with pytest.raises(RuntimeError, match="request failed") as exc:
        publish.resolve_page_token("page", "original")
    assert "private endpoint" not in str(exc.value)
    assert exc.value.__context__ is None


def test_transport_failures_hide_url_and_protocol_status_text(monkeypatch):
    request = Mock(side_effect=http.client.BadStatusLine("private protocol detail"))
    monkeypatch.setattr(publish.urllib.request, "urlopen", request)
    for url in ["private invalid URL", "https://example.invalid"]:
        with pytest.raises(RuntimeError, match="request failed") as exc:
            publish.post_form(url, {})
        assert "private" not in str(exc.value)
        assert exc.value.__context__ is None
    request.assert_called_once()
