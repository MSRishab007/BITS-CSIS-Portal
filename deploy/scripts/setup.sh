#!/usr/bin/env bash
# First-time setup on Ubuntu 22.04 / 24.04. Run from the cloned repository,
# giving the address people will open:
#
#   sudo bash deploy/scripts/setup.sh https://csisdata.bits-pilani.ac.in/assets
#
# * With a path (/assets): the portal is added to the EXISTING Nginx site for
#   that host name. Other sites and applications on the server are not
#   touched; you add one `include` line to that site (the script tells you
#   where). See DEPLOYMENT.md, part A.
# * Without a path (https://assets.example.ac.in or an IP address): the portal
#   gets a server block of its own.
#
# Safe to run again: existing .env, database and bills are kept.
set -euo pipefail

URL="${1:-}"
if [[ -z "$URL" ]]; then echo "Usage: sudo bash deploy/scripts/setup.sh https://<host>[/<path>]"; exit 1; fi
if [[ $EUID -ne 0 ]]; then echo "Please run with sudo."; exit 1; fi

# Split https://host/path into its parts.
[[ "$URL" == *"://"* ]] || URL="http://$URL"
SCHEME="${URL%%://*}"
REST="${URL#*://}"
HOST="${REST%%/*}"
PREFIX=""
if [[ "$REST" == */* ]]; then PREFIX="/${REST#*/}"; PREFIX="${PREFIX%/}"; fi
BASE_URL="$SCHEME://$HOST$PREFIX"
echo "Portal address: $BASE_URL/   (host $HOST, path '${PREFIX:-/}')"

BASE=/srv/asset-portal
APP=$BASE/app
SRC="$(cd "$(dirname "$0")/../.." && pwd)"

echo "==> Packages"
apt-get update -q
apt-get install -y -q python3 python3-venv python3-dev nginx git

echo "==> User and folders"
id portal >/dev/null 2>&1 || useradd --system --home "$BASE" --shell /usr/sbin/nologin portal
mkdir -p "$BASE"/{data/media,logs,backups}
if [[ "$SRC" != "$APP" ]]; then
  if [[ -e "$APP" ]]; then echo "$APP already exists; run this script from inside it instead."; exit 1; fi
  cp -a "$SRC" "$APP"
fi
chown -R portal:portal "$BASE"
# Nginx (www-data) must read static files and bills, nothing else.
chmod 750 "$BASE" "$BASE/data" "$BASE/backups" "$BASE/logs"
usermod -aG portal www-data

echo "==> Python environment"
sudo -u portal python3 -m venv "$BASE/venv"
sudo -u portal "$BASE/venv/bin/pip" install -q --upgrade pip
sudo -u portal "$BASE/venv/bin/pip" install -q -r "$APP/requirements.txt"

echo "==> Settings (.env)"
if [[ ! -f "$APP/.env" ]]; then
  SECRET=$("$BASE/venv/bin/python" -c "import secrets; print(secrets.token_urlsafe(50))")
  cat > "$APP/.env" <<ENV
SECRET_KEY=$SECRET
DEBUG=False
ALLOWED_HOSTS=$HOST
CSRF_TRUSTED_ORIGINS=https://$HOST,http://$HOST
SECURE_COOKIES=$([[ $SCHEME == https ]] && echo True || echo False)
URL_PREFIX=$PREFIX
PORTAL_BASE_URL=$BASE_URL
ALLOWED_EMAIL_DOMAINS=pilani.bits-pilani.ac.in
DEPARTMENT_NAME="Department of Computer Science & Information Systems"
DEPARTMENT_SHORT=CSIS
DATABASE_PATH=$BASE/data/db.sqlite3
MEDIA_ROOT=$BASE/data/media
LOG_DIR=$BASE/logs
BACKUP_DIR=$BASE/backups
BACKUP_KEEP_DAYS=14
BEHIND_PROXY=True
SERVE_BILLS_WITH_NGINX=True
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
  chown portal:portal "$APP/.env"; chmod 600 "$APP/.env"
  echo "    created $APP/.env"
else
  echo "    keeping existing $APP/.env"
fi

echo "==> Database and static files"
cd "$APP"
sudo -u portal "$BASE/venv/bin/python" manage.py migrate --noinput
sudo -u portal "$BASE/venv/bin/python" manage.py collectstatic --noinput -v0
sudo -u portal "$BASE/venv/bin/python" manage.py check --deploy || true

echo "==> Services"
cp deploy/systemd/*.service deploy/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now asset-portal asset-portal-backup.timer asset-portal-reminders.timer asset-portal-email-backup.timer asset-portal-outbox.timer

echo "==> Nginx"
if [[ -n "$PREFIX" ]]; then
  # Add to the existing site for $HOST; don't touch anything else.
  cp deploy/nginx/asset-portal-upstream.conf /etc/nginx/conf.d/asset-portal-upstream.conf
  mkdir -p /etc/nginx/snippets
  sed "s#/assets#$PREFIX#g" deploy/nginx/asset-portal-locations.conf > /etc/nginx/snippets/asset-portal-locations.conf
  if grep -rqs "asset-portal-locations.conf" /etc/nginx/sites-enabled /etc/nginx/conf.d; then
    nginx -t && systemctl reload nginx
    INCLUDE_DONE=yes
  else
    SITE=$(grep -rls "server_name[^;]*\b$HOST\b" /etc/nginx/sites-enabled /etc/nginx/conf.d 2>/dev/null | head -1 || true)
    nginx -t
    INCLUDE_DONE=no
  fi
else
  sed "s/assets.example.bits-pilani.ac.in/$HOST/" deploy/nginx/asset-portal.conf > /etc/nginx/sites-available/asset-portal.conf
  ln -sf /etc/nginx/sites-available/asset-portal.conf /etc/nginx/sites-enabled/asset-portal.conf
  nginx -t
  systemctl reload nginx
  INCLUDE_DONE=yes
fi

echo
echo "Done. Next:"
step=1
if [[ "$INCLUDE_DONE" == no ]]; then
  echo "  $step. Add this line inside the  server { ... }  block for $HOST (the one with 'listen 443'):"
  echo "         include snippets/asset-portal-locations.conf;"
  echo "     ${SITE:+It is probably in: $SITE}"
  echo "     then:  sudo nginx -t && sudo systemctl reload nginx"
  step=$((step+1))
fi
echo "  $step. Create the first Admin (sign in with this email):"
echo "         cd $APP && sudo -u portal $BASE/venv/bin/python manage.py createsuperuser"
step=$((step+1))
echo "  $step. Open $BASE_URL/ and sign in."
[[ -z "$PREFIX" ]] && echo "  $((step+1)). Set up HTTPS (DEPLOYMENT.md)."
echo "  Optional: Google sign-in and warranty emails - DEPLOYMENT.md, parts C and D."
