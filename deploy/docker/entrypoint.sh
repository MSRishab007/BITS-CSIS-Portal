#!/bin/sh
# Container entry point.
#   web        the portal (migrates the database first)       [default]
#   scheduler  nightly backup, daily warranty emails, weekly email backup
#   anything else is run as a command, e.g.  python manage.py createsuperuser
set -e

if ! touch /data/.write-test 2>/dev/null; then
  echo "ERROR: /data is not writable by the portal user (uid 1000)." >&2
  echo "On the host, run:  sudo chown -R 1000:1000 ./data" >&2
  exit 1
fi
rm -f /data/.write-test
mkdir -p /data/media /data/backups /data/logs

case "$1" in
  web)
    python manage.py migrate --noinput
    # Gunicorn 24+ opens a control socket in the working directory, which is
    # read-only here; it isn't needed, so turn it off where that option exists.
    extra=""
    gunicorn --help 2>/dev/null | grep -q -- "--no-control-socket" && extra="--no-control-socket"
    # shellcheck disable=SC2086
    exec gunicorn config.wsgi:application $extra \
      --bind 0.0.0.0:8000 \
      --workers "${GUNICORN_WORKERS:-3}" --threads 2 --worker-class gthread \
      --timeout 120 --graceful-timeout 30 \
      --max-requests 2000 --max-requests-jitter 200 \
      --forwarded-allow-ips "*" \
      --access-logfile - --error-logfile -
    ;;
  scheduler)
    exec sh deploy/docker/scheduler.sh
    ;;
  *)
    exec "$@"
    ;;
esac
