"""Interfaz entre la lógica Anti-AFK y Discord.

El `MonitorService` sólo habla con esta interfaz, de modo que la lógica se puede probar
sin conectarse a Discord (ver tests/fakes.py) y la implementación real vive en
`services/discord_platform.py`.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from database.models import CheckRecord


class Delivery(str, Enum):
    DM = "dm"
    CHANNEL = "channel"
    NONE = "none"


@dataclass
class DeliveryResult:
    delivery: Delivery
    channel_id: int | None = None
    message_id: int | None = None
    error: str | None = None


@dataclass
class ActionResult:
    ok: bool
    error: str | None = None


@dataclass
class LogEntry:
    kind: str                    # warning | confirm | disconnect | error | info
    title: str
    guild_id: int
    user_id: int | None = None
    channel_id: int | None = None
    connected_seconds: int | None = None
    reason: str | None = None
    result: str | None = None
    level: int | None = None
    action: str | None = None
    details: str | None = None


class Platform(Protocol):
    async def deliver_check(
        self, check: CheckRecord, prefer_dm: bool, fallback_channel_id: int | None
    ) -> DeliveryResult: ...

    async def send_reminder(self, check: CheckRecord, seconds_left: int) -> None: ...

    async def finish_check_message(self, check: CheckRecord, text: str) -> None: ...

    async def disconnect(self, guild_id: int, user_id: int) -> ActionResult: ...

    async def move(self, guild_id: int, user_id: int, channel_id: int) -> ActionResult: ...

    async def warn(self, check: CheckRecord) -> ActionResult: ...

    async def log(self, entry: LogEntry, log_channel_id: int | None) -> None: ...

    def human_count(self, guild_id: int, channel_id: int) -> int: ...

    def voice_channel_of(self, guild_id: int, user_id: int) -> int | None: ...

    def member_role_ids(self, guild_id: int, user_id: int) -> list[int] | None: ...

    def is_afk_channel(self, guild_id: int, channel_id: int) -> bool: ...

    def self_mute_of(self, guild_id: int, user_id: int) -> bool | None: ...

    # --- Voice CAPTCHA (sólo ENVÍO de audio; nunca se recibe audio de los miembros) ---
    async def voice_join(self, guild_id: int, channel_id: int) -> str | None:
        """Entra al canal con self_deaf. Devuelve None si todo va bien o el motivo del fallo."""
        ...

    async def voice_play(self, guild_id: int, clip: str, volume: int, cycles: int = 0,
                         user_ids: list[int] | None = None) -> str | None:
        """Reproduce `challenge` | `reminder` | `farewell` y espera a que termine.
        Devuelve None si se reprodujo completo o el motivo del fallo."""
        ...

    async def voice_leave(self, guild_id: int) -> None: ...
