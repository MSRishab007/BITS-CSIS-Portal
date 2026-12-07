#!/bin/sh
# The container's clock for scheduled jobs (instead of systemd timers).
# Times are in TZ (Asia/Kolkata) and can be changed in .env.
#   BACKUP_AT        nightly full backup (database + bills)      02:30
#   REMINDERS_AT     warranty reminder emails                    09:00
#   EMAIL_BACKUP_AT  weekly email backup, on EMAIL_BACKUP_DAY    07:30, 1 (= Monday; 7 = Sunday)
# A job missed while the container was stopped is not caught up; the next
# run covers it (reminders never send twice).
BACKUP_AT="${BACKUP_AT:-02:30}"
REMINDERS_AT="${REMINDERS_AT:-09:00}"
EMAIL_BACKUP_AT="${EMAIL_BACKUP_AT:-07:30}"
EMAIL_BACKUP_DAY="${EMAIL_BACKUP_DAY:-1}"

run() {
  echo "$(date '+%F %T') running: $*"
  python manage.py "$@" || echo "$(date '+%F %T') FAILED: $*"
}

echo "Scheduler started ($(date '+%F %T %Z')): backup $BACKUP_AT, reminders $REMINDERS_AT, email backup day $EMAIL_BACKUP_DAY at $EMAIL_BACKUP_AT"
last=""
while true; do
  now=$(date +%H:%M)
  stamp="$(date +%F) $now"
  if [ "$stamp" != "$last" ]; then
    last="$stamp"
    [ "$now" = "$BACKUP_AT" ] && run portal_backup
    [ "$now" = "$REMINDERS_AT" ] && run send_warranty_reminders
    [ "$now" = "$EMAIL_BACKUP_AT" ] && [ "$(date +%u)" = "$EMAIL_BACKUP_DAY" ] && run email_backup
  fi
  sleep 20
done
