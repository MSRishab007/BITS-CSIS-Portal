"""Sign in with Google (BITS Google Workspace accounts).

Two ways, chosen by the settings:

A. Google's sign-in button (only GOOGLE_CLIENT_ID set; what the csisdata
   OAuth client is set up for). Google's own button on the sign-in page gets a
   signed ID token in the browser and the page POSTs it to
   /accounts/google/token/. The token's signature is checked against Google's
   public keys (google-auth), then the same rules as below apply. Google Cloud
   needs the site under "Authorised JavaScript origins"
   (https://csisdata.bits-pilani.ac.in); no secret, no redirect URI.

B. Redirect flow (GOOGLE_CLIENT_SECRET also set): the OpenID Connect
   "authorization code" flow with PKCE:

  1. /accounts/google/            -> redirect to Google with a random state,
                                     nonce and PKCE challenge kept in the session
  2. Google asks the person to pick their BITS account
  3. /accounts/google/callback/   -> exchange the code for an ID token
                                     (server to server, with the client secret),
                                     check it, sign the matching user in

Google sign-in never creates accounts. The verified email must belong to an
existing, active portal user, so the Admin still decides who gets in, and the
role (Faculty/HoD/Admin) comes from the portal as before.

The ID token comes straight from Google's token endpoint over HTTPS,
authenticated with our client secret, so (as the OpenID Connect spec and
Google's documentation allow) its signature doesn't need checking again; its
issuer, audience, expiry, nonce and email claims are all checked.

Turned on by GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env (DEPLOYMENT.md).
"""
import base64
import hashlib
import json
import logging
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, resolve_url
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from apps.core.links import absolute_url

log = logging.getLogger("apps.accounts")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
SESSION_KEY = "google_oauth"
BUTTON_KEY = "google_button"
FLOW_MAX_AGE = 10 * 60          # seconds the person has to finish on Google's page

# Used by login.html and the help page.
FAILED = "Google sign-in didn't work. Please try again, or sign in with your password."


class GoogleSignInError(Exception):
    """Shown to the person on the sign-in page."""


def enabled() -> bool:
    return bool(settings.GOOGLE_CLIENT_ID)


def mode() -> str:
    """"redirect" (with a client secret) or "button" (client ID only)."""
    if not enabled():
        return ""
    return "redirect" if settings.GOOGLE_CLIENT_SECRET else "button"


def button_nonce(request) -> str:
    """Nonce for Google's button, kept in the session; each token is usable once."""
    nonce = secrets.token_urlsafe(24)
    request.session[BUTTON_KEY] = {"nonce": nonce, "at": int(time.time())}
    return nonce


