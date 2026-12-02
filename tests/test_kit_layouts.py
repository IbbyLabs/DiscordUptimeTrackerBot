"""The kit layouts: structure, accents, app emoji and the Components V2 limits."""

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import aiohttp
import discord
import pytest
from discord import app_commands, ui

from cogs.uptime import MissingManageGuild, UptimeCog, can_manage_guild
from incidents import build_page_incident_messages
from panels import build_panel_specs
from ui.kit import (
    APP_EMOJI_NAMES,
    DOWN_RED,
    PERIWINKLE,
    UP_GREEN,
    WARN_AMBER,
    EmojiKit,
    HostDetailsButton,
)
from ui.status_layout import AboutLayout, AlertLayout, HostLayout, PanelLayout, StatusLayout

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
FULL_KIT = EmojiKit({name: 1000 + i for i, name in enumerate(APP_EMOJI_NAMES)})


def _cog(kit: EmojiKit | None = None, override: str | None = None) -> UptimeCog:
    cog = UptimeCog.__new__(UptimeCog)
    cast(Any, cog).bot = SimpleNamespace(
        version="0.13.0",
        emoji_kit=kit or EmojiKit(),
        config=SimpleNamespace(
            STATUS_PAGE_URL="https://status.example",
            STATUS_EMOJI="🟣",
            STATUS_EMOJI_OVERRIDE=override,
            BRAND_NAME="Uptime Tracker",
            BRAND_NAME_OVERRIDE=None,
            REFRESH_MINUTES=2.0,
            LOCALE="",
        ),
        get_guild=lambda _id: None,
    )
    cast(Any, cog)._settings_cache = {}
    return cog


def _svc(sid, state, group="Streams", **extra):
    return {
        "id": sid, "name": sid.title(), "group": group, "url": f"https://{sid}.test/",
        "hideFromStatusPage": False, "displayState": state, "unstable": False,
        "downSince": "2026-12-02T06:00:00Z" if state == "DOWN" else None,
        "last": {"state": state, "latency": 120, "status": 502 if state == "DOWN" else 200},
        "uptimeWindows": {"h1": 99.0, "h24": 99.5, "d7": 99.9, "d30": 99.94},
        **extra,
    }


def _data(services, **extra):
    summary = {
        "up": sum(1 for s in services if s["displayState"] == "UP"),
        "down": sum(1 for s in services if s["displayState"] == "DOWN"),
        "degraded": sum(1 for s in services if s["displayState"] == "DEGRADED"),
    }
    return {"source": {"name": "Uptime Tracker"}, "summary": summary,
            "generatedAt": "2026-12-02T07:00:00Z", "services": services, **extra}


def _container(view) -> ui.Container:
    containers = [c for c in view.children if isinstance(c, ui.Container)]
    assert len(containers) == 1
    return containers[0]


def _text(view) -> str:
    return "\n".join(
        c.content for c in view.walk_children() if isinstance(c, ui.TextDisplay)
    )


def _detail_ids(view) -> list[str]:
    return [
        c.custom_id for c in view.walk_children()
        if str(getattr(c, "custom_id", None) or "").startswith("uptime_host:")
    ]


def _links(view) -> dict[str, str]:
    return {c.label: c.url for c in view.walk_children() if isinstance(c, ui.Button) and c.url}


def _within_limits(view) -> None:
    assert len(tuple(view.walk_children())) <= 40
    assert view.content_length() <= 4000
    view.to_components()


# --- emoji ---------------------------------------------------------------

def test_the_kit_keeps_only_its_own_names() -> None:
    emojis = [SimpleNamespace(name="up", id=1), SimpleNamespace(name="party", id=2)]
    kit = EmojiKit.from_emojis(emojis)
    assert kit.ids == {"up": 1}
    assert kit.inline("up") == "<:up:1>"
    assert kit.url("up") == "https://cdn.discordapp.com/emojis/1.png"
    assert "down" in kit.missing() and "up" not in kit.missing()


