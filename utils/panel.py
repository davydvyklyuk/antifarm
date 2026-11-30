"""Panel de administración interactivo (embeds + botones + selectores + formularios).

Cada cambio se guarda en SQLite al instante y el panel se redibuja con los valores nuevos.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable

import discord

from database.models import AfkAction, GuildConfig
from services.audio import VOLUME_LEVELS
from utils import embeds
from utils.checks import is_admin
from utils.formatting import human_duration

if TYPE_CHECKING:
    from main import AntiFarmBot

PAGES = {
    "general": ("⚙️", "General", "Activación, acción y tiempos"),
    "captcha": ("🎙️", "Voice CAPTCHA", "Desafío de voz, volumen, avisos, simulación"),
    "voz": ("🔊", "Canales de voz", "Monitorizados, excluidos y destino"),
    "texto": ("💬", "Canales de texto", "Registros y canal alternativo"),
    "objetivos": ("🎯", "Usuarios objetivo", "Todos o sólo una lista concreta"),
    "exclusiones": ("🛡️", "Exclusiones y roles", "Whitelist, roles excluidos y administradores"),
}


def _ids(ids: list[int], fmt: str) -> str:
    if not ids:
        return "—"
    return ", ".join(fmt.format(i) for i in ids[:15]) + (" …" if len(ids) > 15 else "")


def _onoff(value: bool) -> str:
    return "🟢 Sí" if value else "🔴 No"


def config_embed(cfg: GuildConfig, guild: discord.Guild, page: str = "general") -> discord.Embed:
    icon, name, _ = PAGES.get(page, PAGES["general"])
    embed = embeds.base(f"Panel AntiFarm · {icon} {name}", kind="info")
    embed.description = "Los cambios se guardan automáticamente."
    embed.add_field(name="Sistema", value="🟢 Activado" if cfg.enabled else "🔴 Desactivado", inline=True)
    embed.add_field(name="Acción al detectar AFK", value=AfkAction(cfg.action).label
                    + (" · 🧪 SIMULACIÓN" if cfg.simulation_mode else ""), inline=True)
    embed.add_field(name="Objetivos", value="Todos (menos excluidos)" if cfg.target_mode == "all"
                    else f"Sólo lista ({len(cfg.target_user_ids)})", inline=True)
    embed.add_field(
        name="Voice CAPTCHA",
        value=(
            f"Aviso hablado: {_onoff(cfg.voice_enabled)} · volumen **{cfg.voice_volume} %**\n"
            f"Ciclos mute/unmute: **{cfg.cycles_min}–{cfg.cycles_max}** · respuesta **{cfg.response_seconds} s**\n"
            f"Segundo aviso ({cfg.reminder_seconds} s): {_onoff(cfg.second_warning_enabled)} · "
            f"Despedida: {_onoff(cfg.farewell_enabled)}\n"
            f"Botón «Sigo aquí»: {_onoff(cfg.button_fallback_enabled)} "
            f"(por MD: {_onoff(cfg.prefer_dm)})"
        ),
        inline=False,
    )
    embed.add_field(
        name="Tiempos",
        value=(
            f"Inactividad máx.: **{human_duration(cfg.inactivity_seconds)}**\n"
            f"Entre inspecciones: **{human_duration(cfg.min_interval_seconds)} – "
            f"{human_duration(cfg.max_interval_seconds)}**\n"
            f"Usuarios solos: {_onoff(cfg.alone_enabled)} tras **{human_duration(cfg.alone_seconds)}**"
        ),
        inline=True,
    )
    embed.add_field(
        name="Reincidencias",
        value=(
            f"{_onoff(cfg.recidivism_enabled)} · factor ×{cfg.recidivism_factor}/nivel "
            f"(máx. {cfg.recidivism_max_level})\nMínimo {human_duration(cfg.recidivism_min_interval_seconds)} · "
            f"se restablece tras **{cfg.recidivism_reset_hours} h**"
        ),
        inline=True,
    )
    embed.add_field(
        name="Canales",
        value=(
            f"Monitorizados: {_ids(cfg.monitored_channel_ids, '<#{}>') if cfg.monitored_channel_ids else 'todos'}\n"
            f"Excluidos: {_ids(cfg.excluded_channel_ids, '<#{}>')}\n"
            f"Destino al mover: {f'<#{cfg.move_channel_id}>' if cfg.move_channel_id else '—'}\n"
            f"Registros: {f'<#{cfg.log_channel_id}>' if cfg.log_channel_id else '—'} · "
            f"Alternativo: {f'<#{cfg.fallback_channel_id}>' if cfg.fallback_channel_id else '—'}"
        ),
        inline=False,
    )
    embed.add_field(
        name="Usuarios y roles",
        value=(
            f"Objetivo: {_ids(cfg.target_user_ids, '<@{}>') if cfg.target_mode == 'list' else 'todos'}\n"
            f"Excluidos: {_ids(cfg.excluded_user_ids, '<@{}>')}\n"
            f"Roles excluidos: {_ids(cfg.excluded_role_ids, '<@&{}>')}\n"
            f"Roles administradores: {_ids(cfg.admin_role_ids, '<@&{}>')}"
        ),
        inline=False,
    )
    if page == "captcha":
        embed.add_field(
            name="ℹ️ Reglas de seguridad",
            value=(
                "Sólo se aplica la acción si el aviso de voz se reprodujo bien **y** el usuario recibió el "
                "botón alternativo. Si la voz falla, la desconexión se cancela y sólo se advierte. "
                "En modo simulación nunca se desconecta a nadie."
            ),
            inline=False,
        )
    return embed


def parse_number(raw: str, cast: Callable[[str], float], lo: float, hi: float, name: str) -> float:
    try:
        value = cast(raw.strip().replace(",", "."))
    except ValueError as exc:
        raise ValueError(f"«{name}» debe ser un número.") from exc
    if not lo <= value <= hi:
        raise ValueError(f"«{name}» debe estar entre {lo:g} y {hi:g}.")
    return value


class TimesModal(discord.ui.Modal, title="Tiempos de detección"):
    def __init__(self, panel: "PanelView", cfg: GuildConfig) -> None:
        super().__init__()
        self.panel = panel
        self.inactivity = discord.ui.TextInput(label="Inactividad máxima (minutos, 5-720)",
                                               default=str(cfg.inactivity_seconds // 60), max_length=4)
        self.alone = discord.ui.TextInput(label="Tiempo solo en canal (minutos, 1-720)",
                                          default=str(cfg.alone_seconds // 60), max_length=4)
        self.add_item(self.inactivity)
        self.add_item(self.alone)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            inactivity = parse_number(self.inactivity.value, int, 5, 720, "Inactividad")
            alone = parse_number(self.alone.value, int, 1, 720, "Tiempo solo")
        except ValueError as exc:
            await interaction.response.send_message(embed=embeds.error(str(exc)), ephemeral=True)
            return

        def apply(cfg: GuildConfig) -> None:
            cfg.inactivity_seconds = int(inactivity * 60)
            cfg.alone_seconds = int(alone * 60)

        await self.panel.update(interaction, apply)


class CaptchaModal(discord.ui.Modal, title="Desafío Voice CAPTCHA"):
    def __init__(self, panel: "PanelView", cfg: GuildConfig) -> None:
        super().__init__()
        self.panel = panel
        self.cmin = discord.ui.TextInput(label="Ciclos mínimos (2-4)", default=str(cfg.cycles_min), max_length=1)
        self.cmax = discord.ui.TextInput(label="Ciclos máximos (2-4)", default=str(cfg.cycles_max), max_length=1)
        self.response = discord.ui.TextInput(label="Tiempo de respuesta (segundos, 45-600)",
                                             default=str(cfg.response_seconds), max_length=3)
        self.imin = discord.ui.TextInput(label="Mínimo entre inspecciones (minutos, 5-720)",
                                         default=str(cfg.min_interval_seconds // 60), max_length=3)
        self.imax = discord.ui.TextInput(label="Máximo entre inspecciones (minutos, 5-720)",
                                         default=str(cfg.max_interval_seconds // 60), max_length=3)
        for item in (self.cmin, self.cmax, self.response, self.imin, self.imax):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            cmin = parse_number(self.cmin.value, int, 2, 4, "Ciclos mínimos")
            cmax = parse_number(self.cmax.value, int, 2, 4, "Ciclos máximos")
            response = parse_number(self.response.value, int, 45, 600, "Tiempo de respuesta")
            imin = parse_number(self.imin.value, int, 5, 720, "Mínimo entre inspecciones")
            imax = parse_number(self.imax.value, int, 5, 720, "Máximo entre inspecciones")
            if cmax < cmin or imax < imin:
                raise ValueError("El valor máximo no puede ser menor que el mínimo.")
        except ValueError as exc:
            await interaction.response.send_message(embed=embeds.error(str(exc)), ephemeral=True)
            return

        def apply(cfg: GuildConfig) -> None:
            cfg.cycles_min, cfg.cycles_max = int(cmin), int(cmax)
            cfg.response_seconds = int(response)
            cfg.reminder_seconds = 30
            cfg.min_interval_seconds, cfg.max_interval_seconds = int(imin * 60), int(imax * 60)

        await self.panel.update(interaction, apply)


class RecidivismModal(discord.ui.Modal, title="Sistema de reincidencias"):
    def __init__(self, panel: "PanelView", cfg: GuildConfig) -> None:
        super().__init__()
        self.panel = panel
        self.factor = discord.ui.TextInput(label="Factor por nivel (0.1-1, menor = más estricto)",
                                           default=str(cfg.recidivism_factor), max_length=4)
        self.min_int = discord.ui.TextInput(label="Intervalo mínimo absoluto (minutos, 5-120)",
                                            default=str(cfg.recidivism_min_interval_seconds // 60), max_length=3)
        self.reset = discord.ui.TextInput(label="Horas sin infracciones para restablecer (1-720)",
                                          default=str(cfg.recidivism_reset_hours), max_length=3)
        self.max_level = discord.ui.TextInput(label="Nivel máximo (1-10)",
                                              default=str(cfg.recidivism_max_level), max_length=2)
        for item in (self.factor, self.min_int, self.reset, self.max_level):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            factor = parse_number(self.factor.value, float, 0.1, 1, "Factor")
            mn = parse_number(self.min_int.value, int, 5, 120, "Intervalo mínimo")
            reset = parse_number(self.reset.value, int, 1, 720, "Horas para restablecer")
            max_level = parse_number(self.max_level.value, int, 1, 10, "Nivel máximo")
        except ValueError as exc:
            await interaction.response.send_message(embed=embeds.error(str(exc)), ephemeral=True)
            return

        def apply(cfg: GuildConfig) -> None:
            cfg.recidivism_factor = round(float(factor), 2)
            cfg.recidivism_min_interval_seconds = int(mn * 60)
            cfg.recidivism_reset_hours = int(reset)
            cfg.recidivism_max_level = int(max_level)

        await self.panel.update(interaction, apply)


class PanelView(discord.ui.View):
    def __init__(self, bot: "AntiFarmBot", author_id: int, cfg: GuildConfig, page: str = "general") -> None:
        super().__init__(timeout=900)
        self.bot = bot
        self.author_id = author_id
        self.page = page
        self.message: discord.Message | None = None
        self._build(cfg)

    # ------------------------------------------------------------ seguridad
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        cfg = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
        if interaction.user.id != self.author_id or not is_admin(interaction.user, cfg):
            await interaction.response.send_message(
                "⛔ Sólo el administrador que abrió este panel puede usarlo.", ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass

    # ------------------------------------------------------------ guardado automático
    async def update(self, interaction: discord.Interaction, mutate: Callable[[GuildConfig], None],
                     page: str | None = None) -> None:
        guild = interaction.guild
        assert guild is not None
        cfg = await self.bot.db.get_config(guild.id)
        was_enabled = cfg.enabled
        mutate(cfg)
        await self.bot.db.save_config(guild.id, cfg)
        if was_enabled and not cfg.enabled:
            await self.bot.monitor.disable_guild(guild.id)
        if page:
            self.page = page
        self._build(cfg)
        await interaction.response.edit_message(embed=config_embed(cfg, guild, self.page), view=self)

    # ------------------------------------------------------------ construcción
    def _build(self, cfg: GuildConfig) -> None:
        self.clear_items()
        nav = discord.ui.Select(
            row=0, placeholder="Sección del panel",
            options=[discord.SelectOption(label=name, value=key, emoji=icon, description=desc,
                                          default=key == self.page)
                     for key, (icon, name, desc) in PAGES.items()],
        )

        async def on_nav(interaction: discord.Interaction) -> None:
            await self.update(interaction, lambda c: None, page=nav.values[0])

        nav.callback = on_nav
        self.add_item(nav)
        getattr(self, f"_page_{self.page}")(cfg)

    def _toggle(self, label: str, attr: str, value: bool, row: int) -> None:
        btn = discord.ui.Button(
            label=f"{label}: {'ON' if value else 'OFF'}", row=row,
            style=discord.ButtonStyle.success if value else discord.ButtonStyle.secondary,
        )

        async def callback(interaction: discord.Interaction) -> None:
            await self.update(interaction, lambda cfg: setattr(cfg, attr, not getattr(cfg, attr)))

        btn.callback = callback
        self.add_item(btn)

    def _modal_button(self, label: str, emoji: str, modal_cls, row: int) -> None:
        btn = discord.ui.Button(label=label, emoji=emoji, row=row, style=discord.ButtonStyle.primary)

        async def callback(interaction: discord.Interaction) -> None:
            cfg_now = await self.bot.db.get_config(interaction.guild_id)  # type: ignore[arg-type]
            await interaction.response.send_modal(modal_cls(self, cfg_now))

        btn.callback = callback
        self.add_item(btn)

    def _page_general(self, cfg: GuildConfig) -> None:
        self._toggle("Sistema", "enabled", cfg.enabled, 1)
        self._toggle("Usuarios solos", "alone_enabled", cfg.alone_enabled, 1)
        self._toggle("Reincidencias", "recidivism_enabled", cfg.recidivism_enabled, 1)
        self._toggle("Botón por MD", "prefer_dm", cfg.prefer_dm, 1)

        action = discord.ui.Select(
            placeholder="Acción al detectar AFK", row=2,
            options=[
                discord.SelectOption(label="Advertir", value="warn", description="Sólo aviso y registro",
                                     default=cfg.action == "warn"),
                discord.SelectOption(label="Mover", value="move", description="Mover al canal AFK configurado",
                                     default=cfg.action == "move"),
                discord.SelectOption(label="Desconectar", value="disconnect",
                                     description="Desconectar del canal de voz", default=cfg.action == "disconnect"),
            ],
        )

        async def on_action(interaction: discord.Interaction) -> None:
            value = action.values[0]
            await self.update(interaction, lambda c: setattr(c, "action", value))

        action.callback = on_action
        self.add_item(action)
        self._modal_button("Tiempos de detección", "⏱️", TimesModal, 3)
        self._modal_button("Reincidencias", "📈", RecidivismModal, 3)

    def _page_captcha(self, cfg: GuildConfig) -> None:
        self._toggle("Aviso de voz", "voice_enabled", cfg.voice_enabled, 1)
        self._toggle("Segundo aviso", "second_warning_enabled", cfg.second_warning_enabled, 1)
        self._toggle("Despedida", "farewell_enabled", cfg.farewell_enabled, 1)
        self._toggle("Botón alternativo", "button_fallback_enabled", cfg.button_fallback_enabled, 1)
        self._toggle("Simulación", "simulation_mode", cfg.simulation_mode, 1)

        volume = discord.ui.Select(
            placeholder="Volumen del mensaje de voz", row=2,
            options=[discord.SelectOption(label=f"Volumen {v} %", value=str(v), default=v == cfg.voice_volume)
                     for v in VOLUME_LEVELS],
        )

        async def on_volume(interaction: discord.Interaction) -> None:
            value = int(volume.values[0])
            await self.update(interaction, lambda c: setattr(c, "voice_volume", value))

        volume.callback = on_volume
        self.add_item(volume)
        self._modal_button("Editar desafío e intervalos", "🎲", CaptchaModal, 3)

    def _channel_select(self, placeholder: str, attr: str, cfg: GuildConfig,
                        types: list[discord.ChannelType], row: int, multi: bool) -> None:
        current = getattr(cfg, attr)
        ids = current if multi else ([current] if current else [])
        select = discord.ui.ChannelSelect(
            placeholder=placeholder, channel_types=types, min_values=0, max_values=25 if multi else 1,
            row=row, default_values=[discord.Object(id=i) for i in ids[:25]],
        )

        async def callback(interaction: discord.Interaction) -> None:
            chosen = [c.id for c in select.values]
            value = chosen if multi else (chosen[0] if chosen else None)
            await self.update(interaction, lambda c: setattr(c, attr, value))

        select.callback = callback
        self.add_item(select)

    def _page_voz(self, cfg: GuildConfig) -> None:
        voice = [discord.ChannelType.voice, discord.ChannelType.stage_voice]
        self._channel_select("Canales monitorizados (vacío = todos)", "monitored_channel_ids", cfg, voice, 1, True)
        self._channel_select("Canales excluidos", "excluded_channel_ids", cfg, voice, 2, True)
        self._channel_select("Canal destino al «Mover»", "move_channel_id", cfg, voice, 3, False)

    def _page_texto(self, cfg: GuildConfig) -> None:
        text = [discord.ChannelType.text]
        self._channel_select("Canal de registros", "log_channel_id", cfg, text, 1, False)
        self._channel_select("Canal alternativo de verificaciones", "fallback_channel_id", cfg, text, 2, False)

    def _member_select(self, cls, placeholder: str, attr: str, cfg: GuildConfig, row: int,
                       manage_guild_only: bool = False) -> None:
        select = cls(placeholder=placeholder, min_values=0, max_values=25, row=row,
                     default_values=[discord.Object(id=i) for i in getattr(cfg, attr)[:25]])

        async def callback(interaction: discord.Interaction) -> None:
            if manage_guild_only and not interaction.user.guild_permissions.manage_guild:  # type: ignore[union-attr]
                # Evita escalada: sólo «Gestionar servidor» puede delegar administración.
                await interaction.response.send_message(
                    "⛔ Sólo quien tiene «Gestionar servidor» puede cambiar los roles administradores.",
                    ephemeral=True)
                return
            chosen = [v.id for v in select.values]
            await self.update(interaction, lambda c: setattr(c, attr, chosen))

        select.callback = callback
        self.add_item(select)

    def _page_objetivos(self, cfg: GuildConfig) -> None:
        mode = discord.ui.Select(
            row=1, placeholder="Modo de objetivos",
            options=[
                discord.SelectOption(label="Todos los usuarios", value="all", emoji="🌐",
                                     description="Todos menos los excluidos", default=cfg.target_mode == "all"),
                discord.SelectOption(label="Sólo una lista concreta", value="list", emoji="🎯",
                                     description="Sólo los usuarios seleccionados abajo",
                                     default=cfg.target_mode == "list"),
            ],
        )

        async def on_mode(interaction: discord.Interaction) -> None:
            value = mode.values[0]
            await self.update(interaction, lambda c: setattr(c, "target_mode", value))

        mode.callback = on_mode
        self.add_item(mode)
        self._member_select(discord.ui.UserSelect, "Usuarios objetivo (modo lista)", "target_user_ids", cfg, 2)

    def _page_exclusiones(self, cfg: GuildConfig) -> None:
        self._member_select(discord.ui.UserSelect, "Usuarios excluidos (whitelist)", "excluded_user_ids", cfg, 1)
        self._member_select(discord.ui.RoleSelect, "Roles excluidos", "excluded_role_ids", cfg, 2)
        self._member_select(discord.ui.RoleSelect, "Roles con acceso de administración", "admin_role_ids",
                            cfg, 3, manage_guild_only=True)
