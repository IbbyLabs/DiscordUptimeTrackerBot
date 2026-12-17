"""What the bot needs in a channel it posts a board or alerts in.

One list for every place that names it: the old setup commands, the wizard's
channel pages, and the notice when a save is refused.

Read Message History is on it because the bot fetches its own board and panel
messages to edit them each refresh. Pin Messages is not: only the panels in a
server-wide alert channel are pinned, and a refused pin is logged and skipped
rather than stopping anything.
"""

from __future__ import annotations

from typing import Any

import discord

from i18n import Translator


def N_(message: str) -> str:
    """Marks a string for extraction. The translation happens at the use site."""
    return message


SEND = "send_messages"
THREAD_SEND = "send_messages_in_threads"
VIEW = "view_channel"
REQUIRED = (VIEW, SEND, "read_message_history")

LABELS = {
    # TRANSLATORS: Discord's own name for a permission. Use the name Discord shows in your language.
    VIEW: N_("View Channel"),
    # TRANSLATORS: Discord's own name for a permission. Use the name Discord shows in your language.
    SEND: N_("Send Messages"),
    # TRANSLATORS: Discord's own name for a permission. Use the name Discord shows in your language.
    THREAD_SEND: N_("Send Messages in Threads"),
    # TRANSLATORS: Discord's own name for a permission. Use the name Discord shows in your language.
    "read_message_history": N_("Read Message History"),
}


def required(in_thread: bool = False) -> tuple[str, ...]:
    if not in_thread:
        return REQUIRED
    return tuple(THREAD_SEND if name == SEND else name for name in REQUIRED)


def missing_in(perms: discord.Permissions, in_thread: bool = False) -> list[str]:
    return [name for name in required(in_thread) if not getattr(perms, name, False)]


def missing_for(guild: Any, channel_id: int | None) -> list[str]:
    """What the bot lacks in a picked channel. One it cannot see lacks View Channel."""

    if guild is None or channel_id is None:
        return [VIEW]
    channel = guild.get_channel_or_thread(int(channel_id))
    me = getattr(guild, "me", None)
    if channel is None or me is None:
        return [VIEW]
    in_thread = isinstance(channel, discord.Thread)
    return missing_in(channel.permissions_for(me), in_thread)


def permission_text(names: list[str] | tuple[str, ...], translate: Translator) -> str:
    """Permission names as a reader's list, joined the reader's way."""

    _ = translate
    return join_items([_(LABELS[name]) for name in names if name in LABELS], _)


def join_items(labels: list[str], translate: Translator) -> str:
    """Words as a reader's list: "A, B and C"."""

    _ = translate
    if len(labels) < 2:
        return "".join(labels)
    # TRANSLATORS: Joins the last item of a list: "View Channel, Send Messages and Pin Messages".
    return _("{items} and {last}").format(items=", ".join(labels[:-1]), last=labels[-1])
