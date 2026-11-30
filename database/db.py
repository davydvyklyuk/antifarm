"""Capa de persistencia SQLite (asíncrona mediante aiosqlite).

- WAL + synchronous=NORMAL: escrituras seguras y rápidas, sin perder datos ante cortes.
- Configuración por servidor en JSON (fácil de ampliar sin migraciones).
- Caché en memoria de configuraciones para no consultar la BD en cada evento.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

import aiosqlite

from database.models import CheckRecord, CheckStatus, GuildConfig, UserRecord

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id INTEGER PRIMARY KEY,
    data TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS user_records (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    level INTEGER NOT NULL DEFAULT 0,
    last_infraction_at REAL,
    checks_passed INTEGER NOT NULL DEFAULT 0,
    checks_failed INTEGER NOT NULL DEFAULT 0,
    disconnects INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    deadline_at REAL NOT NULL,
    resolved_at REAL,
    delivery TEXT,
    message_channel_id INTEGER,
    message_id INTEGER,
    action TEXT,
    level INTEGER NOT NULL DEFAULT 0,
    connected_seconds INTEGER NOT NULL DEFAULT 0,
    cycles INTEGER NOT NULL DEFAULT 0,
    method TEXT
);
CREATE INDEX IF NOT EXISTS idx_checks_guild_user ON checks (guild_id, user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_checks_status ON checks (status);
"""

_CHECK_COLS = (
    "id, guild_id, user_id, channel_id, reason, status, created_at, deadline_at, resolved_at, "
    "delivery, message_channel_id, message_id, action, level, connected_seconds, cycles, method"
)


