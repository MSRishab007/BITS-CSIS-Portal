import datetime

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import Role, User
from apps.catalog.models import Category, FundingSource, ItemType, Vendor
from apps.purchases.models import Purchase, PurchaseItem

DOMAIN = "pilani.bits-pilani.ac.in"


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN])
class SearchAndShellTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.f1 = User.objects.create_user(f"f1@{DOMAIN}", "x", full_name="Faculty One")
        cls.f2 = User.objects.create_user(f"f2@{DOMAIN}", "x", full_name="Faculty Two")
        cls.hod = User.objects.create_user(f"hod@{DOMAIN}", "x", full_name="The HoD", role=Role.HOD)
        vendor, _ = Vendor.get_or_create_by_name("Zebronics")
        gadgets = Category.objects.get(name="Gadgets")
        for owner, inv in ((cls.f1, "ZB-1"), (cls.f2, "ZB-2")):
            p = Purchase.objects.create(owner=owner, vendor=vendor, invoice_number=inv,
                                        purchase_date=datetime.date(2026, 5, 1), bill_amount=500)
            item = PurchaseItem.objects.create(
                purchase=p, category=gadgets, item_type=ItemType.objects.get(name="Mouse"), item_name=f"Mouse {inv}",
                quantity=1, funding_source=FundingSource.objects.first())
            item.sync_units(serials=[f"SN-{inv}"])

    def search(self, user, q):
        self.client.force_login(user)
        return [(r["group"], r["label"]) for r in self.client.get(reverse("core:search"), {"q": q}).json()["results"]]

    def test_faculty_search_only_own_records(self):
        found = self.search(self.f1, "ZB")
        self.assertIn(("Invoices", "ZB-1"), found)
        self.assertNotIn(("Invoices", "ZB-2"), found)
        self.assertEqual([r for r in self.search(self.f1, "SN-ZB-2")], [])  # someone else's serial number
        self.assertNotIn("People", {g for g, _ in self.search(self.f1, "Faculty")})

    def test_hod_search_everything_and_people(self):
        found = self.search(self.hod, "ZB")
        self.assertIn(("Invoices", "ZB-2"), found)
        self.assertIn(("People", "Faculty Two"), self.search(self.hod, "faculty two"))
        self.assertIn(("Vendors", "Zebronics"), self.search(self.hod, "zebro"))

    def test_short_query_returns_nothing(self):
        self.assertEqual(self.search(self.f1, "z"), [])

    def test_shell_has_logo_and_command_menu(self):
        self.client.force_login(self.f1)
        r = self.client.get(reverse("core:home"))
        self.assertContains(r, "bits-logo-160.png")
        self.assertContains(r, 'x-data="cmdk"')
        self.assertContains(r, 'id="cmdk-pages"')
        self.assertNotContains(r, "/manage/people/")  # faculty don't get management pages

    def test_assets_are_versioned_and_toggle_is_in_sidebar(self):
        """A stale cached stylesheet must not be paired with new pages (it broke the layout once)."""
        import re
        self.client.force_login(self.hod)
        html = self.client.get(reverse("core:home")).content.decode()
        for path in ("css/app.css", "js/app.js", "js/purchase-form.js"):
            self.assertRegex(html, rf'/static/{re.escape(path)}\?v=[0-9a-f]{{8}}"')
        sidebar = html[html.index('<aside class="sidebar"'):html.index("</aside>")]
        self.assertIn("collapse-btn", sidebar)
        self.assertRegex(html, r'<svg class="i i-[a-z-]+" width="18" height="18"')   # icons have a size even without CSS

    def test_smooth_navigation_shell(self):
        self.client.force_login(self.hod)
        r = self.client.get(reverse("core:home"))
        self.assertContains(r, 'hx-boost="true" hx-target="#content" hx-select="#content"')
        self.assertContains(r, 'id="content"')
        self.assertContains(r, 'id="nav-links"')
        self.assertContains(r, "htmx-2.0.11.min.js")
        # sign-out and technical admin are normal page loads
        self.assertContains(r, 'class="inline" hx-boost="false"')

    def test_downloads_are_not_swapped_into_the_page(self):
        self.client.force_login(self.hod)
        for url in (reverse("purchases:list"), reverse("analytics:overview"), reverse("purchases:bulk_upload")):
            self.assertContains(self.client.get(url), 'hx-boost="false"', msg_prefix=url)

    def test_bits_colour_order_and_tagline(self):
        from pathlib import Path
        from django.conf import settings
        css = (Path(settings.BASE_DIR) / "static" / "css" / "app.css").read_text(encoding="utf-8")
        self.assertIn("--tri: linear-gradient(90deg, var(--bits-yellow) 0 33.33%, var(--bits-blue) 33.33% 66.66%, "
                      "var(--bits-red) 66.66% 100%)", css)
        r = self.client.get(reverse("accounts:login"))
        self.assertContains(r, "<span>innovate</span><i>·</i><span>achieve</span><i>·</i><span>lead</span>", html=False)

    def test_login_page_has_logo(self):
        r = self.client.get(reverse("accounts:login"))
        self.assertContains(r, "bits-logo-480.png")

    def test_login_page_google_placeholder(self):
        r = self.client.get(reverse("accounts:login"))
        self.assertContains(r, "Continue with Google")
        self.assertContains(r, "Google sign-in is coming soon")
        self.assertNotContains(r, "accounts.google.com")  # no real Google flow yet


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN])
class ExpiredTokenTests(TestCase):
    """A sign-in form loaded before a sign-in/out elsewhere has a stale token."""

    def setUp(self):
        from django.test import Client
        self.user = User.objects.create_user(f"tara@{DOMAIN}", "Pass-word-123", full_name="Tara Iyer")
        self.client = Client(enforce_csrf_checks=True)

    def stale_login(self):
        self.client.get(reverse("accounts:login"))  # sets the CSRF cookie
        return self.client.post(reverse("accounts:login"),
                                {"username": "tara", "password": "Pass-word-123", "csrfmiddlewaretoken": "x" * 64})

    def test_stale_login_form_redirects_back_with_explanation(self):
        r = self.stale_login()
        self.assertRedirects(r, reverse("accounts:login"), fetch_redirect_response=False)
        page = self.client.get(reverse("accounts:login"))
        self.assertContains(page, "That sign-in page had expired")
        self.assertNotContains(page, "CSRF verification failed")

    def test_stale_login_when_already_signed_in_says_who(self):
        self.client.force_login(self.user)
        r = self.stale_login()
        self.assertRedirects(r, reverse("core:home"), fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse("core:home")), "already signed in as Tara Iyer")

    def test_other_forms_get_friendly_page(self):
        self.client.force_login(self.user)
        self.client.get(reverse("core:home"))
        r = self.client.post(reverse("accounts:logout"), {"csrfmiddlewaretoken": "x" * 64})
        self.assertContains(r, "This page expired", status_code=403)

    def test_valid_login_still_works(self):
        page = self.client.get(reverse("accounts:login"))
        token = page.cookies["csrftoken"].value
        r = self.client.post(reverse("accounts:login"),
                             {"username": "tara", "password": "Pass-word-123", "csrfmiddlewaretoken": token})
        self.assertRedirects(r, reverse("core:home"))

    def test_sign_in_button_disables_on_submit(self):
        self.assertContains(self.client.get(reverse("accounts:login")), "Signing in…")


