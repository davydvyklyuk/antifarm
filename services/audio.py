"""Audio pregenerado en Ogg Opus, sin FFmpeg ni libopus en tiempo de ejecución.

Los mensajes se codifican una sola vez (tools/generate_voice.py) en paquetes Opus de 20 ms,
48 kHz estéreo. En ejecución sólo se leen los paquetes y se envían tal cual a Discord
(`AudioSource.is_opus() == True`), lo que reduce CPU y RAM al mínimo y evita depender de
binarios externos en el hosting.

El volumen no se puede cambiar sobre Opus sin recodificar, así que se pregenera cada mensaje
en varios niveles (VOLUME_LEVELS) y se elige el más cercano al configurado.
"""
from __future__ import annotations

import os
import struct
from typing import Iterator

VOLUME_LEVELS = (25, 50, 75, 100, 125, 150)
FRAME_SAMPLES = 960  # 20 ms a 48 kHz
CLIPS = {
    "challenge_2": "Control de actividad. Silencia y desilencia tu micrófono dos veces para confirmar tu presencia.",
    "challenge_3": "Control de actividad. Silencia y desilencia tu micrófono tres veces para confirmar tu presencia.",
    "challenge_4": "Control de actividad. Silencia y desilencia tu micrófono cuatro veces para confirmar tu presencia.",
    "reminder": "Atención. Quedan treinta segundos para confirmar tu presencia.",
    "farewell": "Control de actividad finalizado. Gracias por vuestra colaboración.",
    # Fragmentos para el mensaje personalizado: «Control de actividad. Miguel, silencia y ...»
    "intro": "Control de actividad.",
    "instr_2": "silencia y desilencia tu micrófono dos veces para confirmar tu presencia.",
    "instr_3": "silencia y desilencia tu micrófono tres veces para confirmar tu presencia.",
    "instr_4": "silencia y desilencia tu micrófono cuatro veces para confirmar tu presencia.",
}
ASSETS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "voice")
NAMES_DIR = os.path.join(ASSETS_DIR, "names")
MIN_CYCLES, MAX_CYCLES = 2, 4  # hay audio pregenerado para 2, 3 y 4 ciclos


def nearest_volume(volume: int) -> int:
    return min(VOLUME_LEVELS, key=lambda v: abs(v - volume))


def clip_path(name: str, volume: int, base_dir: str = ASSETS_DIR) -> str:
    return os.path.join(base_dir, f"{name}_v{nearest_volume(volume)}.opus")


# ----------------------------------------------------------------------------- CRC Ogg
def _crc_table() -> list[int]:
    table = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) if r & 0x80000000 else (r << 1)
        table.append(r & 0xFFFFFFFF)
    return table


_CRC = _crc_table()


