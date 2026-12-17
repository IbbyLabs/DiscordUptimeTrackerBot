import asyncio
import logging
import os
import sqlite3
import tempfile
from types import SimpleNamespace
from typing import Any, cast

import discord

import cogs.uptime as uptime
from cogs.uptime import UptimeCog
from incidents import filter_alert_plan
from tracker_db import TrackerDatabase
from ui.status_layout import StatusLayout


def _config() -> SimpleNamespace:
    return SimpleNamespace(
        STATUS_API_URL="https://status.example.com/api",
        INCIDENTS_API_URL="http://localhost/v1/incidents",
        STATUS_PAGE_URL="https://status.example.com",
        STATUS_EMOJI="🟣",
        BRAND_NAME="Status Tracker",
        BRAND_NAME_OVERRIDE=None,
        STATUS_EMOJI_OVERRIDE=None,
        LOCALE=None,
        REFRESH_MINUTES=10.0,
        BOT_OWNER_ID=None,
    )


def _cog(db: Any = None) -> UptimeCog:
    bot = SimpleNamespace(
        version="9.9.9", config=_config(), user=None, add_view=lambda view: None, db=db
    )
    return UptimeCog(cast(Any, bot))


def _service(sid: str, name: str, group: str, state: str = "UP") -> dict[str, Any]:
    return {
        "id": sid,
        "name": name,
        "group": group,
        "url": f"https://example.com/{sid}",
        "hideFromStatusPage": False,
        "requiresAuth": False,
        "uptimePercent": 100,
        "displayState": state,
        "last": {"state": state, "latency": 10},
    }


DATA: dict[str, Any] = {
    "source": {"name": "Status Tracker"},
    "summary": {"up": 3, "down": 1, "degraded": 0},
    "services": [
        _service("aio-main", "AIOStreams Main", "AIOStreams"),
        _service("aio-backup", "AIOStreams Backup", "AIOStreams", "DOWN"),
        _service("cinemeta", "Cinemeta", "Stremio"),
        _service("torbox", "TorBox", "Debrid Services"),
    ],
}


def _body(view: discord.ui.LayoutView) -> str:
    return "\n".join(getattr(c, "content", "") or "" for c in view.walk_children())


async def _fresh() -> tuple[TrackerDatabase, str]:
    t = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    t.close()
    db = TrackerDatabase(t.name)
    await db.init()
    return db, t.name


def _http_error(cls: type[discord.HTTPException], status: int) -> discord.HTTPException:
    return cls(cast(Any, SimpleNamespace(status=status, reason="test")), "test")


# Storage


def test_a_single_service_board_round_trips_beside_the_full_board() -> None:
    async def run() -> None:
        db, path = await _fresh()
        try:
            await db.upsert_tracked_message("1", "10", "100")
            await db.upsert_tracked_message("1", "11", "110", "group:AIOStreams", "AIOStreams")
            await db.upsert_tracked_message("1", "12", "120", "host:cinemeta", "Cinemeta")

            rows = await db.list_tracked_messages()
            assert [(r["service"], r["service_name"], r["message_id"]) for r in rows] == [
                ("", None, "100"),
                ("group:AIOStreams", "AIOStreams", "110"),
                ("host:cinemeta", "Cinemeta", "120"),
            ]
            assert (await db.get_tracked_message("1"))["message_id"] == "100"
            assert (await db.get_tracked_message("1", "host:cinemeta"))["channel_id"] == "12"

            # The same service in the same guild replaces its own board only.
            await db.upsert_tracked_message("1", "13", "130", "group:AIOStreams", "AIOStreams")
            assert len(await db.list_tracked_messages()) == 3
            assert (await db.get_tracked_message("1", "group:AIOStreams"))["message_id"] == "130"

            await db.delete_tracked_message("1", "host:cinemeta")
            assert {r["service"] for r in await db.list_tracked_messages("1")} == {
                "",
                "group:AIOStreams",
            }
            await db.delete_tracked_message("1")
            assert await db.list_tracked_messages() == []
        finally:
            os.unlink(path)

    asyncio.run(run())


