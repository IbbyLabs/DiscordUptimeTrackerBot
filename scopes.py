"""What a board or an alert setup covers.

A scope is a list of keys: "group:<name>" for a type, "hoster:<name>" for
everything one hoster runs, and "host:<id>" for one service. An empty list is
everything. Membership is resolved against the live feed each time, so a
service that joins a group or a hoster joins every scope naming it.

A stored row keeps its identity in `service`: empty for everything, the key
itself for a single key, and "mix:<digest>" for several, with the keys in the
`scope` column. Rows written before scopes existed carry one key or none and
no `scope`, and read back exactly as they always did.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

GROUP = "group"
HOSTER = "hoster"
HOST = "host"
MIX = "mix"
KINDS = (GROUP, HOSTER, HOST)
# The group a service falls into when the page publishes none. Matches the cog.
DEFAULT_GROUP = "Other"
# A board name is shown in a heading and stored for the shortcuts to match.
NAME_LIMIT = 100
# Boards, and separately alert channels, that track less than everything, per server.
MAX_SCOPED_SETUPS = 10


def make_key(kind: str, value: str) -> str:
    return f"{kind}:{value}"


def split_key(key: str) -> tuple[str, str]:
    kind, _sep, value = key.partition(":")
    return kind, value


def normalise(keys: Iterable[str]) -> list[str]:
    """Known keys, once each, in a stable order."""

    seen: set[str] = set()
    out: list[str] = []
    for key in keys:
        kind, value = split_key(str(key))
        if kind not in KINDS or not value or key in seen:
            continue
        seen.add(key)
        out.append(key)
    order = {kind: index for index, kind in enumerate(KINDS)}
    return sorted(out, key=lambda k: (order[split_key(k)[0]], split_key(k)[1].casefold()))


def service_key(keys: Iterable[str]) -> str:
    """The stored identity of a scope. One key is stored as itself."""

    keys = normalise(keys)
    if not keys:
        return ""
    if len(keys) == 1:
        return keys[0]
    digest = hashlib.sha1(
        json.dumps(keys, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:16]
    return make_key(MIX, digest)


def stored_scope(keys: Iterable[str]) -> list[str] | None:
    """What goes in the `scope` column: the keys for a mix, nothing otherwise."""

    keys = normalise(keys)
    return keys if len(keys) > 1 else None


def row_keys(row: dict[str, Any]) -> list[str]:
    """The keys a stored row covers. An old row is its `service` or everything."""

    scope = row.get("scope")
    if isinstance(scope, list) and scope:
        return normalise(scope)
    service = str(row.get("service") or "")
    if not service or split_key(service)[0] == MIX:
        return []
    return [service]


def is_everything(row: dict[str, Any]) -> bool:
    return not str(row.get("service") or "")


def is_legacy_target(row: dict[str, Any]) -> bool:
    """A row the single group or service code already draws and filters."""

    service = str(row.get("service") or "")
    return split_key(service)[0] in (GROUP, HOST) and not row.get("scope")


def service_group(service: dict[str, Any]) -> str:
    return str(service.get("group") or DEFAULT_GROUP)


def service_hoster(service: dict[str, Any]) -> str:
    return str(service.get("hoster") or "").strip()


def visible(services: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [s for s in services if not s.get("hideFromStatusPage")]


def matches(service: dict[str, Any], key: str) -> bool:
    kind, value = split_key(key)
    if kind == GROUP:
        return service_group(service) == value
    if kind == HOSTER:
        hoster = service_hoster(service)
        return bool(hoster) and hoster.casefold() == value.casefold()
    if kind == HOST:
        return str(service.get("id") or "") == value
    return False


def resolve(services: Iterable[dict[str, Any]], keys: Iterable[str]) -> list[dict[str, Any]]:
    """The visible services a scope covers, in feed order, each once.

    No keys means everything.
    """

    keys = normalise(keys)
    shown = visible(services)
    if not keys:
        return shown
    return [s for s in shown if any(matches(s, key) for key in keys)]


def breakdown(
    services: Iterable[dict[str, Any]], keys: Iterable[str]
) -> list[tuple[str, str, int]]:
    """Each key with the name it reads as and how many services it covers alone."""

    shown = visible(services)
    out: list[tuple[str, str, int]] = []
    for key in normalise(keys):
        kind, value = split_key(key)
        members = [s for s in shown if matches(s, key)]
        name = value
        if kind == HOST and members:
            name = str(members[0].get("name") or value)
        out.append((key, name, len(members)))
    return out


def scope_name(services: Iterable[dict[str, Any]], keys: Iterable[str]) -> str:
    """The names of the picks, joined for a heading. Empty for everything."""

    names = [name for _key, name, _count in breakdown(services, keys)]
    return " + ".join(names)[:NAME_LIMIT]


def groups(services: Iterable[dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for service in visible(services):
        name = service_group(service)
        out[name] = out.get(name, 0) + 1
    return out


def hosters(services: Iterable[dict[str, Any]]) -> dict[str, int]:
    """Each hoster the feed names, with its service count. Services with none are left out."""

    out: dict[str, int] = {}
    for service in visible(services):
        name = service_hoster(service)
        if name:
            out[name] = out.get(name, 0) + 1
    return dict(sorted(out.items(), key=lambda item: (-item[1], item[0].casefold())))


def scoped_payload(data: dict[str, Any], keys: Iterable[str]) -> dict[str, Any]:
    """The feed narrowed to a scope, for the board renderer.

    The page's own verdict and its operator note are about the whole estate,
    so they go. A group keeps the state the page gives it only when every one
    of its services is in scope.
    """

    services = data.get("services") or []
    chosen = resolve(services, keys)
    chosen_ids = {id(s) for s in chosen}
    states = ("up", "down", "degraded", "unknown", "maintenance")
    summary = {state: 0 for state in states}
    for service in chosen:
        label = str(service.get("displayState") or "").upper()
        label = "DOWN" if label == "RECOVERING" else (label or "UNKNOWN")
        if label.lower() in summary:
            summary[label.lower()] += 1
    whole = {
        name for name in groups(services)
        if all(id(s) in chosen_ids for s in visible(services) if service_group(s) == name)
    }
    published = []
    for group in data.get("groups") or []:
        if not isinstance(group, dict):
            continue
        kept = dict(group)
        if str(group.get("name")) not in whole:
            kept.pop("state", None)
        published.append(kept)
    payload = {
        key: value for key, value in data.items()
        if key not in ("services", "summary", "overall", "bulletin", "groups")
    }
    payload.update(services=chosen, summary=summary)
    if published:
        payload["groups"] = published
    return payload
