"""v1.2.0: item acknowledgement emails, the outbox, sign-in records, the Activity page."""
import json
import time
from unittest import mock

from django.contrib.sessions.models import Session
from django.core import mail
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts import google
from apps.accounts.models import Role, User
from apps.activity import outbox
from apps.activity.models import OutgoingEmail, SignInEvent
from apps.activity.notifications import notify_items_added
from apps.purchases.models import Purchase, PurchaseItem
from apps.purchases.tests.test_bulk import BulkTestBase
from apps.purchases.tests.test_views import DOMAIN, ViewTestBase

LOCMEM = "django.core.mail.backends.locmem.EmailBackend"
PASSWORD = "Correct-horse-42"


def _to(m):
    return sorted(a.lower() for a in m.to)


@override_settings(EMAIL_BACKEND=LOCMEM, EMAIL_SEND_IN_BACKGROUND=False, ITEM_ADDED_EMAILS=True,
                   ITEM_ADDED_NOTIFY_TO=[], PORTAL_BASE_URL="https://csisdata.bits-pilani.ac.in/inventory")
class ItemAddedEmailTests(ViewTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = User.objects.create_user(f"admin@{DOMAIN}", "x", full_name="An Admin", role=Role.ADMIN)

    def create(self, user, **kw):
        self.client.force_login(user)
        kw.setdefault("vendor", self.dell.pk)
        kw.setdefault("vendor_name", self.dell.name)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("purchases:create"), self.post_data(**kw))

    def test_new_record_emails_owner_and_hod_admin(self):
        r = self.create(self.f1, items=2)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 2)
        owner, notice = mail.outbox
        self.assertEqual(_to(owner), [self.f1.email])
        self.assertIn("Recorded: 2 items on INV-100", owner.subject)
        self.assertIn("Logitech K0", owner.body)
        self.assertIn("Logitech K1", owner.body)
        self.assertIn("https://csisdata.bits-pilani.ac.in/inventory/purchases/", owner.body)
        self.assertEqual(_to(notice), sorted([self.hod.email, self.admin.email]))
        self.assertIn("Faculty One added 2 items", notice.subject)
        self.assertTrue(owner.alternatives and "Logitech K0" in owner.alternatives[0][0])
        self.assertEqual(OutgoingEmail.objects.filter(state="SENT").count(), 2)

    def test_hod_adding_doesnt_get_two_emails(self):
        self.create(self.hod, owner=self.hod.pk)
        hod_mails = [m for m in mail.outbox if self.hod.email in m.to]
        self.assertEqual(len(hod_mails), 1)
        self.assertEqual(_to(mail.outbox[-1]), [self.admin.email])   # the notice goes to the Admin only

    def test_add_items_and_rows_added_in_edit(self):
        p = self.make_purchase(self.f1, "A-1")
        self.client.force_login(self.f1)
        data = {"items-TOTAL_FORMS": "1", "items-INITIAL_FORMS": "0", "items-MIN_NUM_FORMS": "1",
                "items-MAX_NUM_FORMS": "1000", **self.item_data(0, item_name="Extra mouse")}
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("purchases:add_items", args=[p.pk]), data)
        self.assertIn("Extra mouse", mail.outbox[0].body)
        mail.outbox.clear()

        # editing without adding rows sends nothing
        existing = list(p.items.order_by("id"))
        data = self.post_data(items=len(existing), initial=len(existing), invoice_number="A-1",
                              vendor=self.dell.pk, vendor_name=self.dell.name)
        for i, it in enumerate(existing):
            data.update(self.item_data(i, item_name=it.item_name, quantity=it.quantity))
            data[f"items-{i}-id"] = it.pk
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("purchases:edit", args=[p.pk]), data)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(mail.outbox, [])

        # adding a row while editing does
        n = len(existing)
        data["items-TOTAL_FORMS"] = str(n + 1)
        data.update(self.item_data(n, item_name="Added while editing"))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("purchases:edit", args=[p.pk]), data)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("Added while editing", mail.outbox[0].body)
        self.assertNotIn("Extra mouse", mail.outbox[0].body)

    def test_someone_else_adding_for_owner(self):
        items = [self.make_purchase(self.f2, "B-1").items.first()]
        with self.captureOnCommitCallbacks(execute=True):
            notify_items_added(items, self.admin)
        owner = mail.outbox[0]
        self.assertEqual(_to(owner), sorted([self.f2.email, self.admin.email]))
        self.assertIn("An Admin recorded", owner.body)
        self.assertEqual(_to(mail.outbox[1]), [self.hod.email])

    @override_settings(ITEM_ADDED_NOTIFY_TO=["office@" + DOMAIN])
    def test_notice_address_can_be_set(self):
        self.create(self.f1)
        self.assertEqual(_to(mail.outbox[-1]), ["office@" + DOMAIN])

    @override_settings(ITEM_ADDED_EMAILS=False)
    def test_can_be_switched_off(self):
        self.create(self.f1)
        self.assertEqual(mail.outbox, [])

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.console.EmailBackend")
    def test_email_off_records_skipped(self):
        self.create(self.f1)
        self.assertEqual(set(OutgoingEmail.objects.values_list("state", flat=True)), {"SKIPPED"})

    def test_failed_send_is_retried_by_the_command(self):
        from django.core.management import call_command
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("SMTP down")):
            self.create(self.f1)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(set(OutgoingEmail.objects.values_list("state", flat=True)), {"FAILED"})
        self.assertIn("SMTP down", OutgoingEmail.objects.first().last_error)
        call_command("send_pending_emails", verbosity=0)
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(set(OutgoingEmail.objects.values_list("state", flat=True)), {"SENT"})
        call_command("send_pending_emails", verbosity=0)      # nothing sent twice
        self.assertEqual(len(mail.outbox), 2)

    def test_nothing_queued_when_save_fails(self):
        self.client.force_login(self.f1)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("purchases:create"), self.post_data(invoice_number="", vendor=self.dell.pk,
                                                                         vendor_name=self.dell.name))
        self.assertEqual(OutgoingEmail.objects.count(), 0)


