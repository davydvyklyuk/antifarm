"""Núcleo del sistema Anti-AFK con Voice CAPTCHA.

Flujo de una inspección (una por servidor a la vez, porque un bot sólo puede estar en un
canal de voz por servidor):
  1. Se detectan usuarios con indicios de inactividad (o solos) en un canal.
  2. Se elige un desafío aleatorio: N ciclos de silenciar/desilenciar (N entre min y max).
  3. Se envía el botón «Sigo aquí» (alternativa accesible) por MD o canal alternativo.
  4. El bot entra al canal con self_deaf (no escucha nada) y dicta el desafío, con el nombre
     de los participantes si hay audio pregenerado para ellos.
  5. Cada participante tiene su contador de ciclos, basado sólo en `VoiceState.self_mute`
     (los silencios de servidor puestos por administradores NO cuentan).
  6. Se aprueba en cuanto completa los ciclos o pulsa el botón. Segundo aviso a falta de 30 s.
  7. Al vencer el plazo se decide la acción (ver `_decide`). Mensaje de despedida y el bot sale.

Principios para minimizar falsos positivos:
  * Nunca se recibe, graba ni analiza audio de los miembros.
  * Sólo se sanciona si el aviso de voz se reprodujo bien Y el usuario tenía el botón accesible.
    Si la voz falla, la desconexión automática se cancela y se recurre al botón (sólo advertencia).
  * Tras reinicios o caídas, todo lo pendiente se anula sin sanción.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Iterable

from database.db import Database
from database.models import AfkAction, CheckReason, CheckRecord, CheckStatus, GuildConfig, UserRecord
from services.platform import ActionResult, Delivery, LogEntry, Platform

log = logging.getLogger("antifarm.monitor")

Key = tuple[int, int]  # (guild_id, user_id)
MAX_PARTICIPANTS = 25


@dataclass
class VoiceSession:
    guild_id: int
    user_id: int
    channel_id: int
    joined_at: float
    last_activity: float
    next_check_at: float
    alone_since: float | None = None
    eligible: bool = False
    level: int = 0


@dataclass
class Participant:
    check: CheckRecord
    initial_mute: bool
    last_mute: bool
    transitions: int = 0
    button: bool = False          # se le entregó el botón «Sigo aquí»
    done: bool = False

    @property
    def cycles_done(self) -> int:
        return self.transitions // 2


@dataclass
class Inspection:
    guild_id: int
    channel_id: int
    reason: CheckReason
    cycles: int
    started_at: float
    deadline: float
    participants: dict[int, Participant] = field(default_factory=dict)
    voice_ok: bool = False
    voice_error: str | None = None
    reminded: bool = False
    finishing: bool = False
    named: list[int] = field(default_factory=list)

    def pending(self) -> list[int]:
        return [uid for uid, p in self.participants.items() if not p.done]


class ConfirmResult(str, Enum):
    OK = "ok"
    NOT_OWNER = "not_owner"
    NOT_PENDING = "not_pending"
    NOT_FOUND = "not_found"


class MonitorService:
    def __init__(
        self,
        db: Database,
        platform: Platform,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
    ) -> None:
        self.db = db
        self.platform = platform
        self.clock = clock
        self.rng = rng or random.Random()
        self.sessions: dict[Key, VoiceSession] = {}
        self.inspections: dict[int, Inspection] = {}
        self.paused = True               # hasta que el bot esté listo
        self.disconnected_at: float | None = None
        self._glocks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._guild_enabled: dict[int, bool] = {}
        self._background: set[asyncio.Task] = set()

    # ================================================================ utilidades
    async def _level(self, guild_id: int, user_id: int, cfg: GuildConfig) -> UserRecord:
        """Registro del usuario aplicando el olvido de reincidencias."""
        rec = await self.db.get_user(guild_id, user_id)
        if (
            rec.level > 0
            and rec.last_infraction_at is not None
            and self.clock() - rec.last_infraction_at >= cfg.recidivism_reset_hours * 3600
        ):
            rec.level = 0
            await self.db.save_user(rec)
        return rec

    @staticmethod
    def factor(cfg: GuildConfig, level: int) -> float:
        if not cfg.recidivism_enabled or level <= 0:
            return 1.0
        return cfg.recidivism_factor ** min(level, cfg.recidivism_max_level)

    def _interval(self, cfg: GuildConfig, level: int) -> float:
        base = self.rng.uniform(cfg.min_interval_seconds, cfg.max_interval_seconds)
        floor = min(cfg.recidivism_min_interval_seconds, cfg.min_interval_seconds)
        return max(base * self.factor(cfg, level), floor)

    def _inactivity_threshold(self, cfg: GuildConfig, level: int) -> float:
        floor = min(cfg.recidivism_min_interval_seconds, cfg.inactivity_seconds)
        return max(cfg.inactivity_seconds * self.factor(cfg, level), floor)

    def _schedule(self, s: VoiceSession, cfg: GuildConfig) -> None:
        s.next_check_at = s.last_activity + self._interval(cfg, s.level)

    def _touch(self, s: VoiceSession, cfg: GuildConfig) -> None:
        s.last_activity = self.clock()
        if s.alone_since is not None:
            s.alone_since = s.last_activity
        self._schedule(s, cfg)

    async def is_eligible(self, guild_id: int, user_id: int, channel_id: int, cfg: GuildConfig) -> bool:
        if not cfg.enabled:
            return False
        if channel_id in cfg.excluded_channel_ids or channel_id == cfg.move_channel_id:
            return False
        if cfg.monitored_channel_ids and channel_id not in cfg.monitored_channel_ids:
            return False
        if self.platform.is_afk_channel(guild_id, channel_id):
            return False
        if user_id in cfg.excluded_user_ids:
            return False
        if cfg.target_mode == "list" and user_id not in cfg.target_user_ids:
            return False
        roles = self.platform.member_role_ids(guild_id, user_id)
        if roles is None:  # miembro desconocido -> nunca actuar a ciegas
            return False
        return not set(roles) & set(cfg.excluded_role_ids)

    def monitored_count(self, guild_id: int) -> int:
        return sum(1 for s in self.sessions.values() if s.guild_id == guild_id and s.eligible)

    def pending_count(self, guild_id: int) -> int:
        insp = self.inspections.get(guild_id)
        return len(insp.pending()) if insp else 0

    def _participant(self, guild_id: int, user_id: int) -> tuple[Inspection, Participant] | None:
        insp = self.inspections.get(guild_id)
        if insp and user_id in insp.participants and not insp.participants[user_id].done:
            return insp, insp.participants[user_id]
        return None

    # ================================================================ eventos de voz
    async def on_voice_update(
        self,
        guild_id: int,
        user_id: int,
        before_channel: int | None,
        after_channel: int | None,
        state_changed: bool = False,
        self_mute: bool | None = None,
        mute_changed: bool = False,
        deaf_changed: bool = False,
    ) -> None:
        key = (guild_id, user_id)
        now = self.clock()
        cfg = await self.db.get_config(guild_id)

        # --- Desafío de voz en curso para este usuario ---
        part = self._participant(guild_id, user_id)
        if part:
            insp, p = part
            if after_channel != insp.channel_id:
                await self._close_participant(insp, user_id, CheckStatus.CANCELLED,
                                              "Has salido del canal. Verificación cancelada.")
            elif mute_changed and self_mute is not None and self_mute != p.last_mute:
                p.last_mute = self_mute
                if deaf_changed:
                    pass  # ensordecerse arrastra el micro: no cuenta como ciclo
                else:
                    p.transitions += 1
                    if p.cycles_done >= insp.cycles and self_mute == p.initial_mute:
                        await self._pass(insp, user_id, "voz")

        # --- Seguimiento de sesiones ---
        if after_channel is None:
            self.sessions.pop(key, None)
        elif before_channel is None or key not in self.sessions:
            rec = await self._level(guild_id, user_id, cfg)
            s = VoiceSession(guild_id, user_id, after_channel, now, now, now, level=rec.level)
            self._schedule(s, cfg)
            self.sessions[key] = s
        else:
            s = self.sessions[key]
            if before_channel != after_channel:
                s.channel_id = after_channel
                s.alone_since = None
            # Cambiar de canal o de estado (mute, deaf, stream, cámara) es una acción real.
            if before_channel != after_channel or state_changed:
                s.last_activity = now
                self._schedule(s, cfg)

        for ch in {before_channel, after_channel} - {None}:
            self._refresh_alone(guild_id, ch, now)
        if key in self.sessions:
            await self._refresh_eligibility(self.sessions[key], cfg)

    async def on_activity(self, guild_id: int, user_id: int) -> None:
        """Señal de presencia ajena a la voz (mensaje de texto, interacción...)."""
        s = self.sessions.get((guild_id, user_id))
        if s is not None:
            self._touch(s, await self.db.get_config(guild_id))

    def _refresh_alone(self, guild_id: int, channel_id: int, now: float) -> None:
        alone = self.platform.human_count(guild_id, channel_id) == 1
        for s in self.sessions.values():
            if s.guild_id == guild_id and s.channel_id == channel_id:
                if alone and s.alone_since is None:
                    s.alone_since = now
                elif not alone:
                    s.alone_since = None

    async def _refresh_eligibility(self, s: VoiceSession, cfg: GuildConfig) -> None:
        eligible = await self.is_eligible(s.guild_id, s.user_id, s.channel_id, cfg)
        if eligible and not s.eligible:
            # Recién monitorizado: empieza a contar desde ahora (sin castigar el pasado).
            self._touch(s, cfg)
        s.eligible = eligible

    # ================================================================ reinicios y caídas
    async def resync(self, voice_members: Iterable[tuple[int, int, int]]) -> None:
        """Reconstruye el estado desde Discord (arranque o reconexión).

        Toda verificación pendiente se anula y la inactividad se cuenta desde cero.
        """
        self.paused = True
        for guild_id in list(self.inspections):
            await self.abort_inspection(
                guild_id, CheckStatus.ABORTED,
                "Verificación anulada por un reinicio o una caída del bot. No se tomará ninguna acción.",
            )
        aborted = await self.db.abort_all_pending()
        if aborted:
            log.info("Anuladas %s verificaciones pendientes de una ejecución anterior", aborted)
        now = self.clock()
        fresh: dict[Key, VoiceSession] = {}
        for guild_id, user_id, channel_id in voice_members:
            cfg = await self.db.get_config(guild_id)
            prev = self.sessions.get((guild_id, user_id))
            rec = await self._level(guild_id, user_id, cfg)
            s = VoiceSession(guild_id, user_id, channel_id, prev.joined_at if prev else now,
                             now, now, level=rec.level)
            self._schedule(s, cfg)
            fresh[(guild_id, user_id)] = s
        self.sessions = fresh
        for gid, ch in {(s.guild_id, s.channel_id) for s in fresh.values()}:
            self._refresh_alone(gid, ch, now)
        for s in fresh.values():
            s.eligible = await self.is_eligible(s.guild_id, s.user_id, s.channel_id,
                                                await self.db.get_config(s.guild_id))
        self.disconnected_at = None
        self.paused = False

    def on_connection_lost(self) -> None:
        if not self.paused:
            log.warning("Conexión con Discord perdida: monitorización en pausa")
        self.paused = True
        self.disconnected_at = self.disconnected_at or self.clock()

    async def on_connection_resumed(self, voice_members: Iterable[tuple[int, int, int]]) -> None:
        await self.resync(voice_members)

    # ================================================================ inspecciones
    async def start_inspection(self, guild_id: int, channel_id: int, user_ids: list[int],
                               reason: CheckReason) -> tuple[bool, str]:
        async with self._glocks[guild_id]:
            if self.paused:
                return False, "El bot se está reconectando; inténtalo en unos segundos."
            if guild_id in self.inspections:
                return False, "Ya hay una inspección en curso en este servidor."
            user_ids = [u for u in dict.fromkeys(user_ids)
                        if self.platform.voice_channel_of(guild_id, u) == channel_id][:MAX_PARTICIPANTS]
            if not user_ids:
                return False, "Ningún participante sigue en el canal de voz."

            cfg = await self.db.get_config(guild_id)
            now = self.clock()
            cycles = self.rng.randint(cfg.cycles_min, cfg.cycles_max)
            insp = Inspection(guild_id, channel_id, reason, cycles, now, now + cfg.response_seconds)

            for uid in user_ids:
                rec = await self._level(guild_id, uid, cfg)
                s = self.sessions.get((guild_id, uid))
                check = await self.db.create_check(
                    guild_id=guild_id, user_id=uid, channel_id=channel_id, reason=reason.value,
                    status=CheckStatus.PENDING.value, created_at=now, deadline_at=insp.deadline,
                    level=rec.level, connected_seconds=int(now - s.joined_at) if s else 0, cycles=cycles,
                )
                mute = bool(self.platform.self_mute_of(guild_id, uid))
                insp.participants[uid] = Participant(check, initial_mute=mute, last_mute=mute)
            # Desde aquí los cambios de micro cuentan (nada anterior al desafío).
            self.inspections[guild_id] = insp

            # 1) Alternativa accesible: botón «Sigo aquí» + instrucciones por escrito.
            if cfg.button_fallback_enabled or not cfg.voice_enabled:
                await self._deliver_buttons(insp, cfg)

            # 2) Aviso hablado.
            if cfg.voice_enabled:
                insp.voice_error = await self.platform.voice_join(guild_id, channel_id)
                if insp.voice_error is None:
                    insp.voice_error = await self.platform.voice_play(
                        guild_id, "challenge", cfg.voice_volume, cycles=cycles, user_ids=user_ids)
                insp.voice_ok = insp.voice_error is None
                if not insp.voice_ok:
                    log.warning("Fallo de voz en %s: %s -> se recurre al botón", guild_id, insp.voice_error)
                    if not cfg.button_fallback_enabled:
                        await self._deliver_buttons(insp, cfg)
                    await self.platform.voice_leave(guild_id)

            if not insp.voice_ok and not any(p.button for p in insp.participants.values()):
                # No se pudo avisar a nadie: nunca se sanciona sin aviso.
                for uid in list(insp.participants):
                    await self._close_participant(insp, uid, CheckStatus.UNDELIVERABLE, None)
                self.inspections.pop(guild_id, None)
                await self.platform.log(LogEntry(
                    kind="error", title="No se pudo entregar la inspección", guild_id=guild_id,
                    channel_id=channel_id, reason=reason.label, result=CheckStatus.UNDELIVERABLE.label,
                    action="Ninguna (no se sanciona sin aviso)",
                    details=f"Voz: {insp.voice_error or 'desactivada'}. Botón: no entregado.",
                ), cfg.log_channel_id)
                return False, "No se pudo avisar a los participantes (voz y botón fallaron)."

            # El plazo empieza cuando el aviso ya se ha dado.
            insp.started_at = self.clock()
            insp.deadline = insp.started_at + cfg.response_seconds
            for p in insp.participants.values():
                await self.db.update_check(p.check.id, deadline_at=insp.deadline)
                p.check.deadline_at = insp.deadline

            mentions = ", ".join(f"<@{u}>" for u in insp.participants)
            await self.platform.log(LogEntry(
                kind="info", title="Inspección de actividad iniciada", guild_id=guild_id,
                channel_id=channel_id, reason=reason.label, result=CheckStatus.PENDING.label,
                action=f"Desafío: {cycles} ciclos de silenciar/desilenciar · {cfg.response_seconds} s",
                details=(f"Participantes: {mentions}\nVoz: {'OK' if insp.voice_ok else insp.voice_error or 'desactivada'}"
                         f"{' · SIMULACIÓN' if cfg.simulation_mode else ''}")[:1000],
            ), cfg.log_channel_id)
            return True, f"Inspección iniciada ({cycles} ciclos, {len(insp.participants)} participante/s)."

    async def _deliver_buttons(self, insp: Inspection, cfg: GuildConfig) -> None:
        for uid, p in insp.participants.items():
            if p.button or p.done:
                continue
            res = await self.platform.deliver_check(p.check, cfg.prefer_dm, cfg.fallback_channel_id)
            if res.delivery != Delivery.NONE:
                p.button = True
                p.check.delivery, p.check.message_channel_id, p.check.message_id = (
                    res.delivery.value, res.channel_id, res.message_id)
                await self.db.update_check(p.check.id, delivery=res.delivery.value,
                                           message_channel_id=res.channel_id, message_id=res.message_id)

    async def _close_participant(self, insp: Inspection, uid: int, status: CheckStatus,
                                 text: str | None, **extra) -> bool:
        p = insp.participants[uid]
        if p.done:
            return False
        p.done = True
        changed = await self.db.resolve_check_if_pending(p.check.id, status, **extra)
        if changed and text and p.button:
            try:
                await self.platform.finish_check_message(p.check, text)
            except Exception:  # noqa: BLE001 - nunca romper el flujo por un mensaje
                log.exception("No se pudo actualizar el mensaje de la verificación %s", p.check.id)
        return changed

    async def _pass(self, insp: Inspection, uid: int, method: str) -> None:
        p = insp.participants[uid]
        if not await self._close_participant(
            insp, uid, CheckStatus.PASSED,
            "✅ Presencia confirmada " + ("con el micrófono." if method == "voz" else "con el botón."),
            method=method,
        ):
            return
        cfg = await self.db.get_config(insp.guild_id)
        rec = await self._level(insp.guild_id, uid, cfg)
        rec.checks_passed += 1
        await self.db.save_user(rec)
        s = self.sessions.get((insp.guild_id, uid))
        if s:
            s.level = rec.level
            self._touch(s, cfg)
        await self.platform.log(LogEntry(
            kind="confirm", title="Presencia confirmada", guild_id=insp.guild_id, user_id=uid,
            channel_id=insp.channel_id, connected_seconds=p.check.connected_seconds,
            reason=insp.reason.label, result=CheckStatus.PASSED.label, level=rec.level,
            action=f"Ninguna · método: {method}",
        ), cfg.log_channel_id)
        if not insp.pending():
            self._spawn(self.finish_inspection(insp.guild_id))

    async def confirm(self, check_id: int, user_id: int) -> ConfirmResult:
        """Pulsación del botón «Sigo aquí»."""
        check = await self.db.get_check(check_id)
        if check is None:
            return ConfirmResult.NOT_FOUND
        if check.user_id != user_id:
            return ConfirmResult.NOT_OWNER
        insp = self.inspections.get(check.guild_id)
        if insp and user_id in insp.participants and insp.participants[user_id].check.id == check_id:
            if insp.participants[user_id].done:
                return ConfirmResult.NOT_PENDING
            await self._pass(insp, user_id, "botón")
            return ConfirmResult.OK
        return ConfirmResult.NOT_PENDING

    def _decide(self, insp: Inspection, p: Participant, cfg: GuildConfig) -> tuple[AfkAction | None, str]:
        """Qué hacer con alguien que no respondió. Devuelve (acción o None, explicación)."""
        if cfg.voice_enabled:
            if not insp.voice_ok:
                return AfkAction.WARN, "Advertencia (falló el aviso de voz: desconexión automática cancelada)"
            if not p.button:
                return None, "Ninguna (sin alternativa accesible entregada: no se sanciona)"
        elif not p.button:
            return None, "Ninguna (aviso no entregado)"
        action = AfkAction(cfg.action)
        if action == AfkAction.MOVE and not cfg.move_channel_id:
            return AfkAction.WARN, "Advertencia (no hay canal destino configurado para mover)"
        return action, {AfkAction.WARN: "Advertencia", AfkAction.MOVE: "Movido al canal AFK",
                        AfkAction.DISCONNECT: "Desconectado del canal de voz"}[action]

    async def finish_inspection(self, guild_id: int) -> None:
        insp = self.inspections.get(guild_id)
        if insp is None or insp.finishing:
            return
        insp.finishing = True
        cfg = await self.db.get_config(guild_id)
        try:
            for uid in insp.pending():
                await self._fail(insp, uid, cfg)
            if insp.voice_ok and cfg.farewell_enabled and not self.paused:
                await self.platform.voice_play(guild_id, "farewell", cfg.voice_volume)
        finally:
            await self.platform.voice_leave(guild_id)
            self.inspections.pop(guild_id, None)

    async def _fail(self, insp: Inspection, uid: int, cfg: GuildConfig) -> None:
        p = insp.participants[uid]
        if self.platform.voice_channel_of(insp.guild_id, uid) != insp.channel_id:
            await self._close_participant(insp, uid, CheckStatus.CANCELLED, "Has salido del canal.")
            return
        action, label = self._decide(insp, p, cfg)
        if action is None:
            await self._close_participant(insp, uid, CheckStatus.UNDELIVERABLE, "Verificación finalizada.")
            s = self.sessions.get((insp.guild_id, uid))
            if s:  # siguiente intento en el próximo intervalo, no en bucle
                self._touch(s, cfg)
            await self.platform.log(LogEntry(
                kind="error", title="Inspección sin sanción", guild_id=insp.guild_id, user_id=uid,
                channel_id=insp.channel_id, reason=insp.reason.label,
                result=CheckStatus.UNDELIVERABLE.label, action=label,
            ), cfg.log_channel_id)
            return
        if not await self._close_participant(insp, uid, CheckStatus.FAILED, None):
            return

        rec = await self._level(insp.guild_id, uid, cfg)
        rec.checks_failed += 1
        if cfg.simulation_mode:
            ok, error, stored = True, None, f"simulacion:{action.value}"
            label = f"SIMULACIÓN · se habría aplicado: {label}"
        else:
            rec.last_infraction_at = self.clock()
            if cfg.recidivism_enabled:
                rec.level = min(rec.level + 1, cfg.recidivism_max_level)
            if action == AfkAction.DISCONNECT:
                result = await self.platform.disconnect(insp.guild_id, uid)
            elif action == AfkAction.MOVE:
                result = await self.platform.move(insp.guild_id, uid, cfg.move_channel_id)  # type: ignore[arg-type]
            else:
                result = await self.platform.warn(p.check) if p.button else ActionResult(True)
            ok, error = result.ok, result.error
            stored = action.value if ok else f"error:{action.value}"
            if ok and action == AfkAction.DISCONNECT:
                rec.disconnects += 1
        await self.db.update_check(p.check.id, action=stored, level=rec.level)
        await self.db.save_user(rec)

        s = self.sessions.get((insp.guild_id, uid))
        if s:
            s.level = rec.level
            self._touch(s, cfg)
        if p.button:
            try:
                await self.platform.finish_check_message(p.check, f"No respondiste a tiempo. {label if ok else ''}")
            except Exception:  # noqa: BLE001
                log.exception("No se pudo actualizar el mensaje de la verificación %s", p.check.id)
        kind = "disconnect" if action == AfkAction.DISCONNECT and not cfg.simulation_mode else "warning"
        await self.platform.log(LogEntry(
            kind=kind if ok else "error",
            title="Inspección fallida" if ok else "No se pudo aplicar la acción",
            guild_id=insp.guild_id, user_id=uid, channel_id=insp.channel_id,
            connected_seconds=int(self.clock() - s.joined_at) if s else p.check.connected_seconds,
            reason=insp.reason.label, result=CheckStatus.FAILED.label, level=rec.level,
            action=label if ok else f"{action.label} (fallida)",
            details=None if ok else error,
        ), cfg.log_channel_id)

    async def abort_inspection(self, guild_id: int, status: CheckStatus, text: str) -> None:
        insp = self.inspections.pop(guild_id, None)
        if insp is None:
            return
        for uid in insp.pending():
            await self._close_participant(insp, uid, status, text)
        try:
            await self.platform.voice_leave(guild_id)
        except Exception:  # noqa: BLE001
            log.exception("Error saliendo del canal de voz")

    async def disable_guild(self, guild_id: int) -> None:
        await self.abort_inspection(guild_id, CheckStatus.CANCELLED,
                                    "El sistema Anti-AFK se ha desactivado. Verificación cancelada.")

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def wait_background(self) -> None:
        """Para pruebas: espera a las tareas lanzadas en segundo plano."""
        while self._background:
            tasks = list(self._background)
            await asyncio.gather(*tasks, return_exceptions=True)
            self._background.difference_update(tasks)  # no depender del callback (evita bucle activo)

    # ================================================================ planificador
    async def tick(self) -> None:
        """Se ejecuta cada pocos segundos. Barato: sólo recorre estructuras en memoria."""
        if self.paused:
            return
        now = self.clock()

        for guild_id, insp in list(self.inspections.items()):
            if insp.finishing:
                continue
            cfg = await self.db.get_config(guild_id)
            remaining = insp.deadline - now
            if remaining <= 0 or not insp.pending():
                await self.finish_inspection(guild_id)
            elif (not insp.reminded and insp.voice_ok and cfg.second_warning_enabled
                  and cfg.reminder_seconds and remaining <= cfg.reminder_seconds):
                insp.reminded = True
                for uid in insp.pending():
                    p = insp.participants[uid]
                    if p.button:
                        try:
                            await self.platform.send_reminder(p.check, int(remaining))
                        except Exception:  # noqa: BLE001
                            log.exception("Fallo enviando recordatorio")
                self._spawn(self.platform.voice_play(guild_id, "reminder", cfg.voice_volume))

        # Agrupa usuarios con indicios de inactividad por canal.
        due: dict[tuple[int, int], tuple[CheckReason, list[int]]] = {}
        for key, s in list(self.sessions.items()):
            cfg = await self.db.get_config(s.guild_id)
            if cfg.enabled and self._guild_enabled.get(s.guild_id) is False:
                # Al activar el sistema, nadie arrastra inactividad previa.
                for other in self.sessions.values():
                    if other.guild_id == s.guild_id:
                        other.eligible = False
            self._guild_enabled[s.guild_id] = cfg.enabled
            self._refresh_alone(s.guild_id, s.channel_id, now)
            await self._refresh_eligibility(s, cfg)
            if not s.eligible or s.guild_id in self.inspections:
                continue
            reason: CheckReason | None = None
            if cfg.alone_enabled and s.alone_since is not None and now - s.alone_since >= cfg.alone_seconds:
                reason = CheckReason.ALONE
            elif now - s.last_activity >= self._inactivity_threshold(cfg, s.level) and now >= s.next_check_at:
                reason = CheckReason.INACTIVITY
            if reason is not None:
                entry = due.setdefault((s.guild_id, s.channel_id), (reason, []))
                entry[1].append(s.user_id)

        started_guilds: set[int] = set()
        for (guild_id, channel_id), (reason, users) in due.items():
            if guild_id in started_guilds or guild_id in self.inspections:
                continue  # una inspección por servidor; el resto espera al siguiente ciclo
            started_guilds.add(guild_id)
            ok, msg = await self.start_inspection(guild_id, channel_id, users, reason)
            if not ok:
                cfg = await self.db.get_config(guild_id)
                for uid in users:  # evita reintentar en bucle
                    s = self.sessions.get((guild_id, uid))
                    if s:
                        self._touch(s, cfg)
