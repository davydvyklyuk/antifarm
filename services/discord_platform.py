"""Implementación real de `Platform` sobre discord.py."""
from __future__ import annotations

import asyncio
import logging

import discord

from database.models import CheckRecord
from services import audio
from services.platform import ActionResult, Delivery, DeliveryResult, LogEntry
from utils import embeds
from utils.views import confirm_view

log = logging.getLogger("antifarm.platform")

_ONLY_USER = discord.AllowedMentions(everyone=False, roles=False, users=True)


class DiscordPlatform:
    def __init__(self, bot: discord.Client) -> None:
        self.bot = bot

    # ------------------------------------------------------------ helpers
    def _member(self, guild_id: int, user_id: int) -> discord.Member | None:
        guild = self.bot.get_guild(guild_id)
        return guild.get_member(user_id) if guild else None

    # ------------------------------------------------------------ verificaciones
    async def deliver_check(
        self, check: CheckRecord, prefer_dm: bool, fallback_channel_id: int | None
    ) -> DeliveryResult:
        guild = self.bot.get_guild(check.guild_id)
        member = self._member(check.guild_id, check.user_id)
        if guild is None or member is None:
            return DeliveryResult(Delivery.NONE, error="Miembro o servidor no disponible.")
        embed = embeds.check_embed(guild.name, check.channel_id, check.cycles)
        errors: list[str] = []

        if prefer_dm:
            try:
                msg = await member.send(embed=embed, view=confirm_view(check.id))
                return DeliveryResult(Delivery.DM, msg.channel.id, msg.id)
            except discord.Forbidden:
                errors.append("MD desactivados")
            except discord.HTTPException as exc:
                errors.append(f"Error enviando MD: {exc.status}")

        channel = guild.get_channel(fallback_channel_id) if fallback_channel_id else None
        if isinstance(channel, discord.abc.Messageable):
            perms = channel.permissions_for(guild.me)  # type: ignore[union-attr]
            if perms.send_messages and perms.embed_links and perms.view_channel:
                try:
                    msg = await channel.send(
                        content=member.mention, embed=embed, view=confirm_view(check.id),
                        allowed_mentions=_ONLY_USER,
                    )
                    return DeliveryResult(Delivery.CHANNEL, msg.channel.id, msg.id)
                except discord.HTTPException as exc:
                    errors.append(f"Error en canal alternativo: {exc.status}")
            else:
                errors.append("Sin permisos en el canal alternativo")
        else:
            errors.append("Sin canal alternativo configurado")
        return DeliveryResult(Delivery.NONE, error="; ".join(errors))

    async def send_reminder(self, check: CheckRecord, seconds_left: int) -> None:
        if not check.message_channel_id:
            return
        channel = self.bot.get_partial_messageable(check.message_channel_id)
        ref = channel.get_partial_message(check.message_id) if check.message_id else None
        content = (
            f"<@{check.user_id}> ⏰ **Recordatorio:** te quedan unos {seconds_left} segundos para "
            "pulsar «Sigo aquí»."
        )
        try:
            await channel.send(content=content, reference=ref, allowed_mentions=_ONLY_USER,
                               view=confirm_view(check.id))
        except discord.HTTPException:
            log.warning("No se pudo enviar el recordatorio de la verificación %s", check.id)

    async def finish_check_message(self, check: CheckRecord, text: str) -> None:
        if not check.message_channel_id or not check.message_id:
            return
        channel = self.bot.get_partial_messageable(check.message_channel_id)
        try:
            await channel.get_partial_message(check.message_id).edit(
                embed=embeds.base("Verificación finalizada", text, kind="info"), view=None
            )
        except discord.HTTPException:
            log.debug("No se pudo editar el mensaje %s", check.message_id)

    # ------------------------------------------------------------ acciones
    def _can_move(self, member: discord.Member) -> str | None:
        me = member.guild.me
        channel = member.voice.channel if member.voice else None
        perms = channel.permissions_for(me) if channel else me.guild_permissions
        if not perms.move_members:
            return "El bot no tiene el permiso «Mover miembros» en ese canal."
        return None

    async def disconnect(self, guild_id: int, user_id: int) -> ActionResult:
        member = self._member(guild_id, user_id)
        if member is None or member.voice is None:
            return ActionResult(False, "El usuario ya no está en voz.")
        problem = self._can_move(member)
        if problem:
            return ActionResult(False, problem)
        try:
            await member.move_to(None, reason="AntiFarm: verificación de presencia no respondida")
            return ActionResult(True)
        except discord.Forbidden:
            return ActionResult(False, "Permisos insuficientes para desconectar al usuario.")
        except discord.HTTPException as exc:
            return ActionResult(False, f"Error de Discord ({exc.status}).")

    async def move(self, guild_id: int, user_id: int, channel_id: int) -> ActionResult:
        member = self._member(guild_id, user_id)
        target = self.bot.get_channel(channel_id)
        if member is None or member.voice is None:
            return ActionResult(False, "El usuario ya no está en voz.")
        if not isinstance(target, (discord.VoiceChannel, discord.StageChannel)):
            return ActionResult(False, "El canal de destino no existe o no es de voz.")
        problem = self._can_move(member)
        if problem or not target.permissions_for(member.guild.me).move_members:
            return ActionResult(False, problem or "Sin permiso «Mover miembros» en el canal destino.")
        try:
            await member.move_to(target, reason="AntiFarm: verificación de presencia no respondida")
            return ActionResult(True)
        except discord.HTTPException as exc:
            return ActionResult(False, f"Error de Discord ({exc.status}).")

    async def warn(self, check: CheckRecord) -> ActionResult:
        if not check.message_channel_id:
            return ActionResult(False, "No hay canal donde advertir.")
        channel = self.bot.get_partial_messageable(check.message_channel_id)
        try:
            await channel.send(
                content=f"<@{check.user_id}>",
                embed=embeds.base(
                    "⚠️ Advertencia",
                    "No confirmaste tu presencia a tiempo. Los administradores han sido notificados.",
                    kind="warning",
                ),
                allowed_mentions=_ONLY_USER,
            )
            return ActionResult(True)
        except discord.HTTPException as exc:
            return ActionResult(False, f"No se pudo enviar la advertencia ({exc.status}).")

    # ------------------------------------------------------------ registros
    async def log(self, entry: LogEntry, log_channel_id: int | None) -> None:
        log.info("[%s] %s guild=%s user=%s %s", entry.kind, entry.title, entry.guild_id,
                 entry.user_id, entry.details or "")
        if not log_channel_id:
            return
        guild = self.bot.get_guild(entry.guild_id)
        channel = guild.get_channel(log_channel_id) if guild else None
        if not isinstance(channel, discord.abc.Messageable):
            return
        try:
            await channel.send(embed=embeds.log_embed(entry), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.warning("No se pudo escribir en el canal de registros %s", log_channel_id)

    # ------------------------------------------------------------ consultas de estado
    def human_count(self, guild_id: int, channel_id: int) -> int:
        channel = self.bot.get_channel(channel_id)
        if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return 0
        return sum(1 for m in channel.members if not m.bot)

    def voice_channel_of(self, guild_id: int, user_id: int) -> int | None:
        member = self._member(guild_id, user_id)
        if member is None or member.voice is None or member.voice.channel is None:
            return None
        return member.voice.channel.id

    def member_role_ids(self, guild_id: int, user_id: int) -> list[int] | None:
        member = self._member(guild_id, user_id)
        return [r.id for r in member.roles] if member else None

    def is_afk_channel(self, guild_id: int, channel_id: int) -> bool:
        guild = self.bot.get_guild(guild_id)
        return bool(guild and guild.afk_channel and guild.afk_channel.id == channel_id)

    def self_mute_of(self, guild_id: int, user_id: int) -> bool | None:
        member = self._member(guild_id, user_id)
        return member.voice.self_mute if member and member.voice else None

    # ------------------------------------------------------------ Voice CAPTCHA (sólo envío)
    async def voice_join(self, guild_id: int, channel_id: int) -> str | None:
        guild = self.bot.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if not isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            return "Canal de voz no disponible."
        perms = channel.permissions_for(guild.me)  # type: ignore[union-attr]
        if not (perms.connect and perms.speak):
            return "El bot no tiene permisos «Conectar» y «Hablar» en el canal."
        try:
            vc = guild.voice_client  # type: ignore[union-attr]
            if isinstance(vc, discord.VoiceClient) and vc.is_connected():
                if vc.channel.id != channel_id:
                    await vc.move_to(channel)
            else:
                # self_deaf=True: el bot no recibe ni escucha audio de nadie.
                vc = await channel.connect(timeout=20, reconnect=False, self_deaf=True)
            error = await self._wait_dave_ready(vc)
            if error:
                await self.voice_leave(guild_id)
            return error
        except asyncio.TimeoutError:
            await self.voice_leave(guild_id)
            return "Tiempo de conexión de voz agotado (posible bloqueo de UDP en el hosting)."
        except Exception as exc:  # noqa: BLE001 - discord.py, davey, PyNaCl...
            log.exception("Error conectando a voz")
            await self.voice_leave(guild_id)
            return f"Error de conexión de voz: {type(exc).__name__}: {exc}"[:300]

    @staticmethod
    async def _wait_dave_ready(vc: discord.VoiceClient, timeout: float = 10.0) -> str | None:
        """Espera a que la sesión E2EE (DAVE) pueda cifrar.

        discord.py envía el audio SIN cifrar mientras la sesión DAVE no está lista, y los
        clientes de Discord lo descartan en silencio. Por eso no se habla hasta que esté lista.
        """
        conn = getattr(vc, "_connection", None)
        if conn is None or not hasattr(conn, "can_encrypt"):
            return None
        loop = asyncio.get_running_loop()
        start = loop.time()
        while loop.time() - start < timeout:
            if conn.can_encrypt:
                log.info("DAVE listo (protocolo v%s) en %.1f s", conn.dave_protocol_version, loop.time() - start)
                await asyncio.sleep(0.3)
                return None
            if conn.dave_protocol_version == 0 and loop.time() - start >= 3:
                log.info("Canal sin E2EE (DAVE v0): se envía audio normal")
                return None
            await asyncio.sleep(0.1)
        return "El cifrado de voz DAVE no estuvo listo a tiempo."

    async def voice_play(self, guild_id: int, clip: str, volume: int, cycles: int = 0,
                         user_ids: list[int] | None = None) -> str | None:
        guild = self.bot.get_guild(guild_id)
        vc = guild.voice_client if guild else None
        if not isinstance(vc, discord.VoiceClient) or not vc.is_connected():
            return "El bot no está conectado al canal de voz."
        try:
            if clip == "challenge":
                packets, _ = audio.build_challenge(cycles, volume, user_ids or [])
            else:
                packets = audio.load_clip(clip, volume)
        except (OSError, audio.InvalidOggError) as exc:
            return f"Audio no disponible: {exc}"
        loop = asyncio.get_running_loop()
        done = asyncio.Event()
        errors: list[Exception | None] = []

        def after(err: Exception | None) -> None:
            errors.append(err)
            loop.call_soon_threadsafe(done.set)

        conn = getattr(vc, "_connection", None)
        if conn is not None and getattr(conn, "dave_protocol_version", 0) and not conn.can_encrypt:
            return "Sesión DAVE no lista: el audio no se oiría."
        # Silencio Opus al inicio y al final (recomendado por Discord para no cortar el audio).
        silence = [b"\xf8\xff\xfe"] * 5
        packets = silence + packets + silence
        log.info("Reproduciendo %s (%d paquetes, DAVE cifrando=%s)", clip, len(packets),
                 getattr(conn, "can_encrypt", None))
        try:
            if vc.is_playing():
                vc.stop()
            vc.play(audio.OpusPacketSource(packets), after=after)
            await asyncio.wait_for(done.wait(), timeout=len(packets) * 0.02 + 10)
        except asyncio.TimeoutError:
            vc.stop()
            return "La reproducción no terminó a tiempo."
        except Exception as exc:  # noqa: BLE001
            log.exception("Error reproduciendo audio")
            return f"Error de reproducción: {type(exc).__name__}: {exc}"[:300]
        if errors and errors[0] is not None:
            return f"Error de reproducción: {errors[0]}"[:300]
        return None

    async def voice_leave(self, guild_id: int) -> None:
        guild = self.bot.get_guild(guild_id)
        vc = guild.voice_client if guild else None
        if vc is not None:
            try:
                await vc.disconnect(force=True)
            except Exception:  # noqa: BLE001
                log.debug("Error al salir del canal de voz", exc_info=True)
