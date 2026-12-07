from django.conf import settings
from django.shortcuts import redirect
from django.urls import reverse


class ForcePasswordChangeMiddleware:
    """Send users with a generated password to the change-password page.

    Until they choose their own password, every page except the change
    page, logout and static files redirects there.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (user is not None and user.is_authenticated and user.must_change_password
                # Signed in with Google: they don't use the temporary password, so
                # don't make them choose one now (asked again at a password sign-in).
                and request.session.get("signed_in_with") != "google"):
            allowed = (
                reverse("accounts:password_change"),
                reverse("accounts:logout"),
                reverse("core:healthz"),
                settings.STATIC_URL,
            )
            if not request.path.startswith(allowed):
                return redirect("accounts:password_change")
        return self.get_response(request)
