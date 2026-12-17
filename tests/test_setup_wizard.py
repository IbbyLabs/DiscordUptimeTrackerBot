"""The guided `/tracker setup`, the scopes it saves, and the shortcuts beside it."""

import asyncio
import logging
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import discord
import pytest
from discord import ui

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import channel_access
import scopes
import setups
from cogs.uptime import UptimeCog
from incidents import filter_alert_plan_to_scope, visible_service_keys
from tests.test_single_service_board import (
    FakeChannel,
    FakeInteraction,
    _body,
    _cog,
    _http_error,
    _service,
)
from i18n import available_locales, translator_for
from tracker_db import TrackerDatabase
from ui.setup_pages import WizardState, merge_picks, option_window
from ui.setup_wizard import SetupWizard


def svc(sid: str, name: str, group: str, hoster: str | None = None, state: str = "UP") -> dict:
    service = _service(sid, name, group, state)
    service["hoster"] = hoster
    return service


FEED: dict[str, Any] = {
    "source": {"name": "Status Tracker"},
    "summary": {"up": 4, "down": 1, "degraded": 0},
    "overall": {"state": "DOWN", "reason": "the whole estate verdict"},
    "services": [
        svc("elf-torrentio", "Torrentio ElfHosted", "Content Scrapers", "ElfHosted"),
        svc("elf-comet", "Comet ElfHosted", "Comet", "ElfHosted", "DOWN"),
        svc("torrentio", "Torrentio", "Content Scrapers"),
        svc("mid-aio", "AIOStreams Midnight", "AIOStreams", "Midnight"),
        svc("pengu", "PenguPlay", "Tools"),
        {**svc("elf-hidden", "Hidden ElfHosted", "Tools", "ElfHosted"), "hideFromStatusPage": True},
    ],
}


def ids(services: list[dict]) -> list[str]:
    return [s["id"] for s in services]


# The scope model


def test_one_key_is_stored_as_itself_and_several_as_one_stable_mix() -> None:
    assert scopes.service_key([]) == ""
    assert scopes.service_key(["group:Comet"]) == "group:Comet"
    assert scopes.service_key(["hoster:ElfHosted"]) == "hoster:ElfHosted"
    mix = scopes.service_key(["host:pengu", "hoster:ElfHosted"])
    assert mix.startswith("mix:")
    assert mix == scopes.service_key(["hoster:ElfHosted", "host:pengu", "host:pengu"])
    assert scopes.stored_scope(["group:Comet"]) is None
    assert scopes.stored_scope(["host:pengu", "hoster:ElfHosted"]) == ["hoster:ElfHosted", "host:pengu"]
    assert scopes.normalise(["nonsense", "group:", "group:Comet"]) == ["group:Comet"]


def test_an_old_row_reads_as_the_key_it_always_held() -> None:
    assert scopes.row_keys({"service": ""}) == []
    assert scopes.row_keys({"service": None}) == []
    assert scopes.row_keys({"service": "group:AIOStreams"}) == ["group:AIOStreams"]
    assert scopes.row_keys({"service": "host:cinemeta"}) == ["host:cinemeta"]
    assert scopes.is_legacy_target({"service": "group:AIOStreams"})
    assert scopes.is_legacy_target({"service": "host:cinemeta"})
    assert not scopes.is_legacy_target({"service": "hoster:ElfHosted"})
    mix = {"service": "mix:abc", "scope": ["host:pengu", "hoster:ElfHosted"]}
    assert scopes.row_keys(mix) == ["hoster:ElfHosted", "host:pengu"]
    assert not scopes.is_legacy_target(mix)
    # A mix whose keys were lost covers nothing, never everything.
    assert scopes.row_keys({"service": "mix:abc"}) == []


def _pre_scope_db() -> str:
    """A database as the bot wrote it before scopes, shaped like the live one."""

    t = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    t.close()
    with sqlite3.connect(t.name) as conn:
        for table, extra in (("tracked_messages", "message_id TEXT NOT NULL,"), ("alert_channels", "")):
            conn.execute(
                f"""CREATE TABLE {table} (
                    guild_id TEXT NOT NULL, service TEXT NOT NULL DEFAULT '',
                    service_name TEXT, channel_id TEXT NOT NULL, {extra}
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, service))"""
            )
        conn.executemany(
            "INSERT INTO tracked_messages (guild_id, service, service_name, channel_id, message_id)"
            " VALUES (?, ?, ?, ?, ?)",
            [("1", "", None, "10", "100"), ("1", "group:AIOStreams", "AIOStreams", "11", "110"),
             ("2", "host:cinemeta", "Cinemeta", "20", "200")],
        )
        conn.executemany(
            "INSERT INTO alert_channels (guild_id, service, service_name, channel_id) VALUES (?, ?, ?, ?)",
            [("1", "", None, "12"), ("2", "host:cinemeta", "Cinemeta", "21")],
        )
    return t.name


