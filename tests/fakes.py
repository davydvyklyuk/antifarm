"""Discord simulado para probar la lógica sin conectarse."""
from __future__ import annotations

import asyncio
import random

from database.db import Database
from database.models import CheckRecord, GuildConfig
from services.monitor import MonitorService
from services.platform import ActionResult, Delivery, DeliveryResult, LogEntry

G = 1        # guild
VC1, VC2 = 100, 200
TEXT_FALLBACK = 300


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakePlatform:
    def __init__(self) -> None:
        self.voice: dict[tuple[int, int], int] = {}
        self.self_mute: dict[tuple[int, int], bool] = {}
        self.roles: dict[tuple[int, int], list[int]] = {}
        self.dm_closed: set[int] = set()
        self.fallback_ok = True
        self.voice_join_error: str | None = None
        self.voice_play_error: str | None = None
        self.can_move = True
        self.delivered: list[tuple[int, str]] = []
        self.disconnected: list[int] = []
        self.moved: list[tuple[int, int]] = []
        self.warned: list[int] = []
        self.reminders: list[int] = []
        self.played: list[tuple[str, int, int]] = []
        self.voice_connected: int | None = None
        self.left = 0
        self.logs: list[LogEntry] = []
        self.finished: dict[int, str] = {}

    # ---- utilidades de prueba
    def put(self, uid: int, channel: int | None, mute: bool = False) -> None:
        if channel is None:
            self.voice.pop((G, uid), None)
        else:
            self.voice[(G, uid)] = channel
            self.self_mute[(G, uid)] = mute
        self.roles.setdefault((G, uid), [])

    # ---- Platform
    async def deliver_check(self, check: CheckRecord, prefer_dm: bool, fallback_channel_id):
        if prefer_dm and check.user_id not in self.dm_closed:
            self.delivered.append((check.user_id, "dm"))
            return DeliveryResult(Delivery.DM, 900 + check.user_id, 5000 + check.id)
        if fallback_channel_id and self.fallback_ok:
            self.delivered.append((check.user_id, "channel"))
            return DeliveryResult(Delivery.CHANNEL, fallback_channel_id, 6000 + check.id)
        return DeliveryResult(Delivery.NONE, error="MD cerrados")

    async def send_reminder(self, check, seconds_left):
        self.reminders.append(check.user_id)

    async def finish_check_message(self, check, text):
        self.finished[check.user_id] = text

    async def disconnect(self, guild_id, user_id):
        if not self.can_move:
            return ActionResult(False, "Permisos insuficientes")
        self.disconnected.append(user_id)
        self.voice.pop((guild_id, user_id), None)
        return ActionResult(True)

    async def move(self, guild_id, user_id, channel_id):
        if not self.can_move:
            return ActionResult(False, "Permisos insuficientes")
        self.moved.append((user_id, channel_id))
        self.voice[(guild_id, user_id)] = channel_id
        return ActionResult(True)

    async def warn(self, check):
        self.warned.append(check.user_id)
        return ActionResult(True)

    async def log(self, entry: LogEntry, log_channel_id):
        self.logs.append(entry)

    def human_count(self, guild_id, channel_id):
        return sum(1 for (g, _), ch in self.voice.items() if g == guild_id and ch == channel_id)

    def voice_channel_of(self, guild_id, user_id):
        return self.voice.get((guild_id, user_id))

    def member_role_ids(self, guild_id, user_id):
        return self.roles.get((guild_id, user_id), [])

    def is_afk_channel(self, guild_id, channel_id):
        return False

    def self_mute_of(self, guild_id, user_id):
        return self.self_mute.get((guild_id, user_id))

    async def voice_join(self, guild_id, channel_id):
        if self.voice_join_error:
            return self.voice_join_error
        self.voice_connected = channel_id
        return None

    async def voice_play(self, guild_id, clip, volume, cycles=0, user_ids=None):
        if self.voice_play_error:
            return self.voice_play_error
        self.played.append((clip, volume, cycles))
        await asyncio.sleep(0)
        return None

    async def voice_leave(self, guild_id):
        self.voice_connected = None
        self.left += 1


class Harness:
    """Monitor + BD temporal + plataforma falsa."""

    def __init__(self, db_path: str, seed: int = 7) -> None:
        self.clock = FakeClock()
        self.platform = FakePlatform()
        self.db = Database(db_path)
        self.monitor = MonitorService(self.db, self.platform, clock=self.clock, rng=random.Random(seed))

    async def start(self, **cfg_values) -> GuildConfig:
        await self.db.connect()
        cfg = GuildConfig(enabled=True, fallback_channel_id=TEXT_FALLBACK, log_channel_id=400)
        for k, v in cfg_values.items():
            setattr(cfg, k, v)
        await self.db.save_config(G, cfg)
        await self.monitor.resync([])
        return cfg

    async def join(self, uid: int, channel: int = VC1, mute: bool = False) -> None:
        before = self.platform.voice_channel_of(G, uid)
        self.platform.put(uid, channel, mute)
        await self.monitor.on_voice_update(G, uid, before, channel, self_mute=mute)

    async def leave(self, uid: int) -> None:
        before = self.platform.voice_channel_of(G, uid)
        self.platform.put(uid, None)
        await self.monitor.on_voice_update(G, uid, before, None)

    async def toggle_mute(self, uid: int, deaf_changed: bool = False) -> None:
        key = (G, uid)
        new = not self.platform.self_mute[key]
        self.platform.self_mute[key] = new
        ch = self.platform.voice[key]
        await self.monitor.on_voice_update(G, uid, ch, ch, state_changed=True, self_mute=new,
                                           mute_changed=True, deaf_changed=deaf_changed)

    async def run_for(self, seconds: float, step: float = 5) -> None:
        elapsed = 0.0
        while elapsed < seconds:
            self.clock.advance(step)
            elapsed += step
            await self.monitor.tick()
            await self.monitor.wait_background()

    async def close(self) -> None:
        await self.monitor.wait_background()
        await self.db.close()
