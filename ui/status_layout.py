from typing import TYPE_CHECKING, Any, Callable

import discord
from discord import ui

import status_api
from i18n import Translator, translator_for
from ui.host_layout import (  # noqa: F401  re-exported for callers and tests
    HostLayout,
    _state_word,
    collapse_timeline,
)
from ui.kit import (
    BOARD_THUMBNAIL,
    BRAND_THUMBNAIL,
    BREAK,
    MAX_DETAIL_SECTIONS,
    DOWN_RED,
    PERIWINKLE,
    UP_GREEN,
    DetailRow,
    credit_line,
    details_button,
    details_fit,
    head,
    incidents_url,
    kit_for,
    link_buttons,
    render_rows,
    state_accent,
    state_thumbnail,
)

if TYPE_CHECKING:
    from cogs.uptime import UptimeCog

ACCENT = PERIWINKLE
# A Components V2 message allows 40 components and 4000 display characters.
# Group lines go in one text display rather than one each, which is what keeps
# a 19-group board inside both.
MAX_CHARS = 4000
SELECT_OPTION_LIMIT = 25
BOARD_DETAIL_SECTIONS = 5


# Redirects rather than the destinations, so reissuing a link is one change
# here rather than an edit everywhere it has been pasted.
BRAND_SITE_URL = "https://ibbylabs.dev"
KOFI_URL = "https://kofi.ibbylabs.dev"
COMMUNITY_URL = "https://discord.ibbylabs.dev"
DM_URL = "https://dm.ibbylabs.dev"
SOURCE_URL = "https://github.com/IbbyLabs/DiscordUptimeTrackerBot"

CHUNK_CHARS = 1000
MAX_BODY_CHUNKS = 3


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _body_chunks(
    lines: list[str], max_chunks: int = MAX_BODY_CHUNKS
) -> tuple[list[str], int]:
    """Whole lines packed into text displays, plus how many did not fit.

    Splitting beats trimming: a trimmed board looks complete while a service is
    missing from it. The caller renders the dropped count so the gap is visible.
    """
    chunks: list[str] = []
    current: list[str] = []
    length = 0
    for index, line in enumerate(lines):
        if current and length + len(line) + 1 > CHUNK_CHARS:
            chunks.append("\n".join(current))
            if len(chunks) == max_chunks:
                return chunks, len(lines) - index
            current, length = [], 0
        current.append(line)
        length += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks, 0


def _more_line(dropped: int, translate: Translator) -> str:
    # TRANSLATORS: The board hit its size limit. Sits under a truncated list.
    return "-# " + translate.ngettext(
        "{count} more not shown here",
        "{count} more not shown here",
        dropped,
    ).format(count=dropped)


# Display characters kept free under MAX_CHARS, so a measured fit is not exact.
TEXT_MARGIN = 200
TEXT_BUDGET = MAX_CHARS - TEXT_MARGIN

Build = Callable[[list[int]], list[ui.Item[Any]]]


def _chunk_all(lines: list[str]) -> list[str]:
    return _body_chunks(lines, max_chunks=len(lines) or 1)[0]


def _rows(
    rows: list[Any], keep: int, translate: Translator, max_sections: int = MAX_DETAIL_SECTIONS
) -> list[ui.Item[Any]]:
    """The first `keep` rows, and a line counting the rest."""
    items = render_rows(rows[:keep], translate, max_sections=max_sections, chunk=_chunk_all)
    dropped = sum(1 for row in rows[keep:] if row is not BREAK)
    if dropped:
        items.append(ui.TextDisplay(_more_line(dropped, translate)))
    return items