def test_the_migration_leaves_every_existing_row_as_it_was() -> None:
    async def run() -> None:
        path = _pre_scope_db()
        try:
            db = TrackerDatabase(path)
            await db.init()
            await db.init()
            boards = await db.list_tracked_messages()
            assert boards == [
                {"guild_id": "1", "channel_id": "10", "message_id": "100", "service": "",
                 "service_name": None},
                {"guild_id": "1", "channel_id": "11", "message_id": "110",
                 "service": "group:AIOStreams", "service_name": "AIOStreams"},
                {"guild_id": "2", "channel_id": "20", "message_id": "200",
                 "service": "host:cinemeta", "service_name": "Cinemeta"},
            ]
            assert await db.list_alert_channels() == [
                {"guild_id": "1", "channel_id": "12", "service": None, "service_name": None},
                {"guild_id": "2", "channel_id": "21", "service": "host:cinemeta",
                 "service_name": "Cinemeta"},
            ]
            assert [scopes.row_keys(r) for r in boards] == [[], ["group:AIOStreams"], ["host:cinemeta"]]
            # They still draw exactly what they drew.
            cog = _cog()
            body = _body(cog.board_layout(FEED, {**boards[1], "service": "group:Comet"}, {}))
            assert "Comet ElfHosted" in body and "PenguPlay" not in body

            mix = ["hoster:ElfHosted", "host:pengu"]
            await db.upsert_tracked_message("1", "13", "130", "mix:x", "ElfHosted + PenguPlay", scope=mix)
            await db.upsert_alert_channel("1", "14", "mix:x", "ElfHosted + PenguPlay", scope=mix)
            assert (await db.get_tracked_message("1", "mix:x"))["scope"] == mix
            assert (await db.get_alert_channel("1", "mix:x"))["scope"] == mix
            # The shortcut writing the same key clears a scope it does not know about.
            await db.upsert_tracked_message("1", "13", "131", "mix:x", "ElfHosted + PenguPlay")
            assert "scope" not in await db.get_tracked_message("1", "mix:x")
        finally:
            os.unlink(path)

    asyncio.run(run())


# Resolving a scope against the feed


def test_a_type_takes_every_service_in_that_group() -> None:
    assert ids(scopes.resolve(FEED["services"], ["group:Content Scrapers"])) == [
        "elf-torrentio", "torrentio"
    ]


def test_a_hoster_takes_its_services_and_never_one_without_a_hoster() -> None:
    elf = scopes.resolve(FEED["services"], ["hoster:ElfHosted"])
    assert ids(elf) == ["elf-torrentio", "elf-comet"]
    assert ids(scopes.resolve(FEED["services"], ["hoster:elfhosted"])) == ids(elf)
    assert "torrentio" not in ids(elf)
    assert scopes.hosters(FEED["services"]) == {"ElfHosted": 2, "Midnight": 1}


def test_a_single_addon_takes_only_itself() -> None:
    assert ids(scopes.resolve(FEED["services"], ["host:pengu"])) == ["pengu"]


def test_a_mix_counts_an_overlap_once() -> None:
    keys = ["group:Content Scrapers", "hoster:ElfHosted", "host:torrentio"]
    assert ids(scopes.resolve(FEED["services"], keys)) == ["elf-torrentio", "elf-comet", "torrentio"]
    assert [(name, n) for _k, name, n in scopes.breakdown(FEED["services"], keys)] == [
        ("Content Scrapers", 2), ("ElfHosted", 2), ("Torrentio", 1)
    ]


def test_a_new_service_joins_its_hosters_scope_on_its_own() -> None:
    grown = [*FEED["services"], svc("elf-new", "New ElfHosted", "Tools", "ElfHosted")]
    assert "elf-new" in ids(scopes.resolve(grown, ["hoster:ElfHosted"]))


def test_a_scoped_board_draws_only_its_services_under_its_own_name() -> None:
    cog = _cog()
    keys = ["hoster:ElfHosted", "host:pengu"]
    item = {"guild_id": "1", "service": scopes.service_key(keys), "service_name": "ElfHosted + PenguPlay",
            "scope": keys}
    view = cog.board_layout(FEED, item, {})
    body = _body(view)
    assert "ElfHosted + PenguPlay" in body
    assert "Comet ElfHosted" in body
    for other in ("Torrentio ·", "AIOStreams", "Hidden"):
        assert other not in body
    # Counted from its own services, not the page's verdict on everything.
    assert "the whole estate verdict" not in body
    assert "1 down" in body
    assert view.content_length() <= 4000
    assert len(tuple(view.walk_children())) <= 40

    hoster = cog.board_layout(FEED, {"guild_id": "1", "service": "hoster:Midnight",
                                     "service_name": "Midnight"}, {})
    body = _body(hoster)
    assert "Midnight · 1 service" in body and "**AIOStreams** · 1 of 1 up" in body
    assert "Tools" not in body and "Comet" not in body


def test_a_scoped_board_with_nothing_left_says_so(caplog) -> None:
    cog = _cog()
    with caplog.at_level(logging.WARNING, logger="uptimebot.cogs.uptime"):
        view = cog.board_layout(FEED, {"guild_id": "1", "service": "hoster:Gone",
                                       "service_name": "Gone"}, {})
    assert "isn’t on the board any more" in _body(view)
    assert any(getattr(r, "service", None) == "hoster:Gone" for r in caplog.records)


# Alerts with a scope


