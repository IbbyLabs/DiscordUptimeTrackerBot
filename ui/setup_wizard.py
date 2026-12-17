"""`/tracker setup`: one private message, edited page by page.

Page 0 lists the server's setups when it has any. Then five steps: what to
track, the board channel, the alert channel, a preview of the real board, and
a confirmation that saves. Every page answers by editing the same message.

The single addons list is longer than the 25 options a dropdown holds, so it
shows the picked addons plus up to 25 matches for a search typed in a modal.
Picks the dropdown is not showing are kept when it changes.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable

import discord
from discord import ui

import channel_access
import scopes
import setups
from i18n import Translator, translator_for
from ui.kit import NoticeLayout
from ui.setup_pages import STEPS, WizardPages, WizardState, merge_picks

if TYPE_CHECKING:
    from cogs.uptime import UptimeCog

log = logging.getLogger("uptimebot.ui.setup_wizard")

# Under the 15 minutes an interaction token lasts, so the expiry notice can
# still be written with the token of the last press.
TIMEOUT_SECONDS = 10 * 60


class SearchModal(ui.Modal):
    def __init__(self, wizard: "SetupWizard", kind: str) -> None:
        _ = wizard._
        # TRANSLATORS: Title of a small form for searching the addons list.
        super().__init__(title=_("Search addons"), timeout=TIMEOUT_SECONDS)
        self.wizard = wizard
        self.kind = kind
        self.query: ui.TextInput[Any] = ui.TextInput(
            # TRANSLATORS: Label of the search box. Matches part of an addon's name.
            label=_("Name contains"),
            default=wizard.state.queries.get(kind, ""),
            required=False,
            max_length=100,
        )
        self.add_item(self.query)

    async def on_submit(  # pylint: disable=arguments-differ
        self, interaction: discord.Interaction
    ) -> None:
        self.wizard.state.queries[self.kind] = str(self.query.value or "").strip()
        await self.wizard.show(interaction)


class SetupWizard(WizardPages, ui.LayoutView):
    """The guided setup. Only the member who ran the command can press it."""

    def __init__(
        self,
        cog: "UptimeCog",
        owner_id: int,
        guild: Any,
        data: dict[str, Any],
        settings: dict[str, Any],
        existing: list[setups.Setup],
    ) -> None:
        super().__init__(timeout=TIMEOUT_SECONDS)
        self.cog = cog
        self.owner_id = owner_id
        self.guild = guild
        self.data = data
        self.settings = settings
        self._: Translator = settings.get("translate") or translator_for(None)
        self.existing = existing
        self.state = WizardState(page="list" if existing else "scope")
        self.message: Any = None
        self._last: discord.Interaction | None = None
        self.render()

    # Plumbing

    @property
    def guild_id(self) -> str:
        return str(self.guild.id)

    def _extra(self, **more: Any) -> dict[str, Any]:
        return {
            "guild_id": self.guild_id, "user_id": self.owner_id, "page": self.state.page, **more
        }

    async def show(self, interaction: discord.Interaction) -> None:
        self.render()
        self._last = interaction
        if interaction.response.is_done():
            await interaction.edit_original_response(view=self)
        else:
            await interaction.response.edit_message(view=self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        from cogs.uptime import may_manage_guild  # pylint: disable=import-outside-toplevel

        _ = self._
        if interaction.user.id != self.owner_id:
            log.info("Refused a setup wizard press from someone else", extra=self._extra(
                presser_id=interaction.user.id))
            # TRANSLATORS: Reply when someone presses another member's setup wizard.
            await self._notice(interaction, _("This setup belongs to someone else."))
            return False
        if not may_manage_guild(interaction):
            log.info("Refused a setup wizard press without Manage Server", extra=self._extra())
            await self._notice(interaction, _("You need Manage Server to do that."))
            return False
        return True

    async def _notice(self, interaction: discord.Interaction, text: str) -> None:
        settings = self.settings
        view = NoticeLayout(text, warn=True, **settings)
        try:
            await interaction.response.send_message(view=view, ephemeral=True)
        except discord.HTTPException as exc:
            log.warning("Could not answer a refused wizard press: %s", exc, extra=self._extra())

    async def on_error(
        self, interaction: discord.Interaction, error: Exception, item: ui.Item[Any]
    ) -> None:
        log.error(
            "A setup wizard step failed", exc_info=error,
            extra=self._extra(item=getattr(item, "custom_id", None)),
        )
        _, settings = self._, self.settings
        view = NoticeLayout(
            # TRANSLATORS: Reply when a command failed for a reason the member cannot fix.
            _("Something went wrong."), _("Try again in a minute."), warn=True, **settings
        )
        try:
            if interaction.response.is_done():
                await interaction.followup.send(view=view, ephemeral=True)
            else:
                await interaction.response.send_message(view=view, ephemeral=True)
        except discord.HTTPException as exc:
            log.warning("Could not report a failed wizard step: %s", exc, extra=self._extra())

    async def on_timeout(self) -> None:
        _, settings = self._, self.settings
        view = NoticeLayout(
            # TRANSLATORS: Shown when the setup wizard was left alone too long.
            _("This setup timed out. Nothing more was saved."),
            # TRANSLATORS: {command} is a slash command such as /tracker setup.
            _("Run {command} to start again.").format(command="`/tracker setup`"),
            **settings,
        )
        log.info("A setup wizard timed out", extra=self._extra())
        try:
            if self._last is not None:
                await self._last.edit_original_response(view=view)
            elif self.message is not None:
                await self.message.edit(view=view)
        except discord.HTTPException as exc:
            log.info("Could not mark a timed-out setup wizard: %s", exc, extra=self._extra())

    async def _close(self, interaction: discord.Interaction, text: str | None) -> None:
        """Cancel with a line saying so, or close by deleting the message."""

        self.stop()
        self.state.page = "closed"
        self._last = interaction
        settings = self.settings
        if text is not None:
            await interaction.response.edit_message(view=NoticeLayout(text, **settings))
            return
        await interaction.response.defer()
        try:
            await interaction.delete_original_response()
        except discord.HTTPException as exc:
            log.info("Could not delete a closed setup wizard: %s", exc, extra=self._extra())

    # Handlers

    def _edit_handler(self, index: int) -> Callable[[discord.Interaction], Any]:
        async def handler(interaction: discord.Interaction) -> None:
            setup = self.existing[index]
            self.state = WizardState.from_setup(setup)
            log.info("Editing a setup in the wizard", extra=self._extra(service=setup.key))
            await self.show(interaction)
        return handler

    def _remove_handler(self, index: int) -> Callable[[discord.Interaction], Any]:
        async def handler(interaction: discord.Interaction) -> None:
            self.state.remove_index = index
            self.state.page = "confirm_remove"
            await self.show(interaction)
        return handler

    def _pick_handler(
        self, kind: str, select: ui.Select[Any], shown: list[str]
    ) -> Callable[[discord.Interaction], Any]:
        async def handler(interaction: discord.Interaction) -> None:
            picks = merge_picks(getattr(self.state, kind), shown, list(select.values))
            setattr(self.state, kind, picks)
            self.state.clash = None
            await self.show(interaction)
        return handler

    def _search_handler(self, kind: str) -> Callable[[discord.Interaction], Any]:
        async def handler(interaction: discord.Interaction) -> None:
            self._last = interaction
            await interaction.response.send_modal(SearchModal(self, kind))
        return handler

    def _clear_handler(self, kind: str) -> Callable[[discord.Interaction], Any]:
        async def handler(interaction: discord.Interaction) -> None:
            self.state.queries.pop(kind, None)
            await self.show(interaction)
        return handler

    def _channel_handler(
        self, select: ui.ChannelSelect[Any], *, board: bool
    ) -> Callable[[discord.Interaction], Any]:
        async def handler(interaction: discord.Interaction) -> None:
            picked = select.values[0].id if select.values else None
            if board:
                self.state.board_channel_id = picked
            else:
                self.state.alerts_channel_id = picked
            self.state.refused = None
            await self.show(interaction)
        return handler

    async def on_new(self, interaction: discord.Interaction) -> None:
        self.state = WizardState(page="scope")
        await self.show(interaction)

    async def on_page_prev(self, interaction: discord.Interaction) -> None:
        self.state.list_page = max(0, self.state.list_page - 1)
        await self.show(interaction)

    async def on_page_next(self, interaction: discord.Interaction) -> None:
        self.state.list_page += 1
        await self.show(interaction)

    async def on_close(self, interaction: discord.Interaction) -> None:
        log.info("Closed the setup wizard", extra=self._extra())
        await self._close(interaction, None)

    async def on_cancel(self, interaction: discord.Interaction) -> None:
        log.info("Cancelled the setup wizard", extra=self._extra())
        # TRANSLATORS: Shown after Cancel in the setup wizard.
        await self._close(interaction, self._("Setup cancelled. Nothing was saved."))

    async def on_everything(self, interaction: discord.Interaction) -> None:
        state = self.state
        state.everything = not state.everything
        state.clash = None
        if state.everything:
            state.types, state.hosters, state.singles = [], [], []
            state.queries = {}
        await self.show(interaction)

    async def on_no_alerts(self, interaction: discord.Interaction) -> None:
        self.state.no_alerts = not self.state.no_alerts
        if self.state.no_alerts:
            self.state.alerts_channel_id = None
        self.state.refused = None
        await self.show(interaction)

    async def on_remove_keep(self, interaction: discord.Interaction) -> None:
        self.state.page = "list"
        self.state.remove_index = None
        await self.show(interaction)

    async def on_remove_confirm(self, interaction: discord.Interaction) -> None:
        _ = self._
        setup = self.existing[self.state.remove_index or 0]
        await interaction.response.defer()
        await setups.remove_setup(self.cog, self.guild_id, setup.key)
        self.existing = await setups.list_setups(self.cog.bot.db, self.guild_id)
        name = (
            # TRANSLATORS: Fills {name} in "Removed the setup for {name}."
            _("everything") if setup.everything
            else self.cog.display_group(setup.name or setup.key, _)
        )
        self.state = WizardState(page="list", removed_name=name)
        await self.show(interaction)

    async def on_back(self, interaction: discord.Interaction) -> None:
        state = self.state
        state.refused = None
        if state.page == "failed":
            state.page = "confirm"
        elif state.page == "scope":
            state = self.state = WizardState(page="list")
        else:
            state.page = STEPS[STEPS.index(state.page) - 1]
        await self.show(interaction)

    async def on_next(self, interaction: discord.Interaction) -> None:
        state = self.state
        page = state.page
        if page in ("confirm", "failed"):
            await self.save(interaction)
            return
        if page == "scope":
            clash = self._clashing_setup()
            state.clash = clash.key if clash else None
            if clash is not None:
                log.info(
                    "Refused wizard picks that another setup already tracks guild=%s service=%s",
                    self.guild_id, clash.key, extra=self._extra(service=clash.key),
                )
                await self.show(interaction)
                return
        if page == "board" or (page == "alerts" and not state.no_alerts):
            channel_id = state.board_channel_id if page == "board" else state.alerts_channel_id
            missing = channel_access.missing_for(self.guild, channel_id)
            if missing:
                state.refused = (channel_id or 0, missing)
                log.info(
                    "Refused a wizard channel the bot cannot use guild=%s channel=%s missing=%s",
                    self.guild_id, channel_id, missing,
                    extra=self._extra(channel_id=channel_id, missing=missing),
                )
                await self.show(interaction)
                return
        state.refused = None
        state.page = STEPS[STEPS.index(page) + 1]
        await self.show(interaction)

    def _clashing_setup(self) -> setups.Setup | None:
        key = scopes.service_key(self.state.keys())
        return next(
            (s for s in self.existing if s.key == key and s.key != self.state.edit_key), None
        )

    async def save(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        result = await setups.save_setup(
            self.cog, self.guild, self.state.draft(), self.cog.last_status or self.data
        )
        self.state.result = result
        if result.ok:
            self.state.page = "saved"
            self.existing = await setups.list_setups(self.cog.bot.db, self.guild_id)
            self.state.edit_key = scopes.service_key(self.state.keys())
        else:
            self.state.page = "failed"
        await self.show(interaction)
