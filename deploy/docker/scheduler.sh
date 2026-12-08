#!/bin/sh
# The container's clock for scheduled jobs (instead of systemd timers).
# Times are in TZ (Asia/Kolkata). Each can be set in .env (or as a container
# environment variable):
#   BACKUP_AT          nightly full backup (database + bills)         02:30
#   REMINDERS_AT       warranty reminder emails                       09:00
#   EMAIL_BACKUP_AT    email backup (Excel + database copy)           07:30
#   EMAIL_BACKUP_DAY   which days: daily, or 1-7 (1 = Monday), or a   1
#                      list like 1,4
# Every 5 minutes it also retries emails that couldn't be sent at once.
# A job missed while the container was stopped is not caught up; the next
# run covers it (reminders never send twice).
ENV_FILE="${ENV_FILE:-/app/.env}"

# A setting from the environment, else from .env, else the default.
conf() {
  eval "v=\${$1:-}"
  if [ -z "$v" ] && [ -f "$ENV_FILE" ]; then
    v=$(grep -m1 "^$1=" "$ENV_FILE" | cut -d= -f2- | tr -d "\"'" | sed 's/[[:space:]]*$//')
  fi
  [ -n "$v" ] && echo "$v" || echo "$2"
}
BACKUP_AT=$(conf BACKUP_AT 02:30)
REMINDERS_AT=$(conf REMINDERS_AT 09:00)
EMAIL_BACKUP_AT=$(conf EMAIL_BACKUP_AT 07:30)
EMAIL_BACKUP_DAY=$(conf EMAIL_BACKUP_DAY 1)

email_backup_today() {
  case "$EMAIL_BACKUP_DAY" in
    daily|"*"|1-7) return 0 ;;
  esac
  case ",$(echo "$EMAIL_BACKUP_DAY" | tr -d ' ')," in
    *",$(date +%u),"*) return 0 ;;
  esac
  return 1
}

run() {
  echo "$(date '+%F %T') running: $*"
  python manage.py "$@" || echo "$(date '+%F %T') FAILED: $*"
}

echo "Scheduler started ($(date '+%F %T %Z')): backup $BACKUP_AT, reminders $REMINDERS_AT, email backup $EMAIL_BACKUP_AT on days: $EMAIL_BACKUP_DAY"
last=""
while true; do
  now=$(date +%H:%M)
  stamp="$(date +%F) $now"
  if [ "$stamp" != "$last" ]; then
    last="$stamp"
    [ "$now" = "$BACKUP_AT" ] && run portal_backup
    [ "$now" = "$REMINDERS_AT" ] && run send_warranty_reminders
    [ "$now" = "$EMAIL_BACKUP_AT" ] && email_backup_today && run email_backup
    # every 5 minutes: emails that couldn't be sent straight away (quiet when idle)
    case "$now" in *0|*5) python manage.py send_pending_emails ;; esac
  fi
  sleep 20
done