def _row(rid: str, sid: str, name: str, group: str) -> dict:
    return {"id": rid, "service_id": sid, "name": name, "group": group, "state": "DOWN",
            "opened_at": "2026-08-21T22:15:05Z", "closed_at": None}


PLAN = {
    "open": [_row("a", "elf-comet", "Comet ElfHosted", "Comet"),
             _row("b", "torrentio", "Torrentio", "Content Scrapers"),
             _row("c", "pengu", "PenguPlay", "Tools")],
    "close": [_row("d", "mid-aio", "AIOStreams Midnight", "AIOStreams")],
    "silent": [],
    "all_clear": True,
}


def test_a_scoped_plan_keeps_only_services_in_scope() -> None:
    keys = ["hoster:ElfHosted", "group:Tools"]
    members = visible_service_keys(scopes.resolve(FEED["services"], keys))
    narrowed = filter_alert_plan_to_scope(PLAN, keys, members)
    assert [r["id"] for r in narrowed["open"]] == ["a", "c"]
    assert narrowed["close"] == [] and narrowed["all_clear"] is False


def test_each_alert_channel_hears_only_its_scope() -> None:
    channels = {cid: FakeChannel(cid) for cid in (10, 20, 30, 40)}
    mix = ["hoster:Midnight", "host:pengu"]

    class DB:
        async def list_alert_channels(self):
            return [
                {"guild_id": "1", "channel_id": "10", "service": None, "service_name": None},
                {"guild_id": "1", "channel_id": "20", "service": "hoster:ElfHosted",
                 "service_name": "ElfHosted"},
                {"guild_id": "1", "channel_id": "30", "service": scopes.service_key(mix),
                 "service_name": "Midnight + PenguPlay", "scope": mix},
                {"guild_id": "1", "channel_id": "40", "service": "group:Content Scrapers",
                 "service_name": "Content Scrapers"},
            ]

        async def get_guild_settings(self, _gid):
            return {}

        async def get_panel_message(self, _gid, _panel):
            return None

    cog = _cog(DB())
    cast(Any, cog.bot).get_guild = lambda _gid: None
    cog.last_status = FEED

    async def resolve(cid):
        return channels[cid]

    cast(Any, cog).resolve_tracker_channel = resolve
    asyncio.run(cog.send_alerts(PLAN))
    assert len(channels[10].sent) == 2
    elf = _body(channels[20].sent[0]["view"])
    assert len(channels[20].sent) == 1 and "Comet ElfHosted" in elf and "Torrentio" not in elf
    mixed = "\n".join(_body(m["view"]) for m in channels[30].sent)
    assert "PenguPlay" in mixed and "AIOStreams Midnight" in mixed and "Comet" not in mixed
    scrapers = _body(channels[40].sent[0]["view"])
    assert "Torrentio is down" in scrapers


# The cap


def _capped_rows(count: int) -> list[dict]:
    return [{"service": ""}, *({"service": f"host:s{i}"} for i in range(count))]


def test_the_cap_counts_every_setup_that_tracks_part_of_the_list() -> None:
    full = _capped_rows(scopes.MAX_SCOPED_SETUPS)
    assert setups.cap_hit(full, "hoster:ElfHosted", None)
    assert setups.cap_hit(full + [{"service": "mix:a"}], "group:X", None)
    assert not setups.cap_hit(full, "", None)
    # Saving a key that already exists, or editing one into another, replaces it.
    assert not setups.cap_hit(full, "host:s3", None)
    assert not setups.cap_hit(full, "hoster:ElfHosted", "host:s3")
    assert not setups.cap_hit(_capped_rows(scopes.MAX_SCOPED_SETUPS - 1), "hoster:ElfHosted", None)


# The wizard


class Msg:
    def __init__(self, mid: int, channel: "Chan") -> None:
        self.id = mid
        self.channel = channel
        self.flags = SimpleNamespace(components_v2=True)
        self.edits = 0

    async def edit(self, **_kwargs):
        self.edits += 1

    async def delete(self):
        self.channel.deleted.append(self.id)
        self.channel.messages.pop(self.id, None)


ALL = discord.Permissions(view_channel=True, send_messages=True, read_message_history=True,
                          send_messages_in_threads=True)


class Chan:
    next_id = 1000

    def __init__(self, cid: int, perms: discord.Permissions = ALL) -> None:
        self.id = cid
        self.perms = perms
        self.messages: dict[int, Msg] = {}
        self.sent: list[Any] = []
        self.deleted: list[int] = []

    def permissions_for(self, _me):
        return self.perms

    async def send(self, **kwargs):
        Chan.next_id += 1
        message = Msg(Chan.next_id, self)
        self.messages[message.id] = message
        self.sent.append(kwargs)
        return message

    async def fetch_message(self, mid):
        if int(mid) not in self.messages:
            raise _http_error(discord.NotFound, 404)
        return self.messages[int(mid)]


class Thread(discord.Thread):
    def __init__(self, cid: int, perms: discord.Permissions) -> None:  # pylint: disable=super-init-not-called
        self.id = cid
        self.perms = perms

    def permissions_for(self, _me):  # type: ignore[override]
        return self.perms


