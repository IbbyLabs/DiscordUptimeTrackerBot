import asyncio
import os
import tempfile
from types import SimpleNamespace
from typing import Any, cast

import discord

import cogs.uptime as uptime
from cogs.uptime import MISSED_ALERT_TRIES, UptimeCog
from tracker_db import TrackerDatabase


def _row(rid: str, name: str, closed: str | None = None) -> dict[str, Any]:
    return {"id": rid, "service_id": rid, "name": name, "group": "Debrid", "state": "DOWN",
            "opened_at": "2026-12-23T20:15:05Z", "closed_at": closed}


class Channel:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.error: Exception | None = None

    async def send(self, *, view: Any) -> None:
        if self.error:
            raise self.error
        self.sent.append(view)


def _refused() -> discord.HTTPException:
    return discord.HTTPException(cast(Any, SimpleNamespace(status=503, reason="Unavailable")), "try later")


class World:
    """Two servers, 1 and 2, both following everything."""

    def __init__(self, db: TrackerDatabase, monkeypatch: Any) -> None:
        self.db = db
        self.rows = [_row("old", "Old")]
        self.channels: dict[int, Channel | None] = {1: Channel(), 2: Channel()}
        cog = UptimeCog.__new__(UptimeCog)
        fake = cast(Any, cog)
        fake.bot = SimpleNamespace(db=db)
        fake.last_status = None

        async def fetch_incidents(*, major_only: bool = True) -> list[dict[str, Any]]:
            return list(self.rows)

        async def resolve(channel_id: int) -> Channel | None:
            return self.channels[channel_id]

        async def settings(_guild_id: str) -> dict[str, Any]:
            return {}

        async def jump(_guild_id: str, _panel: str) -> None:
            return None

        fake.fetch_incidents = fetch_incidents
        fake.resolve_tracker_channel = resolve
        fake.guild_render_settings = settings
        fake.panel_jump_url = jump
        fake.incident_markers = lambda _healthy=None: {}
        fake.active_outages = lambda _data: [r for r in self.rows if r["closed_at"] is None]
        fake.visible_services = lambda _data: [{"id": r["service_id"], "name": r["name"]} for r in self.rows]
        monkeypatch.setattr(
            uptime, "AlertLayout", lambda _cog, _kind, heading, _lines, **_: heading.splitlines()[0]
        )
        self.cog = cog

    async def cycle(self) -> int:
        return await self.cog.process_status_alerts(cast(Any, {}))

    def heard(self, guild: int) -> list[str]:
        channel = self.channels[guild]
        assert channel is not None
        return channel.sent


def _run(monkeypatch: Any, story: Any) -> None:
    async def run() -> None:
        handle = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        handle.close()
        try:
            db = TrackerDatabase(handle.name)
            await db.init()
            await db.upsert_alert_channel("1", "1")
            await db.upsert_alert_channel("2", "2")
            world = World(db, monkeypatch)
            await world.cycle()
            await story(world)
        finally:
            os.unlink(handle.name)

    asyncio.run(run())


def test_a_server_that_missed_an_alert_gets_it_next_cycle_and_nobody_hears_it_twice(monkeypatch: Any) -> None:
    async def story(world: World) -> None:
        cast(Channel, world.channels[2]).error = _refused()
        world.rows.append(_row("a", "Api"))
        assert await world.cycle() == 1
        assert (world.heard(1), world.heard(2)) == (["## Api is down"], [])

        cast(Channel, world.channels[2]).error = None
        assert await world.cycle() == 1
        await world.cycle()
        assert (world.heard(1), world.heard(2)) == (["## Api is down"], ["## Api is down"])
        assert await world.db.list_missed_alerts() == []

    _run(monkeypatch, story)


def test_a_channel_that_could_not_be_found_is_tried_again(monkeypatch: Any) -> None:
    async def story(world: World) -> None:
        found = world.channels[2]
        world.channels[2] = None
        world.rows.append(_row("a", "Api"))
        await world.cycle()
        world.channels[2] = found
        await world.cycle()
        assert world.heard(2) == ["## Api is down"]

    _run(monkeypatch, story)


def test_a_dropped_connection_does_not_repeat_the_alert_elsewhere(monkeypatch: Any) -> None:
    async def story(world: World) -> None:
        cast(Channel, world.channels[2]).error = ConnectionResetError("gone")
        world.rows.append(_row("a", "Api"))
        await world.cycle()
        await world.cycle()
        assert world.heard(1) == ["## Api is down"]

    _run(monkeypatch, story)


def test_a_missed_outage_that_has_ended_is_only_announced_as_back(monkeypatch: Any) -> None:
    async def story(world: World) -> None:
        cast(Channel, world.channels[2]).error = _refused()
        world.rows.append(_row("a", "Api"))
        await world.cycle()
        cast(Channel, world.channels[2]).error = None
        world.rows[1] = _row("a", "Api", closed="2026-12-23T20:40:00Z")
        await world.cycle()
        await world.cycle()
        assert world.heard(1) == ["## Api is down", "## Api is back"]
        assert world.heard(2) == ["## Api is back"]

    _run(monkeypatch, story)


def test_an_alert_every_server_refused_reaches_each_of_them_once(monkeypatch: Any) -> None:
    async def story(world: World) -> None:
        for channel in world.channels.values():
            cast(Channel, channel).error = _refused()
        world.rows.append(_row("a", "Api"))
        await world.cycle()
        for channel in world.channels.values():
            cast(Channel, channel).error = None
        await world.cycle()
        await world.cycle()
        assert (world.heard(1), world.heard(2)) == (["## Api is down"], ["## Api is down"])

    _run(monkeypatch, story)


def test_a_server_that_keeps_refusing_is_given_up_on(monkeypatch: Any) -> None:
    async def story(world: World) -> None:
        cast(Channel, world.channels[2]).error = _refused()
        world.rows.append(_row("a", "Api"))
        for _ in range(MISSED_ALERT_TRIES + 1):
            await world.cycle()
        assert len(await world.db.list_missed_alerts()) == 1
        await world.cycle()
        assert await world.db.list_missed_alerts() == []

    _run(monkeypatch, story)


def test_a_setup_removed_while_an_alert_was_waiting_hears_nothing(monkeypatch: Any) -> None:
    async def story(world: World) -> None:
        cast(Channel, world.channels[2]).error = _refused()
        world.rows.append(_row("a", "Api"))
        await world.cycle()
        cast(Channel, world.channels[2]).error = None
        await world.db.delete_alert_channel("2")
        await world.cycle()
        assert world.heard(2) == []
        assert await world.db.list_missed_alerts() == []

    _run(monkeypatch, story)
