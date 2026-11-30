"""Comandos slash /afk ... (todos validan permisos en el servidor)."""
from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from database.models import AfkAction, CheckReason, CheckStatus
from services.audio import has_name_clip, nearest_volume
from utils import embeds
from utils.checks import NotAuthorized, admin_only, missing_permissions
from utils.formatting import human_duration, memory_mb, ts
from utils.panel import PanelView, config_embed

if TYPE_CHECKING:
    from main import AntiFarmBot

log = logging.getLogger("antifarm.admin")

VOICE_PERMS = {"connect": "Conectar (voz)", "speak": "Hablar (voz)"}


def _voice_missing(guild: discord.Guild) -> list[str]:
    perms = guild.me.guild_permissions
    return [label for attr, label in VOICE_PERMS.items() if not getattr(perms, attr)]


class Admin(commands.Cog):
    afk = app_commands.Group(name="afk", description="Sistema Anti-AFK", guild_only=True)
    whitelist = app_commands.Group(name="whitelist", description="Usuarios y roles excluidos", parent=afk)
    objetivos = app_commands.Group(name="objetivos", description="Usuarios a los que se aplica el sistema",
                                   parent=afk)

    def __init__(self, bot: "AntiFarmBot") -> None:
        self.bot = bot

    async def cog_app_command_error(self, interaction: discord.Interaction,
                                    error: app_commands.AppCommandError) -> None:
        if isinstance(error, NotAuthorized):
            msg = str(error)
        else:
            log.exception("Error en comando", exc_info=error)
            msg = "Se produjo un error inesperado. Quedó registrado en el log."
        send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
        await send(embed=embeds.error(msg), ephemeral=True)

    # ================================================================ configuración
    @afk.command(name="setup", description="Configuración inicial rápida")
    @app_commands.describe(canal_registros="Canal donde se publican los registros",
                           canal_alternativo="Canal para avisos si los MD están cerrados",
                           simulacion="Empezar en modo simulación (sin desconexiones reales). Recomendado.")
    @admin_only()
    async def setup(self, interaction: discord.Interaction, canal_registros: discord.TextChannel,
                    canal_alternativo: discord.TextChannel | None = None, simulacion: bool = True) -> None:
        guild = interaction.guild
        assert guild is not None
        cfg = await self.bot.db.get_config(guild.id)
        cfg.log_channel_id = canal_registros.id
        cfg.fallback_channel_id = canal_alternativo.id if canal_alternativo else cfg.fallback_channel_id
        cfg.simulation_mode = simulacion
        cfg.enabled = True
        await self.bot.db.save_config(guild.id, cfg)
        missing = missing_permissions(guild) + _voice_missing(guild)
        for ch in filter(None, [canal_registros, canal_alternativo]):
            missing += [f"{m} en #{ch.name}" for m in missing_permissions(guild, ch) if "Mover" not in m]
        text = (
            f"Sistema **activado**{' en modo 🧪 simulación' if simulacion else ''}.\n"
            f"Registros: {canal_registros.mention}\n"
            f"Alternativo: {canal_alternativo.mention if canal_alternativo else 'no configurado (sólo MD)'}\n\n"
            "Usa `/afk panel` para ajustar el resto."
        )
        if missing:
            text += "\n\n⚠️ **Permisos que faltan al bot:**\n- " + "\n- ".join(missing)
        await interaction.response.send_message(embed=embeds.ok(text, "✅ AntiFarm configurado"), ephemeral=True)

    @afk.command(name="config", description="Ver o cambiar ajustes rápidos")
    @app_commands.describe(
        accion="Acción al fallar la verificación", inactividad="Minutos sin actividad (5-720)",
        respuesta="Segundos para responder (45-600)", ciclos_min="Ciclos mínimos (2-4)",
        ciclos_max="Ciclos máximos (2-4)", volumen="Volumen del aviso (25-150 %)",
        simulacion="Modo simulación", modo_objetivos="Todos o sólo la lista de objetivos")
    @app_commands.choices(
        accion=[app_commands.Choice(name=a.label, value=a.value) for a in AfkAction],
        modo_objetivos=[app_commands.Choice(name="Todos (menos excluidos)", value="all"),
                        app_commands.Choice(name="Sólo la lista de objetivos", value="list")])
    @admin_only()
    async def config(
        self, interaction: discord.Interaction,
        accion: app_commands.Choice[str] | None = None,
        inactividad: app_commands.Range[int, 5, 720] | None = None,
        respuesta: app_commands.Range[int, 45, 600] | None = None,
        ciclos_min: app_commands.Range[int, 2, 4] | None = None,
        ciclos_max: app_commands.Range[int, 2, 4] | None = None,
        volumen: app_commands.Range[int, 25, 150] | None = None,
        simulacion: bool | None = None,
        modo_objetivos: app_commands.Choice[str] | None = None,
    ) -> None:
        guild = interaction.guild
        assert guild is not None
        cfg = await self.bot.db.get_config(guild.id)
        changes = []
        if accion:
            cfg.action = accion.value
            changes.append(f"Acción → {accion.name}")
        if inactividad:
            cfg.inactivity_seconds = inactividad * 60
            changes.append(f"Inactividad → {inactividad} min")
        if respuesta:
            cfg.response_seconds = respuesta
            changes.append(f"Respuesta → {respuesta} s")
        if ciclos_min:
            cfg.cycles_min = ciclos_min
        if ciclos_max:
            cfg.cycles_max = ciclos_max
        if ciclos_min or ciclos_max:
            if cfg.cycles_max < cfg.cycles_min:
                cfg.cycles_max = cfg.cycles_min
            changes.append(f"Ciclos → {cfg.cycles_min}–{cfg.cycles_max}")
        if volumen:
            cfg.voice_volume = nearest_volume(volumen)
            changes.append(f"Volumen → {cfg.voice_volume} %")
        if simulacion is not None:
            cfg.simulation_mode = simulacion
            changes.append(f"Simulación → {'sí' if simulacion else 'no'}")
        if modo_objetivos:
            cfg.target_mode = modo_objetivos.value
            changes.append(f"Objetivos → {modo_objetivos.name}")
        if changes:
            await self.bot.db.save_config(guild.id, cfg)
        embed = config_embed(cfg, guild)
        if changes:
            embed.description = "✅ Guardado: " + " · ".join(changes)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @afk.command(name="panel", description="Abrir el panel de administración interactivo")
    @admin_only()
    async def panel(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        assert guild is not None
        cfg = await self.bot.db.get_config(guild.id)
        view = PanelView(self.bot, interaction.user.id, cfg)
        await interaction.response.send_message(embed=config_embed(cfg, guild), view=view, ephemeral=True)
        view.message = await interaction.original_response()

    @afk.command(name="enable", description="Activar el sistema Anti-AFK")
    @admin_only()
    async def enable(self, interaction: discord.Interaction) -> None:
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
        cfg.enabled = True
        await self.bot.db.save_config(interaction.guild_id, cfg)  # type: ignore[arg-type]
        await interaction.response.send_message(embed=embeds.ok("Sistema Anti-AFK **activado**."), ephemeral=True)

    @afk.command(name="disable", description="Desactivar el sistema Anti-AFK")
    @admin_only()
    async def disable(self, interaction: discord.Interaction) -> None:
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
        cfg.enabled = False
        await self.bot.db.save_config(interaction.guild_id, cfg)  # type: ignore[arg-type]
        await self.bot.monitor.disable_guild(interaction.guild_id)  # type: ignore[arg-type]
        await interaction.response.send_message(embed=embeds.ok("Sistema Anti-AFK **desactivado**."),
                                                ephemeral=True)

    # ================================================================ estado y estadísticas
    @afk.command(name="status", description="Estado actual del sistema")
    @admin_only()
    async def status(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        assert guild is not None
        cfg = await self.bot.db.get_config(guild.id)
        mon = self.bot.monitor
        insp = mon.inspections.get(guild.id)
        embed = embeds.base("📊 Estado de AntiFarm")
        embed.add_field(name="Sistema", value="🟢 Activado" if cfg.enabled else "🔴 Desactivado")
        embed.add_field(name="Modo", value="🧪 Simulación" if cfg.simulation_mode else "Real")
        embed.add_field(name="Conexión", value="⏸️ Reconectando" if mon.paused else "✅ Conectado")
        embed.add_field(name="Usuarios monitorizados", value=str(mon.monitored_count(guild.id)))
        embed.add_field(name="Inspección en curso",
                        value=(f"<#{insp.channel_id}> · {insp.cycles} ciclos · {len(insp.pending())} pendiente/s "
                               f"· termina {ts(insp.deadline, 'R')}") if insp else "Ninguna", inline=False)
        missing = missing_permissions(guild) + _voice_missing(guild)
        embed.add_field(name="Permisos", value="✅ Correctos" if not missing else "⚠️ Faltan: " + ", ".join(missing),
                        inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @afk.command(name="stats", description="Estadísticas del bot y del servidor")
    @admin_only()
    async def stats(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        assert guild is not None
        s = await self.bot.db.stats(guild.id)
        mem = memory_mb()
        embed = embeds.base("📈 Estadísticas de AntiFarm")
        embed.add_field(name="Monitorizados ahora", value=str(self.bot.monitor.monitored_count(guild.id)))
        embed.add_field(name="Comprobaciones realizadas", value=str(s["total"]))
        embed.add_field(name="Superadas", value=str(s["passed"]))
        embed.add_field(name="Fallidas", value=str(s["failed"]))
        embed.add_field(name="Desconexiones automáticas", value=str(s["disconnects"]))
        embed.add_field(name="Canceladas / no entregadas / anuladas",
                        value=f"{s['cancelled']} / {s['undeliverable']} / {s['aborted']}")
        embed.add_field(name="Tiempo de funcionamiento", value=human_duration(time.time() - self.bot.started_at))
        embed.add_field(name="Memoria aprox.", value=f"{mem:.1f} MB" if mem else "N/D")
        embed.add_field(name="Latencia", value=f"{self.bot.latency * 1000:.0f} ms")
        embed.set_footer(text="Las estadísticas de bots externos (p. ej. bots de estadísticas de voz) no se modifican.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ================================================================ usuarios
    @afk.command(name="historial", description="Historial de verificaciones de un usuario")
    @admin_only()
    async def historial(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        rec = await self.bot.db.get_user(interaction.guild_id, usuario.id)  # type: ignore[arg-type]
        history = await self.bot.db.user_history(interaction.guild_id, usuario.id)  # type: ignore[arg-type]
        embed = embeds.base(f"🗂️ Historial de {usuario.display_name}")
        embed.add_field(name="Nivel de reincidencia", value=str(rec.level))
        embed.add_field(name="Superadas / fallidas", value=f"{rec.checks_passed} / {rec.checks_failed}")
        embed.add_field(name="Desconexiones", value=str(rec.disconnects))
        lines = [
            f"{ts(c.created_at, 'g')} · {CheckReason(c.reason).label} · **{CheckStatus(c.status).label}**"
            f"{f' ({c.method})' if c.method else ''}{f' · {c.action}' if c.action else ''}"
            for c in history
        ]
        embed.add_field(name="Últimas verificaciones", value="\n".join(lines) or "Sin registros", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @afk.command(name="reset", description="Restablecer reincidencias y contadores de un usuario")
    @admin_only()
    async def reset(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        await self.bot.db.reset_user(interaction.guild_id, usuario.id)  # type: ignore[arg-type]
        s = self.bot.monitor.sessions.get((interaction.guild_id, usuario.id))  # type: ignore[arg-type]
        if s:
            s.level = 0
        await interaction.response.send_message(
            embed=embeds.ok(f"Historial de reincidencias de {usuario.mention} restablecido."), ephemeral=True)

    @afk.command(name="check", description="Lanzar ahora una inspección a un usuario")
    @admin_only()
    async def check(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        if usuario.bot:
            await interaction.response.send_message(embed=embeds.error("No se puede verificar a un bot."),
                                                    ephemeral=True)
            return
        if not usuario.voice or not usuario.voice.channel:
            await interaction.response.send_message(embed=embeds.error("El usuario no está en un canal de voz."),
                                                    ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        ok, msg = await self.bot.monitor.start_inspection(
            usuario.guild.id, usuario.voice.channel.id, [usuario.id], CheckReason.MANUAL)
        await interaction.followup.send(embed=embeds.ok(msg) if ok else embeds.error(msg), ephemeral=True)

    # ================================================================ whitelist
    async def _edit_list(self, interaction: discord.Interaction, attr: str, item_id: int, add: bool) -> bool:
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
        ids = getattr(cfg, attr)
        if add == (item_id in ids):
            return False
        ids.append(item_id) if add else ids.remove(item_id)
        await self.bot.db.save_config(interaction.guild_id, cfg)  # type: ignore[arg-type]
        return True

    @whitelist.command(name="add", description="Excluir a un usuario o rol de las verificaciones")
    @admin_only()
    async def wl_add(self, interaction: discord.Interaction, usuario: discord.Member | None = None,
                     rol: discord.Role | None = None) -> None:
        await self._wl(interaction, usuario, rol, add=True)

    @whitelist.command(name="remove", description="Quitar una exclusión")
    @admin_only()
    async def wl_remove(self, interaction: discord.Interaction, usuario: discord.Member | None = None,
                        rol: discord.Role | None = None) -> None:
        await self._wl(interaction, usuario, rol, add=False)

    async def _wl(self, interaction, usuario, rol, add: bool) -> None:
        if not usuario and not rol:
            await interaction.response.send_message(embed=embeds.error("Indica un usuario o un rol."), ephemeral=True)
            return
        done = []
        if usuario and await self._edit_list(interaction, "excluded_user_ids", usuario.id, add):
            done.append(usuario.mention)
        if rol and await self._edit_list(interaction, "excluded_role_ids", rol.id, add):
            done.append(rol.mention)
        verb = "añadido/s a" if add else "quitado/s de"
        text = f"{', '.join(done)} {verb} la whitelist." if done else "No había nada que cambiar."
        await interaction.response.send_message(embed=embeds.ok(text), ephemeral=True)

    @whitelist.command(name="list", description="Ver usuarios y roles excluidos")
    @admin_only()
    async def wl_list(self, interaction: discord.Interaction) -> None:
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
        embed = embeds.base("🛡️ Whitelist")
        embed.add_field(name="Usuarios", value="\n".join(f"<@{u}>" for u in cfg.excluded_user_ids) or "—")
        embed.add_field(name="Roles", value="\n".join(f"<@&{r}>" for r in cfg.excluded_role_ids) or "—")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ================================================================ objetivos
    @objetivos.command(name="add", description="Añadir un usuario a la lista de objetivos")
    @admin_only()
    async def obj_add(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        changed = await self._edit_list(interaction, "target_user_ids", usuario.id, True)
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
        note = "" if cfg.target_mode == "list" else (
            "\n\nℹ️ El modo actual es **todos**: activa el modo lista con `/afk config modo_objetivos` "
            "o en el panel para que sólo se verifique a la lista.")
        text = (f"{usuario.mention} añadido a los objetivos." if changed else "Ya estaba en la lista.") + note
        await interaction.response.send_message(embed=embeds.ok(text), ephemeral=True)

    @objetivos.command(name="remove", description="Quitar un usuario de la lista de objetivos")
    @admin_only()
    async def obj_remove(self, interaction: discord.Interaction, usuario: discord.Member) -> None:
        changed = await self._edit_list(interaction, "target_user_ids", usuario.id, False)
        await interaction.response.send_message(
            embed=embeds.ok(f"{usuario.mention} quitado de los objetivos." if changed else "No estaba en la lista."),
            ephemeral=True)

    @objetivos.command(name="list", description="Ver el modo y la lista de objetivos")
    @admin_only()
    async def obj_list(self, interaction: discord.Interaction) -> None:
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
        embed = embeds.base("🎯 Usuarios objetivo")
        embed.add_field(name="Modo", value="Todos (menos excluidos)" if cfg.target_mode == "all" else "Sólo la lista")
        lines = [f"<@{u}>{' · 🔊 ' + cfg.spoken_names[str(u)] if str(u) in cfg.spoken_names else ''}"
                 f"{' ✅ audio' if has_name_clip(u) else ''}" for u in cfg.target_user_ids]
        embed.add_field(name="Lista", value="\n".join(lines) or "—", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ================================================================ nombres hablados
    @afk.command(name="nombre", description="Nombre que dirá el bot en voz (vacío = quitar)")
    @app_commands.describe(usuario="Usuario", nombre="Cómo se pronuncia (p. ej. «Miguel»)")
    @admin_only()
    async def nombre(self, interaction: discord.Interaction, usuario: discord.Member,
                     nombre: app_commands.Range[str, 0, 40] | None = None) -> None:
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
        if nombre and nombre.strip():
            cfg.spoken_names[str(usuario.id)] = nombre.strip()
        else:
            cfg.spoken_names.pop(str(usuario.id), None)
        await self.bot.db.save_config(interaction.guild_id, cfg)  # type: ignore[arg-type]
        audio = "✅ ya existe el audio" if has_name_clip(usuario.id) else (
            "⏳ falta generar el audio: usa `/afk nombres`, copia el JSON en `voice_names.json` y ejecuta "
            "`python tools/generate_voice.py --only-names` (ver README).")
        await interaction.response.send_message(
            embed=embeds.ok(f"Nombre hablado de {usuario.mention}: **{nombre or '—'}**\n{audio}"), ephemeral=True)

    @afk.command(name="nombres", description="Exportar los nombres hablados (para generar los audios)")
    @admin_only()
    async def nombres(self, interaction: discord.Interaction) -> None:
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
        data = json.dumps(cfg.spoken_names, ensure_ascii=False, indent=2)
        pending = [f"<@{u}>" for u in cfg.spoken_names if not has_name_clip(int(u))]
        text = (f"Copia esto en `voice_names.json`:\n```json\n{data[:3500]}\n```"
                + (f"\nSin audio todavía: {', '.join(pending)}" if pending else "\nTodos tienen audio."))
        await interaction.response.send_message(text, ephemeral=True)

    # ================================================================ ayuda (pública)
    @afk.command(name="help", description="Ayuda de AntiFarm")
    async def help(self, interaction: discord.Interaction) -> None:
        embed = embeds.base("❓ Ayuda de AntiFarm", (
            "AntiFarm detecta usuarios ausentes en canales de voz con un **Voice CAPTCHA**: el bot entra "
            "al canal (ensordecido, no escucha a nadie) y pide **silenciar y desilenciar el micrófono N veces**. "
            "También puedes pulsar **«Sigo aquí»** en el mensaje que recibes.\n"
            "El bot **no graba ni analiza audio**."))
        embed.add_field(name="Administración", value=(
            "`/afk setup` · `/afk panel` · `/afk config` · `/afk status` · `/afk stats`\n"
            "`/afk enable` · `/afk disable` · `/afk check` · `/afk historial` · `/afk reset`\n"
            "`/afk whitelist add|remove|list` · `/afk objetivos add|remove|list`\n"
            "`/afk nombre` · `/afk nombres`"), inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: "AntiFarmBot") -> None:
    await bot.add_cog(Admin(bot))