class TemplateHygieneTests(TestCase):
    def test_no_multiline_hash_comments(self):
        """Django's {# #} comments are single-line; a multi-line one is printed on the page."""
        from pathlib import Path
        from django.conf import settings
        bad = []
        for path in (Path(settings.BASE_DIR) / "templates").rglob("*.html"):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if "{#" in line and "#}" not in line[line.index("{#"):]:
                    bad.append(f"{path.name}:{n}")
        self.assertEqual(bad, [], "Use {% comment %}…{% endcomment %} for multi-line comments")


class ErrorPageAndPolishTests(TestCase):
    """Branded error pages, named unit-grid cells and animated icon parts."""

    def setUp(self):
        self.user = User.objects.create_user(f"ira.test@{DOMAIN}", "x", full_name="Ira Test")

    def test_404_and_403_are_branded(self):
        from django.test import override_settings
        with override_settings(DEBUG=False):
            r = self.client.get("/no-such-page/")
            self.assertEqual(r.status_code, 404)
            self.assertContains(r, "This page isn't here", status_code=404)
            self.assertContains(r, "data-back", status_code=404)
            self.client.force_login(self.user)
            r = self.client.get("/no-such-page/")
            self.assertContains(r, 'id="content"', status_code=404)        # inside the app shell
            r = self.client.get("/manage/people/")
            self.assertContains(r, "You don't have access", status_code=403)

    def test_500_page_needs_no_context(self):
        from django.template.loader import render_to_string
        html = render_to_string("500.html")
        self.assertIn("Something went wrong", html)

    def test_icons_have_animatable_parts(self):
        from django.template.loader import render_to_string
        self.assertIn('class="a-laser"', render_to_string("partials/icon.html", {"name": "scan"}))
        chart = render_to_string("partials/icon.html", {"name": "chart"})
        for part in ("a-b1", "a-b2", "a-b3", "a-b4"):
            self.assertIn(part, chart)


class BulkUploadAndDownloadTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(f"dl.test@{DOMAIN}", "x", full_name="Dl Test")
        self.client.force_login(self.user)

    def test_downloads_are_marked_for_the_animated_download(self):
        html = self.client.get(reverse("purchases:bulk_upload")).content.decode()
        self.assertEqual(html.count("data-download"), 2)
        self.assertIn('class="a-drop"', html)
        self.assertIn("data-download", self.client.get(reverse("purchases:list")).content.decode())

    def test_scanner_styles_do_not_reuse_the_bulk_upload_drop_zone(self):
        # The scanner's drop zone once shared the class name and covered the bulk-upload page.
        from pathlib import Path
        from django.conf import settings
        css = (Path(settings.BASE_DIR) / "static/css/app.css").read_text(encoding="utf-8")
        scanner = css[css.index("QR scanner (/scan/)"):css.index("/* Receipt */")]
        self.assertNotIn(".dropzone", scanner)
        self.assertNotIn(".seg ", scanner)


class PremiumLayerTests(TestCase):
    def test_page_does_not_stretch_past_its_edges(self):
        from pathlib import Path
        from django.conf import settings
        css = (Path(settings.BASE_DIR) / "static/css/app.css").read_text(encoding="utf-8")
        self.assertIn("html { -webkit-text-size-adjust: 100%; overscroll-behavior: none;", css)
        self.assertIn("--spring:", css)


class EntranceAnimationTests(TestCase):
    def test_page_head_animations_do_not_keep_a_transform(self):
        # 'both' would leave a transform on .actions and make fixed menus inside it open off-screen.
        from pathlib import Path
        from django.conf import settings
        css = (Path(settings.BASE_DIR) / "static/css/app.css").read_text(encoding="utf-8")
        import re
        for rule in re.findall(r"\.page-head[^{]*\{[^}]*animation:[^}]*\}", css):
            self.assertNotIn(" both", rule, rule)


class TableScrollTests(TestCase):
    def test_tables_do_not_block_page_scrolling(self):
        # A wide-table box scrolls sideways; blocking scroll chaining on both axes
        # stopped the mouse wheel from scrolling the page over any table.
        import re
        from pathlib import Path
        from django.conf import settings
        css = (Path(settings.BASE_DIR) / "static/css/app.css").read_text(encoding="utf-8")
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)   # comments aren't rules
        # Nor on the sideways axis: a touchpad swipe is slightly diagonal, and
        # overscroll-behavior-x: contain gave the whole gesture to the table.
        for name in ("table-wrap", "unit-grid-wrap", "table", "chart", "flip"):
            for rule in re.findall(r"[^{}]*\." + name + r"\b[^{}]*\{[^}]*\}", css):
                selector, body = rule.split("{", 1)
                if "overscroll-behavior" in body:
                    self.fail(f"overscroll-behavior on a table/chart box: {selector.strip()}")
        # The page itself still stops swipe-to-go-back.
        self.assertIn("html { -webkit-text-size-adjust: 100%; overscroll-behavior: none;", css)


class DashboardSpacingTests(TestCase):
    def test_dashboard_sections_are_not_glued_together(self):
        # An inline margin-top:0 on the charts row made it touch the "Needs attention" card.
        from pathlib import Path
        from django.conf import settings
        html = (Path(settings.BASE_DIR) / "templates/core/home.html").read_text(encoding="utf-8")
        self.assertNotIn('style="margin-top', html)
        css = (Path(settings.BASE_DIR) / "static/css/app.css").read_text(encoding="utf-8")
        self.assertIn(".content > .card + .viz-grid", css)
