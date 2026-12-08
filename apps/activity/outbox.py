"""Emails sent in the background, with retries (OutgoingEmail).

queue() stores the email and, once the surrounding database transaction has
committed, tries to send it on a background thread, so saving a form never
waits for Gmail. Anything that couldn't be sent (mail server down, network)
is retried by `manage.py send_pending_emails`, which the scheduler runs every
5 minutes, for up to EMAIL_RETRY_HOURS (48). Every email stays listed on the
Activity page with its state.
"""
import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import close_old_connections, transaction
from django.db.models import F, Q
from django.utils import timezone

from .models import OutgoingEmail

log = logging.getLogger("apps.activity")
CLAIM_TIMEOUT = timedelta(minutes=10)   # a send that started this long ago is assumed dead


def email_enabled() -> bool:
    return not settings.EMAIL_BACKEND.endswith("console.EmailBackend")


def _clean(addresses):
    seen, out = set(), []
    for a in addresses:
        a = (a or "").strip()
        if a and "@" in a and a.lower() not in seen:
            seen.add(a.lower())
            out.append(a)
    return out


def queue(kind, subject, to, text, html=""):
    """Store an email and send it after the current transaction commits."""
    to = _clean(to)
    if not to:
        return None
    State = OutgoingEmail.State
    row = OutgoingEmail.objects.create(
        kind=kind, subject=subject[:300], to=", ".join(to), body_text=text, body_html=html,
        state=State.PENDING if email_enabled() else State.SKIPPED,
        last_error="" if email_enabled() else "Email isn't set up (EMAIL_HOST in .env is empty).",
    )
    if row.state == State.PENDING:
        transaction.on_commit(lambda: _kick([row.pk]))
    return row


def _kick(ids):
    if getattr(settings, "EMAIL_SEND_IN_BACKGROUND", True):
        threading.Thread(target=_send_in_thread, args=(ids,), daemon=True, name="outbox").start()
    else:
        send_pending(ids)


def _send_in_thread(ids):
    try:
        send_pending(ids)
    except Exception:
        log.exception("Background email send failed")
    finally:
        close_old_connections()


def record_sent(kind, subject, to, ok, error="", text=""):
    """Note an email sent directly (warranty reminders, backups) for the Activity page."""
    try:
        OutgoingEmail.objects.create(
            kind=kind, subject=subject[:300], to=", ".join(_clean(to)), body_text=text,
            state=OutgoingEmail.State.SENT if ok else OutgoingEmail.State.FAILED, attempts=1,
            last_error=str(error)[:1000], sent_at=timezone.now() if ok else None)
    except Exception:
        log.exception("Couldn't record a sent email")


def send_pending(ids=None, limit=50, any_age=False):
    """Send waiting (and earlier failed) emails. Returns (sent, failed)."""
    now = timezone.now()
    State = OutgoingEmail.State
    free = Q(claimed_at__isnull=True) | Q(claimed_at__lt=now - CLAIM_TIMEOUT)
    qs = OutgoingEmail.objects.filter(free, state__in=[State.PENDING, State.FAILED])
    if not any_age:
        qs = qs.filter(created_at__gte=now - timedelta(hours=getattr(settings, "EMAIL_RETRY_HOURS", 48)))
    if ids is not None:
        qs = qs.filter(pk__in=ids)
    rows = list(qs.order_by("created_at", "id")[:limit])
    if not rows:
        return 0, 0
    sent = failed = 0
    connection = get_connection()
    for row in rows:
        # Claim it, so a second sender (thread or scheduler) skips it.
        if not OutgoingEmail.objects.filter(free, pk=row.pk).update(claimed_at=timezone.now()):
            continue
        msg = EmailMultiAlternatives(row.subject, row.body_text, settings.DEFAULT_FROM_EMAIL, row.recipients,
                                     connection=connection)
        if row.body_html:
            msg.attach_alternative(row.body_html, "text/html")
        try:
            msg.send()
        except Exception as exc:
            failed += 1
            OutgoingEmail.objects.filter(pk=row.pk).update(
                state=State.FAILED, attempts=F("attempts") + 1, claimed_at=None, last_error=str(exc)[:1000])
            log.warning("Email %s to %s failed: %s", row.pk, row.to, exc)
        else:
            sent += 1
            OutgoingEmail.objects.filter(pk=row.pk).update(
                state=State.SENT, attempts=F("attempts") + 1, claimed_at=None, last_error="", sent_at=timezone.now())
    try:
        connection.close()
    except Exception:
        pass
    return sent, failed
