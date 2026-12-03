"""A duration beside a from-to agrees with the minutes those times show."""

from i18n import translator_for
from incidents import format_page_incidents, _recovery_parts
from ui.kit import shown_span_text

_ = translator_for(None)


def test_times_a_minute_apart_read_one_minute() -> None:
    assert shown_span_text("2026-12-02T22:44:07Z", "2026-12-02T22:45:59Z", _) == "1 min"


def test_times_two_minutes_apart_read_two_minutes_even_under_two_full_minutes() -> None:
    # 1 min 55 s of real time, but the post shows 22:44 to 22:46.
    assert shown_span_text("2026-12-02T22:44:07Z", "2026-12-02T22:46:02Z", _) == "2 min"


def test_the_same_minute_reads_under_a_minute() -> None:
    assert shown_span_text("2026-12-02T22:44:07Z", "2026-12-02T22:44:51Z", _) == "under a minute"


def _row():
    return {"id": "a", "service_id": "a", "name": "Api", "group": "G", "state": "DOWN",
            "opened_at": "2026-12-02T22:44:07Z", "closed_at": "2026-12-02T22:46:02Z",
            "error": "", "events": []}


def test_the_back_post_agrees_with_its_times() -> None:
    parts = " · ".join(_recovery_parts(_row(), _))
    assert "down for 2 min," in parts


def test_the_incident_list_agrees_with_its_times() -> None:
    [line] = format_page_incidents([_row()])
    assert "down 2 min" in line
