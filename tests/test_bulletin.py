import json
import os
from types import SimpleNamespace
from typing import Any, cast

os.environ.setdefault("BOT_TOKEN", "x")
os.environ.setdefault("STATUS_API_URL", "http://localhost/api")

from cogs.uptime import UptimeCog
from ui.status_layout import StatusLayout

from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"


def _cog():
    cog = UptimeCog.__new__(UptimeCog)
    cast(Any, cog).bot = SimpleNamespace(
        version="1.0.0",
        config=SimpleNamespace(
            STATUS_PAGE_URL="https://status.example/", STATUS_EMOJI="🟣",
            BRAND_NAME="Tracker", BRAND_NAME_OVERRIDE=None,
        ),
    )
    return cog


# The shape the status page publishes, from serializeBulletinStateForApi.
def _bulletin(**over):
    base = {
        "active": True,
        "title": "Torbox usenet is discontinued",
        "message": "Torbox have withdrawn usenet. The row stays for history.",
        "affectedServiceIds": ["torbox-usenet"],
        "affectedServices": [{"id": "torbox-usenet", "name": "Torbox Usenet", "group": "Debrid"}],
        "updatedAt": "2026-08-21T22:00:00Z",
    }
    base.update(over)
    return base


def test_no_bulletin_set_reads_as_none() -> None:
    assert _cog().bulletin(cast(Any, {"bulletin": None})) is None
    assert _cog().bulletin(cast(Any, {})) is None


# active:false is the page saying there is no notice, not a notice saying false.
def test_an_inactive_bulletin_is_not_shown() -> None:
    assert _cog().bulletin(cast(Any, {"bulletin": _bulletin(active=False)})) is None


def test_a_bulletin_with_no_message_is_not_shown() -> None:
    assert _cog().bulletin(cast(Any, {"bulletin": _bulletin(message="   ")})) is None


def test_the_lines_carry_the_title_message_and_who_it_affects() -> None:
    lines = _cog().bulletin_lines(_bulletin())
    body = "\n".join(lines)
    assert "Torbox usenet is discontinued" in body
    assert "withdrawn usenet" in body
    assert "Affects Torbox Usenet" in body
    assert "<t:" in body


def test_a_bulletin_without_a_title_still_renders() -> None:
    body = "\n".join(_cog().bulletin_lines(_bulletin(title=None)))
    assert "Notice" in body


def test_a_long_affected_list_is_summarised() -> None:
    services = [{"id": f"s{i}", "name": f"Service {i}"} for i in range(8)]
    body = "\n".join(_cog().bulletin_lines(_bulletin(affectedServices=services)))
    assert "and 3 more" in body


def test_no_affected_services_omits_the_line() -> None:
    body = "\n".join(_cog().bulletin_lines(_bulletin(affectedServices=[])))
    assert "Affects" not in body


# The outage comes first, then the operator's note, then the group summary.
def test_the_bulletin_sits_between_the_outages_and_the_groups() -> None:
    data = json.load(open(FIXTURES / "status.json"))
    data["bulletin"] = _bulletin()
    body = "\n".join(
        getattr(c, "content", "") or "" for c in StatusLayout(_cog(), data).walk_children()
    )
    lines = [l for l in body.split("\n") if l.strip()]
    position = next(i for i, l in enumerate(lines) if "discontinued" in l)
    outage = next(i for i, l in enumerate(lines) if "**TMDB (ElfHosted)** · down" in l)
    groups = next(i for i, l in enumerate(lines) if " of " in l and " up" in l)
    assert outage < position < groups
    assert "From IbbyLabs" in body


def test_a_board_with_no_bulletin_is_unchanged() -> None:
    data = json.load(open(FIXTURES / "status.json"))
    body = "\n".join(
        getattr(c, "content", "") or "" for c in StatusLayout(_cog(), data).walk_children()
    )
    assert "📢" not in body


def _board_body(data, translate=None):
    kwargs = {"translate": translate} if translate else {}
    return "\n".join(
        getattr(c, "content", "") or ""
        for c in StatusLayout(_cog(), data, **kwargs).walk_children()
    )


def test_the_board_note_names_the_services_it_affects() -> None:
    data = json.load(open(FIXTURES / "status.json"))
    data["bulletin"] = _bulletin()
    body = _board_body(data)
    assert "Torbox have withdrawn usenet. The row stays for history.\n-# Affects Torbox Usenet" in body


def test_a_long_note_is_cut_but_its_services_line_stays() -> None:
    data = json.load(open(FIXTURES / "status.json"))
    names = [{"id": f"s{i}", "name": f"Service {i}"} for i in range(8)]
    data["bulletin"] = _bulletin(message="x" * 2000, affectedServices=names)
    body = _board_body(data)
    assert "…\n-# Affects Service 0, Service 1, Service 2, Service 3, Service 4 and 3 more" in body


def test_the_services_line_is_translated() -> None:
    from i18n import translator_for

    data = json.load(open(FIXTURES / "status.json"))
    data["bulletin"] = _bulletin()
    assert "-# Betrifft Torbox Usenet" in _board_body(data, translator_for("de"))


def test_a_full_note_and_a_mass_outage_still_fit() -> None:
    data = json.load(open(FIXTURES / "status.json"))
    for service in data["services"][:100]:
        service["displayState"] = "DOWN"
        service["downSince"] = "2026-12-02T06:00:00Z"
        service["last"] = {**service["last"], "state": "DOWN", "error": "e" * 100}
    names = [{"id": f"s{i}", "name": "N" * 100} for i in range(9)]
    data["bulletin"] = _bulletin(title="T" * 200, message="x" * 2000, affectedServices=names)
    view = StatusLayout(_cog(), data)
    assert view.content_length() <= 3800
    assert len(tuple(view.walk_children())) <= 40
    view.to_components()
    assert "-# Affects " in _board_body(data)


def test_long_names_are_shortened_so_the_count_survives() -> None:
    names = [{"id": f"s{i}", "name": f"{i} " + "N" * 150} for i in range(12)]
    line = _cog().affects_text(_bulletin(affectedServices=names))
    assert len(line) <= 300
    assert line.endswith(" more")
    count = int(line.rsplit(" and ", 1)[1].split(" ")[0])
    listed = line.split("Affects ", 1)[1].rsplit(" and ", 1)[0].count(", ") + 1
    assert listed + count == 12


def test_the_note_cut_never_splits_markup() -> None:
    from ui.kit import safe_cut

    text = "**From IbbyLabs** · <t:1796194800:R>\nRead [the post](https://example.com/x) now"
    for limit in range(2, len(text)):
        cut = safe_cut(text, limit)
        assert len(cut) <= limit
        assert cut.count("**") % 2 == 0, cut
        assert cut.count("[") == cut.count("](") == cut.count(")"), cut
        assert cut.count("<t:") == cut.count(":R>"), cut
    assert safe_cut("one two three four five", 12) == "one two…"


def test_a_board_note_cut_keeps_its_markup_whole() -> None:
    data = json.load(open(FIXTURES / "status.json"))
    message = "Read " + "[the post](https://example.com/abcdef) " * 40
    data["bulletin"] = _bulletin(message=message)
    note = _cog().board_bulletin_text(data["bulletin"])
    body = note.split("\n-# ")[0]
    assert len(body) <= 500
    assert body.count("[") == body.count("](")