def test_app_emoji_is_the_default_for_every_state() -> None:
    cog = _cog(FULL_KIT)
    assert cog.get_state_emoji("UP") == "<:up:1000>"
    assert cog.get_state_emoji("DOWN") == "<:down:1001>"
    assert cog.get_state_emoji("RECOVERING") == cog.get_state_emoji("DEGRADED") == "<:warn:1002>"
    assert cog.get_state_emoji("MAINTENANCE") == "<:maint:1003>"


def test_a_chosen_healthy_emoji_still_beats_the_app_emoji() -> None:
    cog = _cog(FULL_KIT)
    assert cog.get_state_emoji("UP", "🔵") == "🔵"
    assert cog.get_state_emoji("UP", "123") == "<:emoji:123>"
    assert cog.get_state_emoji("DOWN", "🔵") == "<:down:1001>"


def test_a_missing_app_emoji_falls_back_to_the_old_unicode() -> None:
    cog = _cog()
    assert cog.get_state_emoji("UP") == "🟣"
    assert cog.get_state_emoji("DOWN") == "🔴"
    assert cog.get_state_emoji("DEGRADED") == "🟡"
    assert cog.get_state_emoji("MAINTENANCE") == "🛠️"


def test_the_guild_setting_wins_then_the_instance_then_nothing() -> None:
    async def run():
        cog = _cog(override="🟢")
        rows = {"1": {"status_emoji": "🔵"}, "2": {}}

        async def get_guild_settings(key):
            return rows[key]

        cast(Any, cog).bot.db = SimpleNamespace(get_guild_settings=get_guild_settings)
        assert await cog.guild_status_emoji("1") == "🔵"
        assert await cog.guild_status_emoji("2") == "🟢"
        cast(Any, cog).bot.config.STATUS_EMOJI_OVERRIDE = None
        cog._settings_cache.clear()
        assert await cog.guild_status_emoji("2") is None
    asyncio.run(run())


# --- board ---------------------------------------------------------------

def test_an_all_up_board_is_periwinkle_with_the_uptime_thumbnail() -> None:
    view = StatusLayout(_cog(FULL_KIT), _data([_svc("a", "UP"), _svc("b", "UP", "Debrid")]))
    container = _container(view)
    assert container.accent_colour == PERIWINKLE
    head = container.children[0]
    assert isinstance(head, ui.Section) and isinstance(head.accessory, ui.Thumbnail)
    assert head.accessory.media.url.endswith(f"/{FULL_KIT.ids['thumb_uptime']}.png")
    assert "## All systems operational" in head.children[0].content
    assert "2 services" in head.children[0].content
    assert _detail_ids(view) == []
    assert list(_links(view)) == ["Status page", "Get alerts"]
    assert "<:up:1000> **Streams** · 1 of 1 up" in _text(view)
    assert container.children[-1].content == "-# Developed by IbbyLabs · v0.13.0"
    _within_limits(view)


def test_an_outage_board_is_red_and_puts_each_broken_service_first() -> None:
    services = [_svc("rd", "DOWN", "Debrid"), _svc("tio", "DEGRADED"), _svc("ok", "UP")]
    view = StatusLayout(_cog(FULL_KIT), _data(services))
    container = _container(view)
    assert container.accent_colour == DOWN_RED
    assert "## Rd is down" in _text(view)
    assert _detail_ids(view) == ["uptime_host:rd", "uptime_host:tio"]
    body = _text(view)
    assert body.index("**Rd** · down for") < body.index("**Tio** · answering slowly") < body.index("**Streams** ·")


def test_a_degraded_board_is_amber() -> None:
    view = StatusLayout(_cog(), _data([_svc("tio", "DEGRADED"), _svc("ok", "UP")]))
    assert _container(view).accent_colour == WARN_AMBER


def test_without_app_emoji_the_headline_carries_the_state_instead() -> None:
    view = StatusLayout(_cog(), _data([_svc("a", "UP")]))
    head = _container(view).children[0]
    assert isinstance(head, ui.TextDisplay)
    assert head.content.startswith("## 🟣 All systems operational")


LONG_KIT = EmojiKit({name: 1234567890123456789 + i for i, name in enumerate(APP_EMOJI_NAMES)})
LONG_ERROR = "proxy_error: upstream closed the connection before sending a complete response body " + "x" * 16