def verify_button_token(credential: str) -> dict:
    """Check the ID token's signature, issuer, audience and expiry with Google's
    public keys. Separate function so tests can replace it."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        return id_token.verify_oauth2_token(credential, google_requests.Request(), settings.GOOGLE_CLIENT_ID,
                                            clock_skew_in_seconds=30)
    except ValueError as exc:        # bad signature, wrong audience, expired, malformed
        log.info("Google ID token refused: %s", exc)
        raise GoogleSignInError(FAILED) from exc
    except Exception as exc:         # couldn't fetch Google's keys
        log.warning("Google ID token check failed: %s", exc)
        raise GoogleSignInError("The portal couldn't reach Google just now. "
                                "Please try again, or sign in with your password.") from exc


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _redirect_uri(request) -> str:
    return absolute_url(reverse("accounts:google_callback"), request)


def _safe_next(request, url):
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
        return url
    return resolve_url(settings.LOGIN_REDIRECT_URL)


@require_GET
def google_start(request):
    if mode() != "redirect":
        raise Http404
    state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    request.session[SESSION_KEY] = {
        "state": state, "nonce": nonce, "verifier": verifier, "at": int(time.time()),
        "next": _safe_next(request, request.GET.get("next")),
    }
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": _redirect_uri(request),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    domains = settings.GOOGLE_HOSTED_DOMAINS or settings.ALLOWED_EMAIL_DOMAINS
    if len(domains) == 1:
        params["hd"] = domains[0]   # only a hint for Google's account chooser; checked again below
    return redirect(f"{AUTH_URL}?{urllib.parse.urlencode(params)}")


def exchange_code(code: str, redirect_uri: str, verifier: str) -> dict:
    """POST the code to Google's token endpoint; returns its JSON answer.
    Separate function so tests can replace it."""
    body = urllib.parse.urlencode({
        "code": code,
        "client_id": settings.GOOGLE_CLIENT_ID,
        "client_secret": settings.GOOGLE_CLIENT_SECRET,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    }).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:300]
        log.warning("Google token exchange refused (%s): %s", exc.code, detail)
        raise GoogleSignInError(FAILED) from exc
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        log.warning("Google token exchange failed: %s", exc)
        raise GoogleSignInError("The portal couldn't reach Google just now. "
                                "Please try again, or sign in with your password.") from exc


def decode_id_token(id_token: str) -> dict:
    try:
        payload = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as exc:
        raise GoogleSignInError(FAILED) from exc


def check_claims(claims: dict, nonce: str) -> str:
    """Return the verified, lower-cased email, or raise GoogleSignInError."""
    if claims.get("iss") not in ISSUERS or claims.get("aud") != settings.GOOGLE_CLIENT_ID:
        raise GoogleSignInError(FAILED)
    if int(claims.get("exp", 0)) < time.time() or claims.get("nonce") != nonce:
        raise GoogleSignInError(FAILED)
    email = (claims.get("email") or "").strip().lower()
    if not email or claims.get("email_verified") not in (True, "true"):
        raise GoogleSignInError("Google didn't confirm an email address for that account.")

    domain = email.rsplit("@", 1)[-1]
    allowed = settings.ALLOWED_EMAIL_DOMAINS
    if allowed and domain not in allowed:
        raise GoogleSignInError(f"Please choose your BITS account ({', '.join('@' + d for d in allowed)}), "
                                f"not {email}.")
    # `hd` is present only for Google Workspace (institute-managed) accounts.
    # Requiring it stops a personal Google account that was merely registered
    # with a BITS address from getting in.
    hosted = settings.GOOGLE_HOSTED_DOMAINS
    hd = (claims.get("hd") or "").lower()
    if settings.GOOGLE_REQUIRE_WORKSPACE and not hd:
        raise GoogleSignInError(f"{email} isn't a BITS Google Workspace account. "
                                "Please choose your institute account.")
    if hosted and hd not in hosted:
        raise GoogleSignInError(f"Please choose your BITS account, not {email}.")
    return email


@require_GET
def google_callback(request):
    if mode() != "redirect":
        raise Http404
    flow = request.session.pop(SESSION_KEY, None)
    login_url = reverse("accounts:login")
    try:
        if request.GET.get("error"):
            # e.g. access_denied: the person pressed Cancel on Google's page.
            raise GoogleSignInError("Google sign-in was cancelled.")
        if (not flow or not secrets.compare_digest(request.GET.get("state", ""), flow["state"])
                or time.time() - flow["at"] > FLOW_MAX_AGE):
            raise GoogleSignInError("That sign-in link has expired. Please press "
                                    "“Continue with Google” again.")
        code = request.GET.get("code")
        if not code:
            raise GoogleSignInError(FAILED)

        tokens = exchange_code(code, _redirect_uri(request), flow["verifier"])
        email = check_claims(decode_id_token(tokens.get("id_token", "")), flow["nonce"])

        user = portal_user(email)
    except GoogleSignInError as exc:
        messages.error(request, str(exc))
        return redirect(login_url)

    sign_in(request, user)
    return redirect(flow["next"])


def portal_user(email):
    """The existing, active account for a verified email; Google never creates one."""
    user = get_user_model().objects.filter(email__iexact=email).first()
    if user is not None and user.pending:
        log.info("Google sign-in refused for %s: not yet added to the portal", email)
        raise GoogleSignInError(f"{email} hasn't been added to the portal yet (records may already be "
                                "kept for you). Ask the department office to add you.")
    if user is None or not user.is_active:
        log.info("Google sign-in refused for %s: no active portal account", email)
        raise GoogleSignInError(f"There is no portal account for {email}. "
                                "Ask the department office to add you.")
    return user


def sign_in(request, user):
    request.signin_method = "google"   # recorded on the Activity page
    login(request, user, backend="apps.accounts.backends.EmailOrUsernameBackend")
    request.session["signed_in_with"] = "google"
    log.info("Google sign-in: %s", user.email)


@require_POST
def google_token(request):
    """Google's button posts the ID token here (JSON, with the CSRF header)."""
    if mode() != "button":
        raise Http404
    try:
        body = json.loads(request.body or b"{}")
    except ValueError:
        body = {}
    flow = request.session.pop(BUTTON_KEY, None)
    try:
        credential = body.get("credential") or ""
        if not credential:
            raise GoogleSignInError(FAILED)
        if not flow or time.time() - flow["at"] > 60 * 60:
            raise GoogleSignInError("The sign-in page had expired. Please try again.")
        claims = verify_button_token(credential)
        email = check_claims(claims, flow["nonce"])
        user = portal_user(email)
    except GoogleSignInError as exc:
        # A fresh nonce, so the person can simply press the button again.
        return JsonResponse({"error": str(exc), "nonce": button_nonce(request)}, status=400)
    sign_in(request, user)
    return JsonResponse({"redirect": _safe_next(request, body.get("next"))})
