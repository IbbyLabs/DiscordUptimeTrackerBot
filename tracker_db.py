import json
from typing import Any

import aiosqlite

# The per-guild columns. Whitelisted rather than interpolated, since a column
# name cannot be bound as a parameter.
GUILD_SETTING_FIELDS = ("status_emoji", "status_page_url", "locale")
_GUILD_SETTING_COLUMNS = ", ".join(GUILD_SETTING_FIELDS)

# An empty service is the full board; anything else is a scope key, see scopes.py.
FULL_BOARD = ""
# A setup covering several keys stores them as JSON in `scope`; any other row
# leaves it NULL and its dict carries no "scope" key, as before scopes existed.
_TRACKED_COLUMNS = "guild_id, channel_id, message_id, service, service_name, scope"
# An unfiltered alert channel is stored with the empty service and read back as None.
_ALERT_COLUMNS = "guild_id, channel_id, NULLIF(service, '') AS service, service_name, scope"
_ALERT_TABLE = """
    CREATE TABLE IF NOT EXISTS {name} (
        guild_id TEXT NOT NULL,
        service TEXT NOT NULL DEFAULT '',
        service_name TEXT,
        scope TEXT,
        channel_id TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (guild_id, service)
    )
"""
_TRACKED_TABLE = """
    CREATE TABLE IF NOT EXISTS {name} (
        guild_id TEXT NOT NULL,
        service TEXT NOT NULL DEFAULT '',
        service_name TEXT,
        scope TEXT,
        channel_id TEXT NOT NULL,
        message_id TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (guild_id, service)
    )
"""


def _scope_json(scope: list[str] | None) -> str | None:
    return json.dumps(scope, ensure_ascii=False) if scope else None


