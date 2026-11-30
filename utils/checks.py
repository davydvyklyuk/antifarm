"""Validación de permisos administrativos."""
from __future__ import annotations

import discord
from discord import app_commands

from database.models import GuildConfig


def is_admin(member: discord.abc.User, cfg: GuildConfig) -> bool:
    """Autorizado = permiso «Gestionar servidor» o uno de los roles de administración configurados."""
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.manage_guild or member.guild_permissions.administrator:
        return True
    return any(r.id in cfg.admin_role_ids for r in member.roles)


class NotAuthorized(app_commands.CheckFailure):
    pass


def admin_only():
    """Decorador para comandos slash: valida en el servidor, no sólo en la UI de Discord."""

    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            raise NotAuthorized("Este comando sólo funciona dentro de un servidor.")
        cfg = await interaction.client.db.get_config(interaction.guild.id)  # type: ignore[attr-defined]
        if not is_admin(interaction.user, cfg):
            raise NotAuthorized("No tienes permisos para usar este comando (requiere «Gestionar servidor»).")
        return True

    return app_commands.check(predicate)


REQUIRED_PERMS = {
    "view_channel": "Ver canales",
    "send_messages": "Enviar mensajes",
    "embed_links": "Insertar enlaces",
    "move_members": "Mover miembros (necesario para desconectar/mover)",
}


def missing_permissions(guild: discord.Guild, channel: discord.abc.GuildChannel | None = None) -> list[str]:
    me = guild.me
    perms = channel.permissions_for(me) if channel is not None else me.guild_permissions
    return [label for attr, label in REQUIRED_PERMS.items() if not getattr(perms, attr)]
