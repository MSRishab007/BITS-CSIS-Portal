#!/usr/bin/env bash
# Install the portal WITHOUT sudo, as an ordinary user, when the server's
# web server is run by IT and forwards the portal's path to 127.0.0.1:<port>.
#
#   git clone https://github.com/MSRishab007/BITS-CSIS-Portal.git ~/asset-portal/app
#   bash ~/asset-portal/app/deploy/user/install.sh https://csisdata.bits-pilani.ac.in/inventory 8081
#
# Layout (all in your home folder):
#   ~/asset-portal/app       this code + .env (settings)
#   ~/asset-portal/venv      Python packages
#   ~/asset-portal/data      database + uploaded bills   <- the irreplaceable part
#   ~/asset-portal/backups   nightly backups
#   ~/asset-portal/logs      logs
#   ~/asset-portal/run       process id file
# Jobs (start at boot, restart if stopped, backups, reminders) go in your
# crontab. Safe to run again: .env, database and bills are kept.
set -euo pipefail

URL="${1:-}"
PORT="${2:-8081}"
if [[ -z "$URL" ]]; then
  echo "Usage: bash deploy/user/install.sh https://<host>/<path> [port]"; exit 1
fi
if [[ $EUID -eq 0 ]]; then echo "Run this as your own user, not root (no sudo needed)."; exit 1; fi

