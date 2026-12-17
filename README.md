# DiscordUptimeTrackerBot

DiscordUptimeTrackerBot is a standalone Discord bot for one job: showing a live uptime tracker from a compatible status API.


## Features

- Slash uptime commands
- Active outages listed at the top of the board
- Incident history, with the services each outage affected
- Alerts when a service stops answering and when it starts again
- Live tracker message setup for a guild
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

### One service

`/tracker setup`, `/tracker alerts`, `/tracker stopalerts` and `/tracker remove`
take an optional `service`: a group or a single service, picked from the list as
you type. Leave it empty for the whole board, as before.

```
/tracker setup service:AIOStreams
/tracker alerts service:AIOStreams
```

The first pins a board showing only AIOStreams that updates by itself. The
second sends alerts for AIOStreams only. It runs beside the server-wide alerts
rather than replacing them, and gets alert posts without the pinned panels.
`/tracker stopalerts` and `/tracker remove` with a service stop or remove just
that one. Without one, `stopalerts` stops the server-wide alerts and `remove`
removes every board.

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

