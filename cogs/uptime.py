import asyncio
import difflib
import logging
import time
from urllib.parse import urlparse
from datetime import datetime
from typing import TYPE_CHECKING, Any, Awaitable, Callable, NamedTuple

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks


if TYPE_CHECKING:
    from bot import DiscordUptimeTrackerBot

import channel_access
import scopes
import status_api
from panels import build_panel_specs
from i18n import Translator, has_catalogue, translator_for

_L = app_commands.locale_str
from incidents import (
    alertable_rows,
    build_page_incident_messages,
    filter_alert_plan,
    filter_alert_plan_to_scope,
    format_page_incidents,
    incident_history_note,
    plan_page_incident_alerts,
    visible_service_keys,
)
import setups
from tracker_db import GUILD_SETTING_FIELDS

from ui.kit import (
    BULLETIN_MARK,
    FALLBACK_EMOJI,
    STATE_EMOJI_NAMES,
    DetailRow,
    HostDetailsButton,
    NoticeLayout,
    default_settings,
    duration_text,
    kit_for,
    percent_value,
    plain_cause,
    safe_cut,
    seconds_between,
)
from ui.status_layout import (
    AboutLayout,
    AlertLayout,
    HostLayout,
    IncidentHistoryLayout,
    PanelLayout,
    StatusLayout,
    _state_word,
)
from ui.setup_wizard import SetupWizard

log = logging.getLogger("uptimebot.cogs.uptime")

MAX_SINGLE_SERVICE_SETUPS = scopes.MAX_SCOPED_SETUPS

# How far back to look for the pin notice. Discord posts it immediately after
# the pin, so anything beyond the newest few messages is a different pin.
PIN_NOTICE_SEARCH_LIMIT = 5
# How long a channel that refused a pin is left alone before the bot tries again.
PIN_REFUSED_BACKOFF_SECONDS = 6 * 60 * 60
POST_REFUSED_BACKOFF_SECONDS = 60 * 60
# How many more times a setup is sent an alert it missed, once a cycle.
MISSED_ALERT_TRIES = 30
SEND_ERRORS = (discord.HTTPException, aiohttp.ClientError, asyncio.TimeoutError, OSError)
PANEL_KEYS = ("outages", "known_issues", "history")
# The words the page prints when nothing is impacted.
ALL_CLEAR = "All Systems Operational"
# Pinned panels sit at the top of the channel rather than scrolling away.
PINNED_PANELS = PANEL_KEYS

# Per-guild field -> the config attribute it inherits from when unset.
_SETTING_DEFAULTS = {
    "status_emoji": "STATUS_EMOJI",
    "status_page_url": "STATUS_PAGE_URL",
    "locale": "LOCALE",
}

def N_(message: str) -> str:
    """Marks a string for extraction. The translation happens at the use site."""
    return message


_SETTING_LABELS = {
    # TRANSLATORS: Setting label. The emoji shown beside a healthy service.
    "status_emoji": N_("Status emoji"),
    # TRANSLATORS: Setting label. The web address of the status page this board reads.
    "status_page_url": N_("Status page URL"),
    # TRANSLATORS: Setting label. Which language this server's board is written in.
    "locale": N_("Language"),
}

# The group a service falls into when the page publishes none. This value is a
# dict key as well as a heading, so it is translated where it is shown.
# TRANSLATORS: The group a service falls into when the status page names none.
DEFAULT_GROUP = N_("Other")

# How a stored board or alert filter names what it follows.
GROUP_PREFIX = "group:"
HOST_PREFIX = "host:"
AUTOCOMPLETE_LIMIT = 25
CHOICE_LIMIT = 100
SUGGESTION_CUTOFF = 0.6


class BoardTarget(NamedTuple):
    """What a single-service board or alert channel follows: its stored key and name."""

    key: str
    name: str


def validate_guild_setting(
    field: str, value: str, translate: "Translator | None" = None
) -> tuple[str | None, str | None]:
    """Returns (cleaned, error). A bad URL would break every embed for the guild."""
    _ = translate or translator_for(None)
    value = value.strip()
    if field == "status_page_url":
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return None, _(
                "That is not a valid URL. It needs to start with http:// or https://."
            )
        if len(value) > 500:
            return None, _("That URL is too long.")
        return value, None
    if field == "status_emoji":
        if len(value) > 64:
            return None, _("That emoji is too long.")
        return value, None
    if field == "locale":
        # A tag Discord names, or one we hold a catalogue for. Discord's list
        # omits languages we translate into, such as European Portuguese.
        if not value:
            return "", None
        known = {str(locale.value) for locale in discord.Locale}
        if value not in known and not has_catalogue(value):
            # TRANSLATORS: Error reply. {value} is the tag someone typed.
            return None, _("{value} is not a language this bot can render.").format(
                value=value
            )
        return value, None
    # TRANSLATORS: Error reply. {field} is the name someone typed, not a translated word.
    return None, _("Unknown setting: {field}").format(field=field)

StatusData = dict[str, Any]
StatusSender = Callable[[discord.ui.LayoutView], Awaitable[object]]
ErrorSender = Callable[[discord.ui.LayoutView], Awaitable[object]]
StatusViewSender = Callable[[discord.Embed, discord.ui.View], Awaitable[object]]
def _discord_relative(iso: str) -> str:
    """An ISO timestamp as Discord's relative stamp, or the raw text.

    Discord renders the reader's own timezone, which a preformatted string
    cannot do.
    """

    try:
        moment = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return iso
    return f"<t:{int(moment.timestamp())}:R>"


TRACKER_CHANNEL_TYPES = (
    discord.TextChannel,
    discord.Thread,
    discord.VoiceChannel,
)


AlertChange = dict[str, str | int | float]

# How much of an operator's note the board shows, and of the services line under it.
BULLETIN_BOARD_CHARS = 500
BULLETIN_TITLE_CHARS = 200
BULLETIN_AFFECTS_CHARS = 300
AFFECTS_NAMES_SHOWN = 5
# Name lengths tried, longest first, until the services line fits its cap.
AFFECTS_NAME_WIDTHS = (100, 48, 32, 20, 12)

def is_bot_owner():
    def predicate(interaction: discord.Interaction) -> bool:
        config = getattr(interaction.client, "config", None)
        if not config or getattr(config, "BOT_OWNER_ID", None) is None:
            return False
        return interaction.user.id == config.BOT_OWNER_ID

    return app_commands.check(predicate)



def _parse_iso(value: object) -> datetime | None:
    """An ISO timestamp from the status payload, or None when it is absent or malformed."""

    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

class MissingManageGuild(app_commands.CheckFailure):
    """Raised by can_manage_guild, so the reply can name the permission."""


def can_manage_guild():
    """Whoever administers this server, plus the instance owner.

    Every `/tracker` command configures one guild, so gating them on a single
    BOT_OWNER_ID locks out every server but the operator's. The owner stays
    permitted so a self-hosted single-guild install behaves as it did.
    """

    def predicate(interaction: discord.Interaction) -> bool:
        if may_manage_guild(interaction):
            return True
        raise MissingManageGuild()

    return app_commands.check(predicate)


def may_manage_guild(interaction: discord.Interaction) -> bool:
    """Manage Server, or the instance owner. Shared by the command check and the wizard."""

    config = getattr(interaction.client, "config", None)
    owner_id = getattr(config, "BOT_OWNER_ID", None) if config else None
    if owner_id is not None and interaction.user.id == owner_id:
        return True
    perms = getattr(interaction.user, "guild_permissions", None)
    return bool(perms and perms.manage_guild)


def _permission_name(permission: str) -> str:
    """Discord's display name for a permission flag, such as Manage Server."""
    words = permission.replace("guild", "server").replace("_", " ")
    return words.title()


