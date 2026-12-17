# DiscordUptimeTrackerBot

DiscordUptimeTrackerBot is a standalone Discord bot for one job: showing a live uptime tracker from a compatible status API.


## Features

- Slash uptime commands
- Active outages listed at the top of the board
- Incident history, with the services each outage affected
- Alerts when a service stops answering and when it starts again
- A guided setup for boards and alerts covering any mix of types, hosters and addons
- Automatic refresh for tracked messages
- Automatic alert delivery when service states change
- Group buttons for detailed service views
- Lightweight SQLite storage
- Docker image publishing on tagged GitHub releases

## Commands

- `/uptime`
- `/status`
- `/incidents`
- `/tracker setup`
- `/tracker alerts`
- `/tracker refresh`
- `/tracker stopalerts`
- `/tracker remove`

`tracker` commands require Manage Server, or the instance owner. `/uptime`,
`/status` and `/incidents` are open to any member.

### Guided setup

`/tracker setup` on its own opens a private wizard, one message edited page by
page. Only the member who ran it can see or press it.

1. **What to track.** Pick any mix of types (the groups on the status page,
   such as Debrid Services), hosters (such as ElfHosted) and single addons, or
   press Everything. An addon in more than one pick is counted once. The
   single addons list shows your picks plus up to 25 others; press Search
   addons to find the rest by name.
2. **Board.** The channel the board goes in.
3. **Alerts.** The channel alerts go in, or No alerts. A setup that tracks
   everything also keeps the pinned panels (Active outages, Known issues,
   Incident history) in that channel.
4. **Preview.** The board as it will be posted, with live numbers.
5. **Confirm.** Save and post.

When the server already has setups, the wizard opens on a list of them with
Edit and Remove. Edit fills the wizard in from the saved setup and updates the
board message where it is. Remove asks first.

A hoster is read from the status page each refresh, so a service a hoster adds
later joins that hoster's boards and alerts by itself. Alerts for a setup only
fire for the services it tracks.

The bot needs View Channel, Send Messages (Send Messages in Threads in a
thread) and Read Message History in the board and alert channels, and checks
them when you press Next. With Pin Messages as well, the panels in a channel
that alerts for everything stay pinned.

A server can have up to 10 boards, and separately 10 alert channels, that
track less than everything.

### Shortcuts

`/tracker setup`, `/tracker alerts`, `/tracker stopalerts` and `/tracker remove`
take an optional `service`: a group or a single service, picked from the list as
you type.

```
/tracker setup service:AIOStreams
/tracker alerts service:AIOStreams
```

The first posts a board showing only AIOStreams in the current channel. The
second sends alerts for AIOStreams only to the current channel. It runs beside
the server-wide alerts rather than replacing them, and gets alert posts without
the pinned panels. `/tracker alerts` with no service sends every alert to the
current channel. `/tracker stopalerts` and `/tracker remove` with a service stop
or remove just that one. Without one, `stopalerts` stops the server-wide alerts
and `remove` removes every board.

The bot requests no privileged intents.

## Setup

1. Create a virtual environment.
2. Install dependencies with `pip install -r requirements.txt`.
3. Copy `.env.example` to `.env`.
4. Set `BOT_TOKEN`.
5. Run `python bot.py`.

## Docker

Build locally:

```bash
docker build -t discord-uptime-tracker-bot .
```

Run locally with your env file:

```bash
docker run --env-file .env discord-uptime-tracker-bot
```

## Environment

- `BOT_TOKEN`: Discord bot token
- `BOT_OWNER_ID`: Optional owner override
- `GUILD_ID`: Optional guild for faster command sync during development
- `DATABASE_PATH`: SQLite file path
- `STATUS_EMOJI`: Emoji for healthy services and the presence. Leave it unset
  to draw the bot's own `up` application emoji, with 🟣 where that is missing
- `BRAND_NAME`: Board title. Set it and it wins; leave it unset and the
  status API's own name is used
- `REFRESH_MINUTES`: Automatic refresh interval in minutes

## Status emoji

Messages draw application emoji in the IbbyLabs kit colours (`up`, `down`,
`warn`, `maint`, `idle`) and use the `thumb_*` ones as section thumbnails. The
bot finds them by name at startup and falls back to unicode for any that are
missing, so a fresh application works before they exist. Upload them once:

```bash
BOT_TOKEN=... python scripts/upload_app_emoji.py --dry-run
BOT_TOKEN=... python scripts/upload_app_emoji.py
```

The PNGs are in `assets/emoji`, with their SVG sources in `assets/emoji/src`.
Pass `--replace` after changing the artwork. A server's own `/tracker set`
status emoji still wins over the app emoji.

## Releases

Use the release script to bump the version, validate the repo, create the release commit and tag, push both, and publish a GitHub release:

```bash
bash scripts/release.sh patch
bash scripts/release.sh minor
bash scripts/release.sh major
```

Requirements:

- `gh` must be installed and authenticated
- Your working tree must be clean
- Run the script from the `main` branch

For a safe preview, run:

```bash
bash scripts/release.sh patch --dry-run
```

Publishing a GitHub release triggers the Docker workflow, which builds and pushes a multi-platform image for `linux/amd64` and `linux/arm64` to `ghcr.io/ibbylabs/discorduptimetrackerbot`.

Each release also updates `CHANGELOG.md` automatically and uses commit subjects since the previous tag for both the changelog entry and the GitHub release notes.

