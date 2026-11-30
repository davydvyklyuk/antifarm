"""Embeds profesionales con colores diferenciados por tipo de evento."""
from __future__ import annotations

import datetime as dt

import discord

from services.platform import LogEntry
from utils.formatting import human_duration

COLORS = {
    "info": discord.Color.blurple(),
    "warning": discord.Color.gold(),
    "confirm": discord.Color.green(),
    "disconnect": discord.Color.red(),
    "error": discord.Color.dark_grey(),
}
ICONS = {"info": "🔎", "warning": "⚠️", "confirm": "✅", "disconnect": "⛔", "error": "❗"}
FOOTER = "AntiFarm · Anti-AFK"


def base(title: str, description: str | None = None, kind: str = "info") -> discord.Embed:
    embed = discord.Embed(
        title=title, description=description, color=COLORS.get(kind, COLORS["info"]),
        timestamp=dt.datetime.now(dt.timezone.utc),
    )
    embed.set_footer(text=FOOTER)
    return embed


def log_embed(entry: LogEntry) -> discord.Embed:
    embed = base(f"{ICONS.get(entry.kind, '')} {entry.title}", kind=entry.kind)
    if entry.user_id:
        embed.add_field(name="Usuario", value=f"<@{entry.user_id}> (`{entry.user_id}`)", inline=True)
    if entry.channel_id:
        embed.add_field(name="Canal de voz", value=f"<#{entry.channel_id}>", inline=True)
    if entry.connected_seconds is not None:
        embed.add_field(name="Tiempo conectado", value=human_duration(entry.connected_seconds), inline=True)
    if entry.reason:
        embed.add_field(name="Motivo", value=entry.reason, inline=True)
    if entry.result:
        embed.add_field(name="Resultado", value=entry.result, inline=True)
    if entry.level is not None:
        embed.add_field(name="Reincidencias (nivel)", value=str(entry.level), inline=True)
    if entry.action:
        embed.add_field(name="Acción", value=entry.action, inline=False)
    if entry.details:
        embed.add_field(name="Detalles", value=entry.details[:1000], inline=False)
    return embed


CYCLES_TEXT = {2: "dos", 3: "tres", 4: "cuatro"}


def check_embed(guild_name: str, channel_id: int, cycles: int) -> discord.Embed:
    veces = CYCLES_TEXT.get(cycles, str(cycles))
    return base(
        "🔎 Control de actividad",
        (
            f"Estás conectado en <#{channel_id}> del servidor **{guild_name}** y no hemos detectado "
            "actividad reciente.\n\n"
            f"🎙️ **Silencia y desilencia tu micrófono {veces} veces** para confirmar tu presencia.\n"
            "✋ Si no puedes escuchar el aviso o hacer la secuencia, pulsa **«Sigo aquí»**.\n\n"
            "Tienes poco tiempo: si no respondes, se aplicará la acción configurada por los administradores."
        ),
        kind="warning",
    )


def error(text: str) -> discord.Embed:
    return base("❗ Error", text, kind="error")


def ok(text: str, title: str = "✅ Hecho") -> discord.Embed:
    return base(title, text, kind="confirm")
