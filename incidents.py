"""Incident-level alerting.

An outage is one incident rather than a stream of per-service events: it opens
once, names each affected service once, and closes once. A service the incident
has already named stays out of the channel when it flaps, and the panel carries
it instead.
"""

from datetime import datetime
from typing import Any

from i18n import Translator, translator_for
from ui.kit import DetailRow, duration_text, is_status_code, plain_cause, seconds_between, shown_span_text

AlertChange = dict[str, Any]

# Unicode markers for ongoing and finished incidents; callers pass app emoji.
DEFAULT_MARKERS = {"open": "🔴", "close": "🟢"}
# A recovery shorter than this shows clock times only; a longer one shows dates.
SHORT_SPAN_SECONDS = 12 * 60 * 60


# Services whose transitions are not announced. Both forms are listed because a
# status source can rename a service without changing its id, or the reverse.
_ALERT_SUPPRESSED_NAMES = {
    "webstreamr",
    "webstreamer",
    "webstreamer mbg",
}
_ALERT_SUPPRESSED_IDS = {
    "webstreamr",
    "webstreamer",
    "webstreamr_mbg",
    "webstreamrmbg",
    "webstreamer_mbg",
}


def _alert_filter_name(value: object) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _alert_filter_id(value: object) -> str:
    normalized = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return "_".join(part for part in normalized.split("_") if part)


def is_alert_suppressed(service: dict[str, object]) -> bool:
    return (
        _alert_filter_name(service.get("name")) in _ALERT_SUPPRESSED_NAMES
        or _alert_filter_id(service.get("id")) in _ALERT_SUPPRESSED_IDS
    )


def is_alertable_transition(previous_state: object, current_state: object) -> bool:
    """Crossing the DOWN boundary, in either direction.

    DOWN is the state where the check got no answer; every other reported state
    means it answered. UNKNOWN is unmeasured and maintenance is planned, so
    neither is a verdict about availability on either side of the change.
    """

    previous = str(previous_state or "").strip().upper()
    current = str(current_state or "").strip().upper()
    if not previous or not current:
        return False
    if {previous, current} & {"UNKNOWN", "MAINTENANCE"}:
        return False
    return (previous == "DOWN") != (current == "DOWN")


def normalise_page_incidents(payload: Any) -> list[dict[str, Any]]:
    """The status page's own incident records, in the shape the panel renders.

    Taken from the page rather than rebuilt locally: it holds outages that
    started before this bot did, and the times they actually began.
    """

    items = payload.get("incidents") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return []

    rows: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        service = item.get("service") if isinstance(item.get("service"), dict) else {}
        opened = str(item.get("openedAt") or "")
        if not opened:
            continue
        rows.append({
            "id": str(item.get("id") or ""),
            "service_id": str(service.get("id") or ""),
            "name": str(service.get("name") or service.get("id") or ""),
            "group": str(service.get("group") or ""),
            "state": str(item.get("state") or "").upper(),
            "opened_at": opened,
            # The oldest reading held was already down, so the outage began at
            # or before this.
            "opened_at_is_floor": item.get("openedAtIsFloor") is True,
            "closed_at": str(item.get("closedAt")) if item.get("closedAt") else None,
            # When the recovery hold ended; closed_at is when the service started answering.
            "confirmed_at": str(item.get("confirmedAt")) if item.get("confirmedAt") else None,
            # The hold ran past the first-recovery window because the service was unstable.
            "held_unstable": item.get("heldUnstable") is True,
            "error": str(item.get("error") or "").strip(),
            "events": [
                {
                    "state": str(event.get("state") or "").upper(),
                    "duration": str(event.get("duration") or "").strip(),
                    "error": str(event.get("error") or "").strip(),
                }
                for event in (item.get("events") or [])
                if isinstance(event, dict)
            ],
        })
    # Newest first, since a reader asking what happened means recently.
    rows.sort(key=lambda row: row["opened_at"], reverse=True)
    return rows


