"""Owners not in the portal yet ("not yet added" people)."""
import json
import time
from unittest import mock

from django.core import mail
from django.test import override_settings
from django.urls import reverse

from apps.accounts import google
from apps.accounts.models import Role, User
from apps.accounts.pending import name_from_email
from apps.purchases.models import Purchase
from apps.purchases.tests.test_bulk import BulkTestBase
from apps.purchases.tests.test_views import DOMAIN, ViewTestBase

NEW = f"ravi.kumar@{DOMAIN}"
LOCMEM = "django.core.mail.backends.locmem.EmailBackend"


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN])
class PendingOwnerFormTests(ViewTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = User.objects.create_user(f"admin@{DOMAIN}", "x", full_name="An Admin", role=Role.ADMIN)

    def create(self, who, **kw):
        self.client.force_login(who)
        data = self.post_data(vendor=self.dell.pk, vendor_name=self.dell.name, **kw)
        return self.client.post(reverse("purchases:create"), data)

    def test_hod_records_for_someone_not_in_portal(self):
        r = self.create(self.hod, owner="", new_owner_email="Ravi.Kumar@" + DOMAIN, new_owner_name="")
        self.assertEqual(r.status_code, 302)
        ravi = User.objects.get(email=NEW)
        self.assertTrue(ravi.pending)
        self.assertFalse(ravi.is_active)
        self.assertFalse(ravi.has_usable_password())
        self.assertIsNone(ravi.deactivated_at)
        self.assertEqual(ravi.full_name, "Ravi Kumar")
        self.assertEqual(ravi.role, Role.FACULTY)
        self.assertEqual(ravi.created_by, self.hod)
        p = Purchase.objects.get(invoice_number="INV-100")
        self.assertEqual((p.owner, p.created_by), (ravi, self.hod))

    def test_name_can_be_given(self):
        self.create(self.admin, owner="", new_owner_email=NEW, new_owner_name="Dr. Ravi K. Kumar")
        self.assertEqual(User.objects.get(email=NEW).full_name, "Dr. Ravi K. Kumar")

    def test_email_of_existing_person_uses_them(self):
        self.create(self.hod, owner="", new_owner_email=self.f1.email)
        self.assertEqual(Purchase.objects.get().owner, self.f1)
        self.assertFalse(User.objects.filter(pending=True).exists())

    def test_second_record_for_same_pending_person(self):
        self.create(self.hod, owner="", new_owner_email=NEW)
        self.create(self.hod, owner="", new_owner_email=NEW, invoice_number="INV-200")
        self.assertEqual(User.objects.filter(email=NEW).count(), 1)
        ravi = User.objects.get(email=NEW)
        self.assertEqual(ravi.purchases.count(), 2)
        # and they're in the owner list for the next record
        self.client.force_login(self.hod)
        html = self.client.get(reverse("purchases:create")).content.decode()
        self.assertIn("Ravi Kumar", html)
        self.assertIn("not yet added", html)

    def test_refused_cases(self):
        self.f2.is_active = False
        self.f2.save()
        for email, msg in ((self.f2.email, "deactivated"), ("ravi@gmail.com", ""), ("not-an-email", "")):
            r = self.create(self.hod, owner="", new_owner_email=email)
            self.assertEqual(r.status_code, 200, email)
            self.assertTrue(r.context["form"].errors.get("new_owner_email"), email)
            if msg:
                self.assertIn(msg, r.context["form"].errors["new_owner_email"][0])
        self.assertFalse(Purchase.objects.exists())

    def test_nothing_kept_when_the_form_has_other_errors(self):
        r = self.create(self.hod, owner="", new_owner_email=NEW, invoice_number="")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.filter(email=NEW).exists())

    def test_owner_or_email_needed(self):
        r = self.create(self.hod, owner="")
        self.assertIn("owner", r.context["form"].errors)

    def test_faculty_cannot(self):
        self.create(self.f1, new_owner_email=NEW)
        self.assertFalse(User.objects.filter(email=NEW).exists())
        self.assertEqual(Purchase.objects.get().owner, self.f1)


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN], GOOGLE_CLIENT_ID="cid.apps.googleusercontent.com",
                   GOOGLE_CLIENT_SECRET="", GOOGLE_HOSTED_DOMAINS=[], GOOGLE_REQUIRE_WORKSPACE=True)