def _mass_outage(down=100):
    """The real 108-service fixture with `down` of them failing on long errors."""
    data = json.load(open(FIXTURES / "status.json"))
    for service in data["services"][:down]:
        service["displayState"] = "DOWN"
        service["downSince"] = "2026-12-02T06:00:00Z"
        service["last"] = {**service["last"], "state": "DOWN", "error": LONG_ERROR[:100]}
    total = len(data["services"])
    data["summary"] = {"up": total - down, "down": down, "degraded": 0}
    return data


def _more_count(view) -> int:
    found = re.findall(r"(\d+) more not shown here", _text(view))
    return sum(int(n) for n in found)


def test_a_mass_outage_board_fits_and_counts_what_it_left_out() -> None:
    data = _mass_outage()
    view = StatusLayout(_cog(LONG_KIT), data)
    _within_limits(view)
    assert view.content_length() <= 3800
    assert len(_detail_ids(view)) == 5
    problems = len(_cog(LONG_KIT).problem_rows(data))
    assert problems == 100
    # The problems' own "more" line is the one above the group lines.
    above_groups = _text(view).split(" of ", 1)[0]
    shown = above_groups.count("· down for")
    more = re.findall(r"(\d+) more not shown here", above_groups)
    assert len(more) == 1
    assert shown + int(more[0]) == problems


def test_a_mass_outage_panel_fits_and_counts_what_it_left_out() -> None:
    cog = _cog(LONG_KIT)
    spec = _specs(cog, _mass_outage())["outages"]
    view = PanelLayout(cog, spec.heading, spec.lines, spec.accent, history=spec.history)
    _within_limits(view)
    assert view.content_length() <= 3800
    assert _text(view).count("· down for") + _more_count(view) == 100


def test_a_mass_outage_alert_and_filter_fit() -> None:
    cog = _cog(LONG_KIT)
    rows = [dict(_incident(f"s{i}"), error=LONG_ERROR) for i in range(100)]
    for view in _alerts(cog, {"open": rows}):
        _within_limits(view)
    _within_limits(StatusLayout(cog, _mass_outage(), states=("DOWN",)))
    _within_limits(StatusLayout(cog, _mass_outage(), group_name="Stremio"))


def test_a_details_button_is_left_off_when_its_id_would_not_fit() -> None:
    cog = _cog(FULL_KIT)
    long_id = "x" * 90
    spec = _specs(cog, _data([_svc(long_id, "DOWN"), _svc("rd", "DOWN")]))["outages"]
    view = PanelLayout(cog, spec.heading, spec.lines, spec.accent, history=spec.history)
    assert _detail_ids(view) == ["uptime_host:rd"]
    assert f"**{long_id.title()}**" in _text(view)
    (alert,) = _alerts(cog, {"open": [_incident(long_id)]})
    assert _detail_ids(alert) == []


def test_the_group_view_has_one_line_per_service_and_no_board_header() -> None:
    data = _data([_svc("a", "UP"), _svc("b", "UP")])
    view = StatusLayout(_cog(FULL_KIT), data, group_name="Streams")
    body = _text(view)
    assert body.startswith("## Streams\n-# 2 of 2 up")
    assert "**[A](https://a.test/)** · 120 ms\n-# 99.94% over 30 days" in body
    assert "Developed by" not in body and "Uptime Tracker" not in body
    _within_limits(view)


# --- host ----------------------------------------------------------------

def test_the_host_view_follows_the_state_and_keeps_its_window_buttons() -> None:
    view = HostLayout(_cog(FULL_KIT), _svc("tio", "DOWN"))
    container = _container(view)
    assert container.accent_colour == DOWN_RED
    head = container.children[0]
    assert isinstance(head, ui.Section)
    assert head.children[0].content.startswith("## Tio is down\n-# Streams · since <t:")
    assert "HTTP 502" in head.children[0].content
    labels = [c.label for c in container.walk_children() if isinstance(c, ui.Button)]
    assert labels == ["7 days", "30 days", "Recent checks", "Get alerts"]
    pressed = [c.label for c in container.walk_children() if isinstance(c, ui.Button) and c.disabled]
    assert pressed == ["30 days"]
    assert "30d **99.94%**" in _text(view)
    _within_limits(view)


# --- panels and alerts ---------------------------------------------------

