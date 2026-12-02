"""What the three persistent panels say.

Kept apart from the cog because each one is a rendering decision — what counts,
what it is called, what an empty one reads as — rather than part of the refresh
loop that delivers them.
"""

from typing import Any, NamedTuple

from i18n import Translator, translator_for
from incidents import format_page_incidents, incident_history_note
from ui.kit import BREAK, DOWN_RED, PERIWINKLE, UP_GREEN, WARN_AMBER

OUTAGE_RED = DOWN_RED
HEALTHY_GREEN = UP_GREEN
MAINTENANCE_AMBER = WARN_AMBER
HISTORY_ACCENT = PERIWINKLE


class PanelSpec(NamedTuple):
    key: str
    heading: str
    lines: list[Any]
    accent: int
    history: bool = False


def _checked(cog: Any, data: dict[str, Any], _: Translator) -> str | None:
    generated = cog.last_updated_unix(data)
    if generated is None:
        return None
    return _("checked {when}").format(when=f"<t:{generated}:R>")


def _outage_heading(
    not_responding: int, recovering: int, checked: str | None, _: Translator
) -> str:
    """Say what is true of each, rather than counting them all as one thing."""

    parts = []
    if not_responding:
        # TRANSLATORS: Part of the small print under a heading: "1 down · 1 recovering".
        parts.append(_("{count} down").format(count=not_responding))
    if recovering:
        # TRANSLATORS: Part of that same small print. The service answered again and is being
        # watched before it counts as up.
        parts.append(_("{count} recovering").format(count=recovering))
    if checked:
        parts.append(checked)
    heading = "## " + _("Active outages")
    if parts:
        sub = " · ".join(parts)
        heading += "\n-# " + sub[:1].upper() + sub[1:]
    return heading


def _outage_accent(not_responding: int, recovering: int) -> int:
    if not_responding:
        return OUTAGE_RED
    return MAINTENANCE_AMBER if recovering else HEALTHY_GREEN


def _known_issues_heading(bulletin: bool, issues: int, _: Translator) -> str:
    parts = []
    if bulletin:
        # TRANSLATORS: Small print under the Known issues heading. {brand} is a company name.
        parts.append(_("1 note from {brand}").format(brand="IbbyLabs"))
    if issues:
        # TRANSLATORS: Small print under the Known issues heading.
        parts.append(
            _.ngettext(
                "{count} service in maintenance",
                "{count} services in maintenance",
                issues,
            ).format(count=issues)
        )
    heading = "## " + _("Known issues")
    return heading + ("\n-# " + " · ".join(parts) if parts else "")


def build_panel_specs(
    cog: Any,
    data: dict[str, Any],
    incidents: list[dict[str, Any]],
    translate: Translator | None = None,
    healthy: str | None = None,
) -> list[PanelSpec]:
    """One spec per panel: its key, heading, body rows, accent and links."""

    _ = translate or translator_for(None)

    outages = cog.active_outages(data)
    recovering = cog.recovering_services(data)
    not_responding = len(outages) - len(recovering)
    issues = cog.known_issues(data)
    bulletin = cog.bulletin(data)
    up_mark = cog.get_state_emoji("UP", healthy)
    clear = _("Everything is responding.")
    specs: list[PanelSpec] = [
        PanelSpec(
            "outages",
            _outage_heading(not_responding, len(recovering), _checked(cog, data, _), _),
            [cog.outage_row(service, healthy, _) for service in outages]
            or [f"{up_mark} {clear}"],
            _outage_accent(not_responding, len(recovering)),
        ),
    ]
    # Only when it has something to say. A panel reading "nothing is in
    # maintenance" is one nobody reads on the day it matters.
    if issues or bulletin:
        lines: list[Any] = list(cog.bulletin_lines(bulletin, _)) if bulletin else []
        if lines and issues:
            lines.append(BREAK)
        lines.extend(cog.known_issue_line(service, _) for service in issues)
        specs.append(
            PanelSpec(
                "known_issues",
                _known_issues_heading(bool(bulletin), len(issues), _),
                lines,
                MAINTENANCE_AMBER,
            )
        )
    markers = cog.incident_markers(healthy)
    specs.append(
        PanelSpec(
            "history",
            "## " + _("Incident history") + "\n-# " + incident_history_note(incidents, translate=_),
            format_page_incidents(incidents, translate=_, markers=markers),
            HISTORY_ACCENT,
            True,
        )
    )
    return specs
