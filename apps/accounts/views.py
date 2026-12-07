import os

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.urls import reverse_lazy

from . import google
from .forms import FirstPasswordChangeForm, LoginForm


class LoginView(auth_views.LoginView):
    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["google_signin"] = google.enabled()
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
