"""Unit pages, the unit log (repairs, handovers, moves…), QR labels and the theme switch."""
import datetime

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from apps.purchases.models import Asset, UnitEvent

from .test_units import UnitTestBase

PDF = b"%PDF-1.4\n%test\n"


class UnitPageTests(UnitTestBase):
    def setUp(self):
        self.item = self.make_item(quantity=2, serials=["8DX3LP3", "7DX3LP3"])
        self.unit = self.item.units.order_by("id").first()
        self.client.force_login(self.f1)

    def test_unit_page_shows_details_qr_and_origin(self):
        r = self.client.get(reverse("assets:unit", args=[self.unit.pk]))
        self.assertContains(r, f"U-{self.unit.pk:05d}")
        self.assertContains(r, "8DX3LP3")
        self.assertContains(r, '<svg class="qr"')
        self.assertContains(r, "Purchased · INV-1")
        self.assertContains(r, "Unit 1 of 2")

    def test_short_link_from_label(self):
        r = self.client.get(f"/u/{self.unit.pk}/")
        self.assertRedirects(r, reverse("assets:unit", args=[self.unit.pk]))
        self.client.logout()
        r = self.client.get(f"/u/{self.unit.pk}/")
        self.assertIn("/accounts/login/", r["Location"])          # sign in first, then the unit

    def test_others_units_are_hidden_and_read_only(self):
        other = self.make_item(owner=self.f2, quantity=1, invoice="X-9").units.get()
        self.assertEqual(self.client.get(reverse("assets:unit", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("assets:verify", args=[other.pk])).status_code, 404)
        self.client.force_login(self.hod)
        self.assertEqual(self.client.get(reverse("assets:unit", args=[other.pk])).status_code, 200)

    def log(self, **data):
        data.setdefault("date", timezone.localdate().isoformat())
        return self.client.post(reverse("assets:log", args=[self.unit.pk]), data)

    def test_repair_marks_under_repair_and_closing_marks_working(self):
        r = self.log(kind="REPAIR", summary="PSU failed", service_by="Dell", reference="SR-1", cost="")
        self.assertRedirects(r, reverse("assets:unit", args=[self.unit.pk]))
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.condition, Asset.Condition.REPAIR)
        event = UnitEvent.objects.get()
        self.assertTrue(event.is_open_repair)
        page = self.client.get(reverse("assets:unit", args=[self.unit.pk]))
        self.assertContains(page, "Under repair since")
        self.assertNotContains(page, "Condition Working → Under repair")   # shown under the event, not twice

        r = self.client.post(reverse("assets:event_close", args=[event.pk]), {
            "resolved_on": timezone.localdate().isoformat(), "outcome": "FIXED", "cost": "1500",
            "service_by": "Dell", "reference": "SR-1", "details": "PSU replaced"})
        self.assertRedirects(r, reverse("assets:unit", args=[self.unit.pk]))
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.condition, Asset.Condition.WORKING)
        page = self.client.get(reverse("assets:unit", args=[self.unit.pk]))
        self.assertContains(page, "Repair · Fixed")
        self.assertContains(page, "₹1,500.00")

    def test_not_repairable_marks_not_working(self):
        self.log(kind="REPAIR", summary="Board dead")
        event = UnitEvent.objects.get()
        self.client.post(reverse("assets:event_close", args=[event.pk]), {
            "resolved_on": timezone.localdate().isoformat(), "outcome": "NOT_REPAIRABLE"})
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.condition, Asset.Condition.NOT_WORKING)

    def test_handover_move_transfer_disposal_update_the_unit(self):
        self.unit.administered_by = "CSIS Technical Staff"
        self.unit.save()
        self.log(kind="HANDOVER", from_person="CSIS Technical Staff", to_person="Dr. Kabir Malhotra",
                 reference="CSIS/OO/114")
        self.log(kind="MOVE", to_venue_name="ADAPT Lab", to_rack="Rack 2", to_position="U14")
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.administered_by, "Dr. Kabir Malhotra")
        self.assertEqual(self.unit.location, "ADAPT Lab · Rack 2 · U14")
        page = self.client.get(reverse("assets:unit", args=[self.unit.pk]))
        self.assertContains(page, "Handed over to Dr. Kabir Malhotra")
        self.assertContains(page, "CSIS/OO/114")
        self.log(kind="TRANSFER", to_person="EEE department")
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.status, Asset.Status.TRANSFERRED)
        self.log(kind="DISPOSAL", summary="Written off", reference="WO/2026/7")
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.status, Asset.Status.DISPOSED)

    def test_validation(self):
        r = self.log(kind="HANDOVER", to_person="")
        self.assertContains(r, "Say who it went to.")
        r = self.log(kind="MOVE")
        self.assertContains(r, "Give the new venue, rack or position.")
        r = self.log(kind="NOTE", date=(timezone.localdate() + datetime.timedelta(days=2)).isoformat(), summary="x")
        self.assertContains(r, "can&#x27;t be in the future")
        self.assertFalse(UnitEvent.objects.exists())

    def test_fields_of_other_kinds_are_ignored(self):
        self.log(kind="NOTE", summary="Fan cleaned", to_person="Someone", to_rack="R9")
        event = UnitEvent.objects.get()
        self.assertEqual((event.to_person, event.to_rack), ("", ""))
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.rack, "")

    def test_one_tap_verify(self):
        r = self.client.post(reverse("assets:verify", args=[self.unit.pk]), {"condition": "NOT_WORKING"})
        self.assertRedirects(r, reverse("assets:unit", args=[self.unit.pk]))
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.last_verified_on, timezone.localdate())
        self.assertEqual(self.unit.condition, Asset.Condition.NOT_WORKING)

    @override_settings(MEDIA_ROOT="/tmp/portal-test-media")
    def test_attachment_is_private(self):
        r = self.client.post(reverse("assets:log", args=[self.unit.pk]), {
            "kind": "NOTE", "date": timezone.localdate().isoformat(), "summary": "Service report",
            "attachment": SimpleUploadedFile("report.pdf", PDF, content_type="application/pdf")})
        self.assertEqual(r.status_code, 302)
        event = UnitEvent.objects.get()
        url = reverse("assets:event_file", args=[event.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.force_login(self.f2)
        self.assertEqual(self.client.get(url).status_code, 404)


class LabelTests(UnitTestBase):
    def setUp(self):
        self.item = self.make_item(quantity=3, serials=["A1", "A2", "A3"])
        self.client.force_login(self.f1)

    def test_labels_for_an_item_and_start_position(self):
        r = self.client.get(reverse("assets:labels"), {"item": self.item.pk, "start": 5})
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertEqual(html.count('class="label"'), 3)
        self.assertEqual(html.count('class="label empty"'), 4)       # positions 1–4 left blank on a used sheet
        for unit in self.item.units.all():
            self.assertIn(f"U-{unit.pk:05d}", html)

    @override_settings(PORTAL_BASE_URL="https://assets.example.edu")
    def test_qr_points_at_the_portal_address(self):
        unit = self.item.units.first()
        from apps.purchases.unit_views import unit_url
        self.assertEqual(unit_url(None, unit), f"https://assets.example.edu/u/{unit.public_token}/")

    def test_labels_from_register_filters_and_layouts(self):
        r = self.client.get(reverse("assets:labels"), {"q": "A2", "layout": "l7159"})
        self.assertContains(r, "24 per sheet")
        self.assertEqual(r.content.decode().count('class="label"'), 1)

    def test_nothing_to_label(self):
        self.assertEqual(self.client.get(reverse("assets:labels"), {"q": "nope"}).status_code, 404)


class ThemeTests(UnitTestBase):
    def test_theme_is_set_before_paint_and_switch_is_present(self):
        r = self.client.get(reverse("accounts:login"))
        html = r.content.decode()
        self.assertIn('document.documentElement.dataset.theme = t', html)
        self.assertLess(html.index("dataset.theme"), html.index("css/app.css"))   # before the stylesheet
        self.assertIn("theme-toggle-corner", html)
        self.client.force_login(self.f1)
        self.assertContains(self.client.get(reverse("core:home")), 'role="switch"')


class PublicCardAndScannerTests(UnitTestBase):
    """Scanning a label: anyone sees the basic card; the full record stays private."""

    def setUp(self):
        self.item = self.make_item(quantity=1, serials=["8DX3LP3"])
        self.unit = self.item.units.get()
        self.unit.ip_address = "172.24.16.134"
        self.unit.hostname = "secret-node"
        self.unit.save()
        self.url = f"/u/{self.unit.public_token}/"

    def test_codes_are_random_unique_and_never_plain_numbers(self):
        other = self.make_item(quantity=3, invoice="X-2").units.all()
        tokens = {self.unit.public_token, *(u.public_token for u in other)}
        self.assertEqual(len(tokens), 4)
        for t in tokens:
            self.assertEqual(len(t), 10)
            self.assertFalse(t.isdigit())

    def test_visitor_sees_the_basic_card_only(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        for text in ("8DX3LP3", f"U-{self.unit.pk:05d}", "Sign in for the full record", self.item.item_name):
            self.assertContains(r, text)
        for secret in ("172.24.16.134", "secret-node", "INV-1", str(self.item.amount)):
            self.assertNotContains(r, secret)

    def test_owner_and_hod_go_straight_to_the_full_page(self):
        for user in (self.f1, self.hod):
            self.client.force_login(user)
            self.assertRedirects(self.client.get(self.url), reverse("assets:unit", args=[self.unit.pk]))
        r = self.client.get(self.url + "?view=public")          # preview what visitors see
        self.assertContains(r, "This is what anyone who scans the label sees")

    def test_other_faculty_see_the_card_not_the_record(self):
        self.client.force_login(self.f2)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "belongs to another faculty member")
        self.assertNotContains(r, "172.24.16.134")

    @override_settings(PUBLIC_UNIT_PAGES=False)
    def test_public_cards_can_be_switched_off(self):
        self.assertIn("/accounts/login/", self.client.get(self.url)["Location"])
        r = self.client.get(reverse("scan_lookup"), {"code": self.url})
        self.assertEqual(r.status_code, 403)

    def test_unknown_code_is_a_404(self):
        self.assertEqual(self.client.get("/u/zzzzzzzzzz/").status_code, 404)

    def test_scan_page_is_open_to_visitors(self):
        r = self.client.get(reverse("scan"))
        self.assertContains(r, 'x-data="scanner"')
        self.assertContains(r, "jsQR-1.4.0.min.js")
        self.assertContains(self.client.get(reverse("accounts:login")), reverse("scan"))

    def test_lookup_by_label_address(self):
        r = self.client.get(reverse("scan_lookup"), {"code": f"https://assets.example.edu{self.url}"})
        data = r.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["url"], "")                        # visitor: no link to the full record
        self.assertIn("8DX3LP3", data["html"])
        self.assertNotIn("172.24.16.134", data["html"])
        self.client.force_login(self.f1)
        data = self.client.get(reverse("scan_lookup"), {"code": self.unit.public_token}).json()
        self.assertEqual(data["url"], reverse("assets:unit", args=[self.unit.pk]))
        self.assertIn("Open full record", data["html"])

    def test_lookup_by_unit_number_needs_sign_in_and_access(self):
        code = f"U-{self.unit.pk:05d}"
        r = self.client.get(reverse("scan_lookup"), {"code": code})
        self.assertEqual(r.status_code, 404)
        self.assertIn("Sign in", r.json()["message"])
        self.client.force_login(self.f2)
        self.assertEqual(self.client.get(reverse("scan_lookup"), {"code": code}).status_code, 404)
        self.client.force_login(self.f1)
        self.assertTrue(self.client.get(reverse("scan_lookup"), {"code": code}).json()["ok"])
        self.assertTrue(self.client.get(reverse("scan_lookup"), {"code": f"/u/{self.unit.pk}/"}).json()["ok"])

    def test_other_codes_are_rejected(self):
        r = self.client.get(reverse("scan_lookup"), {"code": "https://example.com/hello"})
        self.assertEqual(r.status_code, 404)
        self.assertIn("isn't a CSIS unit label", r.json()["message"])

    def test_labels_encode_the_public_address(self):
        self.client.force_login(self.f1)
        r = self.client.get(reverse("assets:labels"), {"q": "8DX3LP3"})
        self.assertEqual(r.status_code, 200)


class UnitGridAccessibilityTests(UnitTestBase):
    def test_grid_cells_are_named(self):
        item = self.make_item(quantity=2)
        self.client.force_login(self.f1)
        r = self.client.get(reverse("purchases:units", args=[item.purchase.pk, item.pk]))
        self.assertContains(r, 'aria-label="IP address, unit 2"')


class LabelSheetBackTests(UnitTestBase):
    def test_label_sheet_has_the_back_button_and_a_sensible_parent(self):
        item = self.make_item(quantity=2)
        unit = item.units.order_by("id").first()
        self.client.force_login(self.f1)
        r = self.client.get(reverse("assets:labels"), {"unit": unit.pk})
        self.assertContains(r, "data-back")
        self.assertContains(r, "js/back.js")
        self.assertContains(r, f'href="{reverse("assets:unit", args=[unit.pk])}"')
        self.assertContains(r, f"Back to U-{unit.pk:05d}")
        r = self.client.get(reverse("assets:labels"), {"item": item.pk})
        self.assertContains(r, f'href="{reverse("purchases:detail", args=[item.purchase.pk])}"')
