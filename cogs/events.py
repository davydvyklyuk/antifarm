"""Escucha eventos de Discord y los traduce a señales para el MonitorService."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord
from discord.ext import commands, tasks

if TYPE_CHECKING:
    from main import AntiFarmBot

log = logging.getLogger("antifarm.events")

TICK_SECONDS = 5


def voice_snapshot(bot: discord.Client) -> list[tuple[int, int, int]]:
    """Humanos conectados ahora mismo a canales de voz (para resincronizar)."""
    out = []
    for guild in bot.guilds:
        for channel in [*guild.voice_channels, *guild.stage_channels]:
            for member in channel.members:
                if not member.bot:
                    out.append((guild.id, member.id, channel.id))
    return out


class Events(commands.Cog):
    def __init__(self, bot: "AntiFarmBot") -> None:
        self.bot = bot
        self.ticker.start()

    async def cog_unload(self) -> None:
        self.ticker.cancel()

    # ------------------------------------------------------------ planificador
    @tasks.loop(seconds=TICK_SECONDS)
    async def ticker(self) -> None:
        try:
            await self.bot.monitor.tick()
        except Exception:  # noqa: BLE001 - el bucle nunca debe morir
            log.exception("Error en el ciclo de monitorización")

    @ticker.before_loop
    async def _before(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------ conexión
    @commands.Cog.listener()
    async def on_ready(self) -> None:
        log.info("Conectado como %s en %s servidores", self.bot.user, len(self.bot.guilds))
        await self.bot.monitor.resync(voice_snapshot(self.bot))

    @commands.Cog.listener()
    async def on_disconnect(self) -> None:
        self.bot.monitor.on_connection_lost()

    @commands.Cog.listener()
    async def on_resumed(self) -> None:
        log.info("Sesión reanudada: resincronizando estado de voz")
        await self.bot.monitor.on_connection_resumed(voice_snapshot(self.bot))

    # ------------------------------------------------------------ voz
    @commands.Cog.listener()
    async def on_voice_state_update(
        self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ) -> None:
        if member.bot:
            return
        # Sólo cuentan cambios hechos por el propio usuario (self_*). Los silencios de servidor
        # (`mute`/`deaf`) los ponen administradores y se ignoran.
        mute_changed = before.self_mute != after.self_mute
        deaf_changed = before.self_deaf != after.self_deaf
        state_changed = (
            mute_changed
            or deaf_changed
            or before.self_stream != after.self_stream
            or before.self_video != after.self_video
        )
        try:
            await self.bot.monitor.on_voice_update(
                member.guild.id,
                member.id,
                before.channel.id if before.channel else None,
                after.channel.id if after.channel else None,
                state_changed=state_changed,
                self_mute=after.self_mute if after.channel else None,
                mute_changed=mute_changed,
                deaf_changed=deaf_changed,
            )
        except Exception:  # noqa: BLE001
            log.exception("Error procesando cambio de voz de %s", member.id)

    # ------------------------------------------------------------ otras señales de actividad
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        # Sólo se usa el autor y la marca temporal; el contenido nunca se lee.
        if message.guild is None or message.author.bot:
            return
        await self.bot.monitor.on_activity(message.guild.id, message.author.id)

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id and not interaction.user.bot:
            await self.bot.monitor.on_activity(interaction.guild_id, interaction.user.id)

    # ------------------------------------------------------------ cambios de canales / roles
    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        db = self.bot.db
        cfg = await db.get_config(channel.guild.id)
        changed = False
        for attr in ("monitored_channel_ids", "excluded_channel_ids"):
            ids = getattr(cfg, attr)
            if channel.id in ids:
                ids.remove(channel.id)
                changed = True
        for attr in ("log_channel_id", "fallback_channel_id", "move_channel_id"):
            if getattr(cfg, attr) == channel.id:
                setattr(cfg, attr, None)
                changed = True
        if changed:
            await db.save_config(channel.guild.id, cfg)
            log.info("Canal %s eliminado: configuración actualizada", channel.id)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        cfg = await self.bot.db.get_config(role.guild.id)
        changed = False
        for attr in ("excluded_role_ids", "admin_role_ids"):
            ids = getattr(cfg, attr)
            if role.id in ids:
                ids.remove(role.id)
                changed = True
        if changed:
            await self.bot.db.save_config(role.guild.id, cfg)


async def setup(bot: "AntiFarmBot") -> None:
    await bot.add_cog(Events(bot))