def _specs(cog, data, incidents=()):
    return {s.key: s for s in build_panel_specs(cog, data, list(incidents), healthy=None)}


def test_the_outages_panel_gives_each_outage_a_details_button() -> None:
    cog = _cog(FULL_KIT)
    spec = _specs(cog, _data([_svc("rd", "DOWN"), _svc("ok", "UP")]))["outages"]
    view = PanelLayout(cog, spec.heading, spec.lines, spec.accent, history=spec.history)
    assert spec.accent == DOWN_RED
    assert spec.heading.startswith("## Active outages\n-# 1 down · checked <t:")
    assert _detail_ids(view) == ["uptime_host:rd"]
    assert list(_links(view)) == ["Status page", "Get alerts"]
    _within_limits(view)


def test_the_clear_outages_panel_is_green_and_says_so() -> None:
    spec = _specs(_cog(FULL_KIT), _data([_svc("ok", "UP")]))["outages"]
    assert spec.accent == UP_GREEN
    assert spec.lines == ["<:up:1000> Everything is responding."]


def test_the_history_panel_links_to_every_incident() -> None:
    cog = _cog(FULL_KIT)
    spec = _specs(cog, _data([_svc("ok", "UP")]))["history"]
    view = PanelLayout(cog, spec.heading, spec.lines, spec.accent, history=spec.history)
    assert _links(view) == {"All incidents": "https://status.example/incidents"}
    assert spec.heading == "## Incident history\n-# Major outages"


def _incident(rid, closed=None):
    return {"id": rid, "service_id": rid, "name": rid.title(), "group": "Streams", "state": "DOWN",
            "opened_at": "2026-12-02T06:00:00Z", "closed_at": closed, "error": "HTTP 502",
            "events": []}


def _alerts(cog, plan):
    plan = {"open": [], "close": [], "silent": [], "all_clear": False, **plan}
    return [
        AlertLayout(cog, kind, heading, lines, live_url="https://discord.com/channels/1/2/3")
        for kind, heading, lines in build_page_incident_messages(plan, None, cog.incident_markers())
    ]


def test_an_outage_alert_names_the_service_and_offers_details() -> None:
    (view,) = _alerts(_cog(FULL_KIT), {"open": [_incident("tio")]})
    container = _container(view)
    assert container.accent_colour == DOWN_RED
    assert isinstance(container.children[0], ui.Section)
    assert "## Tio is down\n-# Streams · since <t:" in _text(view)
    assert "We check every 2 minutes" in _text(view)
    assert _detail_ids(view) == ["uptime_host:tio"]
    assert list(_links(view)) == ["Status page"]
    _within_limits(view)


def test_several_outages_at_once_get_a_section_each() -> None:
    (view,) = _alerts(_cog(FULL_KIT), {"open": [_incident("a"), _incident("b")]})
    assert "## 2 services are down" in _text(view)
    assert _detail_ids(view) == ["uptime_host:a", "uptime_host:b"]


def test_a_recovery_says_how_long_and_what_with() -> None:
    (view,) = _alerts(
        _cog(FULL_KIT), {"close": [_incident("tio", "2026-12-02T06:35:00Z")], "all_clear": True}
    )
    assert _container(view).accent_colour == UP_GREEN
    body = _text(view)
    assert "## Tio is back\n-# Streams · down for 35 min, <t:" in body
    assert ":t> · was HTTP 502" in body
    assert "<:up:1000> Every service is responding again." in body
    assert _detail_ids(view) == [] and list(_links(view)) == ["Status page"]


# --- about and replies ---------------------------------------------------

def test_about_shows_the_brand_mark_and_the_four_routes() -> None:
    view = AboutLayout(_cog(FULL_KIT))
    head = _container(view).children[0]
    assert isinstance(head, ui.Section)
    assert head.accessory.media.url.endswith(f"/{FULL_KIT.ids['thumb_ibbylabs']}.png")
    assert list(_links(view)) == ["Status page", "Discord", "DM", "Ko-fi"]