def format_page_incidents(
    rows: list[dict[str, Any]],
    limit: int = 10,
    translate: Translator | None = None,
    markers: dict[str, str] | None = None,
) -> list[str]:
    """Two lines per incident, ongoing ones first and newest within that.

    The duration leads and the cause reads as a sentence. `markers` maps "open"
    and "close" to the emoji drawn beside ongoing and finished incidents.
    """

    _ = translate or translator_for(None)
    marks = {**DEFAULT_MARKERS, **(markers or {})}
    if not rows:
        return [_("No incidents recorded yet.")]

    ongoing = [r for r in rows if not r["closed_at"]]
    closed = [r for r in rows if r["closed_at"]]
    lines: list[str] = []
    for row in (ongoing + closed)[:limit]:
        name = row["name"] or _("Unknown service")
        if row["closed_at"]:
            # Beside a from-to, so it counts the minutes those times show.
            span = shown_span_text(row["opened_at"], row["closed_at"], _) or ""
        else:
            seconds = seconds_between(row["opened_at"], None)
            span = duration_text(seconds, _) if seconds is not None else ""
        started = _iso_stamp(row["opened_at"])
        if row.get("opened_at_is_floor"):
            # TRANSLATORS: An approximate start time. The record began mid-outage.
            started = _("about {when}").format(when=started)
        if row["closed_at"]:
            marker = marks["close"]
            # TRANSLATORS: A finished outage's length: "down 1 h 35 min".
            head = _("down {duration}").format(duration=span) if span else ""
            # TRANSLATORS: A time range. {start} and {end} render as dates and times.
            when = _("{start} to {end}").format(start=started, end=_iso_stamp(row["closed_at"]))
        else:
            marker = marks["open"]
            # TRANSLATORS: An outage still going: "down 35 min, ongoing".
            head = _("down {duration}, ongoing").format(duration=span) if span else ""
            when = _("since {when}").format(when=started)
        detail = [part for part in (row["group"], when, _cause(row, _)) if part]
        title = f"{marker} **{name}**" + (f" · {head}" if head else "")
        lines.append(f"{title}\n-# " + " · ".join(detail))
    return lines


def incident_history_note(
    rows: list[dict[str, Any]], limit: int = 10, translate: Translator | None = None
) -> str:
    """The small print under the history heading.

    The panel shows the most recent few of one request's worth, so it can state
    neither a window nor a total.
    """

    _ = translate or translator_for(None)
    if len(rows) > limit:
        # TRANSLATORS: Under the incident history heading. {limit} is a number.
        return _("The {limit} most recent major outages").format(limit=limit)
    # TRANSLATORS: Under the incident history heading.
    return _("Major outages")


def _cause(row: dict[str, Any], translate: Translator) -> str:
    """Why it went down, from the incident or the first event that says."""

    error = row.get("error") or next(
        (event.get("error") for event in row.get("events") or [] if event.get("error")),
        "",
    )
    return plain_cause(error, translate)


def _iso_stamp(value: str, clock_only: bool = False) -> str:
    """An ISO timestamp as Discord's own, so it reads in the reader's zone."""

    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return str(value)
    if clock_only:
        return f"<t:{int(moment.timestamp())}:t>"
    return f"<t:{int(moment.timestamp())}:f>"


def visible_service_keys(services: list[dict[str, Any]]) -> set[str]:
    """Normalised names and ids of the services a reader can see.

    Both forms, because a status source can rename a service without changing
    its id, or the reverse.
    """

    keys: set[str] = set()
    for service in services:
        name = _alert_filter_name(service.get("name"))
        service_id = _alert_filter_id(service.get("id"))
        if name:
            keys.add(name)
        if service_id:
            keys.add(service_id)
    return keys


def _row_visible(row: dict[str, Any], visible: set[str]) -> bool:
    return (
        _alert_filter_name(row.get("name")) in visible
        or _alert_filter_id(row.get("service_id")) in visible
    )


def alertable_rows(
    rows: list[dict[str, Any]],
    visible: set[str] | None = None,
) -> list[dict[str, Any]]:
    """The incidents worth announcing.

    A suppressed service still appears in the history panel — it did go down —
    but it does not ring a channel. The noisiest service on the page accounts
    for nine of the last fifty incidents.

    `visible` is the set from `visible_service_keys`. A service hidden from the
    status page is not announced either: the incidents route carries it whether
    or not the page shows it, so without this a hidden service is named in the
    channel every time it changes state. Passing None applies no such filter.
    """

    return [
        row for row in rows
        if not is_alert_suppressed({"name": row.get("name"), "id": row.get("service_id")})
        and (visible is None or _row_visible(row, visible))
    ]


