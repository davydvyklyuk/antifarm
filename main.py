"""AntiFarm · Bot Anti-AFK para Discord con Voice CAPTCHA.

Arranque:  python main.py   (requiere DISCORD_TOKEN en el entorno o en .env)
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time

import discord
from discord.ext import commands
from dotenv import load_dotenv

from database.db import Database
from services.discord_platform import DiscordPlatform
from services.monitor import MonitorService
from utils.formatting import env_int
from utils.logging_setup import setup_logging
from utils.views import ConfirmPresenceButton

log = logging.getLogger("antifarm")

EXTENSIONS = ("cogs.events", "cogs.admin")


def build_intents() -> discord.Intents:
    """Sólo intents NO privilegiados: no hace falta leer contenido de mensajes ni presencias."""
    intents = discord.Intents.none()
    intents.guilds = True
    intents.voice_states = True
    intents.guild_messages = True  # sólo autor/hora del mensaje como señal de actividad
    return intents


class AntiFarmBot(commands.Bot):
    def __init__(self, db_path: str, dev_guild_id: int | None, seed: dict[int, dict] | None = None) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,  # sin comandos de texto
            intents=build_intents(),
            help_command=None,
            max_messages=None,                 # sin caché de mensajes: ahorra RAM
            chunk_guilds_at_startup=False,
            member_cache_flags=discord.MemberCacheFlags.from_intents(build_intents()),
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True),
            activity=discord.CustomActivity(name="Vigilando canales de voz"),
        )
        self.db = Database(db_path, seed)
        self.monitor = MonitorService(self.db, DiscordPlatform(self))
        self.started_at = time.time()
        self.dev_guild_id = dev_guild_id

    async def setup_hook(self) -> None:
        await self.db.connect()
        self.add_dynamic_items(ConfirmPresenceButton)  # botón persistente tras reinicios
        for ext in EXTENSIONS:
            await self.load_extension(ext)
        if self.dev_guild_id:
            guild = discord.Object(id=self.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
        else:
            synced = await self.tree.sync()
        log.info("%s comandos slash sincronizados", len(synced))

    async def close(self) -> None:
        for vc in list(self.voice_clients):
            try:
                await vc.disconnect(force=True)
            except Exception:  # noqa: BLE001
                pass
        await super().close()
        await self.db.close()


def data_dir() -> str:
    """En FadeHost el único disco persistente y escribible es /data; en local, ./data."""
    if os.path.isdir("/data") and os.access("/data", os.W_OK):
        return "/data"
    return "data"


def load_seed(path: str = "config_seed.json") -> dict[int, dict]:
    full = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
    if not os.path.exists(full):
        return {}
    with open(full, encoding="utf-8") as fh:
        return {int(k): v for k, v in json.load(fh).items()}


def main() -> None:
    load_dotenv()
    base = data_dir()
    setup_logging(os.getenv("LOG_DIR", f"{base}/logs"), os.getenv("LOG_LEVEL", "INFO"))
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        log.critical("Falta DISCORD_TOKEN. Copia .env.example a .env y añade el token del bot.")
        sys.exit(1)
    if not discord.voice_client.has_nacl:
        log.warning("PyNaCl no está instalado: el aviso de voz fallará y se usará sólo el botón.")
    db_path = os.getenv("DATABASE_PATH", f"{base}/antifarm.db")
    log.info("Base de datos: %s", db_path)
    bot = AntiFarmBot(db_path, env_int("DEV_GUILD_ID"), seed=load_seed())
    # bot.run gestiona reconexiones automáticas con backoff exponencial.
    bot.run(token, log_handler=None)


if __name__ == "__main__":
    main()
