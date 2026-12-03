"""The IbbyLabs kit as Discord renders it: accents, app emoji, thumbnails, links.

Discord ships no custom CSS, so the kit reaches a message through the container
accent, application emoji in the kit's signal colours, section thumbnails and
wording. Every helper here degrades to plain unicode when an emoji is missing.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Iterable, Mapping

import discord
from discord import ui

from i18n import Translator, translator_for

if TYPE_CHECKING:
    from cogs.uptime import UptimeCog

log = logging.getLogger("uptimebot.ui.kit")

PERIWINKLE = 0x7C8CFF
UP_GREEN = 0x5BD69A
WARN_AMBER = 0xF0A93B
DOWN_RED = 0xFF6B6B
MAINT_GREY = 0xB9B6B0
IDLE_GREY = 0x8F8C87

_STATE_ACCENT = {
    "UP": PERIWINKLE,
    "DEGRADED": WARN_AMBER,
    "RECOVERING": WARN_AMBER,
    "DOWN": DOWN_RED,
    "MAINTENANCE": MAINT_GREY,
    "UNKNOWN": IDLE_GREY,
}

# Application emoji names, as scripts/upload_app_emoji.py uploads them.
STATE_EMOJI_NAMES = {
    "UP": "up",
    "DOWN": "down",
    "DEGRADED": "warn",
    "RECOVERING": "warn",
    "MAINTENANCE": "maint",
    "UNKNOWN": "idle",
}
FALLBACK_EMOJI = {
    "DOWN": "🔴",
    "DEGRADED": "🟡",
    "RECOVERING": "🟡",
    "MAINTENANCE": "🛠️",
    "UNKNOWN": "⚪",
}
_STATE_THUMBNAIL = {
    "UP": "thumb_up",
    "DOWN": "thumb_down",
    "DEGRADED": "thumb_warn",
    "RECOVERING": "thumb_warn",
}
BOARD_THUMBNAIL = "thumb_uptime"
BRAND_THUMBNAIL = "thumb_ibbylabs"
APP_EMOJI_NAMES = (
    *dict.fromkeys(STATE_EMOJI_NAMES.values()),
    *dict.fromkeys(_STATE_THUMBNAIL.values()),
    BOARD_THUMBNAIL,
    BRAND_THUMBNAIL,
)
EMOJI_CDN = "https://cdn.discordapp.com/emojis/{id}.png"
BULLETIN_MARK = "📢"

# A Components V2 message allows 40 components. A detail row costs three.
MAX_DETAIL_SECTIONS = 6


def default_settings() -> dict[str, Any]:
    """Render settings for when a guild's own could not be read."""
    return {"healthy": None, "page_url": None, "translate": translator_for(None)}


def state_accent(state: str | None) -> int:
    return _STATE_ACCENT.get(str(state or "").upper(), PERIWINKLE)


@dataclass(frozen=True)
class EmojiKit:
    """The application emoji this bot found at startup, by name."""

    ids: Mapping[str, int] = field(default_factory=dict)

    @classmethod
    def from_emojis(cls, emojis: Iterable[Any]) -> EmojiKit:
        wanted = set(APP_EMOJI_NAMES)
        return cls({e.name: int(e.id) for e in emojis if e.name in wanted})

    def inline(self, name: str) -> str | None:
        emoji_id = self.ids.get(name)
        return f"<:{name}:{emoji_id}>" if emoji_id else None

    def url(self, name: str) -> str | None:
        emoji_id = self.ids.get(name)
        return EMOJI_CDN.format(id=emoji_id) if emoji_id else None

    def missing(self) -> list[str]:
        return [name for name in APP_EMOJI_NAMES if name not in self.ids]


EMPTY_KIT = EmojiKit()


def kit_for(bot: Any) -> EmojiKit:
    kit = getattr(bot, "emoji_kit", None)
    return kit if isinstance(kit, EmojiKit) else EMPTY_KIT


def state_thumbnail(kit: EmojiKit, state: str) -> str | None:
    name = _STATE_THUMBNAIL.get(str(state).upper())
    return kit.url(name) if name else None


def head(text: str, thumbnail: str | None) -> ui.Item[Any]:
    """A heading block, with the thumbnail beside it when there is one."""
    if thumbnail:
        return ui.Section(ui.TextDisplay(text), accessory=ui.Thumbnail(thumbnail))
    return ui.TextDisplay(text)


def credit_line(version: str, translate: Translator) -> str:
    _ = translate
    # TRANSLATORS: Credit line at the foot. {brand} is a company name and is never
    # translated.
    credit = _("Developed by {brand}").format(brand="IbbyLabs")
    return f"-# {credit} · v{version}"


def alerts_url(page_url: str) -> str:
    return page_url.rstrip("/") + "/?subscribe=1"


def incidents_url(page_url: str) -> str:
    return page_url.rstrip("/") + "/incidents"