def test_an_existing_database_keeps_its_board_unfiltered_after_the_migration() -> None:
    async def run() -> None:
        t = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        t.close()
        try:
            with sqlite3.connect(t.name) as conn:
                conn.execute(
                    """
                    CREATE TABLE tracked_messages (
                        guild_id TEXT PRIMARY KEY,
                        channel_id TEXT NOT NULL,
                        message_id TEXT NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    "CREATE TABLE alert_channels (guild_id TEXT PRIMARY KEY,"
                    " channel_id TEXT NOT NULL,"
                    " created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                    " updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
                )
                conn.execute("INSERT INTO tracked_messages VALUES ('1', '10', '100', 'a', 'b')")
                conn.execute("INSERT INTO alert_channels (guild_id, channel_id) VALUES ('1', '20')")

            db = TrackerDatabase(t.name)
            await db.init()
            # Twice, since init runs on every start.
            await db.init()

            assert await db.list_tracked_messages() == [
                {
                    "guild_id": "1",
                    "channel_id": "10",
                    "message_id": "100",
                    "service": "",
                    "service_name": None,
                }
            ]
            assert await db.get_alert_channel("1") == {
                "guild_id": "1",
                "channel_id": "20",
                "service": None,
                "service_name": None,
            }
            # The guild can now hold a single-service board and alerts beside the old ones.
            await db.upsert_tracked_message("1", "11", "110", "host:cinemeta", "Cinemeta")
            assert len(await db.list_tracked_messages("1")) == 2
            await db.upsert_alert_channel("1", "21", "host:cinemeta", "Cinemeta")
            assert [(r["channel_id"], r["service"]) for r in await db.list_alert_channels()] == [
                ("20", None),
                ("21", "host:cinemeta"),
            ]
        finally:
            os.unlink(t.name)

    asyncio.run(run())


def test_filtered_alerts_live_beside_the_server_wide_ones() -> None:
    async def run() -> None:
        db, path = await _fresh()
        try:
            await db.upsert_alert_channel("1", "10")
            await db.upsert_alert_channel("1", "11", "group:AIOStreams", "AIOStreams")
            await db.upsert_alert_channel("2", "20")
            assert await db.list_alert_channels() == [
                {"guild_id": "1", "channel_id": "10", "service": None, "service_name": None},
                {"guild_id": "1", "channel_id": "11", "service": "group:AIOStreams",
                 "service_name": "AIOStreams"},
                {"guild_id": "2", "channel_id": "20", "service": None, "service_name": None},
            ]
            assert (await db.get_alert_channel("1"))["channel_id"] == "10"
            assert (await db.get_alert_channel("1", "group:AIOStreams"))["channel_id"] == "11"
            assert len(await db.list_alert_channels("1")) == 2

            # Moving the filtered setup leaves the server-wide one where it was.
            await db.upsert_alert_channel("1", "12", "group:AIOStreams", "AIOStreams")
            assert (await db.get_alert_channel("1"))["channel_id"] == "10"
            assert (await db.get_alert_channel("1", "group:AIOStreams"))["channel_id"] == "12"

            # Stopping one leaves the other running.
            await db.delete_alert_channel("1")
            assert await db.get_alert_channel("1") is None
            assert await db.get_alert_channel("1", "group:AIOStreams") is not None
            await db.delete_alert_channel("1", "group:AIOStreams")
            assert await db.list_alert_channels("1") == []
        finally:
            os.unlink(path)

    asyncio.run(run())


# Resolving the name someone typed


def test_a_name_resolves_to_a_group_or_a_service_like_status_does() -> None:
    cog = _cog()
    assert cog.resolve_board_target(DATA, "aiostreams") == ("group:AIOStreams", "AIOStreams")
    assert cog.resolve_board_target(DATA, "group:AIOStreams") == ("group:AIOStreams", "AIOStreams")
    assert cog.resolve_board_target(DATA, "Cinemeta") == ("host:cinemeta", "Cinemeta")
    assert cog.resolve_board_target(DATA, "host:cinemeta") == ("host:cinemeta", "Cinemeta")
    assert cog.resolve_board_target(DATA, "cinemeta") == ("host:cinemeta", "Cinemeta")
    assert cog.resolve_board_target(DATA, "Cinemata") is None
    assert cog.resolve_board_target(DATA, "host:gone") is None


def test_an_unknown_name_suggests_the_closest_one_on_the_board() -> None:
    cog = _cog()
    assert cog.closest_target_name(DATA, "Cinemata") == "Cinemeta"
    assert cog.closest_target_name(DATA, "torb") == "TorBox"
    assert cog.closest_target_name(DATA, "zzzzzz") is None


def test_autocomplete_matches_part_of_a_name_whatever_its_case() -> None:
    cog = _cog()
    cog.last_status = DATA
    choices = asyncio.run(cog.service_autocomplete(cast(Any, None), "aIo"))
    assert [c.value for c in choices] == ["group:AIOStreams", "host:aio-main", "host:aio-backup"]
    assert choices[0].name == "AIOStreams"
    assert choices[1].name == "AIOStreams Main · AIOStreams"
    choices = asyncio.run(cog.service_autocomplete(cast(Any, None), "META"))
    assert [c.value for c in choices] == ["host:cinemeta"]


# Rendering


def test_a_group_board_draws_only_that_group() -> None:
    cog = _cog()
    view = cog.board_layout(DATA, {"service": "group:AIOStreams", "service_name": "AIOStreams"}, {})
    body = _body(view)
    assert "AIOStreams Main" in body and "AIOStreams Backup" in body
    assert "Cinemeta" not in body and "TorBox" not in body
    assert "1 of 2 up" in body
    assert "Developed by" in body
    assert view.content_length() <= 4000
    assert len(tuple(view.walk_children())) <= 40


def test_a_service_board_draws_only_that_service() -> None:
    cog = _cog()
    view = cog.board_layout(DATA, {"service": "host:cinemeta", "service_name": "Cinemeta"}, {})
    body = _body(view)
    assert "Cinemeta" in body
    assert "AIOStreams" not in body and "TorBox" not in body
    assert "Developed by" in body


def test_a_board_whose_service_left_says_so_and_shows_nothing_else(caplog) -> None:
    cog = _cog()
    with caplog.at_level(logging.WARNING, logger="uptimebot.cogs.uptime"):
        view = cog.board_layout(
            DATA, {"guild_id": "1", "service": "host:gone", "service_name": "Gone Addon"}, {}
        )
        group_view = cog.board_layout(
            DATA, {"guild_id": "1", "service": "group:Old Group", "service_name": "Old Group"}, {}
        )
    body = _body(view)
    assert "Gone Addon" in body
    assert "isn’t on the board any more" in body
    for other in ("AIOStreams", "Cinemeta", "TorBox"):
        assert other not in body
    assert "Old Group" in _body(group_view)
    assert "isn’t on the board any more" in _body(group_view)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2
    assert "host:gone" in warnings[0].getMessage()


def test_the_missing_warning_fires_once_per_board_until_it_recovers(caplog) -> None:
    cog = _cog()
    gone = {"guild_id": "1", "service": "host:cinemeta", "service_name": "Cinemeta"}
    without = {**DATA, "services": [s for s in DATA["services"] if s["id"] != "cinemeta"]}

    def warnings() -> int:
        return sum(1 for r in caplog.records if r.levelno == logging.WARNING)

    with caplog.at_level(logging.INFO, logger="uptimebot.cogs.uptime"):
        for _cycle in range(3):
            cog.board_layout(without, gone, {})
        assert warnings() == 1
        # Another guild's board for the same service is its own board.
        cog.board_layout(without, {**gone, "guild_id": "2"}, {})
        assert warnings() == 2
        # Back on the page, then gone again: that is news again.
        assert "isn’t on the board" not in _body(cog.board_layout(DATA, gone, {}))
        assert any("back on the status page" in r.getMessage() for r in caplog.records)
        cog.board_layout(without, gone, {})
        assert warnings() == 3


def test_an_old_row_without_a_filter_draws_the_full_board() -> None:
    cog = _cog()
    for item in ({}, {"service": ""}, {"service": None}):
        body = _body(cog.board_layout(DATA, item, {}))
        for name in ("AIOStreams", "Stremio", "Debrid Services"):
            assert name in body


def test_the_refresh_loop_keeps_each_board_on_its_own_service(monkeypatch) -> None:
    drawn: list[dict[str, Any]] = []

    def layout(_cog, _data, **kwargs):
        drawn.append(kwargs)
        return object()

    monkeypatch.setattr(uptime, "StatusLayout", layout)

    class Channel:
        def __init__(self, gone: bool = False) -> None:
            self.gone = gone
            self.edited = 0

        async def fetch_message(self, _mid):
            if self.gone:
                raise _http_error(discord.NotFound, 404)
            channel = self

            class Message:
                flags = SimpleNamespace(components_v2=True)

                async def edit(self, **_kwargs):
                    channel.edited += 1

            return Message()

        async def send(self, **_kwargs):
            return SimpleNamespace(id=999)

    channels = {10: Channel(), 11: Channel(gone=True)}
    upserts: list[tuple[Any, ...]] = []

    async def list_tracked_messages():
        return [
            # An old row, as a database written before the filter existed.
            {"guild_id": "1", "channel_id": "10", "message_id": "100"},
            {"guild_id": "1", "channel_id": "11", "message_id": "110",
             "service": "group:AIOStreams", "service_name": "AIOStreams"},
        ]

    async def upsert_tracked_message(*args):
        upserts.append(args)

    async def resolve(cid):
        return channels[cid]

    async def settings(_gid):
        return {}

    cog = UptimeCog.__new__(UptimeCog)
    cast(Any, cog).bot = SimpleNamespace(
        db=SimpleNamespace(
            list_tracked_messages=list_tracked_messages,
            upsert_tracked_message=upsert_tracked_message,
        )
    )
    cast(Any, cog).resolve_tracker_channel = resolve
    cast(Any, cog).guild_render_settings = settings

    assert asyncio.run(cog.update_tracked_messages(cast(Any, DATA))) == 2
    assert drawn[0].get("group_name") is None
    assert drawn[1].get("group_name") == "AIOStreams"
    # A deleted single-service board comes back as the same single-service board.
    assert upserts == [("1", "11", "999", "group:AIOStreams", "AIOStreams")]


# Commands


class FakeChannel(discord.TextChannel):
    def __init__(self, cid: int = 50) -> None:  # pylint: disable=super-init-not-called
        self.id = cid
        self.sent: list[Any] = []

    async def send(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(id=777)


class FakeInteraction:
    def __init__(self, channel: FakeChannel, perms: discord.Permissions | None = None) -> None:
        self.guild = SimpleNamespace(id=1)
        self.guild_id = 1
        self.app_permissions = perms if perms is not None else discord.Permissions(
            view_channel=True, send_messages=True, read_message_history=True
        )
        self.channel = channel
        self.channel_id = channel.id
        self.user = SimpleNamespace(id=5, guild_permissions=discord.Permissions(manage_guild=True))
        self.client = SimpleNamespace(config=_config())
        self.replies: list[Any] = []
        outer = self

        class Response:
            done = False

            def is_done(self):
                return self.done

            async def defer(self, **_kwargs):
                self.done = True

            async def send_message(self, **kwargs):
                outer.replies.append(kwargs["view"])

        class Followup:
            async def send(self, **kwargs):
                outer.replies.append(kwargs["view"])

        self.response = Response()
        self.followup = Followup()


class RecordingDB:
    def __init__(self) -> None:
        self.tracked: list[tuple[Any, ...]] = []
        self.alerts: list[tuple[Any, ...]] = []
        self.board_rows: list[dict[str, Any]] = []
        self.alert_rows: list[dict[str, Any]] = []

    async def list_tracked_messages(self, _gid=None):
        return self.board_rows

    async def list_alert_channels(self, _gid=None):
        return self.alert_rows

    async def get_guild_settings(self, _gid):
        return {}

    async def upsert_tracked_message(self, *args):
        self.tracked.append(args)

    async def get_alert_channel(self, _gid):
        return None

    async def upsert_alert_channel(self, *args):
        self.alerts.append(args)


def _command_cog() -> tuple[UptimeCog, RecordingDB, FakeChannel]:
    db = RecordingDB()
    cog = _cog(db)
    cast(Any, cog.bot).get_guild = lambda _gid: None
    channel = FakeChannel()

    async def fetch_status():
        return DATA

    async def resolve(_cid):
        return channel

    cast(Any, cog).fetch_status = fetch_status
    cast(Any, cog).resolve_tracker_channel = resolve
    return cog, db, channel


def test_setup_with_a_service_says_exactly_what_it_set_up(caplog) -> None:
    cog, db, channel = _command_cog()
    interaction = FakeInteraction(channel)
    with caplog.at_level(logging.INFO, logger="uptimebot.cogs.uptime"):
        asyncio.run(UptimeCog.setup_tracker.callback(cog, cast(Any, interaction), "aiostreams"))
    assert db.tracked == [("1", "50", "777", "group:AIOStreams", "AIOStreams")]
    assert "Cinemeta" not in _body(channel.sent[0]["view"])
    reply = _body(interaction.replies[-1])
    assert "AIOStreams" in reply and "updates by itself" in reply
    created = [r for r in caplog.records if "single-service board" in r.getMessage()]
    assert created and created[0].levelno == logging.INFO


def test_setup_with_an_unknown_name_refuses_and_suggests_the_closest() -> None:
    cog, db, channel = _command_cog()
    interaction = FakeInteraction(channel)
    asyncio.run(UptimeCog.setup_tracker.callback(cog, cast(Any, interaction), "Cinemata"))
    assert db.tracked == []
    assert channel.sent == []
    reply = _body(interaction.replies[-1])
    assert "Cinemata" in reply and "Cinemeta" in reply


def test_setup_without_a_service_opens_the_wizard_and_posts_nothing() -> None:
    cog, db, channel = _command_cog()
    cog.last_status = DATA
    interaction = FakeInteraction(channel)
    asyncio.run(UptimeCog.setup_tracker.callback(cog, cast(Any, interaction), None))
    assert db.tracked == [] and channel.sent == []
    assert "What should this board track?" in _body(interaction.replies[-1])


def test_alert_setup_stores_the_service_and_rejects_an_unknown_one() -> None:
    cog, db, channel = _command_cog()
    interaction = FakeInteraction(channel)
    asyncio.run(UptimeCog.setup_alerts.callback(cog, cast(Any, interaction), "Cinemeta"))
    assert db.alerts == [("1", "50", "host:cinemeta", "Cinemeta")]
    assert "Cinemeta" in _body(interaction.replies[-1])

    interaction = FakeInteraction(channel)
    asyncio.run(UptimeCog.setup_alerts.callback(cog, cast(Any, interaction), "Torbx"))
    assert len(db.alerts) == 1
    assert "TorBox" in _body(interaction.replies[-1])

    interaction = FakeInteraction(channel)
    asyncio.run(UptimeCog.setup_alerts.callback(cog, cast(Any, interaction), None))
    assert db.alerts[-1] == ("1", "50", None, None)


def test_remove_takes_every_board_in_the_guild_with_it() -> None:
    deleted: list[int] = []

    class Channel:
        async def fetch_message(self, mid):
            class Message:
                async def delete(self):
                    deleted.append(mid)

            return Message()

    class DB:
        def __init__(self):
            self.rows = [
                {"guild_id": "1", "channel_id": "10", "message_id": "100", "service": ""},
                {"guild_id": "1", "channel_id": "11", "message_id": "110",
                 "service": "host:cinemeta"},
            ]

        async def get_guild_settings(self, _gid):
            return {}

        async def list_tracked_messages(self, guild_id=None):
            return [r for r in self.rows if guild_id in (None, r["guild_id"])]

        async def delete_tracked_message(self, guild_id, service=None):
            self.rows = [
                r for r in self.rows
                if not (r["guild_id"] == guild_id and service in (None, r["service"]))
            ]

    db = DB()
    cog = _cog(db)
    cast(Any, cog.bot).get_guild = lambda _gid: None

    async def resolve(_cid):
        return Channel()

    cast(Any, cog).resolve_tracker_channel = resolve
    interaction = FakeInteraction(FakeChannel())
    asyncio.run(UptimeCog.remove_tracker.callback(cog, cast(Any, interaction)))
    assert sorted(deleted) == [100, 110]
    assert db.rows == []
    assert "2" in _body(interaction.replies[-1])


# Alerts


def _alert_row(rid: str, name: str, group: str, sid: str) -> dict[str, Any]:
    return {"id": rid, "service_id": sid, "name": name, "group": group, "state": "DOWN",
            "opened_at": "2026-08-21T22:15:05Z", "closed_at": None}


def test_the_alert_plan_narrows_to_one_service_or_group() -> None:
    plan = {
        "open": [_alert_row("a", "AIOStreams Main", "AIOStreams", "aio-main"),
                 _alert_row("b", "Cinemeta", "Stremio", "cinemeta")],
        "close": [_alert_row("c", "AIOStreams Backup", "AIOStreams", "aio-backup")],
        "silent": ["d"],
        "all_clear": True,
    }
    assert filter_alert_plan(plan, None, None) is plan
    group = filter_alert_plan(plan, "group:aiostreams", "AIOStreams")
    assert [r["id"] for r in group["open"]] == ["a"]
    assert [r["id"] for r in group["close"]] == ["c"]
    # "Every service is responding" is a claim about the whole board.
    assert group["all_clear"] is False
    host = filter_alert_plan(plan, "host:cinemeta", "Cinemeta")
    assert [r["id"] for r in host["open"]] == ["b"] and host["close"] == []
    # A renamed id still matches on the name it was set up with.
    renamed = filter_alert_plan(plan, "host:old-id", "Cinemeta")
    assert [r["id"] for r in renamed["open"]] == ["b"]


def test_a_filtered_alert_channel_only_hears_about_its_service() -> None:
    channels = {10: FakeChannel(10), 20: FakeChannel(20), 30: FakeChannel(30)}

    class DB:
        async def list_alert_channels(self):
            return [
                {"guild_id": "1", "channel_id": "10", "service": None, "service_name": None},
                {"guild_id": "2", "channel_id": "20", "service": "host:cinemeta",
                 "service_name": "Cinemeta"},
                {"guild_id": "3", "channel_id": "30", "service": "group:Debrid Services",
                 "service_name": "Debrid Services"},
            ]

        async def get_guild_settings(self, _gid):
            return {}

        async def get_panel_message(self, _gid, _panel):
            return None

    cog = _cog(DB())
    cast(Any, cog.bot).get_guild = lambda _gid: None

    async def resolve(cid):
        return channels[cid]

    cast(Any, cog).resolve_tracker_channel = resolve
    plan = {
        "open": [_alert_row("a", "AIOStreams Main", "AIOStreams", "aio-main"),
                 _alert_row("b", "Cinemeta", "Stremio", "cinemeta")],
        "close": [],
        "silent": [],
        "all_clear": False,
    }
    sent, undelivered = asyncio.run(cog.send_alerts(plan))
    assert sent == 2
    assert undelivered == set()
    assert len(channels[10].sent) == 1
    assert "2 services are down" in _body(channels[10].sent[0]["view"])
    assert len(channels[20].sent) == 1
    body = _body(channels[20].sent[0]["view"])
    assert "Cinemeta is down" in body and "AIOStreams" not in body
    assert channels[30].sent == []


# Several setups in one guild


class MessageChannel(FakeChannel):
    def __init__(self, cid: int, deleted: list[int]) -> None:
        super().__init__(cid)
        self.deleted = deleted

    async def fetch_message(self, mid):
        deleted = self.deleted

        class Message:
            async def delete(self):
                deleted.append(mid)

        return Message()


def _db_cog(db: TrackerDatabase, deleted: list[int], data: dict[str, Any] = DATA) -> UptimeCog:
    cog = _cog(db)
    cast(Any, cog.bot).get_guild = lambda _gid: None
    cog.last_status = data

    async def resolve(cid):
        return MessageChannel(cid, deleted)

    cast(Any, cog).resolve_tracker_channel = resolve
    return cog


def test_stopalerts_without_a_service_stops_only_the_server_wide_alerts() -> None:
    async def run() -> None:
        db, path = await _fresh()
        try:
            await db.upsert_alert_channel("1", "10")
            await db.upsert_alert_channel("1", "11", "host:cinemeta", "Cinemeta")
            cog = _db_cog(db, [])
            interaction = FakeInteraction(FakeChannel())
            await UptimeCog.remove_alerts.callback(cog, cast(Any, interaction), None)
            assert await db.get_alert_channel("1") is None
            assert await db.get_alert_channel("1", "host:cinemeta") is not None
            reply = _body(interaction.replies[-1])
            assert "server-wide" in reply
            assert "1 alert setup for a single service is still on" in reply
        finally:
            os.unlink(path)

    asyncio.run(run())


def test_stopalerts_with_a_service_stops_only_that_one() -> None:
    async def run() -> None:
        db, path = await _fresh()
        try:
            await db.upsert_alert_channel("1", "10")
            await db.upsert_alert_channel("1", "11", "host:cinemeta", "Cinemeta")
            await db.upsert_alert_channel("1", "12", "group:AIOStreams", "AIOStreams")
            cog = _db_cog(db, [])

            interaction = FakeInteraction(FakeChannel())
            await UptimeCog.remove_alerts.callback(cog, cast(Any, interaction), "TorBox")
            assert len(await db.list_alert_channels("1")) == 3
            assert "no alerts for TorBox" in _body(interaction.replies[-1])

            interaction = FakeInteraction(FakeChannel())
            await UptimeCog.remove_alerts.callback(cog, cast(Any, interaction), "cinemeta")
            assert await db.get_alert_channel("1", "host:cinemeta") is None
            assert await db.get_alert_channel("1") is not None
            assert "Cinemeta" in _body(interaction.replies[-1])

            # The autocomplete value works too.
            interaction = FakeInteraction(FakeChannel())
            await UptimeCog.remove_alerts.callback(
                cog, cast(Any, interaction), "group:AIOStreams"
            )
            assert [r["service"] for r in await db.list_alert_channels("1")] == [None]
        finally:
            os.unlink(path)

    asyncio.run(run())


def test_alert_setups_live_side_by_side_through_the_command() -> None:
    async def run() -> None:
        db, path = await _fresh()
        try:
            cog = _db_cog(db, [])
            interaction = FakeInteraction(FakeChannel(10))
            await UptimeCog.setup_alerts.callback(cog, cast(Any, interaction), None)
            interaction = FakeInteraction(FakeChannel(11))
            await UptimeCog.setup_alerts.callback(cog, cast(Any, interaction), "Cinemeta")
            assert [(r["channel_id"], r["service"]) for r in await db.list_alert_channels()] == [
                ("10", None),
                ("11", "host:cinemeta"),
            ]
        finally:
            os.unlink(path)

    asyncio.run(run())


def test_remove_with_a_service_takes_only_that_board() -> None:
    async def run() -> None:
        db, path = await _fresh()
        try:
            await db.upsert_tracked_message("1", "10", "100")
            await db.upsert_tracked_message("1", "11", "110", "host:cinemeta", "Cinemeta")
            await db.upsert_tracked_message("1", "12", "120", "host:gone", "Gone Addon")
            deleted: list[int] = []
            cog = _db_cog(db, deleted)

            interaction = FakeInteraction(FakeChannel())
            await UptimeCog.remove_tracker.callback(cog, cast(Any, interaction), "TorBox")
            assert deleted == []
            assert len(await db.list_tracked_messages("1")) == 3
            assert "no board for TorBox" in _body(interaction.replies[-1])

            interaction = FakeInteraction(FakeChannel())
            await UptimeCog.remove_tracker.callback(cog, cast(Any, interaction), "Cinemeta")
            assert deleted == [110]
            assert "Cinemeta" in _body(interaction.replies[-1])

            # A board whose service left the page is still found by its stored name.
            interaction = FakeInteraction(FakeChannel())
            await UptimeCog.remove_tracker.callback(cog, cast(Any, interaction), "gone addon")
            assert deleted == [110, 120]
            assert [r["service"] for r in await db.list_tracked_messages("1")] == [""]
        finally:
            os.unlink(path)

    asyncio.run(run())


def test_only_the_server_wide_alert_channel_keeps_the_panels() -> None:
    synced: list[tuple[str, int]] = []
    removed: list[tuple[str, str]] = []

    class DB:
        async def list_alert_channels(self):
            return [
                {"guild_id": "1", "channel_id": "10", "service": None, "service_name": None},
                {"guild_id": "1", "channel_id": "11", "service": "host:cinemeta",
                 "service_name": "Cinemeta"},
            ]

        async def get_guild_settings(self, _gid):
            return {}

    cog = _cog(DB())
    cast(Any, cog.bot).get_guild = lambda _gid: None

    async def resolve(cid):
        return FakeChannel(cid)

    async def fetch_incidents(**_kwargs):
        return []

    async def sync_panel(guild_id, panel, channel, _layout):
        synced.append((panel, channel.id))

    async def remove_panel(guild_id, panel):
        removed.append((guild_id, panel))

    cast(Any, cog).resolve_tracker_channel = resolve
    cast(Any, cog).fetch_incidents = fetch_incidents
    cast(Any, cog).sync_panel = sync_panel
    cast(Any, cog).remove_panel = remove_panel
    asyncio.run(cog.sync_alert_panels(DATA))
    assert synced and {cid for _panel, cid in synced} == {10}


# Per-server cap


def _rows(count: int, *extra: dict[str, Any]) -> list[dict[str, Any]]:
    rows = [{"service": f"host:svc{i}", "service_name": f"svc{i}"} for i in range(count)]
    return [{"service": None, "service_name": None}, *rows, *extra]


def test_the_cap_is_ten() -> None:
    assert uptime.MAX_SINGLE_SERVICE_SETUPS == 10


def test_a_board_past_the_cap_is_refused_before_anything_is_posted(caplog) -> None:
    cog, db, channel = _command_cog()
    db.board_rows = _rows(uptime.MAX_SINGLE_SERVICE_SETUPS)
    interaction = FakeInteraction(channel)
    with caplog.at_level(logging.INFO, logger="uptimebot.cogs.uptime"):
        asyncio.run(UptimeCog.setup_tracker.callback(cog, cast(Any, interaction), "Cinemeta"))
    assert channel.sent == [] and db.tracked == []
    reply = _body(interaction.replies[-1])
    assert "10 single-service boards" in reply and "/tracker remove" in reply
    refused = [r for r in caplog.records if "cap" in r.getMessage()]
    assert refused and refused[0].levelno == logging.INFO
    assert getattr(refused[0], "guild_id") == "1"


def test_alerts_past_the_cap_are_refused_before_anything_is_saved(caplog) -> None:
    cog, db, channel = _command_cog()
    db.alert_rows = _rows(uptime.MAX_SINGLE_SERVICE_SETUPS)
    interaction = FakeInteraction(channel)
    with caplog.at_level(logging.INFO, logger="uptimebot.cogs.uptime"):
        asyncio.run(UptimeCog.setup_alerts.callback(cog, cast(Any, interaction), "Cinemeta"))
    assert db.alerts == []
    reply = _body(interaction.replies[-1])
    assert "10 single-service alert channels" in reply and "/tracker stopalerts" in reply
    assert any("cap" in r.getMessage() for r in caplog.records)


def test_one_under_the_cap_still_sets_up() -> None:
    cog, db, channel = _command_cog()
    db.board_rows = _rows(uptime.MAX_SINGLE_SERVICE_SETUPS - 1)
    db.alert_rows = _rows(uptime.MAX_SINGLE_SERVICE_SETUPS - 1)
    asyncio.run(UptimeCog.setup_tracker.callback(cog, cast(Any, FakeInteraction(channel)), "Cinemeta"))
    asyncio.run(UptimeCog.setup_alerts.callback(cog, cast(Any, FakeInteraction(channel)), "Cinemeta"))
    assert len(db.tracked) == 1 and len(db.alerts) == 1


def test_rerunning_a_saved_service_at_the_cap_is_allowed() -> None:
    cog, db, channel = _command_cog()
    db.board_rows = _rows(uptime.MAX_SINGLE_SERVICE_SETUPS - 1, {"service": "host:cinemeta"})
    db.alert_rows = _rows(uptime.MAX_SINGLE_SERVICE_SETUPS - 1, {"service": "host:cinemeta"})
    asyncio.run(UptimeCog.setup_tracker.callback(cog, cast(Any, FakeInteraction(channel)), "Cinemeta"))
    asyncio.run(UptimeCog.setup_alerts.callback(cog, cast(Any, FakeInteraction(channel)), "Cinemeta"))
    assert len(db.tracked) == 1 and len(db.alerts) == 1
    assert len(channel.sent) == 1


def test_the_server_wide_alerts_are_never_blocked_at_the_cap() -> None:
    cog, db, channel = _command_cog()
    db.alert_rows = _rows(uptime.MAX_SINGLE_SERVICE_SETUPS)
    asyncio.run(UptimeCog.setup_alerts.callback(cog, cast(Any, FakeInteraction(channel)), None))
    assert db.alerts == [("1", "50", None, None)]


def test_setup_in_a_channel_the_bot_cannot_see_says_so_and_saves_nothing() -> None:
    cog, db, channel = _command_cog()
    interaction = FakeInteraction(channel, discord.Permissions.none())
    asyncio.run(UptimeCog.setup_tracker.callback(cog, cast(Any, interaction), "Cinemeta"))
    assert channel.sent == [] and db.tracked == []
    reply = _body(interaction.replies[-1])
    assert "can’t post in this channel" in reply
    assert "View Channel, Send Messages and Read Message History" in reply


def test_setup_turns_a_refused_board_post_into_the_same_notice() -> None:
    cog, db, channel = _command_cog()

    async def refuse(**_kwargs):
        raise _http_error(discord.Forbidden, 403)

    channel.send = refuse  # type: ignore[method-assign]
    interaction = FakeInteraction(channel)
    asyncio.run(UptimeCog.setup_tracker.callback(cog, cast(Any, interaction), "Cinemeta"))
    assert db.tracked == []
    assert "can’t post in this channel" in _body(interaction.replies[-1])


def test_alerts_in_a_channel_the_bot_cannot_post_in_say_so_and_save_nothing() -> None:
    cog, db, channel = _command_cog()
    interaction = FakeInteraction(channel, discord.Permissions(view_channel=True))
    asyncio.run(UptimeCog.setup_alerts.callback(cog, cast(Any, interaction), None))
    assert db.alerts == []
    assert "can’t post in this channel" in _body(interaction.replies[-1])
