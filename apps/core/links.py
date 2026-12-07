"""Absolute links for things that leave the browser: QR labels, emails and
the Google sign-in return address."""
from django.conf import settings


def absolute_url(path: str, request=None) -> str:
    """`path` comes from reverse(), so it already includes URL_PREFIX
    (e.g. /assets/u/AB12/). PORTAL_BASE_URL, when set, wins: labels printed and
    emails sent from anywhere point at the real site. Without it, the current
    request supplies the host."""
    base = (getattr(settings, "PORTAL_BASE_URL", "") or "").rstrip("/")
    if not base:
        if request is None:
            raise ValueError("Set PORTAL_BASE_URL in .env so the portal can write full links.")
        return request.build_absolute_uri(path)
    prefix = getattr(settings, "URL_PREFIX", "")
    if prefix and base.endswith(prefix) and path.startswith(prefix + "/"):
        path = path[len(prefix):]          # the base already ends in /assets: don't repeat it
    return f"{base}{path}"