def ogg_crc(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC[((crc >> 24) & 0xFF) ^ b]
    return crc


# ----------------------------------------------------------------------------- escritura
class OggOpusWriter:
    """Escritor mínimo de Ogg Opus (un paquete por página)."""

    def __init__(self, path: str, channels: int = 2, pre_skip: int = 312, serial: int = 0x41464B31) -> None:
        self.fh = open(path, "wb")
        self.serial = serial
        self.seq = 0
        self.granule = 0
        self.pre_skip = pre_skip
        head = b"OpusHead" + struct.pack("<BBHIhB", 1, channels, pre_skip, 48000, 0, 0)
        self._page(head, granule=0, flags=0x02)
        vendor = b"AntiFarm"
        tags = b"OpusTags" + struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", 0)
        self._page(tags, granule=0, flags=0x00)
        self._last: bytes | None = None

    def _page(self, packet: bytes, granule: int, flags: int) -> None:
        lacing = [255] * (len(packet) // 255) + [len(packet) % 255]
        header = struct.pack("<4sBBqIIIB", b"OggS", 0, flags, granule, self.serial, self.seq, 0, len(lacing))
        page = bytearray(header + bytes(lacing) + packet)
        struct.pack_into("<I", page, 22, ogg_crc(bytes(page)))
        self.fh.write(page)
        self.seq += 1

    def write_packet(self, packet: bytes, samples: int = FRAME_SAMPLES) -> None:
        # Se retrasa un paquete para poder marcar el último con EOS.
        if self._last is not None:
            self._page(self._last, self.granule, 0x00)
        self.granule += samples
        self._last = packet

    def close(self) -> None:
        if self._last is not None:
            self._page(self._last, self.granule, 0x04)
        self.fh.close()


# ----------------------------------------------------------------------------- lectura
class InvalidOggError(ValueError):
    pass


def read_opus_packets(data: bytes) -> list[bytes]:
    """Devuelve los paquetes de audio Opus (sin cabeceras) de un archivo Ogg Opus."""
    packets: list[bytes] = []
    pos = 0
    partial = b""
    while pos < len(data):
        if data[pos:pos + 4] != b"OggS":
            raise InvalidOggError("Cabecera de página Ogg no válida")
        nsegs = data[pos + 26]
        lacing = data[pos + 27: pos + 27 + nsegs]
        body_start = pos + 27 + nsegs
        body_len = sum(lacing)
        page = bytearray(data[pos: body_start + body_len])
        stored_crc = struct.unpack_from("<I", page, 22)[0]
        struct.pack_into("<I", page, 22, 0)
        if ogg_crc(bytes(page)) != stored_crc:
            raise InvalidOggError("CRC de página Ogg incorrecto")
        offset = body_start
        for seg in lacing:
            partial += data[offset: offset + seg]
            offset += seg
            if seg < 255:
                packets.append(partial)
                partial = b""
        pos = body_start + body_len
    if len(packets) < 2 or not packets[0].startswith(b"OpusHead") or not packets[1].startswith(b"OpusTags"):
        raise InvalidOggError("No es un archivo Ogg Opus")
    return packets[2:]


def load_clip(name: str, volume: int, base_dir: str = ASSETS_DIR) -> list[bytes]:
    with open(clip_path(name, volume, base_dir), "rb") as fh:
        return read_opus_packets(fh.read())


def name_clip_path(user_id: int, volume: int, base_dir: str = NAMES_DIR) -> str:
    return os.path.join(base_dir, f"{user_id}_v{nearest_volume(volume)}.opus")


def has_name_clip(user_id: int, base_dir: str = NAMES_DIR) -> bool:
    return os.path.exists(name_clip_path(user_id, 100, base_dir))


def build_challenge(cycles: int, volume: int, user_ids: list[int], max_names: int = 5,
                    base_dir: str = ASSETS_DIR) -> tuple[list[bytes], list[int]]:
    """Construye el anuncio del desafío.

    Si hay audio pregenerado con el nombre de algún participante se usa la versión
    personalizada («Control de actividad. Miguel, Ana, silencia y ...»); si no, la genérica.
    Devuelve (paquetes, ids_nombrados).
    """
    names_dir = os.path.join(base_dir, "names")
    named = [u for u in user_ids if has_name_clip(u, names_dir)][:max_names]
    if not named:
        return load_clip(f"challenge_{cycles}", volume, base_dir), []
    packets = load_clip("intro", volume, base_dir)
    for uid in named:
        with open(name_clip_path(uid, volume, names_dir), "rb") as fh:
            packets += read_opus_packets(fh.read())
    packets += load_clip(f"instr_{cycles}", volume, base_dir)
    return packets, named


def iter_packets(packets: list[bytes]) -> Iterator[bytes]:
    yield from packets


try:  # La fuente de audio sólo se define si discord.py está disponible.
    import discord

    class OpusPacketSource(discord.AudioSource):
        """Envía paquetes Opus ya codificados (sin decodificar ni recodificar)."""

        def __init__(self, packets: list[bytes]) -> None:
            self._it = iter(packets)

        def read(self) -> bytes:
            return next(self._it, b"")

        def is_opus(self) -> bool:
            return True
except ImportError:  # pragma: no cover
    pass