class PendingSignInTests(ViewTestBase):
    def setUp(self):
        from apps.accounts.pending import resolve_owner
        self.ravi, _ = resolve_owner(NEW, created_by=self.hod)

    def test_password_sign_in_refused_with_clear_message(self):
        r = self.client.post(reverse("accounts:login"), {"username": NEW, "password": "anything-at-all"})
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertContains(r, "haven&#x27;t been added to the portal yet")

    def test_google_sign_in_refused(self):
        self.client.get(reverse("accounts:login"))
        nonce = self.client.session[google.BUTTON_KEY]["nonce"]
        claims = {"iss": "https://accounts.google.com", "aud": "cid.apps.googleusercontent.com",
                  "exp": int(time.time()) + 300, "email": NEW, "email_verified": True, "hd": DOMAIN, "nonce": nonce}
        with mock.patch.object(google, "verify_button_token", return_value=claims):
            r = self.client.post(reverse("accounts:google_token"), data=json.dumps({"credential": "t"}),
                                 content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("hasn't been added", r.json()["error"])
        self.assertNotIn("_auth_user_id", self.client.session)


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN])
class AddPendingToPortalTests(ViewTestBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = User.objects.create_user(f"admin@{DOMAIN}", "x", full_name="An Admin", role=Role.ADMIN)

    def setUp(self):
        from apps.accounts.pending import resolve_owner
        self.ravi, _ = resolve_owner(NEW, created_by=self.hod)
        self.p = self.make_purchase(self.ravi, "R-1")

    def test_people_page_tab(self):
        self.client.force_login(self.hod)
        r = self.client.get(reverse("administration:people"), {"status": "pending"})
        self.assertContains(r, "Ravi Kumar")
        self.assertContains(r, "Not yet added")
        r = self.client.get(reverse("administration:people"))          # Active tab
        self.assertNotContains(r, "Ravi Kumar")
        r = self.client.get(reverse("administration:people"), {"status": "inactive"})   # Deactivated tab
        self.assertNotContains(r, "Ravi Kumar")

    def test_only_admin_adds(self):
        self.client.force_login(self.hod)
        self.assertEqual(self.client.post(reverse("administration:person_add_pending", args=[self.ravi.pk]),
                                          {"role": "FACULTY"}).status_code, 403)
        self.client.force_login(self.admin)
        r = self.client.post(reverse("administration:person_add_pending", args=[self.ravi.pk]), {"role": "FACULTY"})
        self.assertContains(r, "1 record already theirs")
        self.ravi.refresh_from_db()
        self.assertTrue(self.ravi.is_active)
        self.assertFalse(self.ravi.pending)
        self.assertTrue(self.ravi.must_change_password)
        self.assertTrue(self.ravi.has_usable_password())
        password = r.context["credentials"][0][1]
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": NEW, "password": password})
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.ravi.pk)

    def test_add_person_with_that_email_becomes_them(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("administration:person_add"),
                             {"full_name": "Ravi Kumar", "email": NEW, "username": "", "role": "FACULTY",
                              "employee_id": "", "designation": "", "phone": ""})
        self.assertEqual(r.status_code, 200, r.context.get("form") and r.context["form"].errors)
        self.assertEqual(User.objects.filter(email=NEW).count(), 1)
        self.ravi.refresh_from_db()
        self.assertTrue(self.ravi.is_active and not self.ravi.pending)
        self.assertEqual(self.p.__class__.objects.get(pk=self.p.pk).owner, self.ravi)

    def test_add_many_with_that_email_becomes_them(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("administration:people_bulk_add"), {"lines": f"Ravi Kumar, {NEW}, HoD"})
        self.ravi.refresh_from_db()
        self.assertTrue(self.ravi.is_active and not self.ravi.pending)
        self.assertEqual(self.ravi.role, Role.HOD)
        self.assertEqual(User.objects.filter(email=NEW).count(), 1)

    def test_deactivate_button_refused_for_pending(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("administration:person_toggle", args=[self.ravi.pk]))
        self.ravi.refresh_from_db()
        self.assertTrue(self.ravi.pending)

    def test_name_from_email(self):
        self.assertEqual(name_from_email("leela.nair@x"), "Leela Nair")
        self.assertEqual(name_from_email("f2020_123@x"), "F2020 123")


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN], EMAIL_BACKEND=LOCMEM, EMAIL_SEND_IN_BACKGROUND=False,
                   ITEM_ADDED_NOTIFY_TO=[], PORTAL_BASE_URL="https://csisdata.bits-pilani.ac.in/inventory")
class PendingEmailTests(ViewTestBase):
    def test_pending_owner_not_emailed_recorder_told(self):
        admin = User.objects.create_user(f"admin@{DOMAIN}", "x", full_name="An Admin", role=Role.ADMIN)
        self.client.force_login(self.hod)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("purchases:create"), self.post_data(
                vendor=self.dell.pk, vendor_name=self.dell.name, owner="", new_owner_email=NEW))
        recipients = [a for m in mail.outbox for a in m.to]
        self.assertNotIn(NEW, recipients)
        hod_mail = next(m for m in mail.outbox if self.hod.email in m.to)
        self.assertIn(f"Dear {self.hod.full_name}", hod_mail.body)
        self.assertIn("for Ravi Kumar", hod_mail.body)
        self.assertIn("isn't in the portal yet", hod_mail.body)
        notice = next(m for m in mail.outbox if admin.email in m.to)
        self.assertIn("Not in the portal yet: Ravi Kumar", notice.body)


@override_settings(ALLOWED_EMAIL_DOMAINS=["pilani.bits-pilani.ac.in"])
class PendingBulkTests(BulkTestBase):
    def test_bulk_owner_email_not_in_portal(self):
        email = "new.person@pilani.bits-pilani.ac.in"
        r = self.upload(self.hod, [self.row(owner=email, owner_name="New Person")])
        self.assertContains(r, "in the portal yet")
        self.assertContains(r, "New Person")
        self.assertFalse(User.objects.filter(email=email).exists())     # preview keeps nothing
        self.client.post(reverse("purchases:bulk_confirm"))
        u = User.objects.get(email=email)
        self.assertTrue(u.pending)
        self.assertEqual(u.full_name, "New Person")
        self.assertEqual(Purchase.objects.get().owner, u)

    def test_bulk_unknown_username_still_an_error(self):
        r = self.upload(self.hod, [self.row(owner="nobody")])
        self.assertContains(r, "use their BITS email")
