# Hope backend — single Render-free service (API + worker in 1 process).
# ffmpeg included: real video gen + 720p clipping + thumbnails without any
# Python media deps. PLAYWRIGHT/ML deps intentionally absent (512MB RAM).
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
        fonts-dejavu-core fonts-noto-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

COPY backend/ ./
COPY frontend/ ./frontend/
# Data dir holds SQLite (dev) / local media fallback; on Render free disk is
# ephemeral -> set R2_* + DATABASE_URL (Neon) in production.
RUN mkdir -p data/media

EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