[[ "$URL" == *"://"* ]] || URL="https://$URL"
SCHEME="${URL%%://*}"; REST="${URL#*://}"; HOST="${REST%%/*}"; PREFIX=""
if [[ "$REST" == */* ]]; then PREFIX="/${REST#*/}"; PREFIX="${PREFIX%/}"; fi
BASE_URL="$SCHEME://$HOST$PREFIX"

APP="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BASE="$(dirname "$APP")"
echo "Portal address : $BASE_URL/"
echo "Listening on   : http://127.0.0.1:$PORT  (the web server forwards ${PREFIX:-/} here)"
echo "Installing in  : $BASE"
echo

echo "==> Checking Python"
PY3=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then PY3="$c"; break; fi
done
if [[ -z "$PY3" ]]; then
  echo "Python 3.10 or newer is needed. Without sudo, install it with uv (no admin rights):"
  echo "    curl -LsSf https://astral.sh/uv/install.sh | sh  &&  source ~/.local/bin/env"
  echo "    uv python install 3.12"
  echo "then run this script again."
  exit 1
fi
echo "    $("$PY3" --version)"

mkdir -p "$BASE/data/media" "$BASE/backups" "$BASE/logs" "$BASE/run"
chmod 700 "$BASE/data" "$BASE/backups"

echo "==> Python packages"
if [[ ! -x "$BASE/venv/bin/python" ]]; then
  if ! "$PY3" -m venv "$BASE/venv" 2>/dev/null; then
    rm -rf "$BASE/venv"
    UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
    if [[ -x "$UV" ]]; then "$UV" venv --seed --python "$PY3" "$BASE/venv"   # --seed: include pip
    else
      echo "Python's venv module is missing (Ubuntu package python3-venv) and there's no sudo to install it."
      echo "Install uv instead (no admin rights; it makes the same environment), then run this script again:"
      echo "    curl -LsSf https://astral.sh/uv/install.sh | sh  &&  source ~/.local/bin/env"
      exit 1
    fi
  fi
fi
if [[ -x "$BASE/venv/bin/pip" ]]; then
  "$BASE/venv/bin/pip" install -q --upgrade pip
  "$BASE/venv/bin/pip" install -q -r "$APP/requirements.txt"
else
  uv pip install -q --python "$BASE/venv/bin/python" -r "$APP/requirements.txt"
fi

echo "==> Settings (.env)"
if [[ ! -f "$APP/.env" ]]; then
  SECRET=$("$BASE/venv/bin/python" -c "import secrets; print(secrets.token_urlsafe(50))")
  cat > "$APP/.env" <<ENV
SECRET_KEY=$SECRET
DEBUG=False
ALLOWED_HOSTS=$HOST,127.0.0.1,localhost
CSRF_TRUSTED_ORIGINS=https://$HOST,http://$HOST
SECURE_COOKIES=$([[ $SCHEME == https ]] && echo True || echo False)
URL_PREFIX=$PREFIX
PORTAL_BASE_URL=$BASE_URL
PORTAL_PORT=$PORT
ALLOWED_EMAIL_DOMAINS=pilani.bits-pilani.ac.in
DEPARTMENT_NAME="Department of Computer Science & Information Systems"
DEPARTMENT_SHORT=CSIS
DATABASE_PATH=$BASE/data/db.sqlite3
MEDIA_ROOT=$BASE/data/media
LOG_DIR=$BASE/logs
BACKUP_DIR=$BASE/backups
BACKUP_KEEP_DAYS=14
BEHIND_PROXY=True
# The portal serves its own CSS/JS and bills (IT's web server just forwards).
SERVE_STATIC=True
SERVE_BILLS_WITH_NGINX=False
STATIC_MANIFEST=True
SECURE_HSTS_SECONDS=0
MAX_UPLOAD_MB=50
BULK_UPLOAD_MAX_MB=10
PUBLIC_UNIT_PAGES=True

# ---- Sign in with Google (DEPLOYMENT.md, part C). Off while empty. ----
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=

# ---- Email for warranty reminders (DEPLOYMENT.md, part D). Off while EMAIL_HOST is empty. ----
EMAIL_HOST=
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=
DEFAULT_FROM_EMAIL=
WARRANTY_REMINDER_DAYS=60,30,7
WARRANTY_DIGEST_TO=

# ---- Weekly email backup (DEPLOYMENT.md, Backups). Off while empty. ----
BACKUP_EMAIL_TO=
BACKUP_EMAIL_MAX_MB=18
ENV
  chmod 600 "$APP/.env"
  echo "    created $APP/.env"
else
  echo "    keeping existing $APP/.env"
fi

echo "==> Database and static files"
cd "$APP"
"$BASE/venv/bin/python" manage.py migrate --noinput
"$BASE/venv/bin/python" manage.py collectstatic --noinput -v0
"$BASE/venv/bin/python" manage.py check --deploy --fail-level ERROR >/dev/null 2>&1 \
  || "$BASE/venv/bin/python" manage.py check --deploy --fail-level ERROR

echo "==> Scheduled jobs (your crontab)"
CTL="$APP/deploy/user/portalctl"
chmod +x "$CTL"
BLOCK="# >>> asset-portal (managed by deploy/user/install.sh) >>>
@reboot $CTL ensure
*/5 * * * * $CTL ensure
30 2 * * * $CTL backup
0 9 * * * $CTL reminders
30 7 * * 1 $CTL email-backup
*/5 * * * * $CTL pending-emails
# <<< asset-portal <<<"
OLD="$(crontab -l 2>/dev/null || true)"
if printf '%s\n%s\n' "$(printf '%s\n' "$OLD" | sed '/# >>> asset-portal/,/# <<< asset-portal/d')" "$BLOCK" | crontab - 2>/dev/null; then
  echo "    installed (crontab -l to see)"
else
  echo "    WARNING: crontab isn't allowed for $(whoami). Ask IT to allow it (or to add these lines"
  echo "    to this user's crontab), otherwise the portal won't restart after a reboot and"
  echo "    backups/reminders won't run:"
  echo "$BLOCK" | sed 's/^/      /'
fi

echo "==> Starting"
"$CTL" restart

cat <<DONE

Done. The portal is running on http://127.0.0.1:$PORT.

Next:
  1. Create the first Admin (sign in with this email):
       cd $APP && $BASE/venv/bin/python manage.py createsuperuser
  2. Ask IT to forward ${PREFIX:-/}/ on $HOST to http://127.0.0.1:$PORT
     (lines for their Nginx: deploy/user/nginx-for-it.conf).
  3. Open $BASE_URL/
Day to day: $CTL status | restart | logs | update | backup
DONE
