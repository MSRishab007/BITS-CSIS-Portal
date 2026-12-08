import os

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.urls import reverse, reverse_lazy

from . import google
from .forms import FirstPasswordChangeForm, LoginForm


class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def render_to_response(self, context, **kwargs):
        response = super().render_to_response(context, **kwargs)
        if context.get("google_signin") == "button":
            # Google's button opens a pop-up that must be able to answer this page,
            # and Google checks which site the button is on from the Referer.
            response["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
            response["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["google_signin"] = google.mode()          # "", "button" or "redirect"
        if context["google_signin"] == "button":
            domains = settings.GOOGLE_HOSTED_DOMAINS or settings.ALLOWED_EMAIL_DOMAINS
            context["google_config"] = {
                "clientId": settings.GOOGLE_CLIENT_ID,
                "nonce": google.button_nonce(self.request),
                "hd": domains[0] if len(domains) == 1 else "",
                "tokenUrl": reverse("accounts:google_token"),
                "next": context.get("next") or "",
            }
        if settings.DEMO_MODE:  # one-click sign-in buttons for the demo accounts
            context["demo_password"] = os.environ.get("DEMO_PASSWORD", "Demo-pass-2026")
            context["demo_accounts"] = [("ira.sundaram", "HoD"), ("kabir.malhotra", "Faculty"), ("admin", "Admin")]
        return context


class LogoutView(auth_views.LogoutView):
    pass


class PasswordChangeView(auth_views.PasswordChangeView):
    template_name = "accounts/password_change.html"
    form_class = FirstPasswordChangeForm
    success_url = reverse_lazy("core:home")

    def form_valid(self, form):
        response = super().form_valid(form)  # saves the new password, keeps user signed in
        user = form.user
        if user.must_change_password:
            user.must_change_password = False
            user.save(update_fields=["must_change_password"])
        messages.success(self.request, "Your password has been changed.")
        return response
