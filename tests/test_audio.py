"""Audio Opus pregenerado: formato válido, todos los clips y niveles presentes."""
from __future__ import annotations

import os

import pytest

from services import audio


def test_todos_los_clips_existen_y_son_ogg_opus_validos():
    for name in audio.CLIPS:
        for vol in audio.VOLUME_LEVELS:
            packets = audio.load_clip(name, vol)
            assert len(packets) > 50, f"{name}_v{vol} vacío"
            assert all(0 < len(p) < 1500 for p in packets)


def test_volumen_mas_cercano():
    assert audio.nearest_volume(90) == 100
    assert audio.nearest_volume(10) == 25
    assert audio.nearest_volume(500) == 150


def test_roundtrip_escritor_lector(tmp_path):
    path = os.path.join(tmp_path, "x.opus")
    w = audio.OggOpusWriter(path)
    pkts = [bytes([i % 256]) * (i + 1) for i in range(300)]  # incluye paquetes > 255 bytes
    for p in pkts:
        w.write_packet(p)
    w.close()
    with open(path, "rb") as fh:
        assert audio.read_opus_packets(fh.read()) == pkts


def test_crc_corrupto_es_detectado(tmp_path):
    path = audio.clip_path("reminder", 100)
    data = bytearray(open(path, "rb").read())
    data[200] ^= 0xFF
    with pytest.raises(audio.InvalidOggError):
        audio.read_opus_packets(bytes(data))


def test_mensaje_generico_sin_nombres():
    packets, named = audio.build_challenge(3, 100, [123456789])
    assert named == [] and packets == audio.load_clip("challenge_3", 100)


def test_mensaje_personalizado_con_nombre(tmp_path):
    base = tmp_path / "voice"
    names = base / "names"
    names.mkdir(parents=True)
    for f in os.listdir(audio.ASSETS_DIR):
        if f.endswith(".opus"):
            (base / f).write_bytes(open(os.path.join(audio.ASSETS_DIR, f), "rb").read())
    (names / "42_v100.opus").write_bytes(open(audio.clip_path("intro", 100), "rb").read())
    packets, named = audio.build_challenge(2, 100, [42, 7], base_dir=str(base))
    assert named == [42]
    expected = (audio.load_clip("intro", 100) * 2) + audio.load_clip("instr_2", 100)
    assert packets == expected


def test_fuente_opus_no_requiere_codificador():
    src = audio.OpusPacketSource([b"a", b"b"])
    assert src.is_opus() and src.read() == b"a" and src.read() == b"b" and src.read() == b""