def plan_page_incident_alerts(
    *,
    announced: dict[str, dict[str, bool]],
    rows: list[dict[str, Any]],
    anything_still_down: bool,
) -> dict[str, Any]:
    """What to announce, given the page's incidents and what we have said.

    The page owns which incidents exist; this owns which have been spoken about.
    An incident we have never seen and which is already closed is history rather
    than news, so it is recorded silently.
    """

    to_open: list[dict[str, Any]] = []
    to_close: list[dict[str, Any]] = []
    silent: list[str] = []

    for row in rows:
        incident_id = row["id"]
        if not incident_id:
            continue
        state = announced.get(incident_id)
        ongoing = row["closed_at"] is None

        if state is None:
            if ongoing:
                to_open.append(row)
            else:
                # Opened and closed between two cycles, or before we ever
                # looked. Announcing both ends at once says nothing useful.
                silent.append(incident_id)
            continue

        if ongoing and not state["opened"]:
            to_open.append(row)
        elif not ongoing and not state["closed"]:
            to_close.append(row)

    # Taken from the status payload rather than from these rows. The incident
    # list is paged, so an outage running longer than the page's window falls
    # off it — and an all-clear derived from a truncated list is a false one.
    return {
        "open": to_open,
        "close": to_close,
        "silent": silent,
        "all_clear": bool(to_close) and not anything_still_down,
    }


def _row_in_target(row: dict[str, Any], kind: str, value: str, name: str | None) -> bool:
    if kind == "group":
        return str(row.get("group") or "").casefold() == value.casefold()
    if _alert_filter_id(row.get("service_id")) == _alert_filter_id(value):
        return True
    return bool(name) and _alert_filter_name(row.get("name")) == _alert_filter_name(name)


