"""Upload the kit's status emoji and thumbnails as this bot's application emoji.

The bot resolves them by name at startup and falls back to unicode for any it
cannot find, so this only needs running once per application, and again with
--replace after the artwork changes.

    BOT_TOKEN=... python scripts/upload_app_emoji.py --dry-run
    BOT_TOKEN=... python scripts/upload_app_emoji.py
    BOT_TOKEN=... python scripts/upload_app_emoji.py --replace

PNGs come from assets/emoji/<name>.png; their SVG sources sit in assets/emoji/src.
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ui.kit import APP_EMOJI_NAMES  # noqa: E402

API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (https://github.com/IbbyLabs/DiscordUptimeTrackerBot, 1)"
MAX_BYTES = 256 * 1024

log = logging.getLogger("uptimebot.upload_emoji")


def _request(token: str, method: str, path: str, body: dict | None = None) -> object:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bot {token}",
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read()
    return json.loads(raw) if raw else None


def _image(path: Path) -> str:
    data = path.read_bytes()
    if len(data) > MAX_BYTES:
        raise ValueError(f"{path.name} is {len(data)} bytes; Discord allows {MAX_BYTES}")
    return "data:image/png;base64," + base64.b64encode(data).decode()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=ROOT / "assets" / "emoji")
    parser.add_argument(
        "--dry-run", action="store_true", help="say what would change, change nothing"
    )
    parser.add_argument(
        "--replace",
        action="store_true",
        help=(
            "delete and re-upload emoji that already exist; a failed upload leaves"
            " that emoji missing until the next run"
        ),
    )
    args = parser.parse_args()
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    missing_files = [n for n in APP_EMOJI_NAMES if not (args.dir / f"{n}.png").is_file()]
    if missing_files:
        log.error("These PNGs are missing from %s: %s", args.dir, ", ".join(missing_files))
        return 1

    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        log.error("Set BOT_TOKEN to the bot's token before running this")
        return 1

    try:
        app = _request(token, "GET", "/applications/@me")
        app_id = str(app["id"])  # type: ignore[index]
        listed = _request(token, "GET", f"/applications/{app_id}/emojis")
    except urllib.error.HTTPError as exc:
        log.error("Discord refused the request with HTTP %s; check the token", exc.code)
        return 1
    except urllib.error.URLError as exc:
        log.error("Could not reach Discord: %s", exc.reason)
        return 1
    items = (listed or {}).get("items", [])  # type: ignore[union-attr]
    existing = {e["name"]: str(e["id"]) for e in items}
    log.info("Application %s has %d emoji already", app_id, len(existing))

    failed = 0
    for name in APP_EMOJI_NAMES:
        path = args.dir / f"{name}.png"
        if name in existing and not args.replace:
            log.info("Skipping %s, which is already uploaded", name)
            continue
        if args.dry_run:
            action = "replace" if name in existing else "upload"
            log.info("Would %s %s from %s", action, name, path.name)
            continue
        replaced = False
        try:
            if name in existing:
                _request(token, "DELETE", f"/applications/{app_id}/emojis/{existing[name]}")
                replaced = True
            created = _request(
                token,
                "POST",
                f"/applications/{app_id}/emojis",
                {"name": name, "image": _image(path)},
            )
            log.info("Uploaded %s as %s", name, created["id"])  # type: ignore[index]
        except (urllib.error.URLError, ValueError) as exc:
            failed += 1
            if replaced:
                log.error(
                    "Deleted %s but failed to upload its replacement, so it stays missing"
                    " until the next run; the bot draws unicode for it meanwhile: %s",
                    name,
                    exc,
                )
            else:
                log.error("Failed to upload %s: %s", name, exc)
    if failed:
        log.error("%d emoji failed; the bot draws unicode for those until they exist", failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
