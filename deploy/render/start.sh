#!/usr/bin/env bash
# Render start step. Runs on every start, so an empty (or wiped) database is
# migrated and, in demo mode, filled with sample data before the app starts.
set -o errexit
mkdir -p "$(dirname "${DATABASE_PATH:-db.sqlite3}")" "${MEDIA_ROOT:-media}"
python manage.py migrate --noinput
if [ "${DEMO_MODE:-false}" = "true" ]; then
  python manage.py seed_demo   # does nothing if there are purchases already
fi
exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-10000}" --workers 2 --threads 4 --timeout 120 \
  --access-logfile - --error-logfile -
