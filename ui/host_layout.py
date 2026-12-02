"""One service in detail: state, uptime windows and a collapsed timeline."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

import discord
from discord import ui

import status_api
from i18n import Translator, translator_for
from ui.kit import (
    alerts_url,
    head,
    kit_for,
    parse_time,
    percent_text,
    plain_cause,
    state_accent,
    state_thumbnail,
)

if TYPE_CHECKING:
    from cogs.uptime import UptimeCog

TIMELINE_WIDTH = {"d7": 28, "d30": 30}
STATE_BLOCK = {"UP": "🟩", "DEGRADED": "🟨", "DOWN": "🟥"}
UNKNOWN_BLOCK = "⬛"
# Worst wins when buckets merge: a short outage inside a wider bar has to
# survive the collapse or the bar reports a clean week that was not one.
STATE_RANK = {"DOWN": 3, "DEGRADED": 2, "UP": 1}
DEFAULT_WINDOW = "d30"


def collapse_timeline(buckets: list[dict[str, Any]], width: int) -> str:
    if not buckets:
        return ""
    step = max(1, -(-len(buckets) // width))
    out = []
    for start in range(0, len(buckets), step):
        window = buckets[start : start + step]
        present = [b for b in window if not b.get("missing")]
        if not present:
            out.append(UNKNOWN_BLOCK)
            continue
        worst = max(
            (str(b.get("state") or "") for b in present),
            key=lambda state: STATE_RANK.get(state, 0),
        )
        out.append(STATE_BLOCK.get(worst, UNKNOWN_BLOCK))
    return "".join(out)


def _coverage_is_short(timeline: dict[str, Any]) -> bool:
    """True only when history is missing enough of the window to matter.

    `hasFullCoverage` goes false for a couple of minutes' shortfall, which is
    every window, so reporting it directly labels healthy data as incomplete.
    """

    def parse(value: Any) -> Any:
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None

    start, end = parse(timeline.get("windowStart")), parse(timeline.get("windowEnd"))
    covered = parse(timeline.get("coverageStart"))
    if not (start and end and covered):
        return False
    span = (end - start).total_seconds()
    return span > 0 and (covered - start).total_seconds() / span > 0.05


def _period_counts(buckets: list[dict[str, Any]]) -> tuple[int, int]:
    """Periods that went down, and periods that only degraded.

    Kept apart because a bucket is DEGRADED when any single check in it was
    slow, so counting the two together reports an outage on a service whose
    uptime is 100%.
    """
    down = sum(1 for b in buckets if str(b.get("state") or "") == "DOWN")
    degraded = sum(1 for b in buckets if str(b.get("state") or "") == "DEGRADED")
    return down, degraded


def _state_word(state: str, translate: Translator) -> str:
    """The display state as a reader sees it. An unlisted state passes through."""
    _ = translate
    return {
        # TRANSLATORS: A service's state, shown as a single word beside it.
        "UP": _("Up"),
        # TRANSLATORS: Choice in a command that filters services by state, and a service's state
        # elsewhere.
        "DOWN": _("Down"),
        # TRANSLATORS: Choice in that filter, and a service's state. Working, but not properly.
        "DEGRADED": _("Degraded"),
        # TRANSLATORS: A service's state, one word beside its name. It answered again and is
        # being watched before it counts as up.
        "RECOVERING": _("Recovering"),
        # TRANSLATORS: A service's state, one word beside its name. Planned work, not a fault.
        "MAINTENANCE": _("Maintenance"),
        # TRANSLATORS: A service's state, one word beside its name. Nothing has been heard about
        # it either way.
        "UNKNOWN": _("Unknown"),
    }.get(state.upper(), state.title())


def service_headline(name: str, state: str, translate: Translator, kind: str | None = None) -> str:
    """The state as a sentence naming the service. `kind` words a degraded one (degraded_kind)."""
    _ = translate
    state = state.upper()
    if state == "DOWN":
        # TRANSLATORS: Headline. {name} is a service name.
        return _("{name} is down").format(name=name)
    if state == "DEGRADED":
        if kind == "unanswered":
            # TRANSLATORS: Headline. {name} is a service name. Its latest check got no answer.
            return _("{name} didn't answer its latest check").format(name=name)
        if kind == "trouble":
            # TRANSLATORS: Headline. {name} is a service name. It works, but not properly; the
            # reason is shown underneath.
            return _("{name} is having trouble").format(name=name)
        if kind == "quiet":
            # TRANSLATORS: Headline. {name} is a service name. Slower than usual, not enough to
            # count as a problem.
            return _("{name} is a little slow").format(name=name)
        # TRANSLATORS: Headline. {name} is a service name. It answers, but slowly.
        return _("{name} is answering slowly").format(name=name)
    if state == "RECOVERING":
        # TRANSLATORS: Headline. The service answered again and is watched before it counts as up.
        return _("{name} is recovering").format(name=name)
    if state == "MAINTENANCE":
        # TRANSLATORS: Headline. Planned work, not a fault.
        return _("{name} is in maintenance").format(name=name)
    if state == "UNKNOWN":
        # TRANSLATORS: Headline. Nothing has been heard about the service either way.
        return _("No recent check for {name}").format(name=name)
    # TRANSLATORS: Headline. {name} is a service name.
    return _("{name} is up").format(name=name)


def _discord_time(value: Any) -> str:
    parsed = parse_time(value) if value else None
    if parsed is None:
        return "—"
    return f"<t:{int(parsed.timestamp())}:R>"


class WindowButton(ui.Button["HostLayout"]):
    def __init__(self, label: str, window: str, current: str, service_id: str) -> None:
        super().__init__(
            label=label,
            style=(
                discord.ButtonStyle.primary
                if window == current
                else discord.ButtonStyle.secondary
            ),
            custom_id=f"uptime_window_{window}_{service_id}"[:100],
            disabled=window == current,
        )
        self.window = window
        self.service_id = service_id

    async def callback(self, interaction: discord.Interaction) -> None:
        view: "HostLayout" = self.view  # type: ignore[assignment]
        await interaction.response.defer()
        detail = await view.cog.fetch_service_detail(self.service_id)
        settings = await view.cog.settings_or_default(interaction.guild_id)
        if detail is None:
            await interaction.followup.send(
                view=view.cog.feed_error_notice(settings), ephemeral=True
            )
            return
        await interaction.edit_original_response(
            view=HostLayout(view.cog, detail, window=self.window, **settings)
        )


class HostLayout(ui.LayoutView):
    """One service: its current state, uptime windows, and a collapsed timeline.

    `window` is d7, d30 or recent; recent lists the last checks instead of bars.
    """

    def __init__(
        self,
        cog: "UptimeCog",
        service: dict[str, Any],
        *,
        window: str = DEFAULT_WINDOW,
        healthy: str | None = None,
        page_url: str | None = None,
        translate: Translator | None = None,
    ) -> None:
        super().__init__(timeout=None)
        self._ = _ = translate or translator_for(None)
        self.cog = cog
        page_url = page_url or cog.bot.config.STATUS_PAGE_URL
        last = service.get("last") or {}
        state = status_api.display_state(service)
        # TRANSLATORS: Stands in for a service the status page gave no name for.
        name = str(service.get("name") or _("Unknown service"))
        if service.get("requiresAuth"):
            name = f"{name} 🔒"
        service_id = str(service.get("id") or "")

        thumbnail = state_thumbnail(kit_for(cog.bot), state)
        headline = service_headline(name, state, _, status_api.degraded_kind(service))
        if not thumbnail:
            headline = f"{cog.get_state_emoji(state, healthy)} {headline}"
        children: list[ui.Item[Any]] = [
            head(f"## {headline}\n-# " + " · ".join(self._facts(service, state)), thumbnail)
        ]

        notes = self._notes(service, last)
        uptime_line = self._uptime_line(service.get("uptimeWindows") or {})
        if notes or uptime_line:
            children.append(ui.Separator())
        if uptime_line:
            children.append(ui.TextDisplay(uptime_line))
        if notes:
            children.append(ui.TextDisplay("\n".join(notes)))
        body, caption = self._window_body(service, window)
        if body:
            children.append(ui.TextDisplay(f"{caption}\n{body}"))

        buttons: list[ui.Item[Any]] = []
        if service_id:
            buttons = [
                # TRANSLATORS: Buttons choosing how far back a service's history chart reaches.
                WindowButton(_("7 days"), "d7", window, service_id),
                # TRANSLATORS: Button choosing how far back the history chart reaches.
                WindowButton(_("30 days"), "d30", window, service_id),
                # TRANSLATORS: Button choosing to show the last few individual checks
                # instead of a chart.
                WindowButton(_("Recent checks"), "recent", window, service_id),
            ]
        buttons.append(ui.Button(label=_("Get alerts"), url=alerts_url(page_url)))
        children.append(ui.ActionRow(*buttons))
        self.add_item(ui.Container(*children, accent_colour=state_accent(state)))

    def _facts(self, service: dict[str, Any], state: str) -> list[str]:
        _ = self._
        last = service.get("last") or {}
        facts: list[str] = []
        group = service.get("group")
        if group:
            facts.append(self.cog.display_group(str(group), _))
        since = service.get("downSince") if state != "UP" else service.get("upSince")
        if since:
            # TRANSLATORS: Tail of an outage line: "Torbox (Debrid) since 14:02". Not a sentence
            # on its own.
            facts.append(_("since {when}").format(when=_discord_time(since)))
        status = last.get("status")
        if state != "UP" and status:
            facts.append(_("HTTP {status}").format(status=status))
        if state in ("UP", "DEGRADED") and last.get("latency"):
            # TRANSLATORS: A response time. {ms} is a number of milliseconds.
            facts.append(_("{ms} ms").format(ms=int(last["latency"])))
        for cause in (plain_cause(last.get("error"), _), str(last.get("degradedReason") or "")):
            if cause and cause[:200] not in facts:
                facts.append(cause[:200])
        if not facts:
            facts.append(_state_word(state, _))
        return facts

    def _notes(self, service: dict[str, Any], last: dict[str, Any]) -> list[str]:
        _ = self._
        notes = []
        if last.get("flapping"):
            # TRANSLATORS: A warning under a service that keeps changing between up and down.
            notes.append(_("⚠️ Flapping between states"))
        maintenance = service.get("maintenance")
        if maintenance:
            # TRANSLATORS: A note under a service having planned work done.
            note = _("🔧 Under maintenance")
            reason = maintenance.get("reason") if isinstance(maintenance, dict) else None
            notes.append(f"{note} · {reason}" if reason else note)
        return notes

    def _uptime_line(self, windows: dict[str, Any]) -> str:
        _ = self._
        parts = []
        windows_shown = (("h1", "1h", 1), ("h24", "24h", 1), ("d7", "7d", 2), ("d30", "30d", 2))
        for key, label, places in windows_shown:
            if windows.get(key) is None:
                continue
            value = percent_text(windows[key], _, places)
            parts.append(f"{label} **{value}**" if key == "d30" else f"{label} {value}")
        if not parts:
            return ""
        # TRANSLATORS: Uptime figures for several windows. {windows} is a list like "1h 99.1% ·
        # 24h 99.8%".
        return _("**Uptime** · {windows}").format(windows=" · ".join(parts))

    def _window_body(self, service: dict[str, Any], window: str) -> tuple[str, str]:
        _ = self._
        if window == "recent":
            checks = list(service.get("history") or [])[-10:]
            if not checks:
                return "", ""
            lines = [
                f"{STATE_BLOCK.get(str(c.get('state') or ''), UNKNOWN_BLOCK)} "
                f"{_discord_time(c.get('time'))} · {c.get('status') or '—'} · "
                + _("{ms} ms").format(ms=int(c.get("latency") or 0))
                for c in reversed(checks)
            ]
            return "\n".join(lines), "**" + _.ngettext(
                # TRANSLATORS: Caption over a list of a service's most recent
                # checks. The singular carries no number: "Last check", not
                # "Last 1 check".
                "Last check", "Last {n} checks", len(lines)
            ).format(n=len(lines)) + "**"
        timeline = (service.get("historyTimeline") or {}).get(window) or {}
        buckets = timeline.get("buckets") or []
        if not buckets:
            return "", ""
        bar = collapse_timeline(buckets, TIMELINE_WIDTH.get(window, 30))
        down, degraded = _period_counts(buckets)
        span = _("7 days") if window == "d7" else _("30 days")
        # Counts are of source periods, not of blocks drawn.
        parts = [
            # TRANSLATORS: One item in a comma-separated caption: "168 periods, no outages". A
            # period is one block of the history chart.
            _.ngettext("{n} period", "{n} periods", len(buckets)).format(n=len(buckets))
        ]
        parts.append(
            # TRANSLATORS: One item in that caption, counting periods that had an outage.
            _.ngettext("{n} with an outage", "{n} with an outage", down).format(n=down)
            if down
            # TRANSLATORS: One item in a comma-separated caption: "168 periods, no outages".
            else _("no outages")
        )
        if degraded:
            parts.append(
                # TRANSLATORS: One item in that caption, counting periods that were degraded
                # rather than down.
                _.ngettext(
                    "{n} with slow or failed checks",
                    "{n} with slow or failed checks",
                    degraded,
                ).format(n=degraded)
            )
        if _coverage_is_short(timeline):
            # TRANSLATORS: One item in a comma-separated caption, meaning the window is not fully covered.
            parts.append(_("partial history"))
        # TRANSLATORS: Caption over the history chart. {span} is a length of time such as "7
        # days".
        caption = _("Last {span}").format(span=span)
        return bar, f"**{caption}** · " + ", ".join(parts)
