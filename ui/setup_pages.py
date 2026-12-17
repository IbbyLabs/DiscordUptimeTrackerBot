"""The pages of the setup wizard: what each one shows and which buttons it carries.

Kept apart from the handlers in ui/setup_wizard.py. A page reads the wizard's
state and returns the containers for one edit of the message.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable

import discord
from discord import ui

import channel_access
import scopes
import setups
from i18n import Translator
from ui.kit import DOWN_RED, PERIWINKLE, UP_GREEN, WARN_AMBER

if TYPE_CHECKING:
    from cogs.uptime import UptimeCog

OPTION_LIMIT = 25
SETUPS_PER_PAGE = 5
PICKS_SHOWN = 8
COMPONENT_LIMIT = 40
STEPS = ("scope", "board", "alerts", "preview", "confirm")
CHANNEL_TYPES = [
    discord.ChannelType.text,
    discord.ChannelType.news,
    discord.ChannelType.voice,
    discord.ChannelType.public_thread,
    discord.ChannelType.private_thread,
    discord.ChannelType.news_thread,
]
KIND_KEYS = {"types": scopes.GROUP, "hosters": scopes.HOSTER, "singles": scopes.HOST}

def N_(message: str) -> str:
    """Marks a string for extraction. The translation happens at the use site."""
    return message


STEP_TITLES = {
    # TRANSLATORS: Wizard step title: "Step 1 of 5 · What to track".
    "scope": N_("What to track"),
    # TRANSLATORS: Wizard step title, the channel the status board goes in.
    "board": N_("Board"),
    # TRANSLATORS: Wizard step title, the channel alerts go in.
    "alerts": N_("Alerts"),
    # TRANSLATORS: Wizard step title, a look at the board before it is posted.
    "preview": N_("Preview"),
    # TRANSLATORS: Wizard step title, the last check before saving.
    "confirm": N_("Confirm"),
}
KIND_LABELS = {
    # TRANSLATORS: Label above a dropdown of service groups, such as "Debrid Services".
    "types": N_("Types"),
    # TRANSLATORS: Label above a dropdown of who hosts the addons, such as "ElfHosted".
    "hosters": N_("Hosters"),
    # TRANSLATORS: Label above a dropdown of individual addons.
    "singles": N_("Single addons"),
}
KIND_PLACEHOLDERS = {
    # TRANSLATORS: Placeholder in the Types dropdown.
    "types": N_("Pick types…"),
    # TRANSLATORS: Placeholder in the Hosters dropdown.
    "hosters": N_("Pick hosters…"),
    # TRANSLATORS: Placeholder in the Single addons dropdown.
    "singles": N_("Pick addons…"),
}


@dataclass
class WizardState:
    page: str = "list"
    types: list[str] = field(default_factory=list)
    hosters: list[str] = field(default_factory=list)
    singles: list[str] = field(default_factory=list)
    everything: bool = False
    board_channel_id: int | None = None
    alerts_channel_id: int | None = None
    no_alerts: bool = False
    edit_key: str | None = None
    queries: dict[str, str] = field(default_factory=dict)
    list_page: int = 0
    remove_index: int | None = None
    # (channel id, missing permission names) after a refused Next.
    refused: tuple[int, list[str]] | None = None
    # Key of another setup that already tracks exactly these picks.
    clash: str | None = None
    result: setups.SaveResult | None = None
    removed_name: str | None = None

    def keys(self) -> list[str]:
        if self.everything:
            return []
        return scopes.normalise(
            [scopes.make_key(prefix, value)
             for kind, prefix in KIND_KEYS.items() for value in getattr(self, kind)]
        )

    def has_scope(self) -> bool:
        return self.everything or bool(self.keys())

    def alerts_chosen(self) -> bool:
        return self.no_alerts or self.alerts_channel_id is not None

    def draft(self) -> setups.Draft:
        return setups.Draft(
            self.keys(),
            self.board_channel_id,
            None if self.no_alerts else self.alerts_channel_id,
            self.edit_key,
        )

    @classmethod
    def from_setup(cls, setup: setups.Setup) -> "WizardState":
        state = cls(page="scope", edit_key=setup.key, everything=setup.everything)
        for key in setup.keys:
            kind, value = scopes.split_key(key)
            target = {v: k for k, v in KIND_KEYS.items()}[kind]
            getattr(state, target).append(value)
        if setup.board:
            state.board_channel_id = int(setup.board["channel_id"])
        if setup.alerts:
            state.alerts_channel_id = int(setup.alerts["channel_id"])
        else:
            state.no_alerts = True
        return state


def merge_picks(current: list[str], shown: list[str], picked: list[str]) -> list[str]:
    """A dropdown only changes what it shows. Picks it is not showing stay."""

    hidden = [value for value in current if value not in shown]
    return hidden + [value for value in picked if value not in hidden]


def option_window(
    choices: list[tuple[str, str, str]], picked: list[str], query: str
) -> tuple[list[tuple[str, str, str]], int]:
    """The options a dropdown shows, picked ones first, and how many match the search."""

    needle = query.strip().casefold()
    matching = [c for c in choices if needle in c[1].casefold()]
    chosen = [c for c in choices if c[0] in picked]
    rest = [c for c in matching if c[0] not in picked]
    return (chosen + rest)[:OPTION_LIMIT], len(matching)


def _toggle_style(on: bool) -> discord.ButtonStyle:
    """Green while a toggle button is on."""
    return discord.ButtonStyle.success if on else discord.ButtonStyle.secondary


def _count(container: ui.Container[Any]) -> int:
    return 1 + sum(1 for _child in container.walk_children())


def _mention(channel_id: int | None) -> str:
    return f"<#{channel_id}>" if channel_id else ""


class WizardPages:
    """Rendering for SetupWizard. Handlers referenced here live on the wizard."""

    cog: "UptimeCog"
    _: Translator
    state: WizardState
    existing: list[setups.Setup]
    data: dict[str, Any]
    settings: dict[str, Any]
    guild_id: str
    on_back: Callable[[discord.Interaction], Any]
    on_next: Callable[[discord.Interaction], Any]
    on_cancel: Callable[[discord.Interaction], Any]
    on_new: Callable[[discord.Interaction], Any]
    on_close: Callable[[discord.Interaction], Any]
    on_page_prev: Callable[[discord.Interaction], Any]
    on_page_next: Callable[[discord.Interaction], Any]
    on_everything: Callable[[discord.Interaction], Any]
    on_no_alerts: Callable[[discord.Interaction], Any]
    on_remove_confirm: Callable[[discord.Interaction], Any]
    on_remove_keep: Callable[[discord.Interaction], Any]
    _edit_handler: Callable[[int], Any]
    _remove_handler: Callable[[int], Any]
    _pick_handler: Callable[..., Any]
    _search_handler: Callable[[str], Any]
    _clear_handler: Callable[[str], Any]
    _channel_handler: Callable[..., Any]
    clear_items: Callable[[], Any]
    add_item: Callable[[Any], Any]

    def services(self) -> list[dict[str, Any]]:
        data = self.cog.last_status or self.data
        return list(data.get("services") or [])

    def render(self) -> None:
        self.clear_items()
        page = self.state.page
        builders: dict[str, Callable[[], list[ui.Item[Any]]]] = {
            "list": self._list_page,
            "confirm_remove": self._remove_page,
            "scope": self._scope_page,
            "board": self._board_page,
            "alerts": self._alerts_page,
            "preview": self._preview_page,
            "confirm": self._confirm_page,
            "saved": self._saved_page,
            "failed": self._failed_page,
        }
        for item in builders[page]():
            self.add_item(item)

    def _button(
        self,
        label: str,
        handler: Callable[[discord.Interaction], Any],
        *,
        custom_id: str,
        style: discord.ButtonStyle = discord.ButtonStyle.secondary,
        disabled: bool = False,
    ) -> ui.Button[Any]:
        button: ui.Button[Any] = ui.Button(
            label=label, custom_id=custom_id, style=style, disabled=disabled
        )
        button.callback = handler  # type: ignore[method-assign]
        return button

    def _nav(self, next_label: str, can_next: bool, back: bool = True) -> ui.ActionRow[Any]:
        _ = self._
        buttons = []
        if back:
            # TRANSLATORS: Wizard button, goes to the previous step.
            buttons.append(self._button(_("Back"), self.on_back, custom_id="wizard_back"))
        buttons.append(self._button(
            next_label, self.on_next, custom_id="wizard_next",
            style=discord.ButtonStyle.primary, disabled=not can_next
        ))
        # TRANSLATORS: Wizard button, leaves without saving.
        buttons.append(self._button(_("Cancel"), self.on_cancel, custom_id="wizard_cancel"))
        return ui.ActionRow(*buttons)

    def _step_head(self, heading: str, sub: str | None = None) -> str:
        _ = self._
        step = STEPS.index(self.state.page) + 1
        # TRANSLATORS: Small print at the top of each wizard page: "Step 1 of 5 · What to track".
        text = "-# " + _("Step {step} of {total} · {title}").format(
            step=step, total=len(STEPS), title=_(STEP_TITLES[self.state.page])
        ) + f"\n## {heading}"
        return text + (f"\n-# {sub}" if sub else "")

    def _tracking_text(self) -> str:
        _ = self._
        services = self.services()
        keys = self.state.keys()
        if self.state.everything:
            total = len(scopes.visible(services))
            # TRANSLATORS: Summary when every addon is tracked. {n} is how many there are now.
            return _.ngettext(
                "Tracking **everything**: {n} addon, and new ones as they appear",
                "Tracking **everything**: all {n} addons, and new ones as they appear",
                total,
            ).format(n=total)
        if not keys:
            # TRANSLATORS: Under the dropdowns before anything is picked.
            return "-# " + _("Nothing picked yet.")
        count = len(scopes.resolve(services, keys))
        picks = [
            f"{self.cog.display_group(name, _)} ({n})"
            for _key, name, n in scopes.breakdown(services, keys)
        ]
        if len(picks) > PICKS_SHOWN:
            extra = len(picks) - PICKS_SHOWN
            # TRANSLATORS: Ends a cut-short list of picks: "and 3 more".
            more = _.ngettext("and {n} more", "and {n} more", extra).format(n=extra)
            picks = picks[:PICKS_SHOWN] + [more]
        # TRANSLATORS: Summary of the picks. Overlapping picks are counted once in {n}.
        return _.ngettext(
            "Tracking **{n} addon**: {picks}", "Tracking **{n} addons**: {picks}", count
        ).format(n=count, picks=", ".join(picks))

    def _setup_line(self, setup: setups.Setup) -> str:
        _ = self._
        if setup.everything:
            # TRANSLATORS: Under a setup on the setups list.
            what = _("Tracking everything")
        else:
            name = setup.name or scopes.scope_name(self.services(), setup.keys) or setup.key
            # TRANSLATORS: Under a setup on the setups list. {name} names its picks.
            what = _("Tracking {name}").format(name=self.cog.display_group(name, _))
        if setup.board and setup.alerts:
            # TRANSLATORS: Under a setup on the setups list.
            where = _("alerts in {channel}").format(
                channel=_mention(int(setup.alerts["channel_id"]))
            )
        elif setup.board:
            # TRANSLATORS: Under a setup on the setups list.
            where = _("no alerts")
        else:
            # TRANSLATORS: Under a setup on the setups list that has alerts and no board.
            where = _("alerts only, no board")
        row = setup.board or setup.alerts or {}
        return f"**{_mention(int(row.get('channel_id') or 0))}**\n-# {what} · {where}"

    def _list_page(self) -> list[ui.Item[Any]]:
        _ = self._
        count = len(self.existing)
        # TRANSLATORS: Heading of the list of this server's boards and alerts.
        head = "## " + _("Tracker setups") + "\n-# " + _.ngettext(
            # TRANSLATORS: Under that heading. {n} is how many setups the server has.
            "{n} in this server · each one is a board plus its alerts",
            "{n} in this server · each one is a board plus its alerts",
            count,
        ).format(n=count)
        if self.state.removed_name:
            # TRANSLATORS: After removing a setup. {name} names what it tracked.
            head += "\n" + _("Removed the setup for {name}.").format(name=self.state.removed_name)
        children: list[ui.Item[Any]] = [ui.TextDisplay(head), ui.Separator()]
        pages = max(1, -(-count // SETUPS_PER_PAGE))
        self.state.list_page = min(self.state.list_page, pages - 1)
        start = self.state.list_page * SETUPS_PER_PAGE
        for index in range(start, min(count, start + SETUPS_PER_PAGE)):
            children.append(ui.TextDisplay(self._setup_line(self.existing[index])))
            children.append(ui.ActionRow(
                # TRANSLATORS: Button beside a setup on the setups list.
                self._button(_("Edit"), self._edit_handler(index),
                             custom_id=f"wizard_edit_{index}"),
                # TRANSLATORS: Button beside a setup on the setups list.
                self._button(_("Remove"), self._remove_handler(index),
                             custom_id=f"wizard_remove_{index}",
                             style=discord.ButtonStyle.danger),
            ))
        if not count:
            # TRANSLATORS: On the setups list once the last one is removed.
            children.append(ui.TextDisplay(_("No setups in this server yet.")))
        children.append(ui.Separator())
        # TRANSLATORS: Button on the setups list, starts the wizard for a new board.
        row = [self._button(_("New setup"), self.on_new, custom_id="wizard_new",
                            style=discord.ButtonStyle.primary)]
        if pages > 1:
            # TRANSLATORS: Button on the setups list, shows the previous few.
            row.append(self._button(_("Previous"), self.on_page_prev, custom_id="wizard_page_prev",
                                    disabled=self.state.list_page == 0))
            # TRANSLATORS: Button on the setups list, shows the next few.
            row.append(self._button(_("More"), self.on_page_next, custom_id="wizard_page_next",
                                    disabled=self.state.list_page >= pages - 1))
        # TRANSLATORS: Button that closes the setups list.
        row.append(self._button(_("Close"), self.on_close, custom_id="wizard_close"))
        children.append(ui.ActionRow(*row))
        return [ui.Container(*children, accent_colour=PERIWINKLE)]

    def _remove_page(self) -> list[ui.Item[Any]]:
        _ = self._
        setup = self.existing[self.state.remove_index or 0]
        row = setup.board or setup.alerts or {}
        # TRANSLATORS: Asked before removing a setup. {channel} is a channel link.
        text = "### " + _("Remove the {channel} setup?").format(
            channel=_mention(int(row.get("channel_id") or 0))
        ) + "\n" + (
            # TRANSLATORS: Under the remove question.
            _("The board message there is deleted and its alerts stop.") if setup.board
            # TRANSLATORS: Under the remove question, for a setup with alerts and no board.
            else _("Its alerts stop.")
        )
        return [ui.Container(
            ui.TextDisplay(text),
            ui.ActionRow(
                self._button(_("Remove"), self.on_remove_confirm, custom_id="wizard_remove_confirm",
                             style=discord.ButtonStyle.danger),
                # TRANSLATORS: Button that backs out of removing a setup.
                self._button(_("Keep it"), self.on_remove_keep, custom_id="wizard_remove_keep"),
            ),
            accent_colour=PERIWINKLE,
        )]

    def _kind_choices(self, kind: str) -> list[tuple[str, str, str]]:
        _ = self._
        services = self.services()
        if kind == "types":
            counts = scopes.groups(services)
            order = list(self.cog.group_services(self.cog.last_status or self.data))
            return [
                (name, self.cog.display_group(name, _),
                 # TRANSLATORS: Beside an option in the Types and Hosters dropdowns.
                 _.ngettext("{n} addon", "{n} addons", counts[name]).format(n=counts[name]))
                for name in order
            ]
        if kind == "hosters":
            return [
                (name, name, _.ngettext("{n} addon", "{n} addons", n).format(n=n))
                for name, n in scopes.hosters(services).items()
            ]
        return [
            (str(s["id"]), str(s.get("name") or s["id"]),
             scopes.service_hoster(s) or self.cog.display_group(scopes.service_group(s), _))
            for s in scopes.visible(services) if s.get("id")
        ]

    def _kind_select(self, kind: str) -> list[ui.Item[Any]]:
        _ = self._
        choices = self._kind_choices(kind)
        picked = list(getattr(self.state, kind))
        label = f"**{_(KIND_LABELS[kind])}**"
        if not choices:
            # TRANSLATORS: Under a dropdown label when the status page lists none of that kind.
            return [ui.TextDisplay(label + "\n-# " + _("None on the status page."))]
        query = self.state.queries.get(kind, "")
        shown, matching = option_window(choices, picked, query)
        if len(choices) > OPTION_LIMIT:
            if query:
                # TRANSLATORS: Under the addons dropdown. {query} is what was searched for.
                label += "\n-# " + _.ngettext(
                    "{n} match for “{query}”, picked ones first.",
                    "{n} matches for “{query}”, picked ones first.",
                    matching,
                ).format(n=matching, query=query)
            else:
                # TRANSLATORS: Under the addons dropdown. The list holds 25 at a time.
                label += "\n-# " + _(
                    "Showing {shown} of {total}. Search to find the rest."
                ).format(shown=len(shown), total=len(choices))
        options = [
            discord.SelectOption(
                label=text[:100], value=value[:100], description=(desc or None) and desc[:100],
                default=value in picked,
            )
            for value, text, desc in shown
        ]
        select: ui.Select[Any] = ui.Select(
            custom_id=f"wizard_pick_{kind}",
            placeholder=(
                # TRANSLATORS: Placeholder in the dropdowns once Everything is pressed.
                _("Everything is tracked") if self.state.everything else _(KIND_PLACEHOLDERS[kind])
            ),
            min_values=0,
            max_values=max(1, len(options)),
            options=options,
            disabled=self.state.everything,
        )
        shown_values = [o.value for o in options]
        handler = self._pick_handler(kind, select, shown_values)
        select.callback = handler  # type: ignore[method-assign]
        items: list[ui.Item[Any]] = [ui.TextDisplay(label), ui.ActionRow(select)]
        if len(choices) > OPTION_LIMIT and not self.state.everything:
            row = [self._button(
                # TRANSLATORS: Button that opens a search box for the addons list.
                _("Search addons"), self._search_handler(kind), custom_id=f"wizard_search_{kind}"
            )]
            if query:
                # TRANSLATORS: Button that clears the addons search.
                row.append(self._button(_("Clear search"), self._clear_handler(kind),
                                        custom_id=f"wizard_clear_{kind}"))
            items.append(ui.ActionRow(*row))
        return items

    def _scope_page(self) -> list[ui.Item[Any]]:
        _ = self._
        children: list[ui.Item[Any]] = [ui.TextDisplay(self._step_head(
            # TRANSLATORS: Heading of the first wizard step.
            _("What should this board track?"),
            # TRANSLATORS: Under that heading.
            _("Mix and match. An addon in more than one pick is counted once."),
        ))]
        for kind in KIND_KEYS:
            children.extend(self._kind_select(kind))
        everything = self._button(
            # TRANSLATORS: Button that tracks every addon, including ones added later.
            _("Everything"), self.on_everything, custom_id="wizard_everything",
            style=_toggle_style(self.state.everything),
        )
        hint = (
            # TRANSLATORS: Beside the Everything button once it is pressed.
            _("Press Everything again to pick by hand.") if self.state.everything
            # TRANSLATORS: Beside the Everything button.
            else _("Or press Everything to track the whole status page.")
        )
        children.extend([
            ui.ActionRow(everything),
            ui.TextDisplay("-# " + hint),
            ui.Separator(),
            ui.TextDisplay(self._tracking_text()),
            *self._clash_text(),
            # TRANSLATORS: Wizard button, goes to the next step.
            self._nav(_("Next"), self.state.has_scope(), back=bool(self.existing)),
        ])
        return [ui.Container(*children, accent_colour=PERIWINKLE)]

    def _clash_text(self) -> list[ui.Item[Any]]:
        key = self.state.clash
        setup = next((s for s in self.existing if s.key == key), None) if key is not None else None
        if setup is None:
            return []
        row = setup.board or setup.alerts or {}
        # TRANSLATORS: Shown on Next when another setup already tracks the same picks.
        # {channel} is a channel link.
        text = self._("{channel} already tracks exactly this. Edit that setup, or change your picks.")
        return [ui.TextDisplay("⚠️ " + text.format(channel=_mention(row.get("channel_id"))))]

    def _refusal_text(self, channel_id: int | None) -> str | None:
        refused = self.state.refused
        if refused is None or refused[0] != channel_id:
            return None
        _ = self._
        # TRANSLATORS: Shown when the bot lacks permissions in a picked channel. {channel} is a
        # channel link and {permissions} a list of Discord permission names.
        text = _("Uptime Tracker can’t use {channel} yet. It is missing {permissions}.")
        return "⚠️ " + text.format(
            channel=_mention(channel_id),
            permissions=channel_access.permission_text(refused[1], _),
        )

    def _permission_note(self) -> str:
        _ = self._
        # TRANSLATORS: Under a channel picker. {permissions} is a list of Discord permission names.
        return "-# " + _(
            "The bot needs {permissions} there. They are checked when you press Next."
        ).format(permissions=channel_access.permission_text(channel_access.REQUIRED, _))

    def _channel_select(
        self, current: int | None, placeholder: str, *, custom_id: str, disabled: bool = False
    ) -> ui.ChannelSelect[Any]:
        defaults = (
            [discord.SelectDefaultValue(id=current, type=discord.SelectDefaultValueType.channel)]
            if current and not disabled else []
        )
        select: ui.ChannelSelect[Any] = ui.ChannelSelect(
            custom_id=custom_id,
            channel_types=CHANNEL_TYPES,
            placeholder=placeholder,
            min_values=0 if disabled else 1,
            max_values=1,
            default_values=defaults,
            disabled=disabled,
        )
        return select

    def _board_page(self) -> list[ui.Item[Any]]:
        _ = self._
        select = self._channel_select(
            # TRANSLATORS: Placeholder in a channel picker.
            self.state.board_channel_id, _("Pick a channel…"), custom_id="wizard_board_channel"
        )
        select.callback = self._channel_handler(select, board=True)  # type: ignore[method-assign]
        refusal = self._refusal_text(self.state.board_channel_id)
        children: list[ui.Item[Any]] = [
            ui.TextDisplay(self._step_head(
                # TRANSLATORS: Heading of the board channel step.
                _("Where should the board go?"),
                # TRANSLATORS: Under that heading.
                _("The status board is posted here and kept up to date."),
            )),
            # TRANSLATORS: Label above the channel picker.
            ui.TextDisplay("**" + _("Channel") + "**"),
            ui.ActionRow(select),
        ]
        if refusal:
            children.append(ui.TextDisplay(refusal))
        children.extend([
            ui.TextDisplay(self._permission_note()),
            self._nav(_("Next"), self.state.board_channel_id is not None),
        ])
        return [ui.Container(*children, accent_colour=WARN_AMBER if refusal else PERIWINKLE)]

    def _alerts_page(self) -> list[ui.Item[Any]]:
        _ = self._
        state = self.state
        select = self._channel_select(
            state.alerts_channel_id,
            # TRANSLATORS: Placeholder in the alert channel picker once No alerts is pressed.
            _("No alerts") if state.no_alerts else _("Pick a channel…"),
            custom_id="wizard_alerts_channel",
            disabled=state.no_alerts,
        )
        select.callback = self._channel_handler(select, board=False)  # type: ignore[method-assign]
        no_alerts = self._button(
            # TRANSLATORS: Button that skips alerts for this setup.
            _("No alerts"), self.on_no_alerts, custom_id="wizard_no_alerts",
            style=_toggle_style(state.no_alerts),
        )
        refusal = None if state.no_alerts else self._refusal_text(state.alerts_channel_id)
        children: list[ui.Item[Any]] = [
            ui.TextDisplay(self._step_head(
                # TRANSLATORS: Heading of the alerts step.
                _("Where should alerts go?"),
                # TRANSLATORS: Under that heading.
                _("When one of the tracked addons goes down, and again when it is back."),
            )),
            # TRANSLATORS: Label above the alert channel picker.
            ui.TextDisplay("**" + _("Alert channel") + "**"),
            ui.ActionRow(select),
            ui.ActionRow(no_alerts),
        ]
        if state.no_alerts:
            # TRANSLATORS: Shown once No alerts is pressed.
            off = _("No alerts will be sent. The board still updates by itself.")
            children.append(ui.TextDisplay("-# " + off))
        else:
            # TRANSLATORS: Beside the No alerts button.
            children.append(ui.TextDisplay("-# " + _("Or skip this and add alerts later.")))
        if refusal:
            children.append(ui.TextDisplay(refusal))
        if state.everything:
            # TRANSLATORS: Names the pinned panels. {panels} is a list of panel headings.
            kept = _("Pinned panels: {panels}").format(panels=channel_access.join_items(
                [_("Active outages"), _("Known issues"), _("Incident history")], _
            ))
        else:
            # TRANSLATORS: What else goes in an alert channel that tracks part of the list.
            kept = _("Nothing else. The pinned panels come with alerts for everything.")
        facts = [
            # TRANSLATORS: Read-only line on the alerts step: what gets posted.
            # TRANSLATORS: What an alert channel gets, after "Sent".
            "**" + _("Sent") + "** · " + _("An outage message, then a recovery message"),
            # TRANSLATORS: Read-only line on the alerts step: what else the channel holds.
            "**" + _("Also kept here") + "** · " + kept,
            # TRANSLATORS: Small print on the alerts step.
            "-# " + _("Alerts have no other settings yet. No role pings, no per-event switches."),
        ]
        if not state.no_alerts:
            facts.append(self._permission_note())
            if state.everything:
                # TRANSLATORS: Small print on the alerts step. Pin Messages is Discord's own name.
                pins = _("With Pin Messages as well, the panels stay pinned at the top.")
                facts.append("-# " + pins)
        children.extend([
            ui.Separator(),
            ui.TextDisplay("\n".join(facts)),
            self._nav(_("Next"), state.alerts_chosen()),
        ])
        return [ui.Container(*children, accent_colour=WARN_AMBER if refusal else PERIWINKLE)]

    def board_item(self) -> dict[str, Any]:
        keys = self.state.keys()
        key = scopes.service_key(keys)
        item: dict[str, Any] = {"guild_id": self.guild_id, "service": key}
        if keys:
            item["service_name"] = scopes.scope_name(self.services(), keys)
        stored = scopes.stored_scope(keys)
        if stored:
            item["scope"] = stored
        return item

    def _preview_page(self) -> list[ui.Item[Any]]:
        _ = self._
        wizard = ui.Container(
            ui.TextDisplay(self._step_head(
                # TRANSLATORS: Heading of the preview step.
                _("Here is your board"),
                # TRANSLATORS: Under that heading. {channel} is a channel link.
                _("Posted in {channel}. Live numbers from the status page.").format(
                    channel=_mention(self.state.board_channel_id)
                ),
            )),
            # TRANSLATORS: Wizard button on the preview step, goes on to confirm.
            self._nav(_("Looks good"), True),
            accent_colour=PERIWINKLE,
        )
        board = self.cog.board_layout(
            self.cog.last_status or self.data, self.board_item(), self.settings
        )
        containers = [item for item in board.children if isinstance(item, ui.Container)]
        for container in containers:
            board.remove_item(container)
        # The board's own dropdown and links are left off when both would not fit.
        if _count(wizard) + sum(_count(c) for c in containers) > COMPONENT_LIMIT:
            for container in containers:
                for child in list(container.children):
                    if isinstance(child, ui.ActionRow):
                        container.remove_item(child)
        return [wizard, *containers]

    def _confirm_page(self) -> list[ui.Item[Any]]:
        _ = self._
        state = self.state
        alerts = (
            _("No alerts") if state.no_alerts else _mention(state.alerts_channel_id)
        )
        lines = [
            self._tracking_text(),
            # TRANSLATORS: Row label on the confirm step.
            "**" + _("Board") + "** · " + _mention(state.board_channel_id),
            # TRANSLATORS: Row label on the confirm step.
            "**" + _("Alerts") + "** · " + alerts,
        ]
        save = (
            # TRANSLATORS: Wizard button that saves changes to an existing setup.
            _("Save changes") if state.edit_key is not None
            # TRANSLATORS: Wizard button that saves a new setup and posts its board.
            else _("Save and post")
        )
        return [ui.Container(
            ui.TextDisplay(self._step_head(
                # TRANSLATORS: Heading of the confirm step.
                _("Ready to save?")
            )),
            ui.TextDisplay("\n".join(lines)),
            self._nav(save, True),
            accent_colour=PERIWINKLE,
        )]

    def _saved_page(self) -> list[ui.Item[Any]]:
        _ = self._
        result = self.state.result
        board = _mention(self.state.board_channel_id)
        if self.state.no_alerts:
            # TRANSLATORS: After saving. {board} is a channel link.
            where = _("Board posted in {board}. No alerts.").format(board=board)
        else:
            # TRANSLATORS: After saving. {board} and {alerts} are channel links.
            where = _("Board posted in {board}, alerts in {alerts}.").format(
                board=board, alerts=_mention(self.state.alerts_channel_id)
            )
        text = (
            # TRANSLATORS: Heading after saving a setup.
            "### " + _("Saved") + "\n" + where + "\n-# "
            # TRANSLATORS: Small print after saving.
            + _("It refreshes by itself. Run {command} again to edit it.").format(
                command="`/tracker setup`"
            )
        )
        row: list[ui.Item[Any]] = []
        if result and result.jump_url:
            # TRANSLATORS: Link button that opens the board message.
            row.append(ui.Button(label=_("Jump to board"), url=result.jump_url))
        # TRANSLATORS: Button that closes the wizard after saving.
        row.append(self._button(_("Done"), self.on_close, custom_id="wizard_done"))
        return [ui.Container(ui.TextDisplay(text), ui.ActionRow(*row), accent_colour=UP_GREEN)]

    def _failed_page(self) -> list[ui.Item[Any]]:
        _ = self._
        result = self.state.result or setups.SaveResult(False)
        channel = _mention(result.channel_id or self.state.board_channel_id)
        limit = scopes.MAX_SCOPED_SETUPS
        if result.reason == "cap_board":
            # TRANSLATORS: Save refused at the per-server limit of boards.
            title = _(
                "This server already has {limit} boards that track part of the list."
            ).format(limit=limit)
            # TRANSLATORS: Under that heading.
            detail = _("Nothing was saved. Remove one from the setups list, or track everything.")
        elif result.reason == "cap_alerts":
            # TRANSLATORS: Save refused at the per-server limit of alert channels.
            title = _(
                "This server already has {limit} alert channels that track part of the list."
            ).format(limit=limit)
            # TRANSLATORS: Under that heading. No alerts is the button of that name.
            detail = _("Nothing was saved. Remove one from the setups list, or choose No alerts.")
        elif result.reason == "permissions":
            # TRANSLATORS: Save refused. {channel} is a channel link.
            title = _("Could not post in {channel}").format(channel=channel)
            # TRANSLATORS: Under that heading. {permissions} is a list of Discord permission names.
            detail = _(
                "Nothing was saved. Give the bot {permissions} there, then press Try again."
            ).format(
                permissions=channel_access.permission_text(channel_access.REQUIRED, _)
            )
        else:
            title = _("Could not post in {channel}").format(channel=channel)
            # TRANSLATORS: Save failed for a reason on Discord's side.
            detail = _(
                "Nothing was saved. Discord did not take the message. Try again in a minute."
            )
        text = f"### {title}\n{detail}"
        if result.missing and result.reason == "permissions":
            # TRANSLATORS: Small print listing missing permissions.
            text += "\n-# " + _("Missing: {permissions}").format(
                permissions=channel_access.permission_text(result.missing, _)
            )
        return [ui.Container(
            ui.TextDisplay(text),
            # TRANSLATORS: Wizard button that tries the save again.
            self._nav(_("Try again"), True),
            accent_colour=WARN_AMBER if result.reason != "board_post" else DOWN_RED,
        )]