@override_settings(EMAIL_BACKEND=LOCMEM, EMAIL_SEND_IN_BACKGROUND=False, ITEM_ADDED_NOTIFY_TO=[],
                   PORTAL_BASE_URL="https://csisdata.bits-pilani.ac.in/inventory")
class BulkEmailTests(BulkTestBase):
    def test_bulk_upload_one_email_per_owner_and_one_notice(self):
        self.upload(self.hod, [self.row(owner="f1"), self.row(owner="f1", invoice_number="INV-2"),
                               self.row(owner="f2", invoice_number="INV-3")])
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("purchases:bulk_confirm"))
        self.assertEqual(Purchase.objects.count(), 3)
        by_first = {m.to[0]: m for m in mail.outbox}
        self.assertEqual(len(mail.outbox), 2)           # f1 (cc the HoD who uploaded), f2 (cc HoD); HoD told already
        self.assertIn("on 2 records", by_first[self.f1.email].subject)
        self.assertIn("bulk upload", by_first[self.f1.email].body)
        self.assertIn(self.hod.email, by_first[self.f2.email].to)


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN])
class SignInRecordTests(ViewTestBase):
    def setUp(self):
        self.u = User.objects.create_user(f"ravi@{DOMAIN}", PASSWORD, full_name="Ravi")

    def login(self, password=PASSWORD, who=None):
        return self.client.post(reverse("accounts:login"), {"username": who or self.u.email, "password": password},
                                REMOTE_ADDR="10.1.2.3", HTTP_USER_AGENT="Mozilla/5.0 (Windows NT 10.0) Chrome/120 Safari/537")

    def test_success_failure_and_sign_out(self):
        self.login("wrong-password")
        self.login()
        self.client.post(reverse("accounts:logout"))
        kinds = list(SignInEvent.objects.order_by("id").values_list("kind", flat=True))
        self.assertEqual(kinds, ["FAIL", "IN", "OUT"])
        e = SignInEvent.objects.get(kind="IN")
        self.assertEqual((e.user, e.method, e.ip_address, e.device), (self.u, "password", "10.1.2.3", "Chrome on Windows"))
        self.assertEqual(SignInEvent.objects.get(kind="FAIL").user, self.u)

    def test_unknown_username_is_recorded(self):
        self.login(who="nobody")
        e = SignInEvent.objects.get()
        self.assertEqual((e.kind, e.user, e.username), ("FAIL", None, "nobody"))

    def test_lockout_is_recorded(self):
        for _ in range(6):
            self.login("wrong")
        self.assertTrue(SignInEvent.objects.filter(kind="LOCK", user=self.u).exists())

    @override_settings(GOOGLE_CLIENT_ID="cid.apps.googleusercontent.com", GOOGLE_CLIENT_SECRET="",
                       GOOGLE_HOSTED_DOMAINS=[], GOOGLE_REQUIRE_WORKSPACE=True)
    def test_google_sign_in_is_marked(self):
        self.client.get(reverse("accounts:login"))
        nonce = self.client.session[google.BUTTON_KEY]["nonce"]
        claims = {"iss": "https://accounts.google.com", "aud": "cid.apps.googleusercontent.com",
                  "exp": int(time.time()) + 300, "email": self.u.email, "email_verified": True,
                  "hd": DOMAIN, "nonce": nonce}
        with mock.patch.object(google, "verify_button_token", return_value=claims):
            self.client.post(reverse("accounts:google_token"), data=json.dumps({"credential": "t"}),
                             content_type="application/json")
        self.assertEqual(SignInEvent.objects.get(kind="IN").method, "google")


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN])
class ActivityPageTests(ViewTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = User.objects.create_user(f"admin@{DOMAIN}", PASSWORD, full_name="An Admin", role=Role.ADMIN)

    def test_only_admins(self):
        for who, code in ((self.f1, 403), (self.hod, 403), (self.admin, 200)):
            self.client.force_login(who)
            for name in ("changes", "signins", "sessions", "emails"):
                self.assertEqual(self.client.get(reverse(f"activity:{name}")).status_code, code, (who, name))

    def test_sidebar_link_for_admin_only(self):
        self.client.force_login(self.admin)
        self.assertIn(reverse("activity:changes"), self.client.get(reverse("core:home")).content.decode())
        self.client.force_login(self.hod)
        self.assertNotIn(reverse("activity:changes"), self.client.get(reverse("core:home")).content.decode())

    def test_changes_lists_additions_and_edits_with_fields(self):
        self.client.force_login(self.f1)
        self.client.post(reverse("purchases:create"), self.post_data(vendor=self.dell.pk, vendor_name=self.dell.name))
        p = Purchase.objects.get(invoice_number="INV-100")
        p.remarks = "Checked"
        p.save()
        self.client.force_login(self.admin)
        html = self.client.get(reverse("activity:changes")).content.decode()
        self.assertIn("INV-100", html)
        self.assertIn("Logitech K0", html)
        self.assertIn("Faculty One", html)
        self.assertIn("Remarks", html)
        # filters
        html = self.client.get(reverse("activity:changes"), {"kind": "item"}).content.decode()
        self.assertIn("Logitech K0", html)
        self.assertNotIn(">INV-100<", html)
        html = self.client.get(reverse("activity:changes"), {"person": self.f2.pk}).content.decode()
        self.assertNotIn("Logitech K0", html)
        # csv
        r = self.client.get(reverse("activity:changes"), {"format": "csv"})
        self.assertEqual(r["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("Logitech K0", r.content.decode("utf-8-sig"))

    def test_changes_paging(self):
        for i in range(60):
            self.make_purchase(self.f1, f"P-{i}")
        self.client.force_login(self.admin)
        r = self.client.get(reverse("activity:changes"))
        self.assertEqual(len(r.context["rows"]), 50)
        older = self.client.get(reverse("activity:changes"), {"before": r.context["next_before"]})
        self.assertTrue(older.context["rows"])
        self.assertLess(older.context["rows"][0]["when"], r.context["rows"][-1]["when"])

    def test_signins_tab_and_csv(self):
        SignInEvent.objects.create(kind="IN", method="password", user=self.f1, username=self.f1.email,
                                   ip_address="10.0.0.9")
        self.client.force_login(self.admin)
        html = self.client.get(reverse("activity:signins")).content.decode()
        self.assertIn("10.0.0.9", html)
        r = self.client.get(reverse("activity:signins"), {"format": "csv"})
        self.assertIn("10.0.0.9", r.content.decode("utf-8-sig"))

    def test_signed_in_now_and_sign_out(self):
        other = Client()
        other.post(reverse("accounts:login"), {"username": self.f2.email, "password": "x"})
        self.f2.set_password(PASSWORD)
        self.f2.save()
        other.post(reverse("accounts:login"), {"username": self.f2.email, "password": PASSWORD})
        self.client.force_login(self.admin)
        r = self.client.get(reverse("activity:sessions"))
        keys = [row["key"] for row in r.context["rows"] if row["user"] == self.f2]
        self.assertEqual(len(keys), 1)
        self.client.post(reverse("activity:session_end", args=[keys[0]]))
        self.assertFalse(Session.objects.filter(session_key=keys[0]).exists())
        self.assertEqual(other.get(reverse("core:home")).status_code, 302)   # signed out over there
        self.assertTrue(SignInEvent.objects.filter(user=self.f2, kind="OUT", note__contains="An Admin").exists())
        # can't end your own session here
        mine = self.client.session.session_key
        self.client.post(reverse("activity:session_end", args=[mine]))
        self.assertTrue(Session.objects.filter(session_key=mine).exists())

    @override_settings(EMAIL_BACKEND=LOCMEM, EMAIL_SEND_IN_BACKGROUND=False)
    def test_emails_tab_and_retry(self):
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("down")):
            with self.captureOnCommitCallbacks(execute=True):
                outbox.queue("items_added", "Hello", [self.f1.email], "body")
        row = OutgoingEmail.objects.get()
        self.assertEqual(row.state, "FAILED")
        self.client.force_login(self.admin)
        html = self.client.get(reverse("activity:emails")).content.decode()
        self.assertIn("Hello", html)
        self.assertIn("Send again", html)
        self.client.post(reverse("activity:email_retry", args=[row.pk]))
        row.refresh_from_db()
        self.assertEqual(row.state, "SENT")
        self.assertEqual(len(mail.outbox), 1)


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN])
class QuietHistoryTests(ViewTestBase):
    def test_signing_in_adds_no_person_history(self):
        u = User.objects.create_user(f"q@{DOMAIN}", PASSWORD, full_name="Quiet")
        before = u.history.count()
        self.client.post(reverse("accounts:login"), {"username": u.email, "password": PASSWORD})
        self.assertEqual(u.history.count(), before)
        u.full_name = "Quieter"
        u.save()
        self.assertEqual(u.history.count(), before + 1)    # real edits are still recorded

    def test_empty_edits_hidden_on_changes_tab(self):
        admin = User.objects.create_user(f"a2@{DOMAIN}", "x", full_name="Admin Two", role=Role.ADMIN)
        p = self.make_purchase(self.f1, "Q-1")
        p.save()                                            # nothing really changed
        self.client.force_login(admin)
        rows = self.client.get(reverse("activity:changes"), {"kind": "purchase"}).context["rows"]
        self.assertEqual([r["action"] for r in rows], ["+"])
