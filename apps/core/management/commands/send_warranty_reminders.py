"""Email warranty reminders. Run once a day (the asset-portal-reminders timer does).

    python manage.py send_warranty_reminders              # send today's reminders
    python manage.py send_warranty_reminders --dry-run    # show what would be sent, send nothing
    python manage.py send_warranty_reminders --today 2027-01-15   # pretend it's another day (testing)

For each item whose warranty ends within the largest WARRANTY_REMINDER_DAYS
stage (default 60, 30 and 7 days):

* the item's owner gets one email listing all their items that reached a new
  stage today;
* the HoD (or WARRANTY_DIGEST_TO) gets one department summary of the same items.

Each stage is sent once per item and warranty end date (recorded in
WarrantyReminder), so running it twice a day, or after the server was off for
a week, never repeats an email: a missed stage is folded into the next one.
Items whose units have all been disposed of or transferred are skipped.
"""
import datetime
from collections import defaultdict

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives, get_connection
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import Role
from apps.activity.outbox import record_sent
from apps.core.links import absolute_url
from apps.purchases.models import Asset, PurchaseItem, WarrantyReminder


class Command(BaseCommand):
    help = "Email owners (and the HoD) about warranties that are about to end."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="List what would be sent; send and record nothing.")
        parser.add_argument("--today", type=datetime.date.fromisoformat, help="Use this date as today (YYYY-MM-DD).")

    def handle(self, *args, dry_run=False, today=None, **opts):
        stages = settings.WARRANTY_REMINDER_DAYS
        if not stages:
            self.stdout.write("WARRANTY_REMINDER_DAYS is empty: reminders are off.")
            return
        if not settings.PORTAL_BASE_URL and not dry_run:
            raise CommandError("Set PORTAL_BASE_URL in .env (e.g. https://csisdata.bits-pilani.ac.in/assets) "
                               "so the emails can link to the portal.")
        if settings.EMAIL_BACKEND.endswith("console.EmailBackend") and not dry_run:
            # Not "sent" yet, so nothing is recorded and nothing is lost once SMTP is set up.
            self.stdout.write("Email isn't set up (EMAIL_HOST in .env is empty), so no reminders were sent. "
                              "Use --dry-run to see what would go out.")
            return
        today = today or timezone.localdate()

        due = self.due_items(today, stages)
        if not due:
            self.stdout.write(f"{today}: no warranty reminders due.")
            return

        by_owner = defaultdict(list)
        for row in due:
            by_owner[row["item"].purchase.owner].append(row)

        connection = None if dry_run else get_connection()
        sent_rows = []
        for owner, rows in sorted(by_owner.items(), key=lambda kv: kv[0].full_name):
            if not owner.is_active or not owner.email:
                sent_rows += [dict(r, sent_to="") for r in rows]   # summary only
                continue
            if self.send(connection, [owner.email], "warranty_owner",
                         {"person": owner, "rows": rows, "today": today}, dry_run,
                         subject=self.subject(rows)):
                sent_rows += [dict(r, sent_to=owner.email) for r in rows]

        digest_to = settings.WARRANTY_DIGEST_TO or list(
            get_user_model().objects.filter(role=Role.HOD, is_active=True).exclude(email="")
            .values_list("email", flat=True))
        if digest_to and sent_rows:
            self.send(connection, digest_to, "warranty_digest", {"rows": sent_rows, "today": today}, dry_run,
                      subject=f"Warranty summary: {len(sent_rows)} item{'s' if len(sent_rows) != 1 else ''} "
                              f"ending soon")

        if not dry_run:
            for r in sent_rows:
                WarrantyReminder.objects.get_or_create(
                    item=r["item"], warranty_end_date=r["item"].warranty_end_date, days_before=r["stage"],
                    defaults={"sent_to": r["sent_to"] or "(summary only)"})
        self.stdout.write(self.style.SUCCESS(
            f"{today}: {'would send' if dry_run else 'sent'} reminders for {len(sent_rows)} item(s) "
            f"to {len(by_owner)} owner(s){' and the summary to ' + ', '.join(digest_to) if digest_to else ''}."))

    # ------------------------------------------------------------------
    def due_items(self, today, stages):
        """Items at a stage they haven't been reminded about yet."""
        horizon = today + datetime.timedelta(days=max(stages))
        out_of_service = [Asset.Status.DISPOSED, Asset.Status.TRANSFERRED]
        items = (PurchaseItem.objects
                 .filter(warranty_end_date__gte=today, warranty_end_date__lte=horizon)
                 .annotate(n_units=Count("units"),
                           n_live=Count("units", filter=~Q(units__status__in=out_of_service)))
                 .select_related("purchase__owner", "purchase__vendor", "category")
                 .order_by("warranty_end_date", "item_name"))
        rows = []
        for item in items:
            if item.n_units and not item.n_live:
                continue
            days_left = (item.warranty_end_date - today).days
            stage = min(s for s in stages if days_left <= s)
            already = item.warranty_reminders.filter(
                warranty_end_date=item.warranty_end_date, days_before__lte=stage).exists()
            if already:
                continue
            rows.append({"item": item, "stage": stage, "days_left": days_left, "units": item.n_live or item.quantity,
                         "url": absolute_url(reverse("purchases:detail", args=[item.purchase_id]))
                         if settings.PORTAL_BASE_URL else reverse("purchases:detail", args=[item.purchase_id])})
        return rows

    @staticmethod
    def subject(rows):
        if len(rows) == 1:
            r = rows[0]
            when = "today" if r["days_left"] == 0 else f"in {r['days_left']} day{'s' if r['days_left'] != 1 else ''}"
            return f"Warranty ends {when}: {r['item'].item_name}"
        return f"Warranty ending soon on {len(rows)} items"

    def send(self, connection, to, template, context, dry_run, subject):
        context = {**context, "PORTAL_NAME": settings.PORTAL_NAME, "DEPARTMENT_SHORT": settings.DEPARTMENT_SHORT,
                   "portal_url": settings.PORTAL_BASE_URL.rstrip("/") + "/"}
        subject = f"[{settings.DEPARTMENT_SHORT} Assets] {subject}"
        if dry_run:
            self.stdout.write(f"  would email {', '.join(to)}: {subject}")
            for r in context["rows"]:
                self.stdout.write(f"      {r['item'].item_name} - ends {r['item'].warranty_end_date} "
                                  f"({r['days_left']} days, {r['stage']}-day reminder)")
            return True
        text = render_to_string(f"email/{template}.txt", context)
        html = render_to_string(f"email/{template}.html", context)
        msg = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, to, connection=connection)
        msg.attach_alternative(html, "text/html")
        try:
            msg.send()
        except Exception as exc:   # one bad address mustn't stop the rest; not recorded, so retried tomorrow
            self.stderr.write(f"Could not email {', '.join(to)}: {exc}")
            record_sent(template, subject, to, False, exc, text)
            return False
        record_sent(template, subject, to, True, text=text)
        return True
