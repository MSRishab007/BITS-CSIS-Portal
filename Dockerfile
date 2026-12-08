# CSIS Asset Inventory: container image.
# Build and run with docker compose (see DEPLOYMENT.md, "Running with Docker"):
#   docker compose up -d --build
FROM docker.io/library/python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Kolkata

# tzdata: scheduled jobs run on Indian time.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 1000 portal \
 && useradd --uid 1000 --gid portal --home /app --shell /usr/sbin/nologin portal

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
# Static files are collected into the image and served by WhiteNoise
# (hashed names, compressed, cached for a year).
RUN SECRET_KEY=build-only STATIC_MANIFEST=True SERVE_STATIC=True \
    python manage.py collectstatic --noinput -v0 \
 && chmod +x deploy/docker/entrypoint.sh deploy/docker/scheduler.sh \
 && mkdir -p /data \
 && chown portal:portal /data

# Fixed settings for the container; everything else comes from .env.
ENV DATABASE_PATH=/data/db.sqlite3 \
    MEDIA_ROOT=/data/media \
    BACKUP_DIR=/data/backups \
    LOG_DIR=/data/logs \
    SERVE_STATIC=True \
    STATIC_MANIFEST=True \
    SERVE_BILLS_WITH_NGINX=False \
    BEHIND_PROXY=True

USER portal
VOLUME ["/data"]
EXPOSE 8000
ENTRYPOINT ["sh", "deploy/docker/entrypoint.sh"]
CMD ["web"]
