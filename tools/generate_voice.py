"""Genera los mensajes de voz (es-ES) en Ogg Opus. Sólo se ejecuta en desarrollo.

Uso:
    pip install -r requirements-tools.txt
    python tools/generate_voice.py

- TTS: Piper (local, gratuito, código abierto). Voz por defecto: es_ES-davefx-medium.
- Codificación: libopus incluida en discord.py (Windows) o del sistema (Linux/macOS).
- Resultado: assets/voice/<mensaje>_v<volumen>.opus  (se suben al repositorio).
"""
from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import wave

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from services.audio import ASSETS_DIR, CLIPS, FRAME_SAMPLES, VOLUME_LEVELS, OggOpusWriter  # noqa: E402

VOICES_DIR = os.path.join(ROOT, "tools", ".voices")


def ensure_voice(name: str) -> str:
    model = os.path.join(VOICES_DIR, f"{name}.onnx")
    if not os.path.exists(model):
        os.makedirs(VOICES_DIR, exist_ok=True)
        subprocess.run([sys.executable, "-m", "piper.download_voices", "--download-dir", VOICES_DIR, name],
                       check=True)
    return model


def synthesize(model: str, text: str, length_scale: float) -> tuple[np.ndarray, int]:
    from piper import PiperVoice, SynthesisConfig

    voice = PiperVoice.load(model)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        voice.synthesize_wav(text, wav, syn_config=SynthesisConfig(length_scale=length_scale))
    buf.seek(0)
    with wave.open(buf, "rb") as wav:
        rate = wav.getframerate()
        pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16)
    return pcm.astype(np.float32) / 32768.0, rate


def resample(x: np.ndarray, src: int, dst: int = 48000) -> np.ndarray:
    """Remuestreo con interpolación sinc enventanada (calidad suficiente para voz)."""
    if src == dst:
        return x
    n_out = int(round(len(x) * dst / src))
    t = np.arange(n_out) * (src / dst)
    half = 16
    idx = np.floor(t).astype(np.int64)
    out = np.zeros(n_out, dtype=np.float32)
    cutoff = min(1.0, dst / src)
    for k in range(-half + 1, half + 1):
        j = idx + k
        valid = (j >= 0) & (j < len(x))
        d = t - j
        w = cutoff * np.sinc(cutoff * d) * (0.5 + 0.5 * np.cos(np.pi * d / half))
        out[valid] += x[j[valid]] * w[valid]
    return out


def encode(signal: np.ndarray, path: str, gain: float) -> None:
    import discord.opus

    encoder = discord.opus.Encoder()
    encoder.set_bitrate(64)
    pcm = np.clip(signal * gain, -1.0, 1.0)
    stereo = (np.repeat(pcm[:, None], 2, axis=1) * 32767).astype("<i2")
    pad = (-len(stereo)) % FRAME_SAMPLES
    stereo = np.vstack([stereo, np.zeros((pad + FRAME_SAMPLES * 5, 2), dtype="<i2")])  # cola de silencio
    writer = OggOpusWriter(path)
    for start in range(0, len(stereo), FRAME_SAMPLES):
        frame = stereo[start:start + FRAME_SAMPLES].tobytes()
        writer.write_packet(encoder.encode(frame, FRAME_SAMPLES))
    writer.close()


def render(model: str, text: str, speed: float, out_prefix: str, lead_s: float = 0.3,
           tail_s: float = 0.1) -> float:
    signal, rate = synthesize(model, text, speed)
    signal = resample(signal, rate)
    peak = float(np.max(np.abs(signal))) or 1.0
    signal = signal / peak * 0.7  # normalizado: 100 % ≈ -3 dBFS
    signal = np.concatenate([np.zeros(int(lead_s * 48000), np.float32), signal,
                             np.zeros(int(tail_s * 48000), np.float32)])
    for vol in VOLUME_LEVELS:
        encode(signal, f"{out_prefix}_v{vol}.opus", vol / 100)
    return len(signal) / 48000


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--voice", default="es_ES-davefx-medium")
    parser.add_argument("--speed", type=float, default=1.05, help=">1 = más lento")
    parser.add_argument("--names", default=os.path.join(ROOT, "voice_names.json"),
                        help="JSON {id_usuario: nombre hablado}")
    parser.add_argument("--only-names", action="store_true", help="Sólo regenerar los nombres")
    args = parser.parse_args()

    model = ensure_voice(args.voice)
    os.makedirs(ASSETS_DIR, exist_ok=True)
    if not args.only_names:
        for name, text in CLIPS.items():
            secs = render(model, text, args.speed, os.path.join(ASSETS_DIR, name),
                          lead_s=0.3 if not name.startswith("instr") else 0.05)
            print(f"OK {name}: {secs:.1f} s")

    if os.path.exists(args.names):
        with open(args.names, encoding="utf-8") as fh:
            names: dict[str, str] = json.load(fh)
        names_dir = os.path.join(ASSETS_DIR, "names")
        os.makedirs(names_dir, exist_ok=True)
        for user_id, spoken in names.items():
            if not user_id.isdigit() or not spoken.strip():
                print(f"Ignorado: {user_id!r}")
                continue
            secs = render(model, f"{spoken.strip()},", args.speed, os.path.join(names_dir, user_id),
                          lead_s=0.05, tail_s=0.05)
            print(f"OK nombre {user_id} ({spoken}): {secs:.1f} s")


if __name__ == "__main__":
    main()
