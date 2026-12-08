"""Record sign-ins, sign-outs, failed attempts and lock-outs (SignInEvent)."""
import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from .models import SignInEvent

log = logging.getLogger("apps.activity")
SESSION_SIGNED_IN = "activity_signed_in"   # when this session signed in (shown under "Signed in now")


def client_ip(request):
    if request is None:
        return None
    # REMOTE_ADDR is the proxy's address behind Nginx; the first X-Forwarded-For
    # entry is the browser (Nginx sets it: $proxy_add_x_forwarded_for).
    from django.conf import settings
    if getattr(settings, "BEHIND_PROXY", False):
        fwd = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if fwd:
            return fwd.split(",")[0].strip() or None
    return request.META.get("REMOTE_ADDR") or None


def _record(kind, request, user=None, username="", method=""):
    try:
        SignInEvent.objects.create(
            kind=kind, method=method, user=user if user is not None and user.pk else None,
            username=(username or (user.email if user is not None else ""))[:254],
            ip_address=client_ip(request),
            user_agent=(request.META.get("HTTP_USER_AGENT", "") if request is not None else "")[:300],
        )
    except Exception:   # never let logging break a sign-in
        log.exception("Couldn't record a sign-in event")


@receiver(user_logged_in)
def on_signed_in(sender, request, user, **kwargs):
    method = getattr(request, "signin_method", None) or SignInEvent.Method.PASSWORD
    _record(SignInEvent.Kind.SIGNED_IN, request, user, method=method)
    if request is not None and hasattr(request, "session"):
        from django.utils import timezone
        request.session[SESSION_SIGNED_IN] = {
            "at": timezone.now().isoformat(), "ip": client_ip(request), "method": method,
            "ua": request.META.get("HTTP_USER_AGENT", "")[:300],
        }


@receiver(user_logged_out)
def on_signed_out(sender, request, user, **kwargs):
    if user is not None:
        _record(SignInEvent.Kind.SIGNED_OUT, request, user)


@receiver(user_login_failed)
def on_failed(sender, credentials, request=None, **kwargs):
    typed = ((credentials or {}).get("username") or "").strip()
    user = None
    if typed:
        from apps.accounts.backends import find_user
        try:
            user = find_user(typed)
        except Exception:
            user = None
    _record(SignInEvent.Kind.FAILED, request, user, username=typed, method=SignInEvent.Method.PASSWORD)


try:   # django-axes: someone was locked out after too many wrong passwords
    from axes.signals import user_locked_out

    @receiver(user_locked_out)
    def on_locked(sender, request, username=None, ip_address=None, **kwargs):
        User = get_user_model()
        user = User.objects.filter(email__iexact=username or "").first() if username else None
        _record(SignInEvent.Kind.LOCKED, request, user, username=username or "", method=SignInEvent.Method.PASSWORD)
except ImportError:   # pragma: no cover
    pass