class Press:
    def __init__(self, user_id: int = 5, manage: bool = True) -> None:
        self.user = SimpleNamespace(id=user_id, guild_permissions=discord.Permissions(manage_guild=manage))
        self.client = SimpleNamespace(config=SimpleNamespace(BOT_OWNER_ID=None))
        self.views: list[Any] = []
        self.sent: list[Any] = []
        self.modals: list[Any] = []
        self.deleted = False
        outer = self

        class Response:
            done = False

            def is_done(self):
                return self.done

            async def edit_message(self, **kwargs):
                self.done = True
                outer.views.append(kwargs["view"])

            async def defer(self, **_kwargs):
                self.done = True

            async def send_message(self, **kwargs):
                self.done = True
                outer.sent.append(kwargs["view"])

            async def send_modal(self, modal):
                self.done = True
                outer.modals.append(modal)

        self.response = Response()

    async def edit_original_response(self, **kwargs):
        self.views.append(kwargs["view"])

    async def delete_original_response(self):
        self.deleted = True


class World:
    """A guild, its channels and a cog over a real database."""

    def __init__(self, data: dict = FEED) -> None:
        handle = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        handle.close()
        self.path = handle.name
        self.db = TrackerDatabase(self.path)
        asyncio.run(self.db.init())
        self.channels: dict[int, Any] = {10: Chan(10), 20: Chan(20), 30: Chan(30, discord.Permissions.none())}
        self.guild = SimpleNamespace(id=1, me=object(), get_channel_or_thread=self.channels.get)
        self.cog = _cog(self.db)
        cast(Any, self.cog.bot).get_guild = lambda _gid: None
        self.cog.last_status = data

        async def resolve(cid):
            return self.channels.get(int(cid))

        cast(Any, self.cog).resolve_tracker_channel = resolve

    def close(self) -> None:
        os.unlink(self.path)

    def wizard(self, settings: dict | None = None) -> SetupWizard:
        existing = asyncio.run(setups.list_setups(self.db, "1"))
        return SetupWizard(self.cog, 5, self.guild, self.cog.last_status, settings or {}, existing)

    def boards(self) -> list[dict]:
        return asyncio.run(self.db.list_tracked_messages("1"))

    def alerts(self) -> list[dict]:
        return asyncio.run(self.db.list_alert_channels("1"))


def find(view: ui.LayoutView, custom_id: str) -> Any:
    for item in view.walk_children():
        if getattr(item, "custom_id", None) == custom_id:
            return item
    raise AssertionError(f"{custom_id} is not on the {getattr(view, 'state', None)} page")


def press(wizard: SetupWizard, custom_id: str, interaction: Press | None = None, values=None) -> Press:
    interaction = interaction or Press()
    item = find(wizard, custom_id)
    assert not item.disabled, f"{custom_id} is disabled"
    if values is not None:
        item._values = values  # pylint: disable=protected-access

    async def run() -> None:
        if await wizard.interaction_check(cast(Any, interaction)):
            await item.callback(interaction)

    asyncio.run(run())
    return interaction


def channel(cid: int) -> list[Any]:
    return [SimpleNamespace(id=cid)]


def buttons(view: ui.LayoutView) -> list[ui.Button]:
    return [i for i in view.walk_children() if isinstance(i, ui.Button)]


def test_a_server_with_no_setups_starts_at_what_to_track() -> None:
    world = World()
    try:
        wizard = world.wizard()
        assert wizard.state.page == "scope"
        assert "Step 1 of 5 · What to track" in _body(wizard)
        assert find(wizard, "wizard_next").disabled
        with_back = [b for b in buttons(wizard) if b.custom_id == "wizard_back"]
        assert with_back == []
    finally:
        world.close()


def test_the_whole_flow_saves_a_board_for_everything() -> None:
    world = World()
    try:
        wizard = world.wizard()
        press(wizard, "wizard_everything")
        assert "Tracking **everything**: all 5 addons" in _body(wizard)
        press(wizard, "wizard_next")
        assert wizard.state.page == "board"
        assert "View Channel, Send Messages and Read Message History" in _body(wizard)
        press(wizard, "wizard_board_channel", values=channel(10))
        press(wizard, "wizard_next")
        assert wizard.state.page == "alerts"
        assert "Pinned panels: Active outages, Known issues and Incident history" in _body(wizard)
        press(wizard, "wizard_no_alerts")
        assert "No alerts will be sent" in _body(wizard)
        press(wizard, "wizard_next")
        assert wizard.state.page == "preview"
        body = _body(wizard)
        assert "Here is your board" in body and "Comet ElfHosted" in body
        assert wizard.content_length() <= 4000
        assert wizard.total_children_count <= 40
        press(wizard, "wizard_next")
        assert wizard.state.page == "confirm"
        assert "Save and post" in [b.label for b in buttons(wizard)]
        press(wizard, "wizard_next")
        assert wizard.state.page == "saved", wizard.state.result
        assert len(world.channels[10].sent) == 1
        assert [(r["service"], r["channel_id"]) for r in world.boards()] == [("", "10")]
        assert world.alerts() == []
        links = [b.url for b in buttons(wizard) if b.url]
        assert links and links[0].startswith("https://discord.com/channels/1/10/")
        done = press(wizard, "wizard_done")
        assert done.deleted
    finally:
        world.close()


