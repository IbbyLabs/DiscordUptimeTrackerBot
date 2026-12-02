"""The emoji upload script, against a stubbed Discord API."""

import logging
import sys
import urllib.error

import pytest

from scripts import upload_app_emoji as upload


def _stub(monkeypatch, fail_post=None, unreachable=False):
    calls = []

    def request(_token, method, path, body=None):
        calls.append((method, path))
        if unreachable:
            raise urllib.error.URLError("no route to host")
        if path == "/applications/@me":
            return {"id": "42"}
        if method == "GET":
            return {"items": [{"name": "up", "id": "9"}]}
        if method == "POST" and body["name"] == fail_post:
            raise urllib.error.HTTPError(path, 500, "boom", None, None)
        return {"id": "100"}

    monkeypatch.setattr(upload, "_request", request)
    monkeypatch.setenv("BOT_TOKEN", "token")
    return calls


def _run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["upload_app_emoji.py", *args])
    return upload.main()


def test_a_failed_replacement_says_the_emoji_stays_missing(monkeypatch, caplog) -> None:
    calls = _stub(monkeypatch, fail_post="up")
    with caplog.at_level(logging.ERROR):
        assert _run(monkeypatch, "--replace") == 1
    assert ("DELETE", "/applications/42/emojis/9") in calls
    assert "stays missing until the next run" in caplog.text
    assert "draws unicode" in caplog.text


def test_an_existing_emoji_is_skipped_without_replace(monkeypatch) -> None:
    calls = _stub(monkeypatch)
    assert _run(monkeypatch) == 0
    assert not any(method == "DELETE" for method, _path in calls)
    assert ("POST", "/applications/42/emojis") in calls


@pytest.mark.parametrize("flag", [[], ["--dry-run"]])
def test_an_unreachable_api_fails_cleanly(monkeypatch, caplog, flag) -> None:
    _stub(monkeypatch, unreachable=True)
    with caplog.at_level(logging.ERROR):
        assert _run(monkeypatch, *flag) == 1
    assert "Could not reach Discord" in caplog.text
