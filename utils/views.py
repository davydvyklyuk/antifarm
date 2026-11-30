"""Botón persistente «Sigo aquí».

Se usa `DynamicItem`: el ID de la verificación va dentro del custom_id, así el botón
sigue funcionando tras un reinicio del bot (y la BD decide si la verificación sigue viva).
"""
from __future__ import annotations

import logging
import re

import discord

from services.monitor import ConfirmResult

log = logging.getLogger("antifarm.views")


class ConfirmPresenceButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"antifarm:ok:(?P<check_id>[0-9]{1,18})",
):
    def __init__(self, check_id: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Sigo aquí",
                emoji="✋",
                style=discord.ButtonStyle.success,
                custom_id=f"antifarm:ok:{check_id}",
            )
        )
        self.check_id = check_id

    @classmethod
    async def from_custom_id(
        cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str]
    ) -> "ConfirmPresenceButton":
        return cls(int(match["check_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        monitor = interaction.client.monitor  # type: ignore[attr-defined]
        result = await monitor.confirm(self.check_id, interaction.user.id)
        if result == ConfirmResult.NOT_OWNER:
            await interaction.response.send_message(
                "⛔ Esta verificación no es para ti. Sólo la persona mencionada puede confirmarla.",
                ephemeral=True,
            )
            return
        if result in (ConfirmResult.NOT_PENDING, ConfirmResult.NOT_FOUND):
            await interaction.response.send_message(
                "Esta verificación ya no está activa.", ephemeral=True
            )
            return
        embed = discord.Embed(
            title="✅ Presencia confirmada",
            description="¡Gracias! Puedes seguir en el canal de voz.",
            color=discord.Color.green(),
        )
        try:
            await interaction.response.edit_message(content=None, embed=embed, view=None)
        except discord.HTTPException:
            log.exception("No se pudo editar el mensaje de confirmación")
            if not interaction.response.is_done():
                await interaction.response.send_message("✅ Presencia confirmada.", ephemeral=True)


def confirm_view(check_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(ConfirmPresenceButton(check_id))
    return view
