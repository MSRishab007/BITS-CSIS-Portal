"""Send emails still waiting in the outbox (retries failed ones), then remove
old activity records. Run every 5 minutes by the scheduler.

    python manage.py send_pending_emails
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.activity import outbox
from apps.activity.models import OutgoingEmail, SignInEvent


class Command(BaseCommand):
    help = "Send waiting emails (with retries) and prune old activity records."

    def handle(self, *args, **opts):
        sent, failed = outbox.send_pending() if outbox.email_enabled() else (0, 0)
        cutoff = timezone.now() - timedelta(days=settings.ACTIVITY_KEEP_DAYS)
        old_signins, _ = SignInEvent.objects.filter(created_at__lt=cutoff).delete()
        old_mail, _ = OutgoingEmail.objects.filter(created_at__lt=cutoff).delete()
        if sent or failed or old_signins or old_mail or opts.get("verbosity", 1) > 1:
            self.stdout.write(f"emails sent {sent}, failed {failed}; removed {old_signins} old sign-in "
                              f"records, {old_mail} old email records")
