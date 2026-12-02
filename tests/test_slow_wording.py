"""A degraded service is only "slow" when the page calls it slow.

The page publishes `slow` per service from the same test as its headline. A service degraded for
a stated reason is having trouble, one whose latest check got no answer did not answer, and a
quietly slow one is a little slow. Reasons stay in the service's own view, off the summary lines.
"""

import os
from types import SimpleNamespace
from typing import Any, cast

os.environ.setdefault("BOT_TOKEN", "x")
os.environ.setdefault("STATUS_API_URL", "http://localhost/api")

import status_api
from cogs.uptime import UptimeCog
from i18n import translator_for
from ui.host_layout import service_headline


def _cog():
    cog = UptimeCog.__new__(UptimeCog)
    cast(Any, cog).bot = SimpleNamespace(
        version="1.2.3",
        config=SimpleNamespace(
            STATUS_PAGE_URL="https://default.example/",
            STATUS_EMOJI="🟢",
            BRAND_NAME="Uptime Tracker",
            BRAND_NAME_OVERRIDE=None,
        ),
    )
    return cog


# Shapes from the live feed on 2 Dec.
def _letterboxd(latency, slow=None, **last):
    service = {
        "id": "letterboxd", "name": "Letterboxd", "group": "Progress Trackers", "displayState": "DEGRADED",
        "last": {"state": "DEGRADED", "rawState": "DEGRADED", "status": 200, "latency": latency,
                 "degradedReason": None, "error": "High latency detected", **last},
    }
    if slow is not None:
        service["slow"] = slow
    return service


TIMED_OUT = {**_letterboxd(12014, rawState="UNKNOWN", status=0, error="timeout"), "slow": None}
REGIONAL = {
    "id": "opensubtitles", "name": "OpenSubtitles V3 PRO", "group": "Subtitles", "displayState": "DEGRADED", "slow": None,
    "last": {"state": "DEGRADED", "rawState": "DEGRADED", "status": 502, "latency": 75,
             "degradedReason": "Reached by 2 of 2 regional checks",
             "error": "Reached by 2 of 2 regional checks, though the direct check returned HTTP 502"},
}
_ = translator_for(None)


def _line(service):
    return _cog().degraded_line(service, _, "🟢")


def test_kind_follows_the_published_slow_field():
    assert status_api.degraded_kind(_letterboxd(6194, slow="loud")) == "loud"
    assert status_api.degraded_kind(_letterboxd(4357, slow="quiet")) == "quiet"
    assert status_api.degraded_kind(REGIONAL) == "trouble"
    assert status_api.degraded_kind(TIMED_OUT) == "unanswered"


def test_an_older_payload_falls_back_to_the_page_rule():
    old_regional = {k: v for k, v in REGIONAL.items() if k != "slow"}
    old_timeout = {k: v for k, v in TIMED_OUT.items() if k != "slow"}
    assert status_api.degraded_kind(_letterboxd(6194)) == "loud"
    assert status_api.degraded_kind(old_regional) == "trouble"
    assert status_api.degraded_kind(old_timeout) == "unanswered"


def test_summary_lines_for_each_shape():
    assert "Letterboxd** · answering slowly" in _line(_letterboxd(6194, slow="loud"))
    assert "Letterboxd** · a little slow" in _line(_letterboxd(4357, slow="quiet"))
    assert "OpenSubtitles V3 PRO** · having trouble" in _line(REGIONAL)
    assert "Letterboxd** · didn't answer its latest check" in _line(TIMED_OUT)


def test_summary_lines_carry_no_reason():
    for service in (REGIONAL, _letterboxd(6194, slow="loud"), TIMED_OUT):
        line = _line(service)
        assert "regional" not in line and "High latency" not in line and "HTTP" not in line


def test_the_mixed_snapshot_lists_one_slow_and_one_in_trouble():
    data = {"services": [_letterboxd(4357, slow="quiet"), REGIONAL]}
    joined = "\n".join(row.text for row in _cog().problem_rows(data, "🟢", _))
    assert "Letterboxd** · a little slow" in joined
    assert "OpenSubtitles V3 PRO** · having trouble" in joined


def test_service_headlines_mirror_the_page():
    assert service_headline("Letterboxd", "DEGRADED", _, "loud") == "Letterboxd is answering slowly"
    assert service_headline("Letterboxd", "DEGRADED", _, "quiet") == "Letterboxd is a little slow"
    assert service_headline("OpenSubtitles V3 PRO", "DEGRADED", _, "trouble") == "OpenSubtitles V3 PRO is having trouble"
    assert service_headline("Letterboxd", "DEGRADED", _, "unanswered") == "Letterboxd didn't answer its latest check"
