import asyncio
import logging
import sys
from typing import Protocol, Sequence

import aiohttp
import discord
from discord.ext import commands

from config import Config
from i18n import AppCommandTranslator
from tracker_db import TrackerDatabase
from ui.kit import EmojiKit

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("uptimebot")
COMMAND_SYNC_RETRY_DELAYS = (2.0, 5.0, 10.0)


class AppCommandTreeLike(Protocol):
    def copy_global_to(self, *, guild: discord.abc.Snowflake) -> None:
        ...

    async def sync(self, *, guild: discord.abc.Snowflake | None = None) -> Sequence[object]:
        ...


async def sync_app_commands(tree: AppCommandTreeLike, guild_id: int | None) -> bool:
    guild = discord.Object(id=guild_id) if guild_id else None
    scope = f"guild {guild_id}" if guild_id else "global"

    if guild is not None:
        tree.copy_global_to(guild=guild)

    for attempt in range(len(COMMAND_SYNC_RETRY_DELAYS) + 1):
        try:
            synced = await tree.sync(guild=guild)
            if guild_id:
                log.info("Synced %d commands to guild %d", len(synced), guild_id)
            else:
                log.info("Synced %d commands globally", len(synced))
            return True
        except discord.DiscordServerError as exc:
            if attempt >= len(COMMAND_SYNC_RETRY_DELAYS):
                log.warning(
                    (
                        "Command sync failed for %s after %d attempts. "
                        "Starting without fresh command sync: %s"
                    ),
                    scope,
                    attempt + 1,
                    exc,
                )
                return False
            delay = COMMAND_SYNC_RETRY_DELAYS[attempt]
            log.warning(
                (
                    "Command sync failed for %s on attempt %d/%d with "
                    "Discord server error: %s. Retrying in %.1f seconds."
                ),
                scope,
                attempt + 1,
                len(COMMAND_SYNC_RETRY_DELAYS) + 1,
                exc,
                delay,
            )
            await asyncio.sleep(delay)
        except discord.HTTPException as exc:
            log.warning(
                "Command sync failed for %s. Starting without fresh command sync: %s",
                scope,
                exc,
            )
            return False
    return False


def presence_text(up: int, down: int, degraded: int) -> str:
    """The one line the presence carries.

    Down outranks degraded, which outranks the healthy count, so the worst
    thing true of the estate is the thing on show.
    """

    if down:
        return f"{down} service{'' if down == 1 else 's'} down"
    if degraded:
        return f"{degraded} service{'' if degraded == 1 else 's'} degraded"
    if up:
        return f"All {up} services up"
    return "Waiting for the first check"


class DiscordUptimeTrackerBot(commands.Bot):
    def __init__(self) -> None:
        config = Config()
        intents = discord.Intents.default()
        intents.guilds = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
        )
        self.config = config
        self.db: TrackerDatabase | None = None
        self.emoji_kit = EmojiKit()
        self.start_time = discord.utils.utcnow()
        # release-please maintains version.txt for the simple release type, and
        # the image label is cut from the same tag, so a board and a container
        # cannot disagree about which build is running.
        try:
            with open("version.txt", "r", encoding="utf-8") as handle:
                self.version = handle.read().strip()
        except FileNotFoundError:
            self.version = "0.0.0"

    def get_uptime_str(self) -> str:
        diff = discord.utils.utcnow() - self.start_time
        days = diff.days
        hours, remainder = divmod(diff.seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        parts: list[str] = []
        if days > 0:
            parts.append(f"{days} day{'s' if days != 1 else ''}")
        if hours > 0:
            parts.append(f"{hours} hr{'s' if hours != 1 else ''}")
        if minutes > 0:
            parts.append(f"{minutes} min{'s' if minutes != 1 else ''}")
        if seconds > 0 or not parts:
            parts.append(f"{seconds} sec{'s' if seconds != 1 else ''}")
        return ", ".join(parts)

    def _get_presence_emoji(self) -> str | discord.PartialEmoji | None:
        emoji = self.config.STATUS_EMOJI
        if emoji.isdigit():
            return discord.PartialEmoji(name="emoji", id=int(emoji))
        if emoji.startswith("<:") and emoji.endswith(">"):
            parsed_emoji = discord.PartialEmoji.from_str(emoji)
            if parsed_emoji.id is None:
                log.warning("Invalid custom emoji format: %s", emoji)
                return None
            return parsed_emoji
        return emoji or None

    async def set_status_presence(self, up: int, down: int, degraded: int) -> None:
        """Report what is being tracked.

        Driven by each refresh cycle rather than a timer, because the figure
        only moves when a cycle produces one and a timer would re-send the same
        string between them.
        """

        if down:
            emoji: str | discord.PartialEmoji | None = "🔴"
        elif degraded:
            emoji = "🟡"
        else:
            emoji = self._get_presence_emoji()
        try:
            await self.change_presence(
                activity=discord.CustomActivity(
                    name=presence_text(up, down, degraded),
                    emoji=emoji,
                )
            )
        except discord.DiscordException as exc:
            log.error("Failed to update presence: %s", exc)

    async def load_app_emoji(self) -> None:
        """Resolve the kit's application emoji by name. Missing ones fall back to unicode."""

        try:
            emojis = await self.fetch_application_emojis()
        except (
            discord.HTTPException,
            discord.ClientException,
            aiohttp.ClientError,
            asyncio.TimeoutError,
        ) as exc:
            log.warning(
                "Could not list the application emoji, so unicode is drawn instead: %s", exc
            )
            return
        self.emoji_kit = EmojiKit.from_emojis(emojis)
        missing = self.emoji_kit.missing()
        log.info(
            "Loaded %d application emoji; %d missing: %s",
            len(self.emoji_kit.ids),
            len(missing),
            ", ".join(missing) or "none",
        )

    async def setup_hook(self) -> None:
        self.db = TrackerDatabase(self.config.DATABASE_PATH)
        await self.db.init()
        await self.load_app_emoji()
        await self.load_extension("cogs.uptime")
        await self.tree.set_translator(AppCommandTranslator())
        await sync_app_commands(self.tree, self.config.GUILD_ID)

    async def on_ready(self) -> None:
        if self.user is not None:
            log.info(
                "DiscordUptimeTrackerBot ready. Logged in as %s (%d)",
                self.user,
                self.user.id,
            )


async def main() -> None:
    bot = DiscordUptimeTrackerBot()
    async with bot:
        await bot.start(bot.config.BOT_TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