def test_a_feed_error_is_an_amber_notice_with_the_status_page() -> None:
    cog = _cog(FULL_KIT)
    from i18n import translator_for
    view = cog.feed_error_notice(
        {"translate": translator_for(None), "healthy": None, "page_url": "https://guild.example"}
    )
    assert _container(view).accent_colour == WARN_AMBER
    assert _text(view).startswith("<:warn:1002> **Can’t reach the status feed right now.**")
    assert _links(view) == {"Status page": "https://guild.example"}


class _Response:
    def __init__(self):
        self.sent = []

    def is_done(self):
        return False

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)


def _interaction():
    return SimpleNamespace(
        guild_id=None, response=_Response(),
        command=SimpleNamespace(qualified_name="tracker setup"),
    )


def test_a_failed_permission_check_gets_a_real_answer() -> None:
    cog = _cog(FULL_KIT)
    interaction = _interaction()
    asyncio.run(cog.cog_app_command_error(cast(Any, interaction), MissingManageGuild()))
    (sent,) = interaction.response.sent
    assert sent["ephemeral"] is True
    body = _text(sent["view"])
    assert "You need Manage Server to do that." in body
    assert "`/tracker setup`" in body


def test_a_cooldown_says_when_to_try_again() -> None:
    cog = _cog(FULL_KIT)
    interaction = _interaction()
    cooldown = app_commands.CommandOnCooldown(app_commands.Cooldown(1, 10.0), 7.2)
    asyncio.run(cog.cog_app_command_error(cast(Any, interaction), cooldown))
    assert "Try again in 7 s." in _text(interaction.response.sent[0]["view"])


def test_only_the_manage_server_check_claims_manage_server() -> None:
    cog = _cog(FULL_KIT)
    for error in (app_commands.NoPrivateMessage(), app_commands.CheckFailure()):
        interaction = _interaction()
        asyncio.run(cog.cog_app_command_error(cast(Any, interaction), error))
        body = _text(interaction.response.sent[0]["view"])
        assert "Manage Server" not in body, error
        assert "Something went wrong." in body


def test_a_bot_missing_a_permission_says_which() -> None:
    cog = _cog(FULL_KIT)
    interaction = _interaction()
    interaction.channel_id = 5
    error = app_commands.BotMissingPermissions(["send_messages", "manage_guild"])
    asyncio.run(cog.cog_app_command_error(cast(Any, interaction), error))
    body = _text(interaction.response.sent[0]["view"])
    assert "I’m missing the Send Messages, Manage Server permissions here." in body
    assert "You need" not in body


def test_the_error_reply_survives_a_settings_failure() -> None:
    cog = _cog(FULL_KIT)

    async def broken(_guild_id):
        raise RuntimeError("database is locked")

    cast(Any, cog).guild_render_settings = broken
    interaction = _interaction()
    asyncio.run(cog.cog_app_command_error(cast(Any, interaction), MissingManageGuild()))
    assert "You need Manage Server to do that." in _text(interaction.response.sent[0]["view"])


def test_the_manage_server_check_raises_its_own_failure() -> None:
    check = can_manage_guild()(lambda: None).__discord_app_commands_checks__[0]
    member = SimpleNamespace(id=7, guild_permissions=SimpleNamespace(manage_guild=False))
    interaction = SimpleNamespace(user=member, client=SimpleNamespace(config=None))
    try:
        check(interaction)
    except MissingManageGuild:
        pass
    else:
        raise AssertionError("a member without Manage Server passed")
    member.guild_permissions.manage_guild = True
    assert check(interaction) is True


def test_a_missing_or_broken_uptime_window_shows_a_dash() -> None:
    service = _svc("tio", "UP", uptimeWindows={"h1": None, "h24": "n/a", "d7": 99.9, "d30": None})
    view = HostLayout(_cog(FULL_KIT), service)
    assert "**Uptime** · 24h — · 7d 99.90%" in _text(view)
    _within_limits(view)


def test_the_group_view_skips_an_unparsable_uptime() -> None:
    bad = _svc("a", "UP", uptimeWindows={"d30": "n/a"}, uptimePercent=None)
    lines = _cog(FULL_KIT)._detail_lines([bad], False)
    assert lines == ["<:up:1000> **[A](https://a.test/)** · 120 ms"]