def filter_alert_plan(
    plan: dict[str, Any], service: str | None, service_name: str | None = None
) -> dict[str, Any]:
    """The plan narrowed to one "group:<name>" or "host:<id>", or the plan itself when unset.

    A host matches on its id or on the name it was set up with. The all-clear is
    dropped, being a claim about the whole board.
    """

    if not service:
        return plan
    kind, _sep, value = service.partition(":")

    def keep(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [row for row in rows if _row_in_target(row, kind, value, service_name)]

    return {
        **plan,
        "open": keep(plan["open"]),
        "close": keep(plan["close"]),
        "all_clear": False,
    }


def filter_alert_plan_to_scope(
    plan: dict[str, Any], keys: list[str], members: set[str]
) -> dict[str, Any]:
    """The plan narrowed to a scope of several keys, or to one hoster.

    A group or service key matches as it does alone. `members` holds the
    normalised names and ids of the services the scope resolves to in the live
    feed, which is the only place a hoster is named.
    """

    def kept(row: dict[str, Any]) -> bool:
        for key in keys:
            kind, _sep, value = key.partition(":")
            if kind in ("group", "host") and _row_in_target(row, kind, value, None):
                return True
        return _row_visible(row, members)

    return {
        **plan,
        "open": [row for row in plan["open"] if kept(row)],
        "close": [row for row in plan["close"] if kept(row)],
        "all_clear": False,
    }


def build_page_incident_messages(
    plan: dict[str, Any],
    translate: Translator | None = None,
    markers: dict[str, str] | None = None,
) -> list[tuple[str, str, list[Any]]]:
    """The announcements for one cycle, as kind, heading and body rows.

    The kind travels with the message because the heading is translated, and a
    caller that recovered it by matching English would pick the wrong colour in
    every other language. Each incident is a `DetailRow`; a plain string is a
    note for the foot of the message.
    """

    _ = translate or translator_for(None)
    marks = {**DEFAULT_MARKERS, **(markers or {})}
    messages: list[tuple[str, str, list[Any]]] = []

    opened = plan["open"]
    if opened:
        if len(opened) == 1:
            row = opened[0]
            # TRANSLATORS: Alert headline. {name} is a service that has just gone down.
            title = _("{name} is down").format(name=row["name"])
            parts = [
                row.get("group"),
                _("since {when}").format(when=_iso_stamp(row["opened_at"])),
                _cause(row, _),
            ]
            heading = f"## {title}\n-# " + " · ".join(p for p in parts if p)
        else:
            # One ngettext rather than a verb chosen in English: agreement is
            # the translator's to make.
            # TRANSLATORS: Alert headline when several services went down at once.
            heading = "## " + _.ngettext(
                "{count} service is down", "{count} services are down", len(opened)
            ).format(count=len(opened))
        messages.append(("open", heading, [_incident_row(row, marks["open"], _) for row in opened]))

    closed = plan["close"]
    if closed:
        if len(closed) == 1:
            row = closed[0]
            # TRANSLATORS: Alert headline. {name} is a service answering again.
            title = _("{name} is back").format(name=row["name"])
            heading = f"## {title}\n-# " + " · ".join(_recovery_parts(row, _))
        else:
            # TRANSLATORS: Alert headline when several services recovered at once.
            heading = "## " + _.ngettext(
                "{count} service is back", "{count} services are back", len(closed)
            ).format(count=len(closed))
        rows: list[Any] = [_incident_row(row, marks["close"], _) for row in closed]
        for row in closed:
            note = held_recovery_note(row, _)
            if note:
                rows.append(note if len(closed) == 1 else f"**{row['name']}**: {note}")
        if plan["all_clear"]:
            rows.append(_("Every service is responding again."))
        messages.append(("close", heading, rows))

    return messages


def held_recovery_note(row: dict[str, Any], translate: Translator | None = None) -> str:
    """Why a back post came long after the service answered, or "" when it did not.

    Only a hold past the first-recovery window gets the line: a short
    confirmation is the normal case and needs no explanation.
    """

    _ = translate or translator_for(None)
    if not row.get("held_unstable") or not row.get("closed_at") or not row.get("confirmed_at"):
        return ""
    seconds = seconds_between(row["closed_at"], row["confirmed_at"])
    if seconds is None or seconds <= 0:
        return ""
    # TRANSLATORS: Added to a "back" post when the service was held after it answered again.
    # {time} is when it started answering; {duration} is how long it was held.
    return _(
        "Responding since {time}. We waited until it stayed up for {duration} "
        "because it has been unstable today."
    ).format(time=_iso_stamp(row["closed_at"], clock_only=True), duration=duration_text(seconds, _))


def _recovery_parts(row: dict[str, Any], _: Translator) -> list[str]:
    parts = [row.get("group") or ""]
    seconds = seconds_between(row["opened_at"], row.get("closed_at"))
    short = seconds is not None and seconds < SHORT_SPAN_SECONDS
    span = _("{start} to {end}").format(
        start=_iso_stamp(row["opened_at"], short), end=_iso_stamp(row["closed_at"], short)
    )
    shown = shown_span_text(row["opened_at"], row.get("closed_at"), _)
    if shown is not None:
        # TRANSLATORS: How long a recovered service was down, then when: "down for 35 min,
        # 16:44 to 17:19".
        parts.append(_("down for {duration}, {span}").format(duration=shown, span=span))
    else:
        parts.append(span)
    cause = _cause(row, _)
    if cause and is_status_code(row.get("error")):
        # TRANSLATORS: What a recovered service had been failing with: "was HTTP 502".
        parts.append(_("was {cause}").format(cause=cause))
    elif cause:
        parts.append(cause)
    return [p for p in parts if p]


def _incident_row(row: dict[str, Any], marker: str, _: Translator) -> DetailRow:
    if row.get("closed_at"):
        parts = _recovery_parts(row, _)
    else:
        parts = [
            row.get("group") or "",
            _("since {when}").format(when=_iso_stamp(row["opened_at"])),
            _cause(row, _),
        ]
    text = f"{marker} **{row['name']}**\n-# " + " · ".join(p for p in parts if p)
    return DetailRow(text, str(row.get("service_id") or ""))
