"""Warranty reminder emails (manage.py send_warranty_reminders)."""
import datetime
import io

from django.core import mail
from django.core.management import call_command
from django.test import override_settings

from apps.purchases.models import Asset, WarrantyReminder

from .test_units import DOMAIN, UnitTestBase

TODAY = datetime.date(2027, 1, 1)
BASE = "https://csisdata.bits-pilani.ac.in/assets"


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN], PORTAL_BASE_URL=BASE, URL_PREFIX="",
                   WARRANTY_REMINDER_DAYS=[60, 30, 7], WARRANTY_DIGEST_TO=[],
                   EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class WarrantyReminderTests(UnitTestBase):
    def run_cmd(self, day=TODAY, *args):
        out = io.StringIO()
        call_command("send_warranty_reminders", "--today", day.isoformat(), *args, stdout=out, stderr=out)
        return out.getvalue()

    def ends_in(self, days, owner=None, invoice=None):
        return self.make_item(owner=owner, invoice=invoice or f"INV-{days}-{owner.pk if owner else 0}",
                              warranty_end_date=TODAY + datetime.timedelta(days=days), warranty_type="ProSupport")

    def test_owner_and_hod_get_one_email_each(self):
        self.ends_in(45)
        self.ends_in(5, invoice="INV-B")
        self.ends_in(200, invoice="INV-C")   # too far off
        self.ends_in(-3, invoice="INV-D")    # already ended
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 2)
        owner, digest = mail.outbox
        self.assertEqual(owner.to, [self.f1.email])
        self.assertIn("2 items", owner.subject)
        self.assertIn(f"{BASE}/purchases/", owner.body)
        self.assertIn("ProSupport", owner.body)
        self.assertEqual(digest.to, [self.hod.email])
        self.assertIn("Faculty One", digest.body)
        html = owner.alternatives[0][0]
        self.assertIn("5 days left", html)

    def test_each_stage_is_sent_once(self):
        item = self.ends_in(45)
        self.run_cmd()
        self.run_cmd()                                         # same day again
        self.run_cmd(TODAY + datetime.timedelta(days=5))       # still the 60-day stage
        self.assertEqual(len(mail.outbox), 2)                  # owner + summary, once
        self.run_cmd(TODAY + datetime.timedelta(days=15))      # 30 days left
        self.assertEqual(len(mail.outbox), 4)
        stages = sorted(WarrantyReminder.objects.filter(item=item).values_list("days_before", flat=True))
        self.assertEqual(stages, [30, 60])

    def test_missed_stages_are_folded_into_one(self):
        self.ends_in(3)    # server was off for the 60- and 30-day stages
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(list(WarrantyReminder.objects.values_list("days_before", flat=True)), [7])
        self.run_cmd(TODAY + datetime.timedelta(days=1))
        self.assertEqual(len(mail.outbox), 2)

    def test_extended_warranty_starts_again(self):
        item = self.ends_in(5)
        self.run_cmd()
        item.warranty_end_date = TODAY + datetime.timedelta(days=40)
        item.save()
        self.run_cmd()
        self.assertEqual(len(mail.outbox), 4)

    def test_each_owner_gets_only_their_items(self):
        self.ends_in(20, owner=self.f1)
        self.ends_in(20, owner=self.f2)
        self.run_cmd()
        to = sorted(m.to[0] for m in mail.outbox[:2])
        self.assertEqual(to, sorted([self.f1.email, self.f2.email]))
        self.assertIn("2 items", mail.outbox[2].subject)

    def test_disposed_units_are_skipped(self):
        item = self.ends_in(20)
        item.units.update(status=Asset.Status.DISPOSED)
        self.run_cmd()
        self.assertEqual(mail.outbox, [])

    def test_dry_run_sends_and_records_nothing(self):
        self.ends_in(20)
        out = self.run_cmd(TODAY, "--dry-run")
        self.assertIn("would email", out)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(WarrantyReminder.objects.exists())

    @override_settings(WARRANTY_DIGEST_TO=["office@" + DOMAIN])
    def test_digest_address_can_be_set(self):
        self.ends_in(20)
        self.run_cmd()
        self.assertEqual(mail.outbox[-1].to, ["office@" + DOMAIN])

    def test_failed_send_is_retried_next_day(self):
        self.ends_in(20)
        from unittest import mock
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("SMTP down")):
            out = self.run_cmd()
        self.assertIn("Could not email", out)
        self.assertFalse(WarrantyReminder.objects.exists())
        self.run_cmd(TODAY + datetime.timedelta(days=1))
        self.assertEqual(len(mail.outbox), 2)

    @override_settings(PORTAL_BASE_URL="")
    def test_needs_base_url(self):
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            self.run_cmd()