def _fitted(
    build: Build, sizes: list[int], stages: list[tuple[int, int]], accent: int
) -> ui.Container:
    """Build with every row, then with fewer until the text is under budget.

    Measured rather than estimated: emoji ids, names and errors vary too much in
    length for a fixed row count to hold. `stages` lists (body, floor) in the
    order rows are given up.
    """
    keep = list(sizes)
    while True:
        container = ui.Container(*build(keep), accent_colour=accent)
        over = container.content_length() - TEXT_BUDGET
        if over <= 0:
            return container
        for body, floor in stages:
            if keep[body] > floor:
                keep[body] = max(floor, keep[body] - max(1, over // 400))
                break
        else:
            return container


class GroupSelect(ui.Select["StatusLayout"]):
    def __init__(
        self,
        cog: "UptimeCog",
        data: dict[str, Any],
        current: str | None,
        translate: Translator | None = None,
    ) -> None:
        _ = translate or translator_for(None)
        groups = list(cog.group_services(data).keys())
        options = [
            discord.SelectOption(
                label=_truncate(cog.display_group(name, _), 100),
                value=name[:100],
                default=name == current,
            )
            for name in groups[:SELECT_OPTION_LIMIT]
        ]
        super().__init__(
            # TRANSLATORS: Placeholder text in a dropdown listing the service groups.
            placeholder=_("Show a group…"),
            options=options,
            custom_id="uptime_group_select",
        )
        self.cog = cog

    async def callback(self, interaction: discord.Interaction) -> None:
        data = self.cog.last_status or await self.cog.fetch_status()
        settings = await self.cog.settings_or_default(interaction.guild_id)
        if not data:
            await interaction.response.send_message(
                view=self.cog.feed_error_notice(settings), ephemeral=True
            )
            return
        group_name = self.values[0]
        layout = StatusLayout(self.cog, data, group_name=group_name, **settings)
        await interaction.response.send_message(view=layout, ephemeral=True)


class StatusLayout(ui.LayoutView):
    """The status board as Components V2.

    `group_name` picks the detail view for one group and `states` a filtered
    list; without either the board is the summary every group gets one line of.
    `service_id` draws one service, `missing` a board whose service left the
    page, and `board` marks a pinned message, which carries the credit.
    `scope_name` names a board drawn from a narrowed payload in place of the
    tracker's own name.
    """

    def __init__(
        self,
        cog: "UptimeCog",
        data: dict[str, Any],
        *,
        healthy: str | None = None,
        page_url: str | None = None,
        group_name: str | None = None,
        states: tuple[str, ...] = (),
        service_id: str | None = None,
        missing: str | None = None,
        board: bool = False,
        scope_name: str | None = None,
        translate: Translator | None = None,
    ) -> None:
        super().__init__(timeout=None)
        self._ = translate or translator_for(None)
        self.cog = cog
        self.data = data
        self.scope_name = scope_name
        self.healthy = healthy
        self.page_url = page_url = page_url or cog.bot.config.STATUS_PAGE_URL
        groups = cog.group_services(data)

        if missing is not None:
            state, body, sizes, stages = self._missing(missing)
        elif service_id is not None:
            state, body, sizes, stages = self._single(service_id)
        elif group_name is not None:
            state, body, sizes, stages = self._group(group_name, groups.get(group_name, []))
        elif states:
            state, body, sizes, stages = self._filtered(states)
        else:
            state, body, sizes, stages = self._board(groups)

        def build(keep: list[int]) -> list[ui.Item[Any]]:
            children = [*body(keep), ui.Separator()]
            if groups:
                children.append(ui.ActionRow(GroupSelect(cog, data, group_name, self._)))
            children.append(ui.ActionRow(*link_buttons(page_url, self._)))
            if board or (group_name is None and not states and service_id is None):
                # Credit only. A board sits in a channel permanently, so anything
                # that does not change does not belong on it; the links live in /about.
                children.append(ui.TextDisplay(credit_line(cog.bot.version, self._)))
            return children

        self.add_item(_fitted(build, sizes, stages, state_accent(state)))

    def _checked(self) -> str:
        _ = self._
        generated = self.cog.last_updated_unix(self.data)
        if generated is None:
            # TRANSLATORS: Small print replacing the timestamp when the status page gave none.
            return _("The status page did not say when this was generated")
        # TRANSLATORS: Small print. {when} renders as "3 minutes ago".
        return _("checked {when}").format(when=f"<t:{generated}:R>")

    def _with_staleness(self, text: str) -> str:
        # Under the headline rather than buried: a board that stopped updating
        # reads as current, which is the failure this exists to prevent.
        stale = self.cog.staleness_line(self.data, self._)
        return f"{text}\n{stale}" if stale else text

    def _board(self, groups: dict[str, list[Any]]) -> tuple[Any, ...]:
        cog, _ = self.cog, self._
        state, headline = cog.status_headline(cog.visible_services(self.data), self.data, _)
        thumbnail = None
        if state == "UP":
            thumbnail = kit_for(cog.bot).url(BOARD_THUMBNAIL)
        else:
            thumbnail = state_thumbnail(kit_for(cog.bot), state)
        if not thumbnail:
            headline = f"{cog.get_state_emoji(state, self.healthy)} {headline}"
        sub = " · ".join(
            [
                self.scope_name or cog.tracker_name(self.data),
                *cog.board_counts(self.data, _),
                self._checked(),
            ]
        )
        heading = self._with_staleness(f"## {headline}\n-# {sub}")
        problems = cog.problem_rows(self.data, self.healthy, _)
        # The operator wrote it because a state cannot say it.
        bulletin = cog.bulletin(self.data)
        note = cog.board_bulletin_text(bulletin, _) if bulletin else ""
        lines = [
            cog.group_summary_line(
                cog.display_group(name, _),
                items,
                self.healthy,
                cog.published_group_state(self.data, name),
                _,
            )
            for name, items in groups.items()
        ]

        def body(keep: list[int]) -> list[ui.Item[Any]]:
            children: list[ui.Item[Any]] = [head(heading, thumbnail)]
            if problems:
                children.append(ui.Separator())
                children.extend(_rows(problems, keep[0], _, BOARD_DETAIL_SECTIONS))
            if note:
                children.extend([ui.Separator(), ui.TextDisplay(note)])
            children.append(ui.Separator())
            children.extend(_rows(lines, keep[1], _))
            return children

        sections = min(len(problems), BOARD_DETAIL_SECTIONS)
        # Problems past the sections go first, then group lines, then sections.
        return state, body, [len(problems), len(lines)], [(0, sections), (1, 0), (0, 0)]

    def _group(
        self, group_name: str, items: list[dict[str, Any]]
    ) -> tuple[Any, ...]:
        cog, _ = self.cog, self._
        up = sum(1 for item in items if status_api.service_state(item) == "UP")
        state = cog.published_group_state(self.data, group_name) or (
            "UP" if up == len(items) else "DOWN"
        )
        title = f"## {cog.display_group(group_name, _)}\n-# " + _(
            "{up} of {total} up"
        ).format(up=up, total=len(items)) + f" · {self._checked()}"
        has_auth = any(item.get("requiresAuth") for item in items)
        lines = cog._detail_lines(items, has_auth, self.healthy, self.page_url, _)
        return state, *self._listing(title, lines)

    def _single(self, service_id: str) -> tuple[Any, ...]:
        cog, _ = self.cog, self._
        service = next(
            (s for s in cog.visible_services(self.data) if str(s.get("id") or "") == service_id),
            None,
        )
        if service is None:
            return self._missing(service_id)
        group = str(service.get("group") or "")
        sub = " · ".join(part for part in (group, self._checked()) if part)
        title = f"## {service.get('name') or service_id}\n-# {sub}"
        lines = cog._detail_lines(
            [service], bool(service.get("requiresAuth")), self.healthy, self.page_url, _
        )
        return status_api.display_state(service), *self._listing(title, lines)

    def _missing(self, name: str) -> tuple[Any, ...]:
        cog, _ = self.cog, self._
        title = f"## {name}\n-# {self._checked()}"
        # TRANSLATORS: On a pinned board for one service, once the status page no
        # longer lists that service.
        gone = _("This service isn’t on the board any more. It may have been renamed or removed.")
        marker = cog.get_state_emoji("DEGRADED", self.healthy)
        return "DEGRADED", *self._listing(title, [f"{marker} {gone}"])

    def _listing(self, title: str, lines: list[str]) -> tuple[Any, ...]:
        heading = self._with_staleness(title)

        def body(keep: list[int]) -> list[ui.Item[Any]]:
            return [ui.TextDisplay(heading), ui.Separator(), *_rows(lines, keep[0], self._)]

        return body, [len(lines)], [(0, 0)]

    def _filtered(self, states: tuple[str, ...]) -> tuple[Any, ...]:
        cog, _ = self.cog, self._
        wanted = {state.upper() for state in states}
        matched = [
            service
            for service in cog.visible_services(self.data)
            if status_api.service_state(service) in wanted
        ]
        if matched:
            lines = cog._detail_lines(matched, False, self.healthy, self.page_url, _)
        else:
            lines = [_("Nothing in that state right now.")]
        # TRANSLATORS: Says the board is showing only some services. {states} is a list of
        # state names.
        filtered = _("Filtered to {states}").format(
            states=", ".join(_state_word(st, _).lower() for st in states)
        )
        title = f"## {cog.tracker_name(self.data)}\n-# {filtered} · {self._checked()}"
        worst = "DOWN" if "DOWN" in wanted and matched else ("DEGRADED" if matched else "UP")
        return worst, *self._listing(title, lines)


class PanelLayout(ui.LayoutView):
    """One persistent panel, kept current in the alert channel.

    `lines` holds text rows, `DetailRow`s that get a Details button, and `BREAK`
    for a separator. `note` sits above them and is never trimmed. `history`
    swaps Status page and Get alerts for a link to the full incident list.
    """

    def __init__(
        self,
        cog: "UptimeCog",
        heading: str,
        lines: list[Any],
        accent: int,
        *,
        history: bool = False,
        note: str = "",
        healthy: str | None = None,
        page_url: str | None = None,
        translate: Translator | None = None,
    ) -> None:
        super().__init__(timeout=None)
        self._ = _ = translate or translator_for(None)
        del healthy
        page_url = page_url or cog.bot.config.STATUS_PAGE_URL

        def build(keep: list[int]) -> list[ui.Item[Any]]:
            lead: list[ui.Item[Any]] = []
            if note:
                lead = [ui.TextDisplay(note), *([ui.Separator()] if lines else [])]
            if history:
                # TRANSLATORS: Link button label, opens the full list of past outages.
                buttons = [ui.Button(label=_("All incidents"), url=incidents_url(page_url))]
            else:
                buttons = link_buttons(page_url, _)
            return [
                ui.TextDisplay(heading),
                ui.Separator(),
                *lead,
                *_rows(lines, keep[0], _),
                ui.Separator(),
                ui.ActionRow(*buttons),
                ui.TextDisplay(credit_line(cog.bot.version, _)),
            ]

        self.add_item(_fitted(build, [len(lines)], [(0, 0)], accent))


class AlertLayout(ui.LayoutView):
    """One outage or recovery announcement, posted fresh in the alert channel.

    `lines` comes from build_page_incident_messages: a `DetailRow` per incident
    and plain notes. A single incident is named in the heading, so its row
    becomes the Details button rather than a repeat of the heading.
    """

    def __init__(
        self,
        cog: "UptimeCog",
        kind: str,
        heading: str,
        lines: list[Any],
        *,
        live_url: str | None = None,
        healthy: str | None = None,
        page_url: str | None = None,
        translate: Translator | None = None,
    ) -> None:
        super().__init__(timeout=None)
        self._ = _ = translate or translator_for(None)
        page_url = page_url or cog.bot.config.STATUS_PAGE_URL
        opened = kind == "open"
        incidents = [row for row in lines if isinstance(row, DetailRow)]
        notes = [row for row in lines if isinstance(row, str) and row]

        thumbnail = state_thumbnail(kit_for(cog.bot), "DOWN" if opened else "UP")

        footer: list[str] = []
        if opened:
            minutes = max(1, round(float(cog.bot.config.REFRESH_MINUTES)))
            footer.append(
                # TRANSLATORS: Under an outage alert. The bot posts again when the service answers.
                _.ngettext(
                    "We check every minute and post here when it’s back.",
                    "We check every {n} minutes and post here when it’s back.",
                    minutes,
                ).format(n=minutes)
            )
            # An alert is one moment; the panels are the current picture.
            # Omitted when there is no panel to point at.
            if live_url:
                footer.append(
                    # TRANSLATORS: Markdown link. Only the words outside the square brackets are
                    # translated.
                    _("Live status in the [pinned panels]({url}).").format(url=live_url)
                )
        single = incidents[0].service_id if opened and len(incidents) == 1 else ""
        up_mark = cog.get_state_emoji("UP", healthy)

        def build(keep: list[int]) -> list[ui.Item[Any]]:
            children: list[ui.Item[Any]] = [head(heading, thumbnail)]
            if len(incidents) > 1:
                children.append(ui.Separator())
                children.extend(_rows(list(incidents), keep[0], _))
            children.append(ui.Separator())
            if footer:
                children.append(ui.TextDisplay("-# " + " ".join(footer)))
            children.extend(ui.TextDisplay(f"{up_mark} {note}") for note in notes)
            buttons: list[ui.Item[Any]] = []
            if details_fit(single):
                buttons.append(details_button(single, _))
            buttons.extend(link_buttons(page_url, _, alerts=False))
            children.append(ui.ActionRow(*buttons))
            children.append(ui.TextDisplay(credit_line(cog.bot.version, _)))
            return children

        accent = DOWN_RED if opened else UP_GREEN
        self.add_item(_fitted(build, [len(incidents)], [(0, 0)], accent))


class AboutLayout(ui.LayoutView):
    """Who made it, how to reach them, and how to run your own.

    Everything the board deliberately leaves off lives here: a member runs the
    command, so the links reach someone who asked for them rather than everyone
    who can see a pinned message.
    """

    def __init__(
        self,
        cog: "UptimeCog",
        *,
        healthy: str | None = None,
        page_url: str | None = None,
        translate: Translator | None = None,
    ) -> None:
        super().__init__(timeout=None)
        self._ = _ = translate or translator_for(None)
        page_url = page_url or cog.bot.config.STATUS_PAGE_URL
        thumbnail = kit_for(cog.bot).url(BRAND_THUMBNAIL)
        title = _("Uptime Tracker")
        if not thumbnail:
            title = f"{cog.get_state_emoji('UP', healthy)} {title}"
        name = "IbbyLabs"
        brand = f"[{name}]({BRAND_SITE_URL})"
        intro = (
            # TRANSLATORS: The bot's own name, as the heading of its about card.
            f"## {title}\n"
            # TRANSLATORS: {brand} is a company name and is never translated.
            + _("A live status board for Stremio addons, by {brand}.").format(brand=brand)
            + "\n-# "
            # TRANSLATORS: Small print on the about card. The version number is not translated.
            + _("v{version} · MIT licence · [source on GitHub]({url})").format(
                version=cog.bot.version, url=SOURCE_URL
            )
        )
        self.add_item(
            ui.Container(
                head(intro, thumbnail),
                ui.Separator(),
                ui.TextDisplay(
                    _(
                        "**Something broken?** Ask in the {brand} Discord or send a DM."
                        " Every message gets read."
                    ).format(brand="IbbyLabs")
                ),
                ui.ActionRow(
                    # TRANSLATORS: Link button labels on the about card.
                    ui.Button(label=_("Status page"), url=page_url),
                    # TRANSLATORS: Link button label, opens the community chat server.
                    ui.Button(label=_("Discord"), url=COMMUNITY_URL),
                    # TRANSLATORS: Link button label, opens a direct message with the developer.
                    ui.Button(label=_("DM"), url=DM_URL),
                    # TRANSLATORS: Link button label. Financial support for the project, not
                    # customer support. Ko-fi is a site name.
                    ui.Button(label=_("Ko-fi"), url=KOFI_URL),
                ),
                accent_colour=PERIWINKLE,
            )
        )


class IncidentHistoryLayout(ui.LayoutView):
    """Recent incidents as Components V2, the same body as the history panel."""

    def __init__(
        self,
        cog: "UptimeCog",
        lines: list[str],
        *,
        note: str | None = None,
        healthy: str | None = None,
        page_url: str | None = None,
        translate: Translator | None = None,
    ) -> None:
        super().__init__(timeout=None)
        self._ = _ = translate or translator_for(None)
        del healthy
        page_url = page_url or cog.bot.config.STATUS_PAGE_URL
        # TRANSLATORS: Heading above a list of past outages.
        heading = "## " + _("Recent incidents") + (f"\n-# {note}" if note else "")

        def build(keep: list[int]) -> list[ui.Item[Any]]:
            return [
                ui.TextDisplay(heading),
                ui.Separator(),
                *_rows(lines, keep[0], _),
                ui.Separator(),
                ui.ActionRow(ui.Button(label=_("All incidents"), url=incidents_url(page_url))),
            ]

        self.add_item(_fitted(build, [len(lines)], [(0, 0)], PERIWINKLE))

