import asyncio
import os
import tempfile
from types import SimpleNamespace
from typing import Any, cast

from cogs.uptime import UptimeCog
from incidents import build_page_incident_messages
from tracker_db import TrackerDatabase


def _row(rid, closed=None, name="Api"):
    return {"id": rid, "name": name, "group": "Debrid", "state": "DOWN",
            "opened_at": "2026-08-21T22:15:05Z", "closed_at": closed}


class Recorder:
    def __init__(self): self.sent = []


async def _fresh():
    t = tempfile.NamedTemporaryFile(suffix=".db", delete=False); t.close()
    db = TrackerDatabase(t.name); await db.init()
    return db, t.name


def _cog(db, rows, recorder, visible=None):
    cog = UptimeCog.__new__(UptimeCog)
    cast(Any, cog).bot = SimpleNamespace(db=db)

    async def fetch_incidents(*, major_only: bool = True):
        recorder.asked_major_only = major_only
        return list(rows)

    async def send_alerts(plan):
        # The cog builds per guild now, so the stub does what it would.
        built = build_page_incident_messages(plan)
        recorder.sent.extend(built)
        return len(built), set()

    def active_outages(_data):
        # The status payload agrees with the incident list in these tests: a
        # service with an open incident is a service the payload shows down.
        return [r for r in rows if r["closed_at"] is None]

    def visible_services(_data):
        # Same agreement, for the other direction: every service with an
        # incident is one the page shows, unless a test says otherwise.
        return visible if visible is not None else [
            {"id": r.get("service_id", ""), "name": r["name"]} for r in rows
        ]

    cast(Any, cog).fetch_incidents = fetch_incidents
    cast(Any, cog).send_alerts = send_alerts
    cast(Any, cog).active_outages = active_outages
    cast(Any, cog).visible_services = visible_services
    return cog


ALL_CLEAR = "Every service is responding again."


def _headings(rec):
    return [h.splitlines()[0] for _kind, h, _lines in rec.sent]


# Silent intake: the page is truth on the first cycle, the channel carries what
# happens after it.
def test_the_first_cycle_records_every_incident_and_says_nothing() -> None:
    async def run():
        db, path = await _fresh()
        try:
            rec = Recorder()
            cog = _cog(db, [_row("a"), _row("b", name="Web")], rec)
            assert await cog.process_status_alerts(cast(Any, {})) == 0
            assert rec.sent == []
            assert set(await db.get_announced_incidents()) == {"a", "b"}
        finally:
            os.unlink(path)
    asyncio.run(run())


def test_a_new_incident_after_that_is_announced_once() -> None:
    async def run():
        db, path = await _fresh()
        try:
            rec = Recorder()
            rows = [_row("a")]
            cog = _cog(db, rows, rec)
            await cog.process_status_alerts(cast(Any, {}))      # silent intake
            rows.append(_row("b", name="Web"))
            await cog.process_status_alerts(cast(Any, {}))
            assert _headings(rec) == ["## Web is down"]
            await cog.process_status_alerts(cast(Any, {}))      # nothing new
            assert _headings(rec) == ["## Web is down"]
        finally:
            os.unlink(path)
    asyncio.run(run())


def test_the_all_clear_waits_for_the_last_open_incident() -> None:
    async def run():
        db, path = await _fresh()
        try:
            rec = Recorder()
            rows = [_row("a")]
            cog = _cog(db, rows, rec)
            await cog.process_status_alerts(cast(Any, {}))
            rows.append(_row("b", name="Web"))
            await cog.process_status_alerts(cast(Any, {}))

            rows[1] = _row("b", closed="2026-08-21T23:00:00Z", name="Web")
            await cog.process_status_alerts(cast(Any, {}))
            assert _headings(rec)[-1] == "## Web is back"
            assert ALL_CLEAR not in rec.sent[-1][2], "claimed all clear while a was open"

            rows[0] = _row("a", closed="2026-08-21T23:10:00Z")
            await cog.process_status_alerts(cast(Any, {}))
            assert _headings(rec)[-1] == "## Api is back"
            assert ALL_CLEAR in rec.sent[-1][2]
        finally:
            os.unlink(path)
    asyncio.run(run())