def link_buttons(
    page_url: str, translate: Translator, *, alerts: bool = True
) -> list[ui.Button[Any]]:
    _ = translate
    # TRANSLATORS: Link button label, opens the status website.
    buttons = [ui.Button(label=_("Status page"), url=page_url)]
    if alerts:
        # TRANSLATORS: Link button label, opens the status website where alerts are set up.
        buttons.append(ui.Button(label=_("Get alerts"), url=alerts_url(page_url)))
    return buttons


def parse_time(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


_COMPLETE_MARKUP = re.compile(r"\[[^\]\n]*\]\([^)\s]*\)|<t:-?\d+(?::[tTdDfFR])?>")
_MARKUP_OPENERS = ("[", "<t:")


def safe_cut(text: str, limit: int) -> str:
    """`text` cut to at most `limit` characters without splitting Discord markup.

    Backs off to before an unclosed link, timestamp or bold marker, then to a
    word boundary, and ends with an ellipsis.
    """
    if len(text) <= limit:
        return text
    cut = text[: max(0, limit - 1)]
    closed_until = 0
    for match in _COMPLETE_MARKUP.finditer(cut):
        closed_until = match.end()
    opened = max(cut.rfind(opener, closed_until) for opener in _MARKUP_OPENERS)
    if opened >= 0:
        cut = cut[:opened]
    if cut.count("**") % 2:
        cut = cut[: cut.rfind("**")]
    space = cut.rfind(" ")
    if space > len(cut) // 2 and not _inside_markup(cut, space):
        cut = cut[:space]
    return cut.rstrip() + "…"


def _inside_markup(text: str, index: int) -> bool:
    return any(m.start() < index < m.end() for m in _COMPLETE_MARKUP.finditer(text))


def percent_value(value: Any) -> float | None:
    """A published percentage as a number, or None when it is missing or not one."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def percent_text(value: Any, translate: Translator, places: int) -> str:
    """A percentage in the reader's notation, or a dash when there is none."""
    number = percent_value(value)
    if number is None:
        return "—"
    if number >= 100:
        return translate.percent(100, 0)
    return translate.percent(number, places)


def seconds_between(start: Any, end: Any = None) -> float | None:
    began = parse_time(start)
    if began is None:
        return None
    finished = parse_time(end) if end else datetime.now(timezone.utc)
    if finished is None:
        return None
    return max(0.0, (finished - began).total_seconds())


def shown_span_text(start: Any, end: Any, translate: Translator) -> str | None:
    """A finished span as readers see it beside its from-to times.

    Counted in whole minutes between the minute each time shows, so "22:44 to
    22:46" always reads 2 min; "under a minute" only when both show the same minute.
    """
    _ = translate
    began = parse_time(start)
    finished = parse_time(end) if end else None
    if began is None or finished is None:
        return None
    minutes = int(finished.timestamp() // 60) - int(began.timestamp() // 60)
    if minutes <= 0:
        # TRANSLATORS: How long an outage lasted when it started and ended in the same minute.
        return _("under a minute")
    return duration_text(minutes * 60, translate)


DAYS_AFTER_HOURS = 48


def duration_text(seconds: float, translate: Translator) -> str:
    """A span as "35 min", "37 h 49 min", or "3 d 4 h" from two days on."""
    _ = translate
    minutes_total = max(1, int(seconds // 60))
    if minutes_total < 60:
        # TRANSLATORS: A length of time in minutes, abbreviated.
        return _("{minutes} min").format(minutes=minutes_total)
    hours, minutes = divmod(minutes_total, 60)
    if hours >= DAYS_AFTER_HOURS:
        days, hours = divmod(hours, 24)
        # TRANSLATORS: A length of time in days and hours, abbreviated.
        return _("{days} d {hours} h").format(days=days, hours=hours)
    if not minutes:
        # TRANSLATORS: A length of time in whole hours, abbreviated.
        return _("{hours} h").format(hours=hours)
    # TRANSLATORS: A length of time in hours and minutes, abbreviated.
    return _("{hours} h {minutes} min").format(hours=hours, minutes=minutes)


_PROXY_STATUS = re.compile(r"status=(\d{3})")
_HTTP_STATUS = re.compile(r"^HTTP \d{3}$")


def is_status_code(error: Any) -> bool:
    """True when an error is just an HTTP status, which reads as a noun."""
    text = str(error or "").strip()
    return bool(_HTTP_STATUS.match(text) or _PROXY_STATUS.search(text))


def plain_cause(error: Any, translate: Translator | None = None) -> str:
    """A check error as a reader would say it. Unknown errors pass through."""
    _ = translate or translator_for(None)
    text = str(error or "").strip()
    if not text:
        return ""
    low = text.casefold()
    if low.startswith("timeout") or "timed out" in low:
        # TRANSLATORS: Why a service is down: the check gave up waiting for an answer.
        return _("Didn’t answer in time")
    if "empty" in low and "stream" in low or "no streams" in low:
        # TRANSLATORS: Why a service is down: it answered but offered nothing to play.
        return _("Returned no streams")
    proxied = _PROXY_STATUS.search(text)
    if proxied:
        # TRANSLATORS: Why a service is down. {status} is an HTTP status code such as 503.
        return _("HTTP {status}").format(status=proxied.group(1))
    first = text.splitlines()[0]
    return first if len(first) <= 120 else first[:119] + "…"


@dataclass(frozen=True)
class DetailRow:
    """A body row that gets a Details button opening one service."""

    text: str
    service_id: str


# A separator between blocks of rows.
BREAK = object()


DETAILS_PREFIX = "uptime_host:"
CUSTOM_ID_LIMIT = 100


def details_fit(service_id: str) -> bool:
    """True when a Details button for this service fits Discord's custom id limit."""
    return bool(service_id) and len(DETAILS_PREFIX + service_id) <= CUSTOM_ID_LIMIT


class HostDetailsButton(
    ui.DynamicItem[ui.Button[Any]], template=r"uptime_host:(?P<service_id>.+)"
):
    """Opens one service's detail view, privately, from any message.

    Dynamic so a button on a board or alert posted before a restart still works.
    """

    def __init__(self, service_id: str, label: str) -> None:
        super().__init__(
            ui.Button(
                label=label,
                style=discord.ButtonStyle.secondary,
                custom_id=DETAILS_PREFIX + service_id,
            )
        )
        self.service_id = service_id

    @classmethod
    async def from_custom_id(
        cls,
        interaction: discord.Interaction,
        item: ui.Button[Any],
        match: re.Match[str],
    ) -> HostDetailsButton:
        return cls(match["service_id"], item.label or "")

    async def callback(self, interaction: discord.Interaction) -> None:
        cog: UptimeCog | None = interaction.client.get_cog("UptimeCog")  # type: ignore[assignment]
        if cog is not None:
            await cog.open_host_detail(interaction, self.service_id)
            return
        log.warning("A Details button was pressed while the tracker was not loaded")
        settings = default_settings()
        _ = settings["translate"]
        view = NoticeLayout(
            _("Something went wrong."), _("Try again in a minute."), warn=True, **settings
        )
        try:
            await interaction.response.send_message(view=view, ephemeral=True)
        except discord.HTTPException as exc:
            log.warning("Could not answer a Details button: %s", exc)


def details_button(service_id: str, translate: Translator) -> HostDetailsButton:
    _ = translate
    # TRANSLATORS: Button beside a service, opens its detail view.
    return HostDetailsButton(service_id, _("Details"))


def render_rows(
    rows: list[Any],
    translate: Translator,
    *,
    max_sections: int = MAX_DETAIL_SECTIONS,
    chunk: Any = None,
) -> list[ui.Item[Any]]:
    """Rows as components: text packed into displays, detail rows as sections.

    A detail row past `max_sections` renders as text without its button, so a
    long outage list stays complete inside the component limit.
    """
    items: list[ui.Item[Any]] = []
    pending: list[str] = []
    sections = 0

    def flush() -> None:
        if not pending:
            return
        texts = chunk(pending) if chunk else ["\n".join(pending)]
        items.extend(ui.TextDisplay(text) for text in texts)
        pending.clear()

    for row in rows:
        if row is BREAK:
            flush()
            if items and not isinstance(items[-1], ui.Separator):
                items.append(ui.Separator())
            continue
        if isinstance(row, DetailRow):
            if sections < max_sections and details_fit(row.service_id):
                flush()
                items.append(
                    ui.Section(
                        ui.TextDisplay(row.text),
                        accessory=details_button(row.service_id, translate),
                    )
                )
                sections += 1
            else:
                pending.append(row.text)
            continue
        pending.append(str(row))
    flush()
    while items and isinstance(items[-1], ui.Separator):
        items.pop()
    return items


class NoticeLayout(ui.LayoutView):
    """A short private reply in a small container."""

    def __init__(
        self,
        title: str,
        detail: str | None = None,
        *,
        warn: bool = False,
        marker: str | None = None,
        page_link: bool = False,
        healthy: str | None = None,
        page_url: str | None = None,
        translate: Translator | None = None,
    ) -> None:
        super().__init__(timeout=None)
        _ = translate or translator_for(None)
        del healthy
        text = f"{marker} **{title}**" if warn and marker else (f"**{title}**" if warn else title)
        if detail:
            text += f"\n-# {detail}"
        children: list[ui.Item[Any]] = [ui.TextDisplay(text)]
        if page_link and page_url:
            children.append(ui.ActionRow(*link_buttons(page_url, _, alerts=False)))
        self.add_item(
            ui.Container(*children, accent_colour=WARN_AMBER if warn else PERIWINKLE)
        )