def test_a_naive_timestamp_is_read_as_utc() -> None:
    from ui.host_layout import _discord_time
    assert _discord_time("2026-12-02T07:00:00") == "<t:1796194800:R>"
    assert _discord_time("not a time") == "—"


def test_a_details_button_survives_a_restart() -> None:
    button = HostDetailsButton("torrentio", "Details")
    match = re.fullmatch(HostDetailsButton.__discord_ui_compiled_template__, button.custom_id)
    assert match and match["service_id"] == "torrentio"
    rebuilt = asyncio.run(
        HostDetailsButton.from_custom_id(cast(Any, None), button.item, match)
    )
    assert rebuilt.service_id == "torrentio" and rebuilt.item.label == "Details"


def test_the_live_fixture_renders_every_surface_inside_the_limits() -> None:
    cog = _cog(FULL_KIT)
    data = json.load(open(FIXTURES / "status.json"))
    _within_limits(StatusLayout(cog, data))
    for name in cog.group_services(data):
        _within_limits(StatusLayout(cog, data, group_name=name))
    for spec in build_panel_specs(cog, data, []):
        _within_limits(PanelLayout(cog, spec.heading, spec.lines, spec.accent, history=spec.history))


# --- webhooks ------------------------------------------------------------

# Subscriber webhooks and their verification payloads belong to the status
# Worker, whose subscribers parse them. The bot sends none, so nothing in this
# redesign can change one; a webhook send appearing here is a deliberate change.
def test_the_bot_sends_no_webhook_payloads() -> None:
    shipped = [
        p for p in ROOT.rglob("*.py")
        if not {"tests", "scripts", ".venv"} & set(p.relative_to(ROOT).parts)
    ]
    assert shipped
    pattern = re.compile(r"discord\.Webhook|SyncWebhook|/webhooks/|webhook", re.I)
    offenders = [str(p.relative_to(ROOT)) for p in shipped if pattern.search(p.read_text())]
    assert not offenders, offenders


# --- details, startup and settings ----------------------------------------

class _Deferred(_Response):
    def __init__(self):
        super().__init__()
        self.done = False

    def is_done(self):
        return self.done

    async def defer(self, **_kwargs):
        self.done = True


def _detail_interaction():
    followups = []

    async def send(**kwargs):
        followups.append(kwargs)

    interaction = SimpleNamespace(
        guild_id=None, response=_Deferred(), followup=SimpleNamespace(send=send)
    )
    return interaction, followups


def _open(cog, service_id, status):
    async def no_detail(_service_id):
        return None

    async def status_data():
        return status

    cast(Any, cog).fetch_service_detail = no_detail
    cast(Any, cog)._status_data = status_data
    interaction, followups = _detail_interaction()
    asyncio.run(cog.open_host_detail(cast(Any, interaction), service_id))
    (sent,) = followups
    return _text(sent["view"])


def test_a_details_button_for_a_vanished_service_says_so() -> None:
    body = _open(_cog(FULL_KIT), "gone", _data([_svc("ok", "UP")]))
    assert "Couldn’t find that service." in body
    assert "status feed" not in body


def test_a_details_button_with_no_feed_says_the_feed_is_down() -> None:
    assert "Can’t reach the status feed" in _open(_cog(FULL_KIT), "gone", None)


def test_a_details_button_answers_when_the_tracker_is_not_loaded() -> None:
    interaction = _interaction()
    interaction.client = SimpleNamespace(get_cog=lambda _name: None)
    asyncio.run(HostDetailsButton("tio", "Details").callback(cast(Any, interaction)))
    (sent,) = interaction.response.sent
    assert sent["ephemeral"] is True
    assert "Something went wrong." in _text(sent["view"])


@pytest.mark.parametrize(
    "error",
    [
        aiohttp.ClientConnectionError("reset"),
        asyncio.TimeoutError(),
        discord.ClientException("no application id"),
    ],
)
def test_emoji_loading_never_stops_startup(error) -> None:
    import bot as bot_module

    async def fail():
        raise error

    fake = SimpleNamespace(fetch_application_emojis=fail, emoji_kit=EmojiKit())
    asyncio.run(bot_module.DiscordUptimeTrackerBot.load_app_emoji(cast(Any, fake)))
    assert fake.emoji_kit.ids == {}