class UptimeCog(commands.Cog):
    # default_permissions tells Discord the requirement, so a member without it
    # is not offered these at all. It does not replace can_manage_guild(): an
    # admin can override the default in Integrations, and the check is what
    # holds the line when they do.
    tracker = app_commands.Group(
        name="tracker",
        description=_L("Manage uptime tracker messages"),
        default_permissions=discord.Permissions(manage_guild=True),
        guild_only=True,
    )

    def __init__(self, bot: "DiscordUptimeTrackerBot") -> None:
        self.bot = bot
        self.status_api_url = bot.config.STATUS_API_URL
        # Last successful cycle. Read paths serve this rather than fetching, so
        # command traffic does not reach the status API at all.
        self.last_status: StatusData | None = None
        self._settings_cache: dict[str, dict[str, Any]] = {}
        # Two cycles at once would both announce the same outage.
        self._cycle_lock = asyncio.Lock()
        # Boards already warned about as following a service the page dropped.
        self._missing_boards: set[tuple[str, str]] = set()

    async def guild_setting(self, guild_id: int | str | None, field: str) -> Any:
        """A guild's override for `field`, or the instance default.

        A guild with no row, or a NULL column, inherits. That keeps an
        untouched install behaving exactly as it does today.
        """
        default = getattr(self.bot.config, _SETTING_DEFAULTS[field])
        if guild_id is None:
            return default
        key = str(guild_id)
        row = self._settings_cache.get(key)
        if row is None:
            row = await self.bot.db.get_guild_settings(key) or {}
            self._settings_cache[key] = row
        value = row.get(field)
        return default if value is None else value

    async def guild_render_settings(self, guild_id: int | str | None) -> dict[str, Any]:
        """Every per-guild value the embed builders take, as keyword arguments.

        Call sites spread `**` this rather than naming each setting, so adding
        one reaches every render without touching them.
        """
        return {
            "healthy": await self.guild_status_emoji(guild_id),
            "page_url": await self.guild_setting(guild_id, "status_page_url"),
            "translate": translator_for(await self.guild_locale(guild_id)),
        }

    async def guild_status_emoji(self, guild_id: int | str | None) -> str | None:
        """The healthy emoji someone chose, for this guild or the instance.

        None means nobody chose one, and the kit's app emoji is drawn instead.
        """

        override = getattr(self.bot.config, "STATUS_EMOJI_OVERRIDE", None)
        if guild_id is None:
            return override
        key = str(guild_id)
        row = self._settings_cache.get(key)
        if row is None:
            row = await self.bot.db.get_guild_settings(key) or {}
            self._settings_cache[key] = row
        return row.get("status_emoji") or override

    async def guild_translator(self, guild_id: int | str | None) -> Translator:
        """The translator for a guild, for call sites that render no settings."""
        return translator_for(await self.guild_locale(guild_id))

    async def guild_locale(self, guild_id: int | str | None) -> str | None:
        """The language to render a guild's messages in.

        An explicit setting wins, then the guild's own Discord language. None
        means the English in the source.
        """

        chosen = await self.guild_setting(guild_id, "locale")
        if chosen:
            return str(chosen)
        if guild_id is None:
            return None
        guild = self.bot.get_guild(int(guild_id))
        preferred = getattr(guild, "preferred_locale", None)
        return str(preferred) if preferred else None

    def invalidate_guild_settings(self, guild_id: int | str) -> None:
        self._settings_cache.pop(str(guild_id), None)

    async def cog_load(self) -> None:
        # Details buttons carry the service in their custom id, so a board or
        # alert posted before a restart still answers.
        self.bot.add_dynamic_items(HostDetailsButton)
        self.refresh_status_task.change_interval(minutes=self.bot.config.REFRESH_MINUTES)
        self.refresh_status_task.start()
        data = await self.fetch_status()
        if data:
            self.last_status = data
            try:
                self.bot.add_view(
                    StatusLayout(self, data, **await self.guild_render_settings(None))
                )
            except Exception:
                log.exception("Failed to register the status board view at startup")

    async def cog_unload(self) -> None:
        self.refresh_status_task.cancel()

    @tasks.loop(minutes=10.0)
    async def refresh_status_task(self) -> None:
        await self.bot.wait_until_ready()
        # tasks.Loop stops for good on any exception it does not retry itself.
        try:
            await self.run_status_cycle()
        except Exception:
            log.exception("Status cycle failed; the next one runs on schedule")

    async def run_status_cycle(self) -> tuple[int, int]:
        async with self._cycle_lock:
            return await self._run_status_cycle()

    async def _run_status_cycle(self) -> tuple[int, int]:
        data = await self.fetch_status()
        if not data:
            return 0, 0
        self.last_status = data
        # The same payload the board renders, rather than a second fetch.
        await self.bot.set_status_presence(*self._summary_counts(data))
        alerts_sent = await self.process_status_alerts(data)
        updated = await self.update_tracked_messages(data)
        await self.sync_alert_panels(data)
        return updated, alerts_sent

    async def sync_alert_panels(self, data: StatusData) -> None:
        """Keep the three panels current in every guild's server-wide alert channel.

        Rendered from the page rather than from anything this bot accumulated,
        so they are right on the first cycle including outages that started
        before it did.
        """

        if self.bot.db is None:
            return
        channels = await self.bot.db.list_alert_channels()
        if not channels:
            return

        incidents = await self.fetch_incidents()

        for item in channels:
            # A channel set up for one service gets its alert posts and nothing else.
            if item.get("service"):
                continue
            guild_id = str(item.get("guild_id"))
            channel = await self.resolve_tracker_channel(int(item["channel_id"]))
            if channel is None:
                continue
            settings = await self.guild_render_settings(guild_id)
            specs = build_panel_specs(
                self, data, incidents, settings.get("translate"), settings.get("healthy")
            )
            for spec in specs:
                await self.sync_panel(
                    guild_id,
                    spec.key,
                    channel,
                    PanelLayout(
                        self,
                        spec.heading,
                        spec.lines,
                        spec.accent,
                        history=spec.history,
                        note=spec.note,
                        **settings,
                    ),
                )
            # A conditional panel goes when its condition does, rather than
            # sitting pinned with nothing in it.
            rendered = {spec.key for spec in specs}
            for panel in PANEL_KEYS:
                if panel not in rendered:
                    await self.remove_panel(guild_id, panel)

    async def fetch_status(self) -> StatusData | None:
        return await status_api.fetch_status(self.status_api_url)

    async def fetch_incidents(self, *, major_only: bool = True) -> list[dict[str, Any]]:
        return await status_api.fetch_incidents(
            self.bot.config.INCIDENTS_API_URL, major_only=major_only
        )
    async def fetch_service_detail(
        self,
        service_id: str,
        *,
        history: bool = True,
        timeline: bool = True,
        history_limit: int = 12,
    ) -> StatusData | None:
        """One service, with its check history and long-range buckets.

        The timeline is only computed for a single-service request, and both
        extras are off unless asked for, so `serviceId` is not optional here.
        """
        params = {"serviceId": service_id}
        if history:
            params["includeHistory"] = "1"
            params["historyLimit"] = str(history_limit)
        if timeline:
            params["includeTimeline"] = "1"
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    self.status_api_url,
                    params=params,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as response:
                    if response.status != 200:
                        log.error(
                            "Failed to fetch detail for service %s: HTTP %s",
                            service_id,
                            response.status,
                        )
                        return None
                    payload = await response.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            log.error("Error fetching detail for service %s: %s", service_id, exc)
            return None
        services = payload.get("services") if isinstance(payload, dict) else None
        if not services:
            log.warning("No service returned for id %s", service_id)
            return None
        return services[0]

    def find_service(self, data: StatusData, needle: str) -> StatusData | None:
        needle = needle.strip().casefold()
        for service in self.visible_services(data):
            if needle in (str(service.get("id") or "").casefold(), str(service.get("name") or "").casefold()):
                return service
        return None

    def tracker_name(self, data: StatusData) -> str:
        """What to call the board.

        An operator who sets BRAND_NAME means it, so it outranks the status
        API's own name; an install that sets nothing takes the API's.
        """

        override = self.bot.config.BRAND_NAME_OVERRIDE
        if override:
            return str(override)
        source_name = str(data.get("source", {}).get("name") or "").strip()
        return source_name or self.bot.config.BRAND_NAME

    def bulletin(self, data: StatusData) -> dict[str, Any] | None:
        """The operator's own announcement, if one is set.

        Written by hand on the status page for the things a red dot cannot say
        — a service discontinued, a provider changing terms — so it goes above
        everything the board derives.
        """

        bulletin = data.get("bulletin")
        if not isinstance(bulletin, dict) or bulletin.get("active") is not True:
            return None
        if not str(bulletin.get("message") or "").strip():
            return None
        return bulletin

    def bulletin_lines(
        self, bulletin: dict[str, Any], translate: "Translator | None" = None
    ) -> list[str]:
        """The announcement as the Known issues panel shows it."""
        _ = translate or translator_for(None)
        title = safe_cut(str(bulletin.get("title") or "").strip(), BULLETIN_TITLE_CHARS)
        message = safe_cut(str(bulletin.get("message") or "").strip(), BULLETIN_BOARD_CHARS)
        # TRANSLATORS: Heading of an operator's announcement that carries no title of its own.
        head = f"{BULLETIN_MARK} **{title}**" if title else f"{BULLETIN_MARK} **{_('Notice')}**"
        lines = [head, message]

        small = []
        affects = self.affects_text(bulletin, _)
        if affects:
            small.append(affects)

        updated = str(bulletin.get("updatedAt") or "")
        if updated:
            # TRANSLATORS: Small print under an announcement. {when} renders as "3 minutes ago".
            small.append(_("updated {when}").format(when=_discord_relative(updated)))
        if small:
            text = " · ".join(small)
            lines.append("-# " + text[:1].upper() + text[1:])
        return lines

    def affects_text(
        self,
        bulletin: dict[str, Any],
        translate: "Translator | None" = None,
        limit: int = BULLETIN_AFFECTS_CHARS,
    ) -> str:
        """The services an announcement concerns, or "" when it names none.

        Names are shortened, then fewer are listed, until the line fits `limit`;
        the count of the rest is never cut.
        """
        _ = translate or translator_for(None)
        affected = bulletin.get("affectedServices")
        names = [
            str(item.get("name") or item.get("id") or "").strip()
            for item in affected if isinstance(item, dict)
        ] if isinstance(affected, list) else []
        names = [name for name in names if name]
        if not names:
            return ""
        text = ""
        for listed in range(min(len(names), AFFECTS_NAMES_SHOWN), 0, -1):
            for width in AFFECTS_NAME_WIDTHS:
                text = self._affects_line(names, listed, width, _)
                if len(text) <= limit:
                    return text
        return text

    @staticmethod
    def _affects_line(names: list[str], listed: int, width: int, translate: Translator) -> str:
        _ = translate
        shown = ", ".join(
            name if len(name) <= width else name[: width - 1] + "…" for name in names[:listed]
        )
        extra = len(names) - listed
        if extra > 0:
            # TRANSLATORS: Line under an announcement. {names} is a comma-separated list of
            # service names.
            return _.ngettext(
                "Affects {names} and {n} more",
                "Affects {names} and {n} more",
                extra,
            ).format(names=shown, n=extra)
        # TRANSLATORS: Line under an announcement listing the services it concerns.
        return _("Affects {names}").format(names=shown)

    def board_bulletin_text(
        self,
        bulletin: dict[str, Any],
        translate: "Translator | None" = None,
        limit: int = BULLETIN_BOARD_CHARS,
    ) -> str:
        """The announcement as the board shows it: a note from the operator.

        The note is cut to `limit`; the services line after it is kept.
        """
        _ = translate or translator_for(None)
        # TRANSLATORS: Label on an operator's announcement. {brand} is a company name.
        head = f"{BULLETIN_MARK} **" + _("From {brand}").format(brand="IbbyLabs") + "**"
        updated = str(bulletin.get("updatedAt") or "")
        if updated:
            head += f" · {_discord_relative(updated)}"
        title = str(bulletin.get("title") or "").strip()
        message = str(bulletin.get("message") or "").strip()
        note = "\n".join(part for part in (head, f"**{title}**" if title else "", message) if part)
        note = safe_cut(note, limit)
        affects = self.affects_text(bulletin, _)
        return f"{note}\n-# {affects}" if affects else note

    def known_issues(self, data: StatusData) -> list[StatusData]:
        """Services deliberately taken offline, with the reason given.

        Maintenance is how an operator says *why* something is down. Every other
        surface shows a red dot; this is the only place the reason reaches
        anyone.
        """

        return [
            service for service in self.visible_services(data)
            if isinstance(service.get("maintenance"), dict)
        ]

    def known_issue_line(
        self, service: StatusData, translate: "Translator | None" = None
    ) -> str:
        _ = translate or translator_for(None)
        # TRANSLATORS: Stands in for a service the status page gave no name for.
        name = str(service.get("name") or _("Unknown Service"))
        maintenance = service.get("maintenance") or {}
        reason = str(
            maintenance.get("reason")
            or maintenance.get("title")
            or maintenance.get("message")
            # TRANSLATORS: Stands in where the status page offered no explanation for planned
            # work.
            or _("No reason given")
        ).strip()
        started = str(maintenance.get("startedAt") or maintenance.get("changedAt") or "")
        if started:
            # TRANSLATORS: Tail of a line naming a service: "SIMKL · in maintenance since 14:02".
            state = _("in maintenance since {when}").format(when=_discord_relative(started))
        else:
            # TRANSLATORS: Tail of a line naming a service: "SIMKL · in maintenance".
            state = _("in maintenance")
        return f"{self.get_state_emoji('MAINTENANCE')} **{name}** · {state}\n-# {reason}"

    def unstable_count(self, data: StatusData) -> int:
        """Services that are answering but still under a recovery hold.

        Not in the payload summary, which carries up, down, degraded, unknown
        and maintenance, so it is counted from the per-service flag.
        """

        return sum(1 for service in self.visible_services(data) if self.is_unstable(service))

    def headline_counts(self, data: StatusData) -> tuple[int, int, int, int]:
        """Up, down, degraded and unstable, as four counts that add up.

        Unstable is drawn from the up services, so each service is counted once.
        """

        up, down, degraded = self._summary_counts(data)
        unstable = self.unstable_count(data)
        return max(up - unstable, 0), max(down, 0), max(degraded, 0), unstable

    def is_unstable(self, service: StatusData) -> bool:
        return status_api.service_unstable(service)

    def active_outages(self, data: StatusData) -> list[StatusData]:
        """Services the payload currently reports as not responding.

        Read from the payload rather than the incident tables, so the panel is
        right on the first refresh after a restart and cannot drift from what
        the status page says.
        """

        down = [
            service
            for service in self.visible_services(data)
            if status_api.service_state(service) == "DOWN"
        ]
        # Longest outage first: the one that has been broken longest is the one
        # someone is most likely asking about.
        return sorted(down, key=lambda s: str(s.get("downSince") or "9999"))

    def outage_line(
        self,
        service: StatusData,
        translate: "Translator | None" = None,
        healthy: str | None = None,
    ) -> str:
        """One broken service: what it is doing, for how long, and why."""
        _ = translate or translator_for(None)
        name = str(service.get("name") or _("Unknown Service"))
        group = self.display_group(str(service.get("group") or DEFAULT_GROUP), _)
        last = service.get("last") or {}
        since = str(service.get("downSince") or "")
        seconds = seconds_between(since) if since else None
        if status_api.service_recovering(service):
            moment = _parse_iso(last.get("respondingSince"))
            if moment is not None:
                # TRANSLATORS: A held service that answered again, and since when: "responding
                # since 00:20". {time} renders in the reader's own clock.
                held = _("responding since {time}").format(time=f"<t:{int(moment.timestamp())}:t>")
            else:
                # TRANSLATORS: A service that answered again and is being watched before it
                # counts as up.
                held = _("answering again, held until stable")
            detail = [group, held]
            if seconds is not None:
                # TRANSLATORS: How long a recovering service had been down.
                detail.append(_("was down {duration}").format(duration=duration_text(seconds, _)))
            return (
                f"{self.get_state_emoji('RECOVERING', healthy)} **{name}** · "
                # TRANSLATORS: Tail of a line naming a service that is answering again.
                + _("recovering")
                + "\n-# " + " · ".join(detail)
            )
        if seconds is not None:
            # TRANSLATORS: Tail of a line naming a service: "Torrentio · down for 35 min".
            state = _("down for {duration}").format(duration=duration_text(seconds, _))
        else:
            # TRANSLATORS: Tail of a line naming a service that is not answering.
            state = _("down")
        cause = plain_cause(last.get("error"), _)
        if not cause and last.get("status"):
            cause = _("HTTP {status}").format(status=last["status"])
        detail = " · ".join(part for part in (group, cause) if part)
        return f"{self.get_state_emoji('DOWN', healthy)} **{name}** · {state}\n-# {detail}"

    def degraded_line(
        self,
        service: StatusData,
        translate: "Translator | None" = None,
        healthy: str | None = None,
    ) -> str:
        _ = translate or translator_for(None)
        name = str(service.get("name") or _("Unknown Service"))
        group = self.display_group(str(service.get("group") or DEFAULT_GROUP), _)
        last = service.get("last") or {}
        since = str(service.get("lastStateChangeAt") or "")
        seconds = seconds_between(since) if since else None
        kind = status_api.degraded_kind(service)
        duration = duration_text(seconds, _) if seconds is not None else None
        if kind == "unanswered":
            # TRANSLATORS: Tail of a line naming a service whose latest check got no answer.
            state = _("didn't answer its latest check")
        elif kind == "trouble":
            state = (
                # TRANSLATORS: Tail of a line naming a service: "Torrentio · having trouble for 58
                # min". The reason is shown in the service's own view, not here.
                _("having trouble for {duration}").format(duration=duration) if duration
                # TRANSLATORS: Tail of a line naming a service that is working, but not properly.
                else _("having trouble")
            )
        elif kind == "quiet":
            state = (
                # TRANSLATORS: Tail of a line naming a service: "Letterboxd · a little slow for 12
                # min". Slower than usual, not enough to count as a problem.
                _("a little slow for {duration}").format(duration=duration) if duration
                # TRANSLATORS: Tail of a line naming a service that is slower than usual, not enough to
                # count as a problem.
                else _("a little slow")
            )
        else:
            state = (
                # TRANSLATORS: Tail of a line naming a service: "Letterboxd · answering slowly for 58
                # min".
                _("answering slowly for {duration}").format(duration=duration) if duration
                # TRANSLATORS: Tail of a line naming a service that answers, but slowly.
                else _("answering slowly")
            )
        # Reasons stay in the service's own view; the summary line names the group only.
        return f"{self.get_state_emoji('DEGRADED', healthy)} **{name}** · {state}\n-# {group}"

    def outage_row(
        self,
        service: StatusData,
        healthy: str | None = None,
        translate: "Translator | None" = None,
    ) -> DetailRow:
        return DetailRow(
            self.outage_line(service, translate, healthy), str(service.get("id") or "")
        )

    def problem_rows(
        self,
        data: StatusData,
        healthy: str | None = None,
        translate: "Translator | None" = None,
    ) -> list[DetailRow]:
        """What is broken, worst first: down, then recovering, then slow."""
        outages = self.active_outages(data)
        recovering = [s for s in outages if status_api.service_recovering(s)]
        down = [s for s in outages if not status_api.service_recovering(s)]
        rows = [self.outage_row(s, healthy, translate) for s in (*down, *recovering)]
        named = {id(s) for s in outages}
        for service in self.visible_services(data):
            if id(service) in named or status_api.display_state(service) != "DEGRADED":
                continue
            rows.append(DetailRow(
                self.degraded_line(service, translate, healthy), str(service.get("id") or "")
            ))
        return rows

    def recovering_services(self, data: StatusData) -> list[StatusData]:
        return [s for s in self.active_outages(data) if status_api.service_recovering(s)]

    def visible_services(self, data: StatusData) -> list[StatusData]:
        services = data.get("services", [])
        return [service for service in services if not service.get("hideFromStatusPage")]

    def display_group(
        self, name: str, translate: "Translator | None" = None
    ) -> str:
        """A group name as a reader sees it. The key it is grouped under stays English."""

        _ = translate or translator_for(None)
        return _(DEFAULT_GROUP) if name == DEFAULT_GROUP else name

    def group_services(self, data: StatusData) -> dict[str, list[StatusData]]:
        groups: dict[str, list[StatusData]] = {}
        for service in self.visible_services(data):
            group_name = str(service.get("group") or DEFAULT_GROUP)
            groups.setdefault(group_name, []).append(service)
        # The page publishes the order sections appear in. Without it the board
        # shows them in whatever order the services arrived.
        order = {
            str(group.get("name")): group.get("order")
            for group in status_api.published_groups(data)
            if isinstance(group.get("order"), int)
        }
        if not order:
            return groups
        return {
            name: groups[name]
            for name in sorted(groups, key=lambda n: (order.get(n, 10_000), n))
        }

    def published_group_state(self, data: StatusData, name: str) -> str | None:
        """The state the page gives a group, or None when it publishes none."""

        for group in status_api.published_groups(data):
            if str(group.get("name")) == name:
                state = str(group.get("state") or "").upper()
                return state or None
        return None

    def get_state_emoji(self, state: str, healthy: str | None = None) -> str:
        """A chosen healthy emoji wins, then the kit's app emoji, then unicode."""
        state = str(state).upper()
        if state not in FALLBACK_EMOJI:
            if healthy:
                return f"<:emoji:{healthy}>" if healthy.isdigit() else healthy
            state = "UP"
        drawn = kit_for(getattr(self, "bot", None)).inline(STATE_EMOJI_NAMES[state])
        if state != "UP":
            return drawn or FALLBACK_EMOJI[state]
        chosen = drawn or self.bot.config.STATUS_EMOJI
        return f"<:emoji:{chosen}>" if chosen.isdigit() else chosen

    def incident_markers(self, healthy: str | None = None) -> dict[str, str]:
        return {
            "open": self.get_state_emoji("DOWN", healthy),
            "close": self.get_state_emoji("UP", healthy),
        }

    def get_status_text(
        self,
        services: list[StatusData],
        healthy: str | None = None,
        data: StatusData | None = None,
        translate: "Translator | None" = None,
    ) -> str:
        """The headline with its state emoji in front."""
        state, sentence = self.status_headline(services, data, translate)
        return f"{self.get_state_emoji(state, healthy)} {sentence}"

    def status_headline(
        self,
        services: list[StatusData],
        data: StatusData | None = None,
        translate: "Translator | None" = None,
    ) -> tuple[str, str]:
        """The board's state and its headline sentence."""
        _ = translate or translator_for(None)
        down = [
            service for service in services
            if status_api.service_state(service) == "DOWN"
            and not self.is_unstable(service)
            and not status_api.service_recovering(service)
        ]
        # One service down is named: that is the question a reader arrives with.
        single = (
            # TRANSLATORS: Headline. {name} is a service name.
            _("{name} is down").format(name=down[0].get("name") or _("Unknown Service"))
            if len(down) == 1 else None
        )
        # The page publishes its verdict and why. Reading it is the only way the
        # two boards say the same thing: counting states cannot reproduce a rule
        # built on core services, critical services and group ratios.
        verdict = status_api.overall(data) if isinstance(data, dict) else None
        if verdict:
            reason = verdict["reason"]
            sentence = reason[:1].upper() + reason[1:] if reason else ""
            if verdict["state"] == "DOWN":
                # TRANSLATORS: Headline when the status page gave no wording of its own.
                return "DOWN", single or sentence or _("Services down")
            if verdict["state"] == "DEGRADED":
                # TRANSLATORS: Headline. Working, but not properly.
                return "DEGRADED", sentence or _("Services degraded")
            if verdict["state"] == "UP":
                # A verdict of UP with services down is still UP, and the page
                # stopped calling that an all-clear. Saying it here anyway would
                # put the two boards back into disagreement.
                headline = verdict.get("headline") or ALL_CLEAR
                if headline == ALL_CLEAR:
                    # TRANSLATORS: Headline when everything is working.
                    return "UP", _("All systems operational")
                # Amber is read before the words are, and these words are not
                # the all-clear.
                return "DEGRADED", f"{headline} · {sentence}" if sentence else headline

        # Counted the same way as the headline numbers, so the sentence and the
        # figures beneath it cannot disagree about how many are down.
        def count(state: str) -> int:
            return sum(
                1 for service in services
                if status_api.service_state(service) == state
                and not self.is_unstable(service)
            )

        # A recovering service answers, so it is not counted as down here.
        down_count = len(down)
        recovering_count = sum(
            1 for service in services if status_api.service_recovering(service)
        )
        unstable_count = sum(1 for service in services if self.is_unstable(service))
        if down_count > 0:
            if single:
                return "DOWN", single
            # TRANSLATORS: Headline counting the services that are down.
            return "DOWN", _.ngettext(
                "{n} service is down", "{n} services are down", down_count
            ).format(n=down_count)
        if recovering_count > 0:
            # TRANSLATORS: Headline counting services that answered again and are watched
            # before they count as up.
            return "DEGRADED", _.ngettext(
                "{n} service is recovering", "{n} services are recovering", recovering_count
            ).format(n=recovering_count)
        if unstable_count > 0:
            # TRANSLATORS: Headline counting services that keep changing between up and down.
            return "DEGRADED", _.ngettext(
                "{n} service is unstable", "{n} services are unstable", unstable_count
            ).format(n=unstable_count)
        if count("DEGRADED") > 0:
            return "DEGRADED", _("Services degraded")
        if count("MAINTENANCE") > 0:
            # TRANSLATORS: Headline. Planned work, not a fault.
            return "MAINTENANCE", _("Under maintenance")
        return "UP", _("All systems operational")

    def board_counts(
        self, data: StatusData, translate: "Translator | None" = None
    ) -> list[str]:
        """The counts in the board's small print: "117 up · 2 degraded · 1 down"."""
        _ = translate or translator_for(None)
        up, down, degraded, unstable = self.headline_counts(data)
        if not (down or degraded or unstable):
            total = len(self.visible_services(data))
            # TRANSLATORS: Small print under the headline: "120 services".
            return [_.ngettext("{n} service", "{n} services", total).format(n=total)]
        # TRANSLATORS: Part of the counts in small print: "117 up".
        parts = [_("{n} up").format(n=up)]
        if degraded:
            # TRANSLATORS: Part of the counts in small print: "2 degraded".
            parts.append(_("{n} degraded").format(n=degraded))
        if down:
            # TRANSLATORS: Part of the counts in small print: "1 down".
            parts.append(_("{n} down").format(n=down))
        if unstable:
            # TRANSLATORS: Part of the counts in small print: "1 unstable".
            parts.append(_("{n} unstable").format(n=unstable))
        return parts



    def service_key(self, service: StatusData) -> str:
        group_name = str(service.get("group") or DEFAULT_GROUP).strip()
        # A dedup key, not display text. Translating it would key the same
        # nameless service differently per guild.
        service_name = str(service.get("name") or "Unknown Service").strip()
        service_url = str(service.get("url") or "").strip()
        return "|".join((group_name, service_name, service_url))

    def alert_color(self, changes: list[AlertChange]) -> int:
        priority = {
            "DOWN": 4,
            "DEGRADED": 3,
            "MAINTENANCE": 2,
            "UNKNOWN": 1,
            "UP": 0,
        }
        highest = max(priority.get(str(change["state"]), 0) for change in changes)
        if highest >= 4:
            return 0xD90429
        if highest >= 3:
            return 0xF77F00
        if highest >= 2:
            return 0xF4A261
        return 0x2A9D8F


    def last_updated_unix(self, data: StatusData) -> int | None:
        """When the page generated this payload, or None when it does not say.

        Never our own clock: stamping the board with now turns a payload that
        stopped arriving into one that looks freshly delivered.
        """

        generated_at = str(data.get("generatedAt") or "").strip()
        if generated_at:
            try:
                parsed_time = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
                return int(parsed_time.timestamp())
            except ValueError:
                log.warning("The status payload carried an unparseable generatedAt: %r", generated_at)
        return None

    def staleness_line(
        self, data: StatusData, translate: "Translator | None" = None
    ) -> str | None:
        """A line saying the data is old, when the page says it is."""

        _ = translate or translator_for(None)
        verdict = status_api.freshness(data)
        if not verdict or not verdict["stale"]:
            return None
        age = verdict.get("age_seconds")
        after = verdict.get("stale_after_seconds")
        if isinstance(age, (int, float)) and isinstance(after, (int, float)):
            # staleAfterSeconds is the threshold for calling data old, not the
            # interval between checks. The payload publishes no interval.
            return "-# ⚠️ " + _(
                "The status page has not updated for {age}m."
                " Anything over {threshold}m is treated as out of date,"
                " so this board may be behind."
            ).format(age=int(age // 60), threshold=int(after // 60))
        return "-# ⚠️ " + _(
            "The status page has not updated recently,"
            " so this board may be out of date."
        )

    def _summary_counts(self, data: StatusData) -> tuple[int, int, int]:
        summary = data.get("summary", {})
        up_count = int(summary.get("up", 0))
        down_count = int(summary.get("down", 0))
        degraded_count = int(summary.get("degraded", 0))
        return up_count, down_count, degraded_count


    async def resolve_tracker_channel(
        self,
        channel_id: int,
    ) -> discord.abc.Messageable | None:
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return None
        if not isinstance(channel, TRACKER_CHANNEL_TYPES):
            return None
        return channel

    def group_summary_line(
        self,
        name: str,
        services: list[StatusData],
        healthy: str | None = None,
        published_state: str | None = None,
        translate: "Translator | None" = None,
    ) -> str:
        _ = translate or translator_for(None)
        group_up = sum(
            1 for item in services
            if status_api.service_state(item) == "UP"
        )
        group_total = len(services)
        # One bad service in a healthy group is degraded, not down. The page
        # publishes which; without it, any affected service reads red.
        if published_state:
            group_emoji = self.get_state_emoji(published_state, healthy)
        else:
            group_emoji = self.get_state_emoji(
                "UP" if group_up == group_total else "DOWN", healthy
            )
        if any(item.get("requiresAuth") for item in services):
            name = f"{name} 🔒"
        # TRANSLATORS: A group's summary: "42 of 42 up".
        counts = _("{up} of {total} up").format(up=group_up, total=group_total)
        return f"{group_emoji} **{name}** · {counts}"

    def _detail_lines(
        self,
        services: list[StatusData],
        has_auth: bool,
        healthy: str | None = None,
        page_url: str | None = None,
        translate: "Translator | None" = None,
    ) -> list[str]:
        """One service per entry: state and latency, then its 30-day uptime."""
        _ = translate or translator_for(None)
        lines: list[str] = []
        if has_auth:
            lines.append(
                _("Some services are behind authentication and marked with a lock.")
            )
        for service in services:
            last = service.get("last") or {}
            state = status_api.display_state(service)
            latency = int(last.get("latency") or 0)
            url = str(service.get("url") or page_url or self.bot.config.STATUS_PAGE_URL)
            name = str(service.get("name") or _("Unknown Service"))
            if service.get("requiresAuth"):
                name = f"{name} 🔒"
            facts = [] if state == "UP" else [_state_word(state, _)]
            if latency and state in ("UP", "DEGRADED"):
                facts.append(_("{ms} ms").format(ms=latency))
            head = f"{self.get_state_emoji(state, healthy)} **[{name}]({url})**"
            if facts:
                head += " · " + " · ".join(facts)
            windows = service.get("uptimeWindows") or {}
            month = percent_value(windows.get("d30"))
            overall = percent_value(service.get("uptimePercent"))
            if month is not None:
                shown = _.percent(100, 0) if month >= 100 else _.percent(month, 2)
                # TRANSLATORS: Small print under a service. {percent} is a percentage with
                # its sign already placed, such as 99.94%.
                uptime = _("{percent} over 30 days").format(percent=shown)
            elif overall is not None:
                # The sign trails the placeholder rather than following it with
                # a space: "% u" reads as a printf conversion.
                uptime = _("uptime {percent}%").format(percent=_.decimal(overall))
            else:
                lines.append(head)
                continue
            lines.append(f"{head}\n-# {uptime}")
        return lines

    async def process_status_alerts(self, data: StatusData) -> int:
        """Announce what the page says has changed since we last looked.

        The page owns which incidents exist; this owns which have been spoken
        about. The first cycle records without announcing, so a fresh install
        does not open with a burst about outages that predate it.
        """

        if self.bot.db is None:
            return 0
        # Alerting sees every incident the page holds for a service the page
        # shows. The 30-minute rule is the history panel's, and applying it here
        # announced outages it then hid.
        rows = alertable_rows(
            await self.fetch_incidents(major_only=False),
            visible=visible_service_keys(self.visible_services(data)),
        )
        if not rows:
            return 0
        announced = await self.bot.db.get_announced_incidents()
        if not announced:
            await self.bot.db.mark_incidents_seen(
                [row["id"] for row in rows if row["closed_at"] is None]
            )
            await self.bot.db.mark_incidents_seen(
                [row["id"] for row in rows if row["closed_at"] is not None], closed=True
            )
            log.info("First cycle: recorded %d incidents without announcing.", len(rows))
            return 0

        retried = await self.retry_missed_alerts(rows)
        plan = plan_page_incident_alerts(
            announced=announced,
            rows=rows,
            anything_still_down=bool(self.active_outages(data)),
        )
        if plan["silent"]:
            await self.bot.db.mark_incidents_seen(plan["silent"], closed=True)
        if not plan["open"] and not plan["close"]:
            return retried

        sent, undelivered = await self.send_alerts(plan)
        await self.bot.db.mark_incidents_announced(
            [] if "open" in undelivered else [row["id"] for row in plan["open"]],
            [] if "close" in undelivered else [row["id"] for row in plan["close"]],
        )
        return retried + sent

    async def send_alerts(self, plan: dict[str, Any]) -> tuple[int, set[str]]:
        """One message per announcement, to every configured alert channel.

        A channel set up for one service hears only about that service.

        Built inside the loop rather than once: each guild reads its own
        language, so the same plan renders differently per channel.
        """

        if self.bot.db is None:
            return 0, set()
        channels = await self.bot.db.list_alert_channels()
        sent = 0
        # A kind is undelivered when every channel that was reached refused it.
        attempted: set[str] = set()
        delivered: set[str] = set()
        missed: list[tuple[str, str, str, str]] = []
        for item in channels:
            channel_plan = self.alert_plan_for(plan, item)
            if not channel_plan["open"] and not channel_plan["close"]:
                continue
            reached, done, failed = await self.send_alert_messages(item, channel_plan)
            sent += len(done)
            delivered |= done
            if reached:
                attempted |= done | failed
            missed += self.missed_alert_keys(item, channel_plan, failed)
        undelivered = attempted - delivered
        if undelivered:
            log.warning("Alerts not delivered to any channel, retrying next cycle: %s", sorted(undelivered))
        # An undelivered kind goes to every channel again, so it is not also kept per setup.
        missed = [key for key in missed if key[3] not in undelivered]
        if missed:
            log.warning("Alerts missed by %d setups, retrying those next cycle", len({key[:2] for key in missed}))
            await self.bot.db.add_missed_alerts(missed)
        return sent, undelivered

    async def send_alert_messages(
        self, item: dict[str, Any], channel_plan: dict[str, Any]
    ) -> tuple[bool, set[str], set[str]]:
        """Send one setup its part of a plan: whether the channel was found, the kinds sent, the kinds not sent."""

        wanted = {kind for kind in ("open", "close") if channel_plan[kind]}
        done: set[str] = set()
        reached = False
        try:
            channel = await self.resolve_tracker_channel(int(item["channel_id"]))
            if channel is None:
                log.warning("Alert channel %s could not be reached", item["channel_id"])
                return False, done, wanted
            reached = True
            guild_id = str(item.get("guild_id"))
            settings = await self.guild_render_settings(guild_id)
            live_url = await self.panel_jump_url(guild_id, "outages")
            markers = self.incident_markers(settings.get("healthy"))
            for kind, heading, lines in build_page_incident_messages(
                channel_plan, settings.get("translate"), markers
            ):
                try:
                    await channel.send(
                        view=AlertLayout(self, kind, heading, lines, live_url=live_url, **settings)
                    )
                    done.add(kind)
                except SEND_ERRORS as exc:
                    log.error("Failed to send an alert in %s: %s", item["channel_id"], exc)
        except SEND_ERRORS as exc:
            log.error("Failed to reach alert channel %s: %s", item["channel_id"], exc)
        return reached, done, wanted - done

    @staticmethod
    def missed_alert_keys(
        item: dict[str, Any], channel_plan: dict[str, Any], kinds: set[str]
    ) -> list[tuple[str, str, str, str]]:
        return [
            (str(item["guild_id"]), str(item.get("service") or ""), str(row["id"]), kind)
            for kind in sorted(kinds)
            for row in channel_plan[kind]
        ]

    async def retry_missed_alerts(self, rows: list[dict[str, Any]]) -> int:
        """Send each setup the alerts it missed, while they are still true."""

        db = self.bot.db
        missed = await db.list_missed_alerts() if db is not None else []
        if not missed:
            return 0
        setups = {
            (str(item["guild_id"]), str(item.get("service") or "")): item
            for item in await db.list_alert_channels()
        }
        by_id = {str(row["id"]): row for row in rows}
        due: dict[tuple[str, str], dict[str, Any]] = {}
        finished: list[tuple[str, str, str, str]] = []
        for entry in missed:
            setup = (entry["guild_id"], entry["service"])
            row = by_id.get(entry["incident_id"])
            kind = entry["kind"]
            still_true = row is not None and (row["closed_at"] is None) == (kind == "open")
            if entry["tries"] >= MISSED_ALERT_TRIES:
                log.error(
                    "Gave up on an alert after %d tries guild=%s incident=%s kind=%s",
                    entry["tries"], entry["guild_id"], entry["incident_id"], kind,
                )
            elif setup in setups and still_true:
                due.setdefault(setup, {"open": [], "close": [], "all_clear": False})[kind].append(row)
                continue
            finished.append((*setup, entry["incident_id"], kind))
        sent = 0
        again: list[tuple[str, str, str, str]] = []
        for setup, plan in due.items():
            _reached, done, failed = await self.send_alert_messages(setups[setup], plan)
            sent += len(done)
            finished += self.missed_alert_keys(setups[setup], plan, done)
            again += self.missed_alert_keys(setups[setup], plan, failed)
        if finished:
            await db.clear_missed_alerts(finished)
        if again:
            await db.add_missed_alerts(again)
        if sent:
            log.info("Sent %d alerts that had been missed", sent)
        return sent

    def alert_plan_for(self, plan: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        """The part of a plan one alert channel hears about.

        A server-wide channel or one following a single group or service is
        filtered as it always was. A hoster or a mix is resolved against the
        last feed, so a service the hoster adds is announced without a change.
        """

        if scopes.is_everything(item) or scopes.is_legacy_target(item):
            return filter_alert_plan(plan, item.get("service"), item.get("service_name"))
        keys = scopes.row_keys(item)
        if not keys:
            log.error(
                "An alert setup has no readable scope, so it hears nothing guild=%s service=%s",
                item.get("guild_id"), item.get("service"),
                extra={"guild_id": item.get("guild_id"), "service": item.get("service")},
            )
            return {**plan, "open": [], "close": [], "all_clear": False}
        data = self.last_status
        if data is None:
            log.warning(
                "No feed to resolve a scoped alert channel against,"
                " so only its groups and services match guild=%s service=%s",
                item.get("guild_id"), item.get("service"),
                extra={"guild_id": item.get("guild_id"), "service": item.get("service")},
            )
        members = visible_service_keys(scopes.resolve((data or {}).get("services") or [], keys))
        return filter_alert_plan_to_scope(plan, keys, members)

    async def panel_jump_url(self, guild_id: str, panel: str) -> str | None:
        """A link straight to a pinned panel, or None when there is not one."""

        if self.bot.db is None:
            return None
        stored = await self.bot.db.get_panel_message(guild_id, panel)
        if not stored:
            return None
        return (
            f"https://discord.com/channels/{guild_id}/"
            f"{stored['channel_id']}/{stored['message_id']}"
        )

    async def delete_panels(self, guild_id: str) -> int:
        """Remove the panels a guild has, message and record.

        A panel left behind does not read as stale — it reads as current, being
        the same message that was accurate when it stopped. Someone acts on a
        week-old outage. An empty channel is the honest state.
        """

        if self.bot.db is None:
            return 0
        removed = 0
        for panel in PANEL_KEYS:
            if await self.remove_panel(guild_id, panel, forget=False):
                removed += 1
        await self.bot.db.delete_panel_messages(guild_id)
        return removed

    async def remove_panel(self, guild_id: str, panel: str, *, forget: bool = True) -> bool:
        """Delete one panel's message, and its record unless the caller clears them.

        Deleting the message takes its pin with it, so a panel that stops
        applying leaves nothing behind.
        """

        if self.bot.db is None:
            return False
        stored = await self.bot.db.get_panel_message(guild_id, panel)
        if not stored:
            return False
        channel = await self.resolve_tracker_channel(int(stored["channel_id"]))
        if channel is not None:
            try:
                message = await channel.fetch_message(int(stored["message_id"]))
                await message.delete()
            except discord.NotFound:
                pass
            except discord.HTTPException as exc:
                log.warning("Could not delete the %s panel: %s", panel, exc)
        if forget:
            await self.bot.db.delete_panel_message(guild_id, panel)
        return True

    async def sync_panel(
        self,
        guild_id: str,
        panel: str,
        channel: discord.abc.Messageable,
        layout: discord.ui.LayoutView,
    ) -> None:
        """Keep one panel as a single message, edited rather than reposted.

        A panel that posts afresh each cycle turns an alert channel into a
        scrolling log of the same thing. A message someone deleted is posted
        again, since the alternative is a panel that silently stops existing.
        """

        if self.bot.db is None:
            return
        channel_id = getattr(channel, "id", None)
        refused = self.__dict__.setdefault("_post_refused_until", {})
        if refused.get(channel_id, 0) > time.monotonic():
            return
        stored = await self.bot.db.get_panel_message(guild_id, panel)
        if stored and str(stored["channel_id"]) == str(channel_id):
            try:
                message = await channel.fetch_message(int(stored["message_id"]))
                await message.edit(view=layout)
                # A panel that already exists takes this path every cycle, so
                # pinning only on create would never reach one. Checked rather
                # than called each time, since the message says whether it is
                # pinned already.
                if panel in PINNED_PANELS and not getattr(message, "pinned", False):
                    await self.pin_panel_message(panel, message)
                return
            except discord.NotFound:
                pass
            except discord.Forbidden as exc:
                self.pause_refused_channel(channel_id, exc)
                return
            except discord.HTTPException as exc:
                log.error("Failed to edit the %s panel in %s: %s", panel, channel_id, exc)
                return
        if stored:
            await self.unpin_panel_message(panel, stored)
        try:
            message = await channel.send(view=layout)
        except discord.Forbidden as exc:
            self.pause_refused_channel(channel_id, exc)
            return
        except discord.HTTPException as exc:
            log.error("Failed to post the %s panel in %s: %s", panel, channel_id, exc)
            return
        refused.pop(channel_id, None)
        if panel in PINNED_PANELS:
            await self.pin_panel_message(panel, message)
        await self.bot.db.upsert_panel_message(
            guild_id, panel, str(channel_id), str(message.id)
        )

    def pause_refused_channel(self, channel_id: Any, exc: discord.Forbidden) -> None:
        """Stop posting panels to a channel Discord refuses us, for a while."""

        refused = self.__dict__.setdefault("_post_refused_until", {})
        refused[channel_id] = time.monotonic() + POST_REFUSED_BACKOFF_SECONDS
        log.warning(
            "Discord refused the panels in channel %s, so posting there pauses for %d minutes: %s",
            channel_id, POST_REFUSED_BACKOFF_SECONDS // 60, exc,
        )

    async def pin_panel_message(self, panel: str, message: discord.Message) -> None:
        """Pin a panel so it stays reachable without scrolling."""

        refused = self.__dict__.setdefault("_pin_refused_until", {})
        key = (getattr(message.channel, "id", None), panel)
        now = time.monotonic()
        if refused.get(key, 0) > now:
            return
        try:
            await message.pin()
        except discord.NotFound:
            return
        except discord.Forbidden as exc:
            refused[key] = now + PIN_REFUSED_BACKOFF_SECONDS
            log.warning(
                "Could not pin the %s panel in channel %s, so pinning there pauses for %d hours: %s",
                panel, key[0], PIN_REFUSED_BACKOFF_SECONDS // 3600, exc,
            )
            return
        except discord.HTTPException as exc:
            log.warning("Could not pin the %s panel: %s", panel, exc)
            return
        refused.pop(key, None)
        await self.remove_pin_notice(message)

    async def remove_pin_notice(self, message: discord.Message) -> None:
        """Delete the "pinned a message" notice Discord posts for our own pin.

        A tracker that pins its panels on every refresh otherwise fills the
        channel with notices about its own housekeeping.
        """

        try:
            async for entry in message.channel.history(limit=PIN_NOTICE_SEARCH_LIMIT):
                if entry.type is not discord.MessageType.pins_add:
                    continue
                reference = entry.reference
                if reference is not None and reference.message_id != message.id:
                    continue
                await entry.delete()
                return
        except discord.Forbidden:
            log.warning("Cannot delete the pin notice without Manage Messages")
        except discord.HTTPException as exc:
            log.warning("Could not delete the pin notice: %s", exc)

    async def unpin_panel_message(self, panel: str, stored: Any) -> None:
        """Drop the pin from a panel message being replaced.

        A pin list that only ever grows stops being a list of what is current.
        """

        channel = await self.resolve_tracker_channel(int(stored["channel_id"]))
        if channel is None:
            return
        try:
            message = await channel.fetch_message(int(stored["message_id"]))
            await message.unpin()
        except discord.NotFound:
            pass
        except discord.HTTPException as exc:
            log.warning("Could not unpin the %s panel: %s", panel, exc)

    async def _replace_tracker_message(
        self,
        channel: discord.abc.Messageable,
        message: discord.Message,
        layout: "StatusLayout",
        guild_id: str,
        channel_id: int,
        item: dict[str, Any] | None = None,
    ) -> None:
        new_message = await channel.send(view=layout)
        await self.bot.db.upsert_tracked_message(
            guild_id,
            str(channel_id),
            str(new_message.id),
            *self._board_key(item or {}),
            **self._scope_kwargs(item or {}),
        )
        log.info(
            "Replaced the embed tracker message in channel %s with a components message",
            channel_id,
        )
        try:
            await message.delete()
        except discord.HTTPException as exc:
            log.warning(
                "Could not delete the old tracker message in channel %s: %s",
                channel_id,
                exc,
            )

    async def update_tracked_messages(self, data: StatusData | None = None) -> int:
        if self.bot.db is None:
            return 0
        tracked_messages = await self.bot.db.list_tracked_messages()
        if not tracked_messages:
            return 0
        if data is None:
            data = await self.fetch_status()
        if not data:
            return 0
        updated = 0
        for item in tracked_messages:
            guild_id = str(item["guild_id"])
            settings = await self.guild_render_settings(guild_id)
            layout = self.board_layout(data, item, settings)
            channel_id = int(item["channel_id"])
            message_id = int(item["message_id"])
            channel = await self.resolve_tracker_channel(channel_id)
            if channel is None:
                continue
            try:
                message = await channel.fetch_message(message_id)
                if message.flags.components_v2:
                    await message.edit(view=layout)
                else:
                    # Discord will not let the Components V2 flag be added to a
                    # message that was sent without it, so an embed-era tracker
                    # is replaced rather than edited.
                    await self._replace_tracker_message(
                        channel, message, layout, guild_id, channel_id, item
                    )
                updated += 1
            except discord.NotFound:
                try:
                    new_message = await channel.send(view=layout)
                except discord.HTTPException as exc:
                    log.error(
                        "Failed to replace a deleted tracker message in channel %s: %s",
                        channel_id,
                        exc,
                    )
                    continue
                await self.bot.db.upsert_tracked_message(
                    guild_id,
                    str(channel_id),
                    str(new_message.id),
                    *self._board_key(item),
                    **self._scope_kwargs(item),
                )
                updated += 1
            except discord.HTTPException as exc:
                log.error(
                    "Failed to update tracker message in channel %s: %s",
                    channel_id,
                    exc,
                )
        return updated

    def refresh_result_text(
        self, updated: int, alerts_sent: int, translate: "Translator | None" = None
    ) -> str:
        _ = translate or translator_for(None)
        tracker_text = _.ngettext(
            "Refreshed {count} uptime tracker message.",
            "Refreshed {count} uptime tracker messages.",
            updated,
        ).format(count=updated)
        if alerts_sent == 0:
            return tracker_text
        sent = _.ngettext(
            "Sent {count} alert.", "Sent {count} alerts.", alerts_sent
        ).format(count=alerts_sent)
        return f"{tracker_text} {sent}"

    async def send_uptime_response(
        self,
        send_view: StatusSender,
        send_error: ErrorSender,
        guild_id: int | str | None = None,
    ) -> None:
        # Serve the last cycle rather than fetching. This path is per-user, so
        # fetching here scales with people; the cycle already holds data no
        # older than one refresh interval.
        data = self.last_status
        if data is None:
            data = await self.fetch_status()
            if data:
                self.last_status = data
        settings = await self.guild_render_settings(guild_id)
        _ = settings["translate"]
        if not data:
            await send_error(self.feed_error_notice(settings))
            return
        if not self.group_services(data):
            await send_error(self.notice(_("No services were found."), settings, warn=True))
            return
        await send_view(StatusLayout(self, data, **settings))

    def notice(
        self,
        text: str,
        settings: dict[str, Any],
        *,
        warn: bool = False,
        detail: str | None = None,
    ) -> NoticeLayout:
        """A short private reply in the kit's small container."""
        return NoticeLayout(
            text,
            detail,
            warn=warn,
            marker=self.get_state_emoji("DEGRADED") if warn else None,
            **settings,
        )

    @staticmethod
    def bot_can_post(interaction: discord.Interaction) -> bool:
        """Whether the bot may see and post in the channel a command was run in."""
        in_thread = isinstance(interaction.channel, discord.Thread)
        return not channel_access.missing_in(interaction.app_permissions, in_thread)

    def no_access_notice(
        self, settings: dict[str, Any], in_thread: bool = False
    ) -> NoticeLayout:
        _ = settings["translate"]
        return self.notice(
            # TRANSLATORS: Reply when the bot cannot see or post in the channel the command was run in.
            _("I can’t post in this channel."),
            settings,
            warn=True,
            # TRANSLATORS: Second line of the reply when the bot cannot post in a channel.
            # {permissions} is a list of Discord permission names.
            detail=_(
                "Give Uptime Tracker {permissions} here, or run this in another channel."
            ).format(
                permissions=channel_access.permission_text(channel_access.required(in_thread), _)
            ),
        )

    def feed_error_notice(self, settings: dict[str, Any]) -> NoticeLayout:
        _ = settings["translate"]
        return NoticeLayout(
            # TRANSLATORS: Reply when the status data could not be fetched.
            _("Can’t reach the status feed right now."),
            _("Try again in a minute, or check the status page."),
            warn=True,
            marker=self.get_state_emoji("DEGRADED"),
            page_link=True,
            **settings,
        )

    async def _reply(
        self, interaction: discord.Interaction, view: discord.ui.LayoutView
    ) -> None:
        """Answer privately, whether or not the interaction was deferred."""
        if interaction.response.is_done():
            await interaction.followup.send(view=view, ephemeral=True)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)

    async def settings_or_default(self, guild_id: int | str | None) -> dict[str, Any]:
        """The guild's render settings, or defaults when they cannot be read.

        For replies that must reach the member even when the database fails.
        """
        try:
            return await self.guild_render_settings(guild_id)
        except Exception:  # pylint: disable=broad-exception-caught
            log.exception("Failed to load guild settings for a reply; using defaults")
            return default_settings()

    async def open_host_detail(
        self, interaction: discord.Interaction, service_id: str
    ) -> None:
        """One service's detail view, privately, for a Details button."""
        await interaction.response.defer(ephemeral=True, thinking=True)
        settings = await self.settings_or_default(interaction.guild_id)
        _ = settings["translate"]
        detail = await self.fetch_service_detail(service_id)
        if detail is None:
            data = await self._status_data()
            if not data:
                await self._reply(interaction, self.feed_error_notice(settings))
                return
            detail = self.find_service(data, service_id)
        if detail is None:
            log.warning(
                "A Details button named a service the status page did not return: %s",
                service_id,
            )
            notice = self.notice(
                # TRANSLATORS: Reply when a Details button names a service that no longer exists.
                _("Couldn’t find that service."),
                settings,
                warn=True,
                detail=_("It may have left the status page."),
            )
            await self._reply(interaction, notice)
            return
        await interaction.followup.send(
            view=HostLayout(self, detail, **settings), ephemeral=True
        )

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        """A real answer when a check stops a command, rather than Discord's timeout."""
        settings = await self.settings_or_default(interaction.guild_id)
        _ = settings["translate"]
        if isinstance(error, app_commands.CommandOnCooldown):
            seconds = max(1, round(error.retry_after))
            view = self.notice(
                # TRANSLATORS: Reply when a command was used again too soon.
                _("Slow down a moment."),
                settings,
                warn=True,
                # TRANSLATORS: {seconds} is a whole number of seconds.
                detail=_("Try again in {seconds} s.").format(seconds=seconds),
            )
        elif isinstance(error, app_commands.BotMissingPermissions):
            missing = [_permission_name(p) for p in error.missing_permissions]
            log.warning("Missing permissions in channel %s: %s", interaction.channel_id, missing)
            view = self.notice(
                # TRANSLATORS: Reply when the bot itself lacks a Discord permission here.
                # {permissions} is a list of Discord's own permission names.
                _.ngettext(
                    "I’m missing the {permissions} permission here.",
                    "I’m missing the {permissions} permissions here.",
                    len(missing),
                ).format(permissions=", ".join(missing)),
                settings,
                warn=True,
                # TRANSLATORS: Small print under that reply.
                detail=_("Ask a server admin to grant it to the bot."),
            )
        elif isinstance(error, MissingManageGuild):
            command = interaction.command.qualified_name if interaction.command else ""
            view = self.notice(
                # TRANSLATORS: Reply when someone without the permission runs a manager command.
                # Manage Server is Discord's own name for the permission.
                _("You need Manage Server to do that."),
                settings,
                warn=True,
                # TRANSLATORS: {command} is a slash command such as /tracker setup.
                detail=_("Ask a server admin to run {command}.").format(command=f"`/{command}`")
                if command else None,
            )
        else:
            log.error("A command failed: %s", error, exc_info=error)
            view = self.notice(
                # TRANSLATORS: Reply when a command failed for a reason the member cannot fix.
                _("Something went wrong."),
                settings,
                warn=True,
                detail=_("Try again in a minute."),
            )
        try:
            await self._reply(interaction, view)
        except discord.HTTPException as exc:
            log.warning("Could not answer a failed command: %s", exc)

    def resolve_board_target(self, data: StatusData, text: str) -> BoardTarget | None:
        """A group or a service by the name /status takes, or None when the board has neither.

        Accepts an autocomplete value ("group:<name>", "host:<id>") or a typed
        name, matched whole and ignoring case. A group wins over a service of
        the same name.
        """

        text = text.strip()
        if not text:
            return None
        groups = self.group_services(data)
        services = self.visible_services(data)
        if text.startswith(GROUP_PREFIX):
            wanted = text[len(GROUP_PREFIX):]
            if wanted in groups:
                return BoardTarget(GROUP_PREFIX + wanted, wanted)
        elif text.startswith(HOST_PREFIX):
            wanted = text[len(HOST_PREFIX):]
            for service in services:
                if str(service.get("id") or "") == wanted:
                    return BoardTarget(HOST_PREFIX + wanted, str(service.get("name") or wanted))
        needle = text.casefold()
        for name in groups:
            if name.casefold() == needle:
                return BoardTarget(GROUP_PREFIX + name, name)
        service = self.find_service(data, text)
        if service is not None and service.get("id"):
            service_id = str(service["id"])
            return BoardTarget(HOST_PREFIX + service_id, str(service.get("name") or service_id))
        return None

    def closest_target_name(self, data: StatusData, text: str) -> str | None:
        """The board name nearest to one that matched nothing, or None."""

        for prefix in (GROUP_PREFIX, HOST_PREFIX):
            if text.startswith(prefix):
                text = text[len(prefix):]
        needle = text.strip().casefold()
        if not needle:
            return None
        names = [*self.group_services(data)]
        names += [
            str(s.get("name")) for s in self.visible_services(data)
            if s.get("name") and str(s.get("name")) not in names
        ]
        for name in names:
            if needle in name.casefold():
                return name
        folded = {name.casefold(): name for name in names}
        close = difflib.get_close_matches(needle, list(folded), n=1, cutoff=SUGGESTION_CUTOFF)
        return folded[close[0]] if close else None

    def unknown_target_notice(
        self, data: StatusData, text: str, settings: dict[str, Any]
    ) -> NoticeLayout:
        _ = settings["translate"]
        typed = text.strip()[:CHOICE_LIMIT]
        suggestion = self.closest_target_name(data, text)
        if suggestion:
            # TRANSLATORS: Reply when a server manager names a service the status
            # page does not list. {suggestion} is the nearest name that it does.
            detail = _("{name} isn’t on the board. Did you mean {suggestion}?").format(
                name=typed, suggestion=suggestion
            )
        else:
            # TRANSLATORS: Same reply, when no listed name comes close.
            detail = _("{name} isn’t on the board. Start typing and pick a service from the list.").format(
                name=typed
            )
        return self.notice(detail, settings, warn=True)

    @staticmethod
    def _board_key(item: dict[str, Any]) -> tuple[str, ...]:
        """The service a stored board follows, as trailing upsert arguments. Empty for the full board."""

        service = str(item.get("service") or "")
        if not service:
            return ()
        return service, str(item.get("service_name") or service.partition(":")[2])

    @staticmethod
    def _scope_kwargs(item: dict[str, Any]) -> dict[str, Any]:
        """The keys of a mixed board, as an upsert keyword. Empty for every other board."""

        scope = item.get("scope")
        return {"scope": scope} if scope else {}

    @staticmethod
    def _single_service_cap_hit(rows: list[dict[str, Any]], key: str) -> bool:
        """True when a new single-service setup would pass the cap; a saved one is replaced, never blocked."""

        scoped = [row for row in rows if row.get("service")]
        return len(scoped) >= MAX_SINGLE_SERVICE_SETUPS and all(r["service"] != key for r in scoped)

    def board_layout(
        self, data: StatusData, item: dict[str, Any], settings: dict[str, Any]
    ) -> StatusLayout:
        """A tracked board as it should read now: the full board, or only its service."""

        service = str(item.get("service") or "")
        if not service:
            return StatusLayout(self, data, **settings)
        if not scopes.is_legacy_target(item):
            return self._scoped_board(data, item, settings)
        kind, _sep, value = service.partition(":")
        board_key = (str(item.get("guild_id")), service)
        warned = self.__dict__.setdefault("_missing_boards", set())
        layout_kwargs: dict[str, Any] | None = None
        if kind == "group" and value in self.group_services(data):
            layout_kwargs = {"group_name": value}
        elif kind == "host" and any(
            str(s.get("id") or "") == value for s in self.visible_services(data)
        ):
            layout_kwargs = {"service_id": value}
        if layout_kwargs is not None:
            if board_key in warned:
                warned.discard(board_key)
                log.info(
                    "A single-service board's service is back on the status page"
                    " guild=%s service=%s",
                    board_key[0],
                    service,
                    extra={"guild_id": board_key[0], "service": service},
                )
            return StatusLayout(self, data, board=True, **layout_kwargs, **settings)
        if board_key not in warned:
            warned.add(board_key)
            log.warning(
                "A single-service board follows a service the status page no longer lists"
                " guild=%s service=%s",
                board_key[0],
                service,
                extra={"guild_id": board_key[0], "service": service},
            )
        name = str(item.get("service_name") or value or service)
        return StatusLayout(self, data, missing=name, board=True, **settings)

    def _scoped_board(
        self, data: StatusData, item: dict[str, Any], settings: dict[str, Any]
    ) -> StatusLayout:
        """A board for a hoster or a mix, resolved against this feed."""

        service = str(item.get("service") or "")
        keys = scopes.row_keys(item)
        services = data.get("services") or []
        board_key = (str(item.get("guild_id")), service)
        warned = self.__dict__.setdefault("_missing_boards", set())
        if keys and scopes.resolve(services, keys):
            if board_key in warned:
                warned.discard(board_key)
                log.info(
                    "A scoped board's services are back on the status page guild=%s service=%s",
                    board_key[0], service,
                    extra={"guild_id": board_key[0], "service": service},
                )
            name = str(item.get("service_name") or scopes.scope_name(services, keys))
            return StatusLayout(
                self, scopes.scoped_payload(data, keys), board=True, scope_name=name, **settings
            )
        if board_key not in warned:
            warned.add(board_key)
            log.warning(
                "A scoped board covers nothing the status page lists guild=%s service=%s",
                board_key[0], service,
                extra={"guild_id": board_key[0], "service": service, "scope": keys},
            )
        name = str(item.get("service_name") or service)
        return StatusLayout(self, data, missing=name, board=True, **settings)

    def match_stored_target(
        self, rows: list[dict[str, Any]], text: str, data: StatusData | None
    ) -> dict[str, Any] | None:
        """The guild's stored single-service setup a typed name or autocomplete value means.

        Matched against what was stored first, so a service that has since left
        the page can still be stopped, then through the board's own names.
        """

        wanted = text.strip()
        folded = wanted.casefold()
        filtered = [row for row in rows if row.get("service")]
        for row in filtered:
            service = str(row["service"])
            if wanted == service or folded in (
                str(row.get("service_name") or "").casefold(),
                service.partition(":")[2].casefold(),
            ):
                return row
        target = self.resolve_board_target(data, wanted) if data else None
        if target is None:
            return None
        return next((row for row in filtered if row["service"] == target.key), None)

    async def _delete_board_message(self, stored: dict[str, Any], guild_id: str) -> bool:
        """Delete a tracked board's message. True when it is gone."""

        channel = await self.resolve_tracker_channel(int(stored["channel_id"]))
        if channel is None:
            return False
        try:
            message = await channel.fetch_message(int(stored["message_id"]))
            await message.delete()
        except discord.NotFound:
            return True
        except discord.HTTPException as exc:
            log.warning("Could not delete the board for %s: %s", guild_id, exc)
            return False
        return True

    async def service_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        """Groups, then services, whose names contain what has been typed, ignoring case."""

        data = await self._status_data()
        if not data:
            return []
        needle = current.strip().casefold()
        choices = [
            app_commands.Choice(name=name[:CHOICE_LIMIT], value=(GROUP_PREFIX + name)[:CHOICE_LIMIT])
            for name in self.group_services(data)
            if needle in name.casefold()
        ]
        for service in self.visible_services(data):
            name = str(service.get("name") or "")
            if not name or not service.get("id") or needle not in name.casefold():
                continue
            label = " · ".join(part for part in (name, str(service.get("group") or "")) if part)
            choices.append(
                app_commands.Choice(
                    name=label[:CHOICE_LIMIT],
                    value=(HOST_PREFIX + str(service["id"]))[:CHOICE_LIMIT],
                )
            )
        return choices[:AUTOCOMPLETE_LIMIT]

    async def open_setup_wizard(
        self, interaction: discord.Interaction, settings: dict[str, Any]
    ) -> None:
        """The guided setup, privately, for whoever ran the command."""

        _ = settings["translate"]
        if not interaction.guild or self.bot.db is None:
            await self._reply(
                interaction, self.notice(_("Cannot use this command here."), settings, warn=True)
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        data = await self._status_data()
        if not data:
            await self._reply(interaction, self.feed_error_notice(settings))
            return
        guild_id = str(interaction.guild_id)
        existing = await setups.list_setups(self.bot.db, guild_id)
        wizard = SetupWizard(
            self, interaction.user.id, interaction.guild, data, settings, existing
        )
        wizard.message = await interaction.followup.send(view=wizard, ephemeral=True, wait=True)
        log.info(
            "Opened the setup wizard guild=%s user=%s setups=%d",
            guild_id, interaction.user.id, len(existing),
            extra={"guild_id": guild_id, "user_id": interaction.user.id, "setups": len(existing)},
        )

    @tracker.command(name="setup", description=_L("Set up a live status board and its alerts"))
    @app_commands.describe(
        service=_L("Post a board for this service here. Leave empty to open the guided setup."),
    )
    @app_commands.autocomplete(service=service_autocomplete)
    @can_manage_guild()
    async def setup_tracker(
        self, interaction: discord.Interaction, service: str | None = None
    ) -> None:
        settings = await self.guild_render_settings(interaction.guild_id)
        _ = settings["translate"]
        if not (service and service.strip()):
            await self.open_setup_wizard(interaction, settings)
            return
        if not interaction.guild or not isinstance(
            interaction.channel,
            TRACKER_CHANNEL_TYPES,
        ):
            await self._reply(
                interaction,
                self.notice(
                    _("Cannot use this command here."),
                    settings,
                    warn=True,
                ),
            )
            return
        await interaction.response.defer(ephemeral=True)
        data = await self.fetch_status()
        if not data or self.bot.db is None:
            await self._reply(interaction, self.feed_error_notice(settings))
            return
        target = None
        if service and service.strip():
            target = self.resolve_board_target(data, service)
            if target is None:
                await self._reply(interaction, self.unknown_target_notice(data, service, settings))
                return
        guild_id = str(interaction.guild_id)
        if target is not None and self._single_service_cap_hit(
            await self.bot.db.list_tracked_messages(guild_id), target.key
        ):
            log.info(
                "Refused a single-service board setup at the per-server cap guild=%s service=%s",
                guild_id,
                target.key,
                extra={"guild_id": guild_id, "service": target.key,
                       "limit": MAX_SINGLE_SERVICE_SETUPS},
            )
            await self._reply(
                interaction,
                self.notice(
                    # TRANSLATORS: Shown when a server already has the most single-service boards allowed.
                    _(
                        "This server already has {limit} single-service boards. "
                        "Remove one with /tracker remove service: first."
                    ).format(limit=MAX_SINGLE_SERVICE_SETUPS),
                    settings,
                    warn=True,
                ),
            )
            return
        if not self.bot_can_post(interaction):
            log.info(
                "Refused a board setup in a channel the bot cannot post in guild=%s channel=%s",
                guild_id,
                interaction.channel_id,
                extra={"guild_id": guild_id, "channel_id": interaction.channel_id},
            )
            await self._reply(interaction, self.no_access_notice(
                settings, isinstance(interaction.channel, discord.Thread)
            ))
            return
        item = {"guild_id": guild_id}
        if target is not None:
            item.update(service=target.key, service_name=target.name)
        try:
            message = await interaction.channel.send(view=self.board_layout(data, item, settings))
        except discord.Forbidden as exc:
            log.warning(
                "Discord refused the board post during setup guild=%s channel=%s",
                guild_id,
                interaction.channel_id,
                extra={"guild_id": guild_id, "channel_id": interaction.channel_id,
                       "error": str(exc)},
            )
            await self._reply(interaction, self.no_access_notice(
                settings, isinstance(interaction.channel, discord.Thread)
            ))
            return
        await self.bot.db.upsert_tracked_message(
            guild_id,
            str(interaction.channel_id),
            str(message.id),
            *self._board_key(item),
        )
        if target is None:
            done = _("Uptime tracker message created. It will refresh automatically.")
        else:
            log.info(
                "Created a single-service board guild=%s channel=%s message=%s service=%s",
                guild_id,
                interaction.channel_id,
                message.id,
                target.key,
                extra={"guild_id": guild_id, "channel_id": interaction.channel_id,
                       "message_id": message.id, "service": target.key},
            )
            # TRANSLATORS: Reply after setting up a pinned board for one service or group.
            done = _("Live board for {name} created. It updates by itself.").format(
                name=self.display_group(target.name, _)
            )
        await self._reply(interaction, self.notice(done, settings))

    @tracker.command(name="refresh", description=_L("Refresh all live uptime tracker messages"))
    @app_commands.checks.cooldown(1, 60.0, key=lambda i: i.guild_id)
    @can_manage_guild()
    async def refresh_tracker(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        settings = await self.guild_render_settings(interaction.guild_id)
        count, alerts_sent = await self.run_status_cycle()
        text = self.refresh_result_text(count, alerts_sent, settings["translate"])
        await self._reply(interaction, self.notice(text, settings))

    @tracker.command(name="alerts", description=_L("Send status alerts to this channel"))
    @app_commands.describe(
        service=_L("Only send alerts for this service. Leave empty for every service."),
    )
    @app_commands.autocomplete(service=service_autocomplete)
    @can_manage_guild()
    async def setup_alerts(
        self, interaction: discord.Interaction, service: str | None = None
    ) -> None:
        settings = await self.guild_render_settings(interaction.guild_id)
        _ = settings["translate"]
        if not interaction.guild or not interaction.channel or self.bot.db is None:
            await self._reply(
                interaction,
                self.notice(
                    _("Cannot use this command here."),
                    settings,
                    warn=True,
                ),
            )
            return
        channel_id = interaction.channel_id
        if channel_id is None:
            await self._reply(
                interaction,
                self.notice(
                    _("Cannot use this command here."),
                    settings,
                    warn=True,
                ),
            )
            return
        channel = await self.resolve_tracker_channel(channel_id)
        if channel is None:
            await self._reply(
                interaction,
                self.notice(
                    _("Cannot use this command here."),
                    settings,
                    warn=True,
                ),
            )
            return
        if not self.bot_can_post(interaction):
            log.info(
                "Refused an alert setup in a channel the bot cannot post in guild=%s channel=%s",
                interaction.guild_id,
                channel_id,
                extra={"guild_id": str(interaction.guild_id), "channel_id": channel_id},
            )
            await self._reply(interaction, self.no_access_notice(
                settings, isinstance(interaction.channel, discord.Thread)
            ))
            return
        target = None
        if service and service.strip():
            data = await self._status_data()
            if not data:
                await self._reply(interaction, self.feed_error_notice(settings))
                return
            target = self.resolve_board_target(data, service)
            if target is None:
                await self._reply(interaction, self.unknown_target_notice(data, service, settings))
                return
        guild_id = str(interaction.guild_id)
        if target is not None and self._single_service_cap_hit(
            await self.bot.db.list_alert_channels(guild_id), target.key
        ):
            log.info(
                "Refused a single-service alert setup at the per-server cap guild=%s service=%s",
                guild_id,
                target.key,
                extra={"guild_id": guild_id, "service": target.key,
                       "limit": MAX_SINGLE_SERVICE_SETUPS},
            )
            await self._reply(
                interaction,
                self.notice(
                    # TRANSLATORS: Shown when a server already has the most single-service alert channels allowed.
                    _(
                        "This server already has {limit} single-service alert channels. "
                        "Remove one with /tracker stopalerts service: first."
                    ).format(limit=MAX_SINGLE_SERVICE_SETUPS),
                    settings,
                    warn=True,
                ),
            )
            return
        await self.bot.db.upsert_alert_channel(
            guild_id,
            str(channel_id),
            target.key if target else None,
            target.name if target else None,
        )
        if target is None:
            done = _("Status alerts will be sent to this channel.")
        else:
            log.info(
                "Set up single-service alerts guild=%s channel=%s service=%s",
                guild_id,
                channel_id,
                target.key,
                extra={"guild_id": guild_id, "channel_id": channel_id, "service": target.key},
            )
            # TRANSLATORS: Reply after pointing alerts for one service or group at a channel.
            done = _("Alerts for {name} will be sent to this channel.").format(
                name=self.display_group(target.name, _)
            )
        await self._reply(interaction, self.notice(done, settings))

    async def _status_data(self) -> StatusData | None:
        data = self.last_status
        if data is None:
            data = await self.fetch_status()
            if data:
                self.last_status = data
        return data

    async def group_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        data = await self._status_data()
        if not data:
            return []
        needle = current.casefold()
        return [
            app_commands.Choice(name=name[:100], value=name[:100])
            for name in self.group_services(data)
            if needle in name.casefold()
        ][:25]

    async def host_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        data = await self._status_data()
        if not data:
            return []
        needle = current.casefold()
        return [
            app_commands.Choice(
                name=str(service.get("name") or "?")[:100],
                value=str(service.get("id") or service.get("name") or "")[:100],
            )
            for service in self.visible_services(data)
            if needle in str(service.get("name") or "").casefold()
        ][:25]

    @app_commands.command(name="status", description=_L("Service status, by group or by host"))
    @app_commands.describe(
        group=_L("Show one group's services"),
        host=_L("Show one service in detail, with its uptime history"),
        state=_L("List every service currently in this state"),
    )
    @app_commands.choices(
        state=[
            # TRANSLATORS: Choice in a command that filters services by their state.
            app_commands.Choice(name=_L("Down"), value="DOWN"),
            # TRANSLATORS: Choice in that filter, and a service's state. Working, but not
            # properly.
            app_commands.Choice(name=_L("Degraded"), value="DEGRADED"),
            # TRANSLATORS: Choice in that same filter, meaning either state.
            app_commands.Choice(name=_L("Down or degraded"), value="DOWN,DEGRADED"),
        ]
    )
    @app_commands.autocomplete(group=group_autocomplete, host=host_autocomplete)
    async def status_slash(
        self,
        interaction: discord.Interaction,
        group: str | None = None,
        host: str | None = None,
        state: app_commands.Choice[str] | None = None,
    ) -> None:
        settings = await self.guild_render_settings(interaction.guild_id)
        _ = settings["translate"]
        await interaction.response.defer(ephemeral=True)
        data = await self._status_data()
        if not data:
            await self._reply(interaction, self.feed_error_notice(settings))
            return
        if host:
            service = self.find_service(data, host)
            if service is None:
                await self._reply(
                    interaction,
                    self.notice(
                        _("I could not find a service called {name}.").format(name=host),
                        settings,
                        warn=True,
                    ),
                )
                return
            detail = await self.fetch_service_detail(str(service["id"]))
            layout = HostLayout(self, detail or service, **settings)
            await interaction.followup.send(view=layout, ephemeral=True)
            return
        if group and group not in self.group_services(data):
            await self._reply(
                interaction,
                self.notice(
                    _("I could not find a group called {name}.").format(name=group),
                    settings,
                    warn=True,
                ),
            )
            return
        await interaction.followup.send(
            view=StatusLayout(
                self,
                data,
                group_name=group,
                states=tuple(state.value.split(",")) if state else (),
                **settings,
            ),
            ephemeral=True,
        )

    @tracker.command(name="settings", description=_L("Show this server's tracker settings"))
    @can_manage_guild()
    async def show_settings(self, interaction: discord.Interaction) -> None:
        settings = await self.guild_render_settings(interaction.guild_id)
        _ = settings["translate"]
        if not interaction.guild or self.bot.db is None:
            await self._reply(
                interaction,
                self.notice(
                    _("Cannot use this command here."),
                    settings,
                    warn=True,
                ),
            )
            return
        row = await self.bot.db.get_guild_settings(str(interaction.guild_id)) or {}
        # TRANSLATORS: Heading of the reply listing this server's tracker settings.
        lines = ["### " + _("Tracker settings")]
        for field in GUILD_SETTING_FIELDS:
            label = _(_SETTING_LABELS[field])
            override = row.get(field)
            if override is not None:
                lines.append(f"**{label}** · {override}")
                continue
            lines.append(
                f"**{label}** · "
                # TRANSLATORS: Shown beside a setting nobody has changed. {value} is the
                # inherited value.
                + _("{value} · default").format(value=self._default_setting_text(field, _))
            )
        lines.append("-# " + _("Change one with `/tracker set`."))
        await self._reply(interaction, self.notice("\n".join(lines), settings))

    def _default_setting_text(self, field: str, translate: Translator) -> str:
        """What an unchanged setting resolves to, as a reader would recognise it."""
        if field == "status_emoji":
            return self.get_state_emoji(
                "UP", getattr(self.bot.config, "STATUS_EMOJI_OVERRIDE", None)
            )
        default = getattr(self.bot.config, _SETTING_DEFAULTS[field])
        if field == "locale" and not default:
            _ = translate
            # TRANSLATORS: The language setting when nobody chose one: the server's own is used.
            return _("follows the server")
        if field == "status_page_url":
            return urlparse(str(default)).netloc or str(default)
        return str(default)

    @tracker.command(name="set", description=_L("Change a tracker setting for this server"))
    @app_commands.describe(
        field=_L("Which setting to change"),
        value=_L("The new value. Leave this empty to go back to the default."),
    )
    @app_commands.choices(
        field=[
            app_commands.Choice(name=_L("Status emoji"), value="status_emoji"),
            app_commands.Choice(name=_L("Status page URL"), value="status_page_url"),
            app_commands.Choice(name=_L("Language"), value="locale"),
        ]
    )
    @can_manage_guild()
    async def set_setting(
        self,
        interaction: discord.Interaction,
        field: app_commands.Choice[str],
        value: str | None = None,
    ) -> None:
        settings = await self.guild_render_settings(interaction.guild_id)
        _ = settings["translate"]
        if not interaction.guild or self.bot.db is None:
            await self._reply(
                interaction,
                self.notice(
                    _("Cannot use this command here."),
                    settings,
                    warn=True,
                ),
            )
            return
        guild_id = str(interaction.guild_id)
        label = _(_SETTING_LABELS[field.value])
        if value is None or not value.strip():
            await self.bot.db.set_guild_setting(guild_id, field.value, None)
            self.invalidate_guild_settings(guild_id)
            default = self._default_setting_text(field.value, _)
            # TRANSLATORS: Reply after clearing a setting. {setting} is one of the setting
            # labels.
            text = _("{setting} is back to the default: {value}").format(
                setting=label, value=default
            )
            await self._reply(interaction, self.notice(text, settings))
            return
        cleaned, error = validate_guild_setting(field.value, value, _)
        if error:
            await self._reply(interaction, self.notice(error, settings, warn=True))
            return
        await self.bot.db.set_guild_setting(guild_id, field.value, cleaned)
        self.invalidate_guild_settings(guild_id)
        await self._reply(
            interaction,
            self.notice(
                _("{setting} is now {value}. It applies from the next refresh.").format(
                    setting=label, value=cleaned
                ),
                settings,
            ),
        )

    @tracker.command(name="stopalerts", description=_L("Stop sending status alerts in this guild"))
    @app_commands.describe(
        service=_L("Only stop alerts for this service. Leave empty for the server-wide alerts."),
    )
    @app_commands.autocomplete(service=service_autocomplete)
    @can_manage_guild()
    async def remove_alerts(
        self, interaction: discord.Interaction, service: str | None = None
    ) -> None:
        settings = await self.guild_render_settings(interaction.guild_id)
        _ = settings["translate"]
        if not interaction.guild or self.bot.db is None:
            await self._reply(
                interaction,
                self.notice(
                    _("Cannot use this command here."),
                    settings,
                    warn=True,
                ),
            )
            return
        await interaction.response.defer(ephemeral=True)
        guild_id = str(interaction.guild_id)
        setups = await self.bot.db.list_alert_channels(guild_id)
        if service and service.strip():
            stored = self.match_stored_target(setups, service, await self._status_data())
            if stored is None:
                # TRANSLATORS: Reply when asked to stop alerts for a service this
                # server never set up alerts for.
                detail = _("There are no alerts for {name} in this server.").format(
                    name=service.strip()[:CHOICE_LIMIT]
                )
                await self._reply(interaction, self.notice(detail, settings, warn=True))
                return
            await self.bot.db.delete_alert_channel(guild_id, str(stored["service"]))
            name = str(stored.get("service_name") or stored["service"])
            log.info(
                "Stopped single-service alerts guild=%s service=%s",
                guild_id,
                stored["service"],
                extra={"guild_id": guild_id, "service": stored["service"]},
            )
            # TRANSLATORS: Reply after stopping the alerts for one service or group.
            detail = _("Stopped alerts for {name}.").format(name=self.display_group(name, _))
            await self._reply(interaction, self.notice(detail, settings))
            return
        await self.bot.db.delete_alert_channel(guild_id)
        removed = await self.delete_panels(guild_id)
        # TRANSLATORS: Reply after stopping the alerts that cover every service.
        detail = _("Stopped the server-wide alerts.")
        if removed:
            detail += " " + _.ngettext(
                "{n} panel removed.", "{n} panels removed.", removed
            ).format(n=removed)
        remaining = sum(1 for row in setups if row.get("service"))
        if remaining:
            detail += " " + _.ngettext(
                "{count} alert setup for a single service is still on.",
                "{count} alert setups for single services are still on.",
                remaining,
            ).format(count=remaining)
        await self._reply(interaction, self.notice(detail, settings))

    @tracker.command(
        name="remove",
        description=_L("Stop tracking the live uptime message for this guild"),
    )
    @app_commands.describe(
        service=_L("Only remove the board for this service. Leave empty to remove every board."),
    )
    @app_commands.autocomplete(service=service_autocomplete)
    @can_manage_guild()
    async def remove_tracker(
        self, interaction: discord.Interaction, service: str | None = None
    ) -> None:
        settings = await self.guild_render_settings(interaction.guild_id)
        _ = settings["translate"]
        if not interaction.guild or self.bot.db is None:
            await self._reply(
                interaction,
                self.notice(
                    _("Cannot use this command here."),
                    settings,
                    warn=True,
                ),
            )
            return
        await interaction.response.defer(ephemeral=True)
        guild_id = str(interaction.guild_id)
        # The board goes with its record. Left behind it reads as current rather
        # than as stopped, being the same message that was accurate a moment ago.
        boards = await self.bot.db.list_tracked_messages(guild_id)
        if service and service.strip():
            stored = self.match_stored_target(boards, service, await self._status_data())
            if stored is None:
                # TRANSLATORS: Reply when asked to remove a board for a service this
                # server has no board for.
                detail = _("There’s no board for {name} in this server.").format(
                    name=service.strip()[:CHOICE_LIMIT]
                )
                await self._reply(interaction, self.notice(detail, settings, warn=True))
                return
            await self.bot.db.delete_tracked_message(guild_id, str(stored["service"]))
            name = str(stored.get("service_name") or stored["service"])
            log.info(
                "Removed a single-service board guild=%s service=%s",
                guild_id,
                stored["service"],
                extra={"guild_id": guild_id, "service": stored["service"]},
            )
            # TRANSLATORS: Reply after removing the pinned board for one service or group.
            detail = _("Removed the board for {name}.").format(name=self.display_group(name, _))
            if not await self._delete_board_message(stored, guild_id):
                detail += " " + _(
                    "The board itself could not be deleted and is now stale."
                )
            await self._reply(interaction, self.notice(detail, settings))
            return
        # Every board the guild has, full and single-service alike.
        await self.bot.db.delete_tracked_message(guild_id)
        stale = 0
        for stored in boards:
            stale += not await self._delete_board_message(stored, guild_id)
        if len(boards) > 1:
            detail = _.ngettext(
                "Removed {count} tracked uptime message for this guild.",
                "Removed {count} tracked uptime messages for this guild.",
                len(boards),
            ).format(count=len(boards))
        else:
            detail = _("Removed the tracked uptime message for this guild.")
        if stale:
            detail += " " + _(
                "The board itself could not be deleted and is now stale."
            )
        await self._reply(interaction, self.notice(detail, settings))

    # Read-only and ephemeral, so it sits beside /uptime rather than inside the
    # manager-gated group: an outage is what an ordinary member wants to look up.
    # Top-level and open to anyone, like /incidents: a member wanting to know
    # who made this, or how to run their own, is not a server manager.
    @app_commands.command(name="about", description=_L("Who made this bot, and how to run your own"))
    @app_commands.checks.cooldown(1, 10.0, key=lambda i: i.guild_id)
    async def about_slash(self, interaction: discord.Interaction) -> None:
        settings = await self.guild_render_settings(
            str(interaction.guild_id) if interaction.guild_id else None
        )
        await interaction.response.send_message(
            view=AboutLayout(self, **settings), ephemeral=True
        )

    # TRANSLATORS: An outage affects services, not people.
    @app_commands.command(name="incidents", description=_L("Recent outages and the services they affected"))
    @app_commands.checks.cooldown(1, 10.0, key=lambda i: i.guild_id)
    async def incidents_slash(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        settings = await self.guild_render_settings(
            str(interaction.guild_id) if interaction.guild_id else None
        )
        rows = await self.fetch_incidents()
        layout = IncidentHistoryLayout(
            self,
            format_page_incidents(
                rows,
                translate=settings["translate"],
                markers=self.incident_markers(settings["healthy"]),
            ),
            note=incident_history_note(rows, translate=settings["translate"]),
            **settings,
        )
        await interaction.followup.send(view=layout, ephemeral=True)

    @app_commands.command(name="uptime", description=_L("View live service uptime"))
    async def uptime_slash(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        await self.send_uptime_response(
            lambda view: interaction.followup.send(view=view, ephemeral=True),
            lambda view: interaction.followup.send(view=view, ephemeral=True),
            guild_id=interaction.guild_id,
        )


async def setup(bot: "DiscordUptimeTrackerBot") -> None:
    await bot.add_cog(UptimeCog(bot))
