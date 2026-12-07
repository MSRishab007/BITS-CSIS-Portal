"""Running under a sub-path (URL_PREFIX=/assets), as on csisdata.bits-pilani.ac.in."""
from django.test import TestCase, override_settings
from django.urls import set_script_prefix

from apps.accounts.models import User

DOMAIN = "pilani.bits-pilani.ac.in"


@override_settings(FORCE_SCRIPT_NAME="/assets", URL_PREFIX="/assets", ALLOWED_EMAIL_DOMAINS=[DOMAIN],
                   STATIC_URL="static/",  # Django caches STATIC_URL with the prefix of its first use
                   SESSION_COOKIE_PATH="/assets/", CSRF_COOKIE_PATH="/assets/")
class SubPathTests(TestCase):
    # Gunicorn's WSGI handler applies FORCE_SCRIPT_NAME per request; the test
    # client doesn't, so set the prefix the same way here.
    def setUp(self):
        set_script_prefix("/assets/")

    def tearDown(self):
        set_script_prefix("/")

    def test_redirects_links_and_static_carry_the_prefix(self):
        r = self.client.get("/")
        self.assertEqual(r["Location"], "/assets/accounts/login/?next=/assets/")
        html = self.client.get("/accounts/login/").content.decode()
        self.assertIn('href="/assets/static/css/', html)
        self.assertIn('href="/assets/scan/"', html)
        self.assertNotIn('href="/static/', html)
        self.assertEqual(self.client.cookies["csrftoken"]["path"], "/assets/")

    def test_signed_in_pages_and_active_link(self):
        u = User.objects.create_user(f"ravi@{DOMAIN}", "Correct-horse-42", full_name="Ravi")
        self.client.force_login(u)
        html = self.client.get("/purchases/").content.decode()
        self.assertIn('href="/assets/purchases/new/"', html)
        self.assertIn('class="nav-link active" href="/assets/purchases/"', html)
        # The Asset register lives at /assets/assets/; it must not light up on every page.
        self.assertIn('class="nav-link " href="/assets/assets/"', html)

    def test_forced_password_change_inside_prefix(self):
        u = User.objects.create_user(f"new@{DOMAIN}", "Correct-horse-42", full_name="New", must_change_password=True)
        self.client.force_login(u)
        self.assertEqual(self.client.get("/purchases/")["Location"], "/assets/accounts/password/change/")
        self.assertEqual(self.client.get("/accounts/password/change/").status_code, 200)