def test_next_refuses_a_channel_the_bot_cannot_use_and_says_what_is_missing(caplog) -> None:
    world = World()
    try:
        world.channels[40] = Thread(40, discord.Permissions(view_channel=True, read_message_history=True,
                                                           send_messages=True))
        wizard = world.wizard()
        press(wizard, "wizard_pick_types", values=["Tools"])
        press(wizard, "wizard_next")
        press(wizard, "wizard_board_channel", values=channel(30))
        with caplog.at_level(logging.INFO, logger="uptimebot.ui.setup_wizard"):
            press(wizard, "wizard_next")
        assert wizard.state.page == "board"
        body = _body(wizard)
        assert "can’t use <#30> yet" in body and "View Channel" in body
        refused = [r for r in caplog.records if "Refused a wizard channel" in r.getMessage()]
        assert refused and getattr(refused[0], "channel_id") == 30

        # A channel it cannot see at all reads as missing View Channel.
        press(wizard, "wizard_board_channel", values=channel(99))
        press(wizard, "wizard_next")
        assert wizard.state.refused == (99, ["view_channel"])

        press(wizard, "wizard_board_channel", values=channel(10))
        press(wizard, "wizard_next")
        assert wizard.state.page == "alerts"
        # A thread needs Send Messages in Threads, not Send Messages.
        press(wizard, "wizard_alerts_channel", values=channel(40))
        press(wizard, "wizard_next")
        assert wizard.state.page == "alerts"
        assert "Send Messages in Threads" in _body(wizard)
        assert world.boards() == [] and world.alerts() == []
    finally:
        world.close()


def test_picks_from_every_list_mix_and_save_with_scoped_alerts() -> None:
    world = World()
    try:
        wizard = world.wizard()
        press(wizard, "wizard_pick_types", values=["Content Scrapers"])
        press(wizard, "wizard_pick_hosters", values=["ElfHosted"])
        press(wizard, "wizard_pick_singles", values=["elf-torrentio", "pengu"])
        body = _body(wizard)
        assert "Tracking **4 addons**" in body
        assert "Content Scrapers (2), ElfHosted (2)" in body
        assert wizard.state.keys() == [
            "group:Content Scrapers", "hoster:ElfHosted", "host:elf-torrentio", "host:pengu"
        ]
        press(wizard, "wizard_next")
        press(wizard, "wizard_board_channel", values=channel(10))
        press(wizard, "wizard_next")
        press(wizard, "wizard_alerts_channel", values=channel(20))
        assert "Nothing else" in _body(wizard)
        press(wizard, "wizard_next")
        press(wizard, "wizard_next")
        press(wizard, "wizard_next")
        assert wizard.state.page == "saved"
        key = scopes.service_key(wizard.state.keys())
        [board] = world.boards()
        assert board["service"] == key and board["scope"] == wizard.state.keys()
        [alert] = world.alerts()
        assert alert["service"] == key and alert["channel_id"] == "20"
    finally:
        world.close()


def test_edit_prefills_and_saves_in_place_without_a_second_board() -> None:
    world = World()
    try:
        wizard = world.wizard()
        press(wizard, "wizard_everything")
        press(wizard, "wizard_next")
        press(wizard, "wizard_board_channel", values=channel(10))
        press(wizard, "wizard_next")
        press(wizard, "wizard_alerts_channel", values=channel(20))
        for _step in range(3):
            press(wizard, "wizard_next")
        [first] = world.boards()

        wizard = world.wizard()
        assert wizard.state.page == "list"
        assert "Tracking everything" in _body(wizard)
        press(wizard, "wizard_edit_0")
        assert wizard.state.everything and wizard.state.edit_key == ""
        press(wizard, "wizard_everything")
        press(wizard, "wizard_pick_hosters", values=["ElfHosted"])
        press(wizard, "wizard_next")
        assert wizard.state.board_channel_id == 10
        press(wizard, "wizard_next")
        assert wizard.state.alerts_channel_id == 20
        press(wizard, "wizard_next")
        press(wizard, "wizard_next")
        assert "Save changes" in [b.label for b in buttons(wizard)]
        press(wizard, "wizard_next")
        assert wizard.state.page == "saved"

        assert len(world.channels[10].sent) == 1
        assert world.channels[10].messages[int(first["message_id"])].edits == 1
        assert [(r["service"], r["message_id"]) for r in world.boards()] == [
            ("hoster:ElfHosted", first["message_id"])
        ]
        assert [r["service"] for r in world.alerts()] == ["hoster:ElfHosted"]
    finally:
        world.close()


