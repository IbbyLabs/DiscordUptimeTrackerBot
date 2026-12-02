"""Reads of the status service.

Two routes on one host: the board's payload and the incident record. Both fail
to nothing rather than raising, so a refresh cycle degrades instead of dying.
"""

import asyncio
import logging
import re
from typing import Any

import aiohttp

from incidents import normalise_page_incidents

log = logging.getLogger("uptimebot.status_api")

TIMEOUT_SECONDS = 10
_NETWORK_ERRORS = (aiohttp.ClientError, asyncio.TimeoutError, ValueError)


# The largest page the endpoint serves.
INCIDENT_PAGE_SIZE = 100
def service_state(service: dict[str, Any]) -> str:
    """The label the status page resolved for this service.

    RECOVERING sits over a service that is still held down, so counting and
    listing treat it as DOWN, exactly as the page does.
    """

    label = str(service.get("displayState") or "").upper()
    if label == "RECOVERING":
        return "DOWN"
    return label or "UNKNOWN"


def freshness(data: dict[str, Any]) -> dict[str, Any] | None:
    """The page's own verdict on whether its data is current.

    It decides at 360 seconds and publishes the answer. Working it out here
    would be a second copy of that rule; ignoring it means a board that stopped
    updating still reads as current.
    """

    value = data.get("freshness") if isinstance(data, dict) else None
    if not isinstance(value, dict):
        return None
    return {
        "stale": value.get("stale") is True,
        "age_seconds": value.get("ageSeconds"),
        "stale_after_seconds": value.get("staleAfterSeconds"),
    }


def display_state(service: dict[str, Any]) -> str:
    """The label the page shows a reader, RECOVERING included.

    Pair with service_state, which collapses RECOVERING onto DOWN. That one is
    for counting and selecting; this one is for anything that becomes words or
    a colour. The page keeps the two apart on purpose.
    """

    return str(service.get("displayState") or "").upper() or "UNKNOWN"


def check_unanswered(service: dict[str, Any]) -> bool:
    """The latest check got no answer: a timeout or failure held as degraded. Mirrors the page."""

    last = service.get("last") or {}
    if last.get("status") == 0:
        return True
    if str(last.get("rawState") or "").upper() in ("UNKNOWN", "DOWN"):
        return True
    return re.search(r"\btime(d)?\s?out\b", str(last.get("error") or ""), re.I) is not None


def degraded_kind(service: dict[str, Any]) -> str:
    """How a degraded service is worded: "loud", "quiet", "trouble" or "unanswered".

    The page publishes `slow` per service from the same test as its headline. An older
    payload without it falls back to the page's rule: no stated reason and the check answered.
    """

    last = service.get("last") or {}
    if "slow" in service:
        if service.get("slow") in ("loud", "quiet"):
            return str(service["slow"])
    elif not last.get("degradedReason") and not check_unanswered(service):
        return "loud"
    if not last.get("degradedReason") and check_unanswered(service):
        return "unanswered"
    return "trouble"


def service_recovering(service: dict[str, Any]) -> bool:
    """True while the page shows RECOVERING: answering again, held until stable.

    Counted with the outages, because the page holds it out of recovered too.
    Described differently, because the page describes it differently — calling a
    service that returns 200 "not responding" is the disagreement this avoids.
    """

    return str(service.get("displayState") or "").upper() == "RECOVERING"


def overall(data: dict[str, Any]) -> dict[str, Any] | None:
    """The page's own verdict on the estate, or None on a payload without one.

    Which services are core, which are critical and where the thresholds sit are
    the page's; this bot cannot reach the same answer by counting states.
    """

    value = data.get("overall") if isinstance(data, dict) else None
    if not isinstance(value, dict):
        return None
    state = str(value.get("state") or "").upper()
    if not state:
        return None
    return {
        "state": state,
        "reason": str(value.get("reason") or ""),
        "headline": str(value.get("headline") or ""),
    }


def published_groups(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Each group's state and the order the page shows it in. Empty when absent."""

    value = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(value, list):
        return []
    return [group for group in value if isinstance(group, dict) and group.get("name")]


def service_unstable(service: dict[str, Any]) -> bool:
    """Answering, but still inside its recovery hold."""

    return service.get("unstable") is True


async def _get_json(url: str, what: str) -> Any:
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS)
            ) as response:
                if response.status != 200:
                    log.error("Failed to fetch %s: HTTP %s", what, response.status)
                    return None
                return await response.json()
    except _NETWORK_ERRORS as exc:
        log.error("Error fetching %s: %s", what, exc)
        return None


async def fetch_status(url: str) -> dict[str, Any] | None:
    payload = await _get_json(url, "status")
    if not isinstance(payload, dict):
        if payload is not None:
            log.error("Unexpected status payload type: %s", type(payload).__name__)
        return None
    return payload


async def fetch_incidents(url: str, *, major_only: bool = True) -> list[dict[str, Any]]:
    """The status page's incident records, newest first.

    Empty on failure, so the panel says it has no history rather than the
    command failing in front of someone.
    """

    # One request. 100 is the largest page the endpoint serves and costs the
    # same as asking for fewer, so it buys the widest window available for it.
    #
    # major_only applies the status page's 30-minute rule and merges neighbouring
    # outages. It belongs to the history panel, which is a list of notable
    # outages, and not to alerting: it keeps a short incident while it is open
    # and drops it once closed, so an outage under 30 minutes was announced and
    # could never be retracted. The page debounces both edges on its own —
    # three consecutive failed checks open an incident, and a recovery is held
    # until the service has been clean for 15 minutes or more.
    #
    # Unfiltered costs a shorter window: the 100 rows fill faster, so a
    # long-running incident can fall off the page before it closes.
    separator = "&" if "?" in url else "?"
    query = f"limit={INCIDENT_PAGE_SIZE}"
    if major_only:
        query += "&majorOnly=true"
    return normalise_page_incidents(await _get_json(f"{url}{separator}{query}", "incidents"))