class Database:
    def __init__(self, path: str, seed: dict[int, dict] | None = None) -> None:
        self.path = path
        self._conn: aiosqlite.Connection | None = None
        self._config_cache: dict[int, GuildConfig] = {}
        # Configuración inicial (config_seed.json) para servidores aún sin configurar:
        # permite llevar la configuración local al hosting sin repetir /afk setup.
        self._seed = seed or {}

    # ------------------------------------------------------------------ ciclo de vida
    async def connect(self) -> None:
        if self.path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.executescript(SCHEMA)
        await self._conn.execute(
            "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Base de datos no conectada")
        return self._conn

    # ------------------------------------------------------------------ configuración
    async def get_config(self, guild_id: int) -> GuildConfig:
        cached = self._config_cache.get(guild_id)
        if cached is not None:
            return cached
        async with self.conn.execute(
            "SELECT data FROM guild_config WHERE guild_id = ?", (guild_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None and guild_id in self._seed:
            cfg = GuildConfig.from_dict(self._seed[guild_id])
            await self.save_config(guild_id, cfg)
            return cfg
        cfg = GuildConfig.from_dict(json.loads(row["data"]) if row else None)
        self._config_cache[guild_id] = cfg
        return cfg

    async def save_config(self, guild_id: int, cfg: GuildConfig) -> None:
        cfg.normalize()
        await self.conn.execute(
            "INSERT INTO guild_config (guild_id, data, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
            (guild_id, json.dumps(cfg.to_dict()), time.time()),
        )
        await self.conn.commit()
        self._config_cache[guild_id] = cfg

    async def configured_guild_ids(self) -> list[int]:
        async with self.conn.execute("SELECT guild_id FROM guild_config") as cur:
            return [r["guild_id"] for r in await cur.fetchall()]

    # ------------------------------------------------------------------ usuarios
    async def get_user(self, guild_id: int, user_id: int) -> UserRecord:
        async with self.conn.execute(
            "SELECT * FROM user_records WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return UserRecord(guild_id=guild_id, user_id=user_id)
        return UserRecord(**dict(row))

    async def save_user(self, rec: UserRecord) -> None:
        await self.conn.execute(
            "INSERT INTO user_records (guild_id, user_id, level, last_infraction_at, checks_passed, "
            "checks_failed, disconnects) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET level = excluded.level, "
            "last_infraction_at = excluded.last_infraction_at, checks_passed = excluded.checks_passed, "
            "checks_failed = excluded.checks_failed, disconnects = excluded.disconnects",
            (rec.guild_id, rec.user_id, rec.level, rec.last_infraction_at, rec.checks_passed,
             rec.checks_failed, rec.disconnects),
        )
        await self.conn.commit()

    async def reset_user(self, guild_id: int, user_id: int) -> None:
        await self.conn.execute(
            "DELETE FROM user_records WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )
        await self.conn.commit()

    # ------------------------------------------------------------------ comprobaciones
    async def create_check(self, **values: Any) -> CheckRecord:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cur = await self.conn.execute(
            f"INSERT INTO checks ({cols}) VALUES ({marks})", tuple(values.values())
        )
        await self.conn.commit()
        check = await self.get_check(cur.lastrowid)
        assert check is not None
        return check

    async def get_check(self, check_id: int) -> CheckRecord | None:
        async with self.conn.execute(
            f"SELECT {_CHECK_COLS} FROM checks WHERE id = ?", (check_id,)
        ) as cur:
            row = await cur.fetchone()
        return CheckRecord(**dict(row)) if row else None

    async def update_check(self, check_id: int, **values: Any) -> None:
        sets = ", ".join(f"{k} = ?" for k in values)
        await self.conn.execute(
            f"UPDATE checks SET {sets} WHERE id = ?", (*values.values(), check_id)
        )
        await self.conn.commit()

    async def resolve_check_if_pending(self, check_id: int, status: CheckStatus, **extra: Any) -> bool:
        """Cambia el estado sólo si sigue pendiente (evita condiciones de carrera)."""
        values = {"status": status.value, "resolved_at": time.time(), **extra}
        sets = ", ".join(f"{k} = ?" for k in values)
        cur = await self.conn.execute(
            f"UPDATE checks SET {sets} WHERE id = ? AND status = ?",
            (*values.values(), check_id, CheckStatus.PENDING.value),
        )
        await self.conn.commit()
        return cur.rowcount == 1

    async def abort_all_pending(self) -> int:
        """Al arrancar: ninguna comprobación anterior al reinicio puede sancionar."""
        cur = await self.conn.execute(
            "UPDATE checks SET status = ?, resolved_at = ? WHERE status = ?",
            (CheckStatus.ABORTED.value, time.time(), CheckStatus.PENDING.value),
        )
        await self.conn.commit()
        return cur.rowcount

    async def user_history(self, guild_id: int, user_id: int, limit: int = 10) -> list[CheckRecord]:
        async with self.conn.execute(
            f"SELECT {_CHECK_COLS} FROM checks WHERE guild_id = ? AND user_id = ? "
            "ORDER BY created_at DESC LIMIT ?",
            (guild_id, user_id, limit),
        ) as cur:
            return [CheckRecord(**dict(r)) for r in await cur.fetchall()]

    async def stats(self, guild_id: int) -> dict[str, int]:
        async with self.conn.execute(
            "SELECT status, COUNT(*) AS n FROM checks WHERE guild_id = ? GROUP BY status", (guild_id,)
        ) as cur:
            by_status = {r["status"]: r["n"] for r in await cur.fetchall()}
        async with self.conn.execute(
            "SELECT COUNT(*) AS n FROM checks WHERE guild_id = ? AND action = 'disconnect'", (guild_id,)
        ) as cur:
            row = await cur.fetchone()
        return {
            "total": sum(by_status.values()),
            "passed": by_status.get(CheckStatus.PASSED.value, 0),
            "failed": by_status.get(CheckStatus.FAILED.value, 0),
            "cancelled": by_status.get(CheckStatus.CANCELLED.value, 0),
            "undeliverable": by_status.get(CheckStatus.UNDELIVERABLE.value, 0),
            "aborted": by_status.get(CheckStatus.ABORTED.value, 0),
            "pending": by_status.get(CheckStatus.PENDING.value, 0),
            "disconnects": row["n"] if row else 0,
        }