# It opened and closed between two cycles; announcing both ends at once is noise.
def test_an_incident_that_came_and_went_unseen_is_silent() -> None:
    async def run():
        db, path = await _fresh()
        try:
            rec = Recorder()
            rows = [_row("a")]
            cog = _cog(db, rows, rec)
            await cog.process_status_alerts(cast(Any, {}))
            rows.append(_row("b", closed="2026-08-21T23:00:00Z", name="Web"))
            await cog.process_status_alerts(cast(Any, {}))
            assert rec.sent == []
            assert "b" in await db.get_announced_incidents()
        finally:
            os.unlink(path)
    asyncio.run(run())


def test_a_failed_fetch_announces_nothing_rather_than_an_all_clear() -> None:
    async def run():
        db, path = await _fresh()
        try:
            rec = Recorder()
            cog = _cog(db, [], rec)
            assert await cog.process_status_alerts(cast(Any, {})) == 0
            assert rec.sent == []
            assert await db.get_announced_incidents() == {}
        finally:
            os.unlink(path)
    asyncio.run(run())


def _suppressed_row(rid, closed=None):
    return {"id": rid, "service_id": "webstreamr-mbg", "name": "WebStreamr MBG",
            "group": "Content Scrapers", "state": "DOWN",
            "opened_at": "2026-08-21T22:15:05Z", "closed_at": closed}


# The suppression list has to be reached by the alert path, not merely defined
# beside it — nine of the last fifty incidents on the page are this one service.
def test_a_suppressed_service_never_reaches_the_channel() -> None:
    async def run():
        db, path = await _fresh()
        try:
            rec = Recorder()
            rows = [_row("a")]
            cog = _cog(db, rows, rec)
            await cog.process_status_alerts(cast(Any, {}))       # silent intake
            rows.append(_suppressed_row("noisy-1"))
            await cog.process_status_alerts(cast(Any, {}))
            assert rec.sent == [], "announced a service on the suppression list"

            rows.append(_row("b", name="Real"))
            await cog.process_status_alerts(cast(Any, {}))
            assert _headings(rec) == ["## Real is down"], "the real one should still fire"
        finally:
            os.unlink(path)
    asyncio.run(run())


# The page's 30-minute rule keeps a short incident while it is open and drops it
# once closed, so alerting through that filter announced outages it could never
# retract. Alerting asks for the unfiltered list; the history panel keeps it.
def test_alerting_asks_the_page_for_everything_not_just_major_outages() -> None:
    async def run():
        db, path = await _fresh()
        try:
            rec = Recorder()
            cog = _cog(db, [_row("a")], rec)
            await cog.process_status_alerts({})
            assert rec.asked_major_only is False, (
                "alerting through majorOnly announces outages the same filter hides"
            )
        finally:
            os.unlink(path)

    asyncio.run(run())


# The reported fault: a service kept off the status page still had its name and
# its downtime posted to a public channel. The incidents route carries it either
# way, so the alert path has to apply the page's own visibility.
def test_a_service_hidden_from_the_page_never_reaches_the_channel() -> None:
    async def run():
        db, path = await _fresh()
        try:
            rec = Recorder()
            rows = [_row("a", name="Api")]
            cog = _cog(db, rows, rec, visible=[{"id": "", "name": "Api"}])
            await cog.process_status_alerts(cast(Any, {}))
            rec.sent.clear()

            rows.append(_row("b", name="Private"))
            assert await cog.process_status_alerts(cast(Any, {})) == 0
            assert rec.sent == []
        finally:
            os.unlink(path)
    asyncio.run(run())