def test_clearing_a_setting_reports_the_real_default() -> None:
    cog = _cog(FULL_KIT)
    from i18n import translator_for
    _ = translator_for(None)
    assert cog._default_setting_text("status_emoji", _) == "<:up:1000>"
    assert cog._default_setting_text("locale", _) == "follows the server"
    assert cog._default_setting_text("status_page_url", _) == "status.example"


def test_tracker_set_with_no_value_names_the_effective_default() -> None:
    cog = _cog(FULL_KIT)
    cleared = []

    async def set_guild_setting(guild_id, field, value):
        cleared.append((guild_id, field, value))

    async def get_guild_settings(_key):
        return {}

    cast(Any, cog).bot.db = SimpleNamespace(
        set_guild_setting=set_guild_setting, get_guild_settings=get_guild_settings
    )
    interaction = _interaction()
    interaction.guild_id = 1
    interaction.guild = object()
    field = app_commands.Choice(name="Status emoji", value="status_emoji")
    asyncio.run(UptimeCog.set_setting.callback(cog, cast(Any, interaction), field, None))
    assert cleared == [("1", "status_emoji", None)]
    assert "Status emoji is back to the default: <:up:1000>" in _text(
        interaction.response.sent[0]["view"]
    )


def test_the_host_view_shows_both_an_error_and_a_degraded_reason() -> None:
    service = _svc("tio", "DEGRADED")
    service["last"].update(error="timeout", degradedReason="High latency detected")
    head = _container(HostLayout(_cog(FULL_KIT), service)).children[0]
    small = head.children[0].content.split("\n-# ", 1)[1]
    assert small.endswith("· Didn’t answer in time · High latency detected")


def test_a_huge_note_leaves_the_maintenance_rows_and_counts_only_services() -> None:
    cog = _cog(LONG_KIT)
    services = [
        _svc(f"m{i}", "MAINTENANCE", maintenance={"reason": "Scheduled work " + "r" * 60})
        for i in range(15)
    ]
    data = _data(services, bulletin={"active": True, "title": "Notice", "message": "x " * 2000})
    spec = _specs(cog, data)["known_issues"]
    view = PanelLayout(cog, spec.heading, spec.lines, spec.accent, note=spec.note)
    _within_limits(view)
    body = _text(view)
    assert "**Notice**" in body and "x x" in body
    shown = body.count("· in maintenance")
    more = sum(int(n) for n in re.findall(r"(\d+) more not shown here", body))
    assert shown + more == 15
    assert shown > 0


class _Done(_Response):
    def is_done(self):
        return True

    async def defer(self, **_kwargs):
        return None


def test_the_group_select_answers_when_settings_fail() -> None:
    from ui.status_layout import GroupSelect

    cog = _cog(FULL_KIT)
    data = _data([_svc("a", "UP")])
    cast(Any, cog).last_status = data

    async def broken(_guild_id):
        raise RuntimeError("database is locked")

    cast(Any, cog).guild_render_settings = broken
    select = GroupSelect(cog, data, None)
    cast(Any, select)._values = ["Streams"]
    interaction = _interaction()
    asyncio.run(select.callback(cast(Any, interaction)))
    (sent,) = interaction.response.sent
    assert "## Streams" in _text(sent["view"])


def test_a_window_button_answers_when_settings_fail() -> None:
    from ui.host_layout import WindowButton

    cog = _cog(FULL_KIT)

    async def broken(_guild_id):
        raise RuntimeError("database is locked")

    async def detail(_service_id):
        return _svc("tio", "UP")

    cast(Any, cog).guild_render_settings = broken
    cast(Any, cog).fetch_service_detail = detail
    host = HostLayout(cog, _svc("tio", "UP"))
    button = next(c for c in host.walk_children() if isinstance(c, WindowButton) and c.window == "d7")
    edited = []

    async def edit_original_response(**kwargs):
        edited.append(kwargs)

    interaction = SimpleNamespace(
        guild_id=1, response=_Done(), edit_original_response=edit_original_response
    )
    asyncio.run(button.callback(cast(Any, interaction)))
    (sent,) = edited
    assert "## Tio is up" in _text(sent["view"])
