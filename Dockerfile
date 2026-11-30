# Imagen ligera para AntiFarm (~55 MB de RAM en ejecución).
# No necesita FFmpeg ni libopus: los audios ya están codificados en Opus.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATABASE_PATH=/app/data/antifarm.db \
    LOG_DIR=/app/data/logs

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py ./
COPY cogs ./cogs
COPY services ./services
COPY database ./database
COPY utils ./utils
COPY assets ./assets

# Usuario sin privilegios
RUN useradd --create-home --uid 10001 antifarm && mkdir -p /app/data && chown -R antifarm /app/data
USER antifarm

# /app/data debe ser almacenamiento persistente (SQLite + logs)
VOLUME ["/app/data"]
CMD ["python", "main.py"]