def test_picks_another_setup_already_tracks_are_refused_on_next(caplog) -> None:
    world = World()
    try:
        asyncio.run(world.db.upsert_tracked_message("1", "10", "5", "hoster:ElfHosted", "ElfHosted"))
        asyncio.run(world.db.upsert_tracked_message("1", "20", "6", "host:pengu", "PenguPlay"))
        world.channels[10].messages[5] = Msg(5, world.channels[10])
        world.channels[20].messages[6] = Msg(6, world.channels[20])

        # A new setup with the same picks.
        wizard = world.wizard()
        press(wizard, "wizard_new")
        press(wizard, "wizard_pick_hosters", values=["ElfHosted"])
        with caplog.at_level(logging.INFO, logger="uptimebot.ui.setup_wizard"):
            press(wizard, "wizard_next")
        assert wizard.state.page == "scope"
        assert "<#10> already tracks exactly this" in _body(wizard)
        assert any("already tracks" in r.getMessage() for r in caplog.records)
        press(wizard, "wizard_pick_singles", values=["elf-torrentio"])
        assert "already tracks" not in _body(wizard)
        press(wizard, "wizard_next")
        assert wizard.state.page == "board"

        # Editing one setup to match another.
        wizard = world.wizard()
        index = [s.key for s in wizard.existing].index("host:pengu")
        press(wizard, f"wizard_edit_{index}")
        press(wizard, "wizard_pick_singles", values=[])
        press(wizard, "wizard_pick_hosters", values=["ElfHosted"])
        press(wizard, "wizard_next")
        assert wizard.state.page == "scope" and "<#10> already tracks" in _body(wizard)

        # Editing a setup without changing its picks is not a clash.
        wizard = world.wizard()
        index = [s.key for s in wizard.existing].index("hoster:ElfHosted")
        press(wizard, f"wizard_edit_{index}")
        press(wizard, "wizard_next")
        assert wizard.state.page == "board"
        assert sorted(r["service"] for r in world.boards()) == ["host:pengu", "hoster:ElfHosted"]
    finally:
        world.close()


def test_moving_a_board_posts_in_the_new_channel_and_deletes_the_old_one() -> None:
    world = World()
    try:
        world.channels[11] = Chan(11)
        asyncio.run(world.db.upsert_tracked_message("1", "10", "5", "host:pengu", "PenguPlay"))
        world.channels[10].messages[5] = Msg(5, world.channels[10])
        wizard = world.wizard()
        press(wizard, "wizard_edit_0")
        assert wizard.state.singles == ["pengu"] and wizard.state.no_alerts
        press(wizard, "wizard_next")
        press(wizard, "wizard_board_channel", values=channel(11))
        for _step in range(4):
            press(wizard, "wizard_next")
        assert wizard.state.page == "saved"
        assert world.channels[10].deleted == [5]
        assert len(world.channels[11].sent) == 1
        assert [(r["service"], r["channel_id"]) for r in world.boards()] == [("host:pengu", "11")]
    finally:
        world.close()


def test_remove_asks_first_and_only_remove_is_red(caplog) -> None:
    world = World()
    try:
        asyncio.run(world.db.upsert_tracked_message("1", "10", "5", "host:pengu", "PenguPlay"))
        asyncio.run(world.db.upsert_alert_channel("1", "20", "host:pengu", "PenguPlay"))
        world.channels[10].messages[5] = Msg(5, world.channels[10])
        wizard = world.wizard()
        press(wizard, "wizard_remove_0")
        assert wizard.state.page == "confirm_remove"
        assert "Remove the <#10> setup?" in _body(wizard)
        styles = {b.label: b.style for b in buttons(wizard)}
        assert styles == {"Remove": discord.ButtonStyle.danger, "Keep it": discord.ButtonStyle.secondary}
        press(wizard, "wizard_remove_keep")
        assert wizard.state.page == "list" and len(world.boards()) == 1

        press(wizard, "wizard_remove_0")
        with caplog.at_level(logging.INFO, logger="uptimebot.setups"):
            press(wizard, "wizard_remove_confirm")
        assert world.boards() == [] and world.alerts() == []
        assert world.channels[10].deleted == [5]
        assert "Removed the setup for PenguPlay." in _body(wizard)
        removed = [r for r in caplog.records if "Removed a setup" in r.getMessage()]
        assert removed and getattr(removed[0], "service") == "host:pengu"
    finally:
        world.close()


def test_cancel_is_grey_on_every_step_and_red_means_remove() -> None:
    world = World()
    try:
        wizard = world.wizard()
        seen: list[ui.Button] = []
        press(wizard, "wizard_everything")
        seen += buttons(wizard)
        press(wizard, "wizard_next")
        press(wizard, "wizard_board_channel", values=channel(10))
        seen += buttons(wizard)
        press(wizard, "wizard_next")
        press(wizard, "wizard_no_alerts")
        seen += buttons(wizard)
        press(wizard, "wizard_next")
        seen += [b for b in buttons(wizard) if (b.custom_id or "").startswith("wizard_")]
        press(wizard, "wizard_next")
        seen += buttons(wizard)
        cancels = [b for b in seen if b.custom_id == "wizard_cancel"]
        assert len(cancels) == 5
        assert all(b.style is discord.ButtonStyle.secondary for b in cancels)
        assert all(b.label == "Remove" for b in seen if b.style is discord.ButtonStyle.danger)
        ended = press(wizard, "wizard_cancel")
        assert "Setup cancelled. Nothing was saved." in _body(ended.views[-1])
        assert world.boards() == []
    finally:
        world.close()


