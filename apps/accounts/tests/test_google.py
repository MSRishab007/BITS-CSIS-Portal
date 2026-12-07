"""Sign in with Google: the portal side of the OpenID Connect flow.
Google itself is replaced by a fake token endpoint (exchange_code)."""
import base64
import json
import time
import urllib.parse
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts import google
from apps.accounts.models import User

DOMAIN = "pilani.bits-pilani.ac.in"
CLIENT = "12345-test.apps.googleusercontent.com"


def id_token(**claims):
    body = {"iss": "https://accounts.google.com", "aud": CLIENT, "exp": int(time.time()) + 300,
            "email_verified": True, "hd": DOMAIN, **claims}
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{enc({'alg': 'RS256'})}.{enc(body)}.sig"


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN], GOOGLE_CLIENT_ID=CLIENT, GOOGLE_CLIENT_SECRET="s3cret",
                   GOOGLE_HOSTED_DOMAINS=[], GOOGLE_REQUIRE_WORKSPACE=True, PORTAL_BASE_URL="")
class GoogleSignInTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(f"ravi.kumar@{DOMAIN}", "Correct-horse-42", full_name="Ravi Kumar")

    def start(self, next_url=None):
        r = self.client.get(reverse("accounts:google") + (f"?next={next_url}" if next_url else ""))
        self.assertEqual(r.status_code, 302)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(r["Location"]).query))
        return q

    def finish(self, q, email=f"ravi.kumar@{DOMAIN}", **claims):
        token = id_token(email=email, nonce=q["nonce"], **claims)
        with mock.patch.object(google, "exchange_code", return_value={"id_token": token}) as ex:
            r = self.client.get(reverse("accounts:google_callback"), {"state": q["state"], "code": "abc"})
        return r, ex

    def error_text(self, r):
        return self.client.get(r["Location"]).content.decode()

    def test_redirects_to_google_with_pkce_and_domain_hint(self):
        q = self.start()
        self.assertEqual(q["client_id"], CLIENT)
        self.assertEqual(q["hd"], DOMAIN)
        self.assertEqual(q["code_challenge_method"], "S256")
        self.assertTrue(q["redirect_uri"].endswith("/accounts/google/callback/"))

    def test_existing_user_signs_in(self):
        q = self.start(next_url="/purchases/")
        r, ex = self.finish(q)
        self.assertRedirects(r, "/purchases/", fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.user.pk)
        code, redirect_uri, verifier = ex.call_args.args
        self.assertEqual((code, redirect_uri), ("abc", q["redirect_uri"]))

    def test_email_case_doesnt_matter(self):
        r, _ = self.finish(self.start(), email=f"Ravi.Kumar@{DOMAIN.upper()}", hd=DOMAIN)
        self.assertIn("_auth_user_id", self.client.session)

    def test_unknown_person_is_refused(self):
        r, _ = self.finish(self.start(), email=f"stranger@{DOMAIN}")
        self.assertRedirects(r, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertIn("no portal account", self.error_text(r))

    def test_inactive_user_is_refused(self):
        self.user.is_active = False
        self.user.save()
        self.finish(self.start())
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_other_domain_is_refused(self):
        User.objects.filter(pk=self.user.pk).update(email="ravi@gmail.com")
        r, _ = self.finish(self.start(), email="ravi@gmail.com", hd=None)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertIn("choose your BITS account", self.error_text(r))

    def test_personal_google_account_with_bits_address_is_refused(self):
        r, _ = self.finish(self.start(), hd=None)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_bad_claims_are_refused(self):
        for bad in ({"aud": "someone-else"}, {"iss": "https://evil.example"}, {"exp": 1},
                    {"email_verified": False}, {"nonce": "replayed"}):
            q = self.start()
            token = id_token(email=f"ravi.kumar@{DOMAIN}", **{"nonce": q["nonce"], **bad})
            with mock.patch.object(google, "exchange_code", return_value={"id_token": token}):
                self.client.get(reverse("accounts:google_callback"), {"state": q["state"], "code": "abc"})
            self.assertNotIn("_auth_user_id", self.client.session, bad)

    def test_state_must_match_and_is_single_use(self):
        q = self.start()
        with mock.patch.object(google, "exchange_code") as ex:
            self.client.get(reverse("accounts:google_callback"), {"state": "forged", "code": "abc"})
        ex.assert_not_called()
        r, ex = self.finish(q)   # the flow was used up by the forged attempt
        ex.assert_not_called()
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_cancel_on_google_page(self):
        self.start()
        r = self.client.get(reverse("accounts:google_callback"), {"error": "access_denied"})
        self.assertIn("cancelled", self.error_text(r))

    def test_next_cannot_leave_the_site(self):
        r, _ = self.finish(self.start(next_url="https://evil.example/"))
        self.assertRedirects(r, reverse("core:home"), fetch_redirect_response=False)

    def test_google_sign_in_skips_forced_password_change(self):
        self.user.must_change_password = True
        self.user.save()
        self.finish(self.start())
        self.assertEqual(self.client.get(reverse("core:home")).status_code, 200)

    def test_login_page_shows_real_button(self):
        html = self.client.get(reverse("accounts:login")).content.decode()
        self.assertIn(reverse("accounts:google"), html)
        self.assertNotIn("coming soon", html)


@override_settings(GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET="")
class GoogleSignInOffTests(TestCase):
    def test_off_without_credentials(self):
        self.assertEqual(self.client.get(reverse("accounts:google")).status_code, 404)
        self.assertEqual(self.client.get(reverse("accounts:google_callback")).status_code, 404)
        self.assertIn("coming soon", self.client.get(reverse("accounts:login")).content.decode())


@override_settings(PORTAL_BASE_URL="https://csisdata.bits-pilani.ac.in/assets", URL_PREFIX="/assets")
class AbsoluteUrlTests(TestCase):
    def test_prefix_not_doubled(self):
        from apps.core.links import absolute_url
        self.assertEqual(absolute_url("/assets/u/AB12/"), "https://csisdata.bits-pilani.ac.in/assets/u/AB12/")
        self.assertEqual(absolute_url("/assets/accounts/google/callback/"),
                         "https://csisdata.bits-pilani.ac.in/assets/accounts/google/callback/")