class TrackerDatabase:
    def __init__(self, path: str) -> None:
        self.path = path

    async def init(self) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(_TRACKED_TABLE.format(name="tracked_messages"))
            await db.execute(_ALERT_TABLE.format(name="alert_channels"))
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS announced_incidents (
                    incident_id TEXT PRIMARY KEY,
                    opened_announced_at TEXT,
                    closed_announced_at TEXT,
                    seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS missed_alerts (
                    guild_id TEXT NOT NULL,
                    service TEXT NOT NULL DEFAULT '',
                    incident_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    tries INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, service, incident_id, kind)
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS panel_messages (
                    guild_id TEXT NOT NULL,
                    panel TEXT NOT NULL,
                    channel_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, panel)
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS guild_settings (
                    guild_id TEXT PRIMARY KEY,
                    status_emoji TEXT,
                    status_page_url TEXT,
                    locale TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            # CREATE TABLE IF NOT EXISTS leaves an existing table alone, so a
            # column added after a database was first written has to be asked
            # for separately.
            await self._add_missing_columns(
                db, "guild_settings", {"locale": "TEXT"}
            )
            await db.commit()
            await self._rekey_by_service(
                db, "tracked_messages", _TRACKED_TABLE, "guild_id, channel_id, message_id"
            )
            await self._rekey_by_service(db, "alert_channels", _ALERT_TABLE, "guild_id, channel_id")
            # NULL for every existing row, which keeps it the setup it was.
            for table in ("tracked_messages", "alert_channels"):
                await self._add_missing_columns(db, table, {"scope": "TEXT"})
            await db.commit()

    @staticmethod
    async def _rekey_by_service(db: Any, table: str, schema: str, columns: str) -> None:
        """Rekey a table from one row per guild to one per guild and service.

        SQLite cannot alter a primary key, so the table is rebuilt in one
        transaction. Rows written before carry the empty service: unfiltered.
        """

        async with db.execute(f"PRAGMA table_info({table})") as cursor:
            existing = {row[1] for row in await cursor.fetchall()}
        if "service" in existing:
            return
        copied = f"{columns}, created_at, updated_at"
        await db.executescript(
            "BEGIN;"
            f"DROP TABLE IF EXISTS {table}_new;"
            + schema.format(name=f"{table}_new") + ";"
            f"INSERT INTO {table}_new ({copied}) SELECT {copied} FROM {table};"
            f"DROP TABLE {table};"
            f"ALTER TABLE {table}_new RENAME TO {table};"
            "COMMIT;"
        )

    @staticmethod
    async def _add_missing_columns(
        db: Any, table: str, columns: dict[str, str]
    ) -> None:
        async with db.execute(f"PRAGMA table_info({table})") as cursor:
            existing = {row[1] for row in await cursor.fetchall()}
        for name, kind in columns.items():
            if name not in existing:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

    @staticmethod
    def _setup_row(row: Any) -> dict[str, Any]:
        item = dict(row)
        scope = item.pop("scope", None)
        if scope:
            item["scope"] = json.loads(scope)
        return item

    async def get_tracked_message(
        self, guild_id: str, service: str = FULL_BOARD
    ) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"SELECT {_TRACKED_COLUMNS} FROM tracked_messages"
                " WHERE guild_id = ? AND service = ?",
                (guild_id, service),
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            return None
        return self._setup_row(row)

    async def list_tracked_messages(self, guild_id: str | None = None) -> list[dict[str, Any]]:
        """Every tracked board, or one guild's, full board first."""

        where, params = ("WHERE guild_id = ?", (guild_id,)) if guild_id is not None else ("", ())
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"SELECT {_TRACKED_COLUMNS} FROM tracked_messages {where}"
                " ORDER BY guild_id, service",
                params,
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._setup_row(row) for row in rows]

    async def upsert_tracked_message(
        self,
        guild_id: str,
        channel_id: str,
        message_id: str,
        service: str = FULL_BOARD,
        service_name: str | None = None,
        scope: list[str] | None = None,
    ) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                INSERT INTO tracked_messages
                    (guild_id, channel_id, message_id, service, service_name, scope)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, service) DO UPDATE SET
                    channel_id = excluded.channel_id,
                    message_id = excluded.message_id,
                    service_name = excluded.service_name,
                    scope = excluded.scope,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (guild_id, channel_id, message_id, service or FULL_BOARD, service_name,
                 _scope_json(scope)),
            )
            await db.commit()

    async def delete_tracked_message(self, guild_id: str, service: str | None = None) -> None:
        """One board by its service, or every board in the guild when service is None."""

        async with aiosqlite.connect(self.path) as db:
            if service is None:
                await db.execute("DELETE FROM tracked_messages WHERE guild_id = ?", (guild_id,))
            else:
                await db.execute(
                    "DELETE FROM tracked_messages WHERE guild_id = ? AND service = ?",
                    (guild_id, service),
                )
            await db.commit()

    async def get_alert_channel(
        self, guild_id: str, service: str | None = None
    ) -> dict[str, Any] | None:
        """The guild's server-wide alert channel, or its channel for one service."""

        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"SELECT {_ALERT_COLUMNS} FROM alert_channels"
                " WHERE guild_id = ? AND alert_channels.service = ?",
                (guild_id, service or FULL_BOARD),
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            return None
        return self._setup_row(row)

    async def list_alert_channels(self, guild_id: str | None = None) -> list[dict[str, Any]]:
        """Every alert channel, or one guild's, server-wide first."""

        where, params = ("WHERE guild_id = ?", (guild_id,)) if guild_id is not None else ("", ())
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"SELECT {_ALERT_COLUMNS} FROM alert_channels {where}"
                " ORDER BY guild_id, alert_channels.service",
                params,
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._setup_row(row) for row in rows]

    async def upsert_alert_channel(
        self,
        guild_id: str,
        channel_id: str,
        service: str | None = None,
        service_name: str | None = None,
        scope: list[str] | None = None,
    ) -> None:
        """No service sends every alert. A guild holds one channel per service."""

        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                INSERT INTO alert_channels (guild_id, channel_id, service, service_name, scope)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(guild_id, service) DO UPDATE SET
                    channel_id = excluded.channel_id,
                    service_name = excluded.service_name,
                    scope = excluded.scope,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (guild_id, channel_id, service or FULL_BOARD, service_name, _scope_json(scope)),
            )
            await db.commit()

    async def delete_alert_channel(self, guild_id: str, service: str | None = None) -> None:
        """Stop the server-wide alerts, or only those for one service."""

        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "DELETE FROM alert_channels WHERE guild_id = ? AND service = ?",
                (guild_id, service or FULL_BOARD),
            )
            await db.commit()

    async def get_announced_incidents(self) -> dict[str, dict[str, bool]]:
        """What has already been said about each incident the page has shown us.

        A record of what this bot announced, not a copy of what happened; the
        page owns the incidents themselves.
        """

        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT incident_id, opened_announced_at, closed_announced_at"
                " FROM announced_incidents"
            ) as cursor:
                rows = await cursor.fetchall()
        return {
            str(r[0]): {"opened": r[1] is not None, "closed": r[2] is not None}
            for r in rows
        }

    async def mark_incidents_seen(
        self, incident_ids: list[str], *, closed: bool = False
    ) -> None:
        """Take incidents in without announcing them.

        Recorded as already-announced-open, so an outage present at intake is
        never later reported as starting. Its recovery is still news, so the
        closed marker is left alone unless the incident is already over.
        """

        if not incident_ids:
            return
        closed_at = "CURRENT_TIMESTAMP" if closed else "NULL"
        async with aiosqlite.connect(self.path) as db:
            await db.executemany(
                f"""
                INSERT OR IGNORE INTO announced_incidents
                    (incident_id, opened_announced_at, closed_announced_at)
                VALUES (?, CURRENT_TIMESTAMP, {closed_at})
                """,
                [(i,) for i in incident_ids],
            )
            await db.commit()

    async def mark_incidents_announced(
        self, opened: list[str], closed: list[str]
    ) -> None:
        async with aiosqlite.connect(self.path) as db:
            if opened:
                await db.executemany(
                    """
                    INSERT INTO announced_incidents (incident_id, opened_announced_at)
                    VALUES (?, CURRENT_TIMESTAMP)
                    ON CONFLICT(incident_id) DO UPDATE SET
                        opened_announced_at = COALESCE(opened_announced_at, CURRENT_TIMESTAMP)
                    """,
                    [(i,) for i in opened],
                )
            if closed:
                await db.executemany(
                    """
                    INSERT INTO announced_incidents (incident_id, closed_announced_at)
                    VALUES (?, CURRENT_TIMESTAMP)
                    ON CONFLICT(incident_id) DO UPDATE SET
                        closed_announced_at = COALESCE(closed_announced_at, CURRENT_TIMESTAMP)
                    """,
                    [(i,) for i in closed],
                )
            await db.commit()

    async def list_missed_alerts(self) -> list[dict[str, Any]]:
        """Announcements a setup has not had, though other setups may have."""

        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT guild_id, service, incident_id, kind, tries FROM missed_alerts"
                " ORDER BY created_at, incident_id"
            ) as cursor:
                return [dict(row) for row in await cursor.fetchall()]

    async def add_missed_alerts(self, missed: list[tuple[str, str, str, str]]) -> None:
        """Each is guild, service, incident and kind. One already held counts another try."""

        async with aiosqlite.connect(self.path) as db:
            await db.executemany(
                """
                INSERT INTO missed_alerts (guild_id, service, incident_id, kind)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(guild_id, service, incident_id, kind) DO UPDATE SET
                    tries = tries + 1
                """,
                missed,
            )
            await db.commit()

    async def clear_missed_alerts(self, missed: list[tuple[str, str, str, str]]) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.executemany(
                "DELETE FROM missed_alerts"
                " WHERE guild_id = ? AND service = ? AND incident_id = ? AND kind = ?",
                missed,
            )
            await db.commit()

    async def get_panel_message(self, guild_id: str, panel: str) -> dict[str, str] | None:
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                "SELECT channel_id, message_id FROM panel_messages"
                " WHERE guild_id = ? AND panel = ?",
                (guild_id, panel),
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            return None
        return {"channel_id": str(row[0]), "message_id": str(row[1])}

    async def upsert_panel_message(
        self, guild_id: str, panel: str, channel_id: str, message_id: str
    ) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                INSERT INTO panel_messages (guild_id, panel, channel_id, message_id, updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(guild_id, panel) DO UPDATE SET
                    channel_id = excluded.channel_id,
                    message_id = excluded.message_id,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (guild_id, panel, channel_id, message_id),
            )
            await db.commit()

    async def delete_panel_message(self, guild_id: str, panel: str) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                "DELETE FROM panel_messages WHERE guild_id = ? AND panel = ?",
                (guild_id, panel),
            )
            await db.commit()

    async def delete_panel_messages(self, guild_id: str) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM panel_messages WHERE guild_id = ?", (guild_id,))
            await db.commit()

    async def get_guild_settings(self, guild_id: str) -> dict[str, Any] | None:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"SELECT {_GUILD_SETTING_COLUMNS} "
                "FROM guild_settings WHERE guild_id = ?",
                (guild_id,),
            ) as cursor:
                row = await cursor.fetchone()
        if row is None:
            return None
        return dict(row)

    async def list_guild_settings(self) -> dict[str, dict[str, Any]]:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"SELECT guild_id, {_GUILD_SETTING_COLUMNS} "
                "FROM guild_settings"
            ) as cursor:
                rows = await cursor.fetchall()
        return {row["guild_id"]: dict(row) for row in rows}

    async def set_guild_setting(self, guild_id: str, field: str, value: Any) -> None:
        # Whitelisted rather than interpolated: the column name cannot be bound.
        if field not in GUILD_SETTING_FIELDS:
            raise ValueError(f"unknown guild setting: {field}")
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                f"""
                INSERT INTO guild_settings (guild_id, {field})
                VALUES (?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET
                    {field} = excluded.{field},
                    updated_at = CURRENT_TIMESTAMP
                """,
                (guild_id, value),
            )
            await db.commit()

    async def clear_guild_settings(self, guild_id: str) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM guild_settings WHERE guild_id = ?", (guild_id,))
            await db.commit()