def test_only_the_member_who_ran_it_can_press_it() -> None:
    world = World()
    try:
        wizard = world.wizard()
        stranger = press(wizard, "wizard_everything", Press(user_id=6))
        assert not wizard.state.everything
        assert "belongs to someone else" in _body(stranger.sent[-1])
        demoted = press(wizard, "wizard_everything", Press(manage=False))
        assert not wizard.state.everything
        assert "Manage Server" in _body(demoted.sent[-1])
    finally:
        world.close()


def test_a_timed_out_wizard_says_so_with_the_last_press() -> None:
    world = World()
    try:
        wizard = world.wizard()
        last = press(wizard, "wizard_everything")
        asyncio.run(wizard.on_timeout())
        assert "timed out" in _body(last.views[-1])

        class Expired:
            async def edit_original_response(self, **_kwargs):
                raise _http_error(discord.NotFound, 404)

        wizard._last = cast(Any, Expired())  # pylint: disable=protected-access
        asyncio.run(wizard.on_timeout())
    finally:
        world.close()


def test_a_save_past_the_cap_is_refused_and_posts_nothing() -> None:
    world = World()
    try:
        for i in range(scopes.MAX_SCOPED_SETUPS):
            asyncio.run(world.db.upsert_tracked_message("1", "10", str(i), f"host:s{i}", f"s{i}"))
        draft = setups.Draft(["hoster:ElfHosted"], 10, None)
        result = asyncio.run(setups.save_setup(world.cog, world.guild, draft, FEED))
        assert (result.ok, result.reason) == (False, "cap_board")
        assert world.channels[10].sent == []
        assert len(world.boards()) == scopes.MAX_SCOPED_SETUPS

        for i in range(scopes.MAX_SCOPED_SETUPS):
            asyncio.run(world.db.upsert_alert_channel("1", "20", f"host:s{i}", f"s{i}"))
        draft = setups.Draft(["host:s1"], 10, 20)
        assert asyncio.run(setups.save_setup(world.cog, world.guild, draft, FEED)).ok
        draft = setups.Draft(["hoster:ElfHosted"], 10, 20, edit_key="host:s2")
        assert asyncio.run(setups.save_setup(world.cog, world.guild, draft, FEED)).ok
        everything = setups.Draft([], 10, 20)
        assert asyncio.run(setups.save_setup(world.cog, world.guild, everything, FEED)).ok

        wizard = world.wizard()
        wizard.state = WizardState(page="confirm", hosters=["Midnight"], board_channel_id=10,
                                   alerts_channel_id=20)
        wizard.render()
        press(wizard, "wizard_next")
        assert wizard.state.page == "failed"
        assert "already has 10 boards" in _body(wizard)
    finally:
        world.close()


def test_a_refused_post_saves_nothing_and_names_the_same_permissions() -> None:
    world = World()
    try:
        async def refuse(**_kwargs):
            raise _http_error(discord.Forbidden, 403)

        world.channels[10].send = refuse
        wizard = world.wizard()
        wizard.state = WizardState(page="confirm", everything=True, board_channel_id=10, no_alerts=True)
        wizard.render()
        press(wizard, "wizard_next")
        assert wizard.state.page == "failed"
        body = _body(wizard)
        assert "Could not post in <#10>" in body
        assert "View Channel, Send Messages and Read Message History" in body
        assert world.boards() == []
        assert {b.label for b in buttons(wizard)} == {"Back", "Try again", "Cancel"}
    finally:
        world.close()


def test_every_place_names_the_same_permissions() -> None:
    _ = __import__("i18n").translator_for(None)
    listed = channel_access.permission_text(channel_access.REQUIRED, _)
    assert listed == "View Channel, Send Messages and Read Message History"
    cog = _cog()
    notice = _body(cog.no_access_notice({"translate": _}))
    assert listed in notice
    assert "Pin Messages" not in notice and "Manage Messages" not in notice
    thread = _body(cog.no_access_notice({"translate": _}, in_thread=True))
    assert "View Channel, Send Messages in Threads and Read Message History" in thread


# The singles list, past 25


def test_the_singles_list_shows_picks_first_and_searches_the_rest() -> None:
    many = {**FEED, "services": [svc(f"s{i:03}", f"Addon {i:03}", "Tools") for i in range(60)]}
    world = World(many)
    try:
        wizard = world.wizard()
        select = find(wizard, "wizard_pick_singles")
        assert len(select.options) == 25
        assert "Showing 25 of 60" in _body(wizard)
        press(wizard, "wizard_pick_singles", values=["s000", "s001"])

        opened = press(wizard, "wizard_search_singles")
        modal = opened.modals[-1]
        modal.query._value = "05"  # pylint: disable=protected-access
        submit = Press()
        asyncio.run(modal.on_submit(submit))
        select = find(wizard, "wizard_pick_singles")
        values = [o.value for o in select.options]
        assert values[:2] == ["s000", "s001"]
        assert set(values[2:]) == {"s005", "s050", "s051", "s052", "s053", "s054", "s055",
                                   "s056", "s057", "s058", "s059"}
        # Picking from the search keeps picks the dropdown shows and those it hides.
        press(wizard, "wizard_pick_singles", values=["s000", "s001", "s050"])
        assert wizard.state.singles == ["s000", "s001", "s050"]
        press(wizard, "wizard_pick_singles", values=["s050"])
        assert wizard.state.singles == ["s050"]
        press(wizard, "wizard_clear_singles")
        assert "Showing 25 of 60" in _body(wizard)
    finally:
        world.close()


