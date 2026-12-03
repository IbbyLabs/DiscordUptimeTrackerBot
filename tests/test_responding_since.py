"""A service held in recovery says when it started answering, and the back post
explains a long hold. Alerts are unchanged: still one down post and one back post."""

from typing import Any, cast

from cogs.uptime import UptimeCog
from incidents import build_page_incident_messages, held_recovery_note, plan_page_incident_alerts


def _row(held_unstable=True, confirmed="2026-12-03T01:56:00Z", name="OpenSubtitles V3 PRO"):
    return {
        "id": "os", "service_id": "os", "name": name, "group": "Subtitles", "state": "DOWN",
        "opened_at": "2026-12-02T23:42:00Z", "closed_at": "2026-12-03T00:20:00Z",
        "confirmed_at": confirmed, "held_unstable": held_unstable, "error": "", "events": [],
    }


def _back_post(rows):
    plan = plan_page_incident_alerts(
        announced={r["id"]: {"opened": True, "closed": False} for r in rows},
        rows=rows, anything_still_down=False,
    )
    return build_page_incident_messages(plan)


def _text(row) -> str:
    return row if isinstance(row, str) else row.text


def test_a_long_hold_explains_itself_with_the_real_times() -> None:
    note = held_recovery_note(_row())
    # 00:20 to 01:56 is 1 h 36 min; the time renders in the reader's own clock.
    assert note.startswith("Responding since <t:1796257200:t>. We waited until it stayed up for ")
    assert "1 h 36 min" in note or "1h 36m" in note
    assert note.endswith("because it has been unstable today.")


def test_a_hold_within_the_first_window_adds_nothing() -> None:
    assert held_recovery_note(_row(held_unstable=False)) == ""


def test_a_row_without_the_confirmed_time_adds_nothing() -> None:
    assert held_recovery_note(_row(confirmed=None)) == ""


def test_the_back_post_carries_the_line_once() -> None:
    messages = _back_post([_row()])
    assert [kind for kind, _, _ in messages] == ["close"], "still one back post"
    lines = [_text(r) for r in messages[0][2]]
    assert sum("We waited until it stayed up" in line for line in lines) == 1


def test_a_short_hold_back_post_has_no_extra_line() -> None:
    messages = _back_post([_row(held_unstable=False)])
    assert not any("We waited" in _text(r) for r in messages[0][2])


def test_the_panel_says_when_a_recovering_service_started_responding() -> None:
    service = {
        "id": "os", "name": "OpenSubtitles V3 PRO", "group": "Subtitles",
        "displayState": "RECOVERING", "downSince": "2026-12-02T23:42:00Z",
        "last": {"state": "DOWN", "recovering": True, "respondingSince": "2026-12-03T00:20:00Z"},
    }
    line = _text(UptimeCog.__new__(UptimeCog).outage_row(cast(Any, service)))
    assert "recovering" in line
    assert "responding since <t:1796257200:t>" in line


def test_the_panel_falls_back_without_a_time() -> None:
    service = {
        "id": "os", "name": "OpenSubtitles V3 PRO", "group": "Subtitles",
        "displayState": "RECOVERING", "last": {"state": "DOWN", "recovering": True},
    }
    line = _text(UptimeCog.__new__(UptimeCog).outage_row(cast(Any, service)))
    assert "answering again, held until stable" in line
