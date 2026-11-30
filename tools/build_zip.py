"""Crea el ZIP de despliegue (FadeHost "Upload your code" u otro hosting).

Incluye todos los archivos versionados en Git y, si existen en local, los datos privados
de tu servidor que NO se suben al repositorio público:
  - config_seed.json        configuración inicial (/afk ...) para el primer arranque
  - voice_names.json        nombres hablados
  - assets/voice/names/     audios con los nombres

Uso:  python tools/build_zip.py   ->  antifarm-fadehost.zip
"""
from __future__ import annotations

import os
import subprocess
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "antifarm-fadehost.zip")
PRIVATE = ["config_seed.json", "voice_names.json"]
PRIVATE_DIRS = [os.path.join("assets", "voice", "names")]
NEVER = (".env", ".db", ".db-wal", ".db-shm")


def main() -> None:
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True,
                           check=True).stdout.split()
    extra = [p for p in PRIVATE if os.path.exists(os.path.join(ROOT, p))]
    for d in PRIVATE_DIRS:
        full = os.path.join(ROOT, d)
        if os.path.isdir(full):
            extra += [os.path.join(d, f).replace("\\", "/") for f in os.listdir(full)]
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in dict.fromkeys(files + extra):
            # tools/ solo se usa en local; si se sube, FadeHost instala numpy (~100 MB) sin necesidad.
            if rel.endswith(NEVER) or rel.startswith(("tests/", ".github/", "tools/")):
                continue
            zf.write(os.path.join(ROOT, rel), rel)
    print(f"{OUT}  ({os.path.getsize(OUT) // 1024} KB, {len(extra)} archivos privados incluidos)")


if __name__ == "__main__":
    main()
