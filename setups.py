"""A setup is a board and its alerts, both following one scope.

The two live in separate tables keyed by the same `service`, which is also what
the old `/tracker setup`, `/tracker alerts`, `stopalerts` and `remove` commands
write, so a setup made either way reads back here and the other way.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import discord

import channel_access
import scopes

if TYPE_CHECKING:
    from cogs.uptime import UptimeCog

log = logging.getLogger("uptimebot.setups")


@dataclass
class Setup:
    key: str
    keys: list[str]
    name: str
    board: dict[str, Any] | None = None
    alerts: dict[str, Any] | None = None

    @property
    def everything(self) -> bool:
        return not self.key


@dataclass
class Draft:
    """What the wizard has collected. No keys means everything."""

    keys: list[str]
    board_channel_id: int | None
    alerts_channel_id: int | None
    edit_key: str | None = None


@dataclass
class SaveResult:
    ok: bool
    # "", "cap_board", "cap_alerts", "permissions", "board_post" or "no_board"
    reason: str = ""
    channel_id: int | None = None
    missing: list[str] = field(default_factory=list)
    message_id: int | None = None
    jump_url: str | None = None


def _key(row: dict[str, Any]) -> str:
    return str(row.get("service") or "")


async def list_setups(db: Any, guild_id: str) -> list[Setup]:
    """Every setup in a guild, the one tracking everything first."""

    boards = await db.list_tracked_messages(guild_id)
    alerts = await db.list_alert_channels(guild_id)
    found: dict[str, Setup] = {}
    for row in [*boards, *alerts]:
        key = _key(row)
        if key not in found:
            found[key] = Setup(key, scopes.row_keys(row), str(row.get("service_name") or ""))
    for row in boards:
        found[_key(row)].board = row
    for row in alerts:
        found[_key(row)].alerts = row
    return sorted(found.values(), key=lambda s: (not s.everything, s.board is None))


def cap_hit(rows: list[dict[str, Any]], key: str, replacing: str | None) -> bool:
    """True when saving `key` would pass the cap. Replacing a row never counts against it."""

    if not key:
        return False
    others = [r for r in rows if _key(r) and _key(r) not in (key, replacing)]
    return len(others) >= scopes.MAX_SCOPED_SETUPS


def _extra(guild_id: str, key: str, **more: Any) -> dict[str, Any]:
    return {"guild_id": guild_id, "service": key, **more}


async def save_setup(
    cog: "UptimeCog", guild: Any, draft: Draft, data: dict[str, Any]
) -> SaveResult:
    """Post or edit the board, then store the board and alerts. Nothing is stored on a refusal."""

    db = cog.bot.db
    guild_id = str(guild.id)
    keys = scopes.normalise(draft.keys)
    key = scopes.service_key(keys)
    services = data.get("services") or []
    name = scopes.scope_name(services, keys) if keys else ""
    stored = scopes.stored_scope(keys)
    if draft.board_channel_id is None:
        return SaveResult(False, "no_board")

    boards = await db.list_tracked_messages(guild_id)
    alerts = await db.list_alert_channels(guild_id)
    for reason, rows, wanted in (
        ("cap_board", boards, True),
        ("cap_alerts", alerts, draft.alerts_channel_id is not None),
    ):
        if wanted and cap_hit(rows, key, draft.edit_key):
            log.info(
                "Refused a setup at the per-server cap guild=%s service=%s table=%s",
                guild_id, key, reason,
                extra=_extra(guild_id, key, reason=reason, limit=scopes.MAX_SCOPED_SETUPS),
            )
            return SaveResult(False, reason)

    for channel_id in (draft.board_channel_id, draft.alerts_channel_id):
        if channel_id is None:
            continue
        missing = channel_access.missing_for(guild, channel_id)
        if missing:
            log.info(
                "Refused a setup save in a channel the bot cannot use"
                " guild=%s channel=%s missing=%s",
                guild_id, channel_id, missing,
                extra=_extra(guild_id, key, channel_id=channel_id, missing=missing),
            )
            return SaveResult(False, "permissions", channel_id, missing)

    item: dict[str, Any] = {"guild_id": guild_id, "service": key, "service_name": name or None}
    if stored:
        item["scope"] = stored
    settings = await cog.guild_render_settings(guild_id)
    layout = cog.board_layout(data, item, settings)
    replacing = {key, draft.edit_key} - {None}
    old = [row for row in boards if _key(row) in replacing]
    posted = await _post_board(cog, guild_id, key, draft.board_channel_id, layout, old)
    if not posted.ok:
        return posted

    for row in old:
        if str(row["message_id"]) != str(posted.message_id):
            await cog._delete_board_message(row, guild_id)  # pylint: disable=protected-access
        if _key(row) != key:
            await db.delete_tracked_message(guild_id, _key(row))
    board_args: tuple[Any, ...] = (key, name) if key else ()
    await db.upsert_tracked_message(
        guild_id, str(draft.board_channel_id), str(posted.message_id), *board_args,
        **({"scope": stored} if stored else {}),
    )
    await _store_alerts(cog, guild_id, key, name, stored, draft, alerts, replacing)
    log.info(
        "Saved a setup guild=%s service=%s board_channel=%s message=%s alerts_channel=%s edited=%s",
        guild_id, key, draft.board_channel_id, posted.message_id, draft.alerts_channel_id,
        draft.edit_key,
        extra=_extra(
            guild_id, key, board_channel_id=draft.board_channel_id,
            message_id=posted.message_id, alerts_channel_id=draft.alerts_channel_id,
            edited=draft.edit_key, scope=keys,
        ),
    )
    return posted


async def _post_board(
    cog: "UptimeCog",
    guild_id: str,
    key: str,
    channel_id: int,
    layout: discord.ui.LayoutView,
    old: list[dict[str, Any]],
) -> SaveResult:
    """Edit the board already in the channel, or post one."""

    channel = await cog.resolve_tracker_channel(channel_id)
    if channel is None:
        return SaveResult(False, "permissions", channel_id, [channel_access.VIEW])
    here = next((row for row in old if str(row["channel_id"]) == str(channel_id)), None)
    if here is not None:
        try:
            message = await channel.fetch_message(int(here["message_id"]))
            # An embed-era message cannot take Components V2, so it is replaced.
            if message.flags.components_v2:
                await message.edit(view=layout)
                log.info(
                    "Edited a board in place guild=%s service=%s channel=%s message=%s",
                    guild_id, key, channel_id, message.id,
                    extra=_extra(guild_id, key, channel_id=channel_id, message_id=message.id),
                )
                return _posted(guild_id, channel_id, message.id)
        except discord.NotFound:
            log.info(
                "The board being edited was gone, so a new one is posted guild=%s channel=%s",
                guild_id, channel_id,
                extra=_extra(guild_id, key, channel_id=channel_id),
            )
        except discord.HTTPException as exc:
            return _refused(guild_id, key, channel_id, exc)
    try:
        message = await channel.send(view=layout)
    except discord.HTTPException as exc:
        return _refused(guild_id, key, channel_id, exc)
    return _posted(guild_id, channel_id, message.id)


def _posted(guild_id: str, channel_id: int, message_id: int) -> SaveResult:
    url = f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"
    return SaveResult(True, channel_id=channel_id, message_id=message_id, jump_url=url)


def _refused(guild_id: str, key: str, channel_id: int, exc: discord.HTTPException) -> SaveResult:
    forbidden = isinstance(exc, discord.Forbidden)
    log.warning(
        "Discord refused the board during a setup save guild=%s channel=%s status=%s",
        guild_id, channel_id, getattr(exc, "status", None),
        extra=_extra(guild_id, key, channel_id=channel_id, error=str(exc)),
    )
    return SaveResult(
        False, "permissions" if forbidden else "board_post", channel_id,
        list(channel_access.REQUIRED) if forbidden else [],
    )


async def _store_alerts(
    cog: "UptimeCog",
    guild_id: str,
    key: str,
    name: str,
    stored: list[str] | None,
    draft: Draft,
    alerts: list[dict[str, Any]],
    replacing: set[str | None],
) -> None:
    db = cog.bot.db
    old = [row for row in alerts if _key(row) in replacing]
    had_panels = next((row for row in old if not _key(row)), None)
    keep_panels = (
        draft.alerts_channel_id is not None and not key and had_panels is not None
        and str(had_panels["channel_id"]) == str(draft.alerts_channel_id)
    )
    for row in old:
        if draft.alerts_channel_id is None or _key(row) != key:
            await db.delete_alert_channel(guild_id, _key(row) or None)
    if draft.alerts_channel_id is not None:
        await db.upsert_alert_channel(
            guild_id, str(draft.alerts_channel_id), key or None, name or None,
            **({"scope": stored} if stored else {}),
        )
    if had_panels is not None and not keep_panels:
        # Panels follow the server-wide alert channel; the next cycle posts them afresh.
        removed = await cog.delete_panels(guild_id)
        log.info(
            "Removed the panels with the server-wide alerts they followed guild=%s removed=%d",
            guild_id, removed,
            extra=_extra(guild_id, key, removed=removed),
        )


async def remove_setup(cog: "UptimeCog", guild_id: str, key: str) -> bool:
    """Delete a setup's board and alerts. False when its board message could not be deleted."""

    db = cog.bot.db
    boards = [r for r in await db.list_tracked_messages(guild_id) if _key(r) == key]
    alerts = [r for r in await db.list_alert_channels(guild_id) if _key(r) == key]
    deleted = True
    for row in boards:
        await db.delete_tracked_message(guild_id, key)
        # pylint: disable-next=protected-access
        deleted = await cog._delete_board_message(row, guild_id) and deleted
    if alerts:
        await db.delete_alert_channel(guild_id, key or None)
        if not key:
            await cog.delete_panels(guild_id)
    log.info(
        "Removed a setup guild=%s service=%s boards=%d alerts=%d board_deleted=%s",
        guild_id, key, len(boards), len(alerts), deleted,
        extra=_extra(guild_id, key, boards=len(boards), alerts=len(alerts), board_deleted=deleted),
    )
    if not deleted:
        log.warning(
            "A removed setup's board message could not be deleted guild=%s service=%s",
            guild_id, key, extra=_extra(guild_id, key),
        )
    return deleted