def test_merge_keeps_what_a_dropdown_was_not_showing() -> None:
    assert merge_picks(["a", "z"], ["a", "b"], ["b"]) == ["z", "b"]
    shown, matching = option_window([("a", "Alpha", ""), ("b", "Beta", ""), ("c", "Gamma", "")], ["c"], "a")
    assert [v for v, _l, _d in shown] == ["c", "a", "b"] and matching == 3


# The shortcuts beside it


def test_a_wizard_setup_for_one_addon_is_the_same_row_the_shortcuts_use() -> None:
    world = World()
    try:
        wizard = world.wizard()
        press(wizard, "wizard_pick_singles", values=["pengu"])
        press(wizard, "wizard_next")
        press(wizard, "wizard_board_channel", values=channel(10))
        press(wizard, "wizard_next")
        press(wizard, "wizard_alerts_channel", values=channel(20))
        for _step in range(3):
            press(wizard, "wizard_next")
        assert [(r["service"], r["service_name"]) for r in world.boards()] == [("host:pengu", "PenguPlay")]
        assert "scope" not in world.boards()[0]

        interaction = FakeInteraction(FakeChannel())
        asyncio.run(UptimeCog.remove_tracker.callback(world.cog, cast(Any, interaction), "PenguPlay"))
        assert world.boards() == []
        interaction = FakeInteraction(FakeChannel())
        asyncio.run(UptimeCog.remove_alerts.callback(world.cog, cast(Any, interaction), "PenguPlay"))
        assert world.alerts() == []
    finally:
        world.close()


def test_a_shortcut_setup_shows_up_in_the_wizard_list() -> None:
    world = World()
    try:
        interaction = FakeInteraction(FakeChannel(10))
        world.cog.fetch_status = lambda: asyncio.sleep(0, FEED)  # type: ignore[method-assign]
        asyncio.run(UptimeCog.setup_tracker.callback(world.cog, cast(Any, interaction), "PenguPlay"))
        asyncio.run(UptimeCog.setup_alerts.callback(world.cog, cast(Any, FakeInteraction(FakeChannel(20))), None))
        wizard = world.wizard()
        body = _body(wizard)
        assert "Tracking everything" in body and "alerts only, no board" in body
        assert "Tracking PenguPlay" in body
    finally:
        world.close()


def test_the_command_opens_the_wizard_privately_and_logs_it(caplog) -> None:
    world = World()
    try:
        interaction = FakeInteraction(FakeChannel(10))
        with caplog.at_level(logging.INFO, logger="uptimebot.cogs.uptime"):
            asyncio.run(UptimeCog.setup_tracker.callback(world.cog, cast(Any, interaction), "  "))
        assert isinstance(interaction.replies[-1], SetupWizard)
        assert any("Opened the setup wizard" in r.getMessage() for r in caplog.records)
    finally:
        world.close()


@pytest.mark.parametrize("locale", available_locales())
def test_every_page_renders_in_every_language(locale: str) -> None:
    many = {**FEED, "services": [*FEED["services"],
                                 *(svc(f"s{i:03}", f"Addon {i:03}", "Tools") for i in range(30))]}
    world = World(many)
    try:
        world.channels[11] = Chan(11)
        asyncio.run(world.db.upsert_tracked_message("1", "10", "5", "host:pengu", "PenguPlay"))
        settings = {"translate": translator_for(locale)}
        wizard = world.wizard(settings)
        seen = []

        def check() -> None:
            seen.append(wizard.state.page)
            assert wizard.content_length() <= 4000
            assert wizard.total_children_count <= 40
            for item in wizard.walk_children():
                assert len(getattr(item, "label", None) or "") <= 80
                assert len(getattr(item, "placeholder", None) or "") <= 150

        check()
        press(wizard, "wizard_remove_0")
        check()
        press(wizard, "wizard_remove_keep")
        press(wizard, "wizard_new")
        press(wizard, "wizard_pick_singles", values=["pengu", "s001"])
        press(wizard, "wizard_pick_hosters", values=["ElfHosted"])
        check()
        press(wizard, "wizard_next")
        press(wizard, "wizard_board_channel", values=channel(30))
        press(wizard, "wizard_next")
        check()
        press(wizard, "wizard_board_channel", values=channel(11))
        press(wizard, "wizard_next")
        press(wizard, "wizard_alerts_channel", values=channel(20))
        check()
        for _step in range(2):
            press(wizard, "wizard_next")
            check()
        press(wizard, "wizard_next")
        check()
        assert seen[-1] == "saved"
        wizard = world.wizard(settings)
        press(wizard, "wizard_edit_0")
        press(wizard, "wizard_everything")
        check()
        press(wizard, "wizard_next")
        press(wizard, "wizard_next")
        check()
        press(wizard, "wizard_cancel")
    finally:
        world.close()
