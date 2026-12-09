from django import forms
from django.core.exceptions import ValidationError
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm


def add_email_domain_button(field):
    """Give an email input the "@pilani.bits-pilani.ac.in" button and Tab
    completion (static/js/app.js, "email domain"). No-op without a domain."""
    if settings.ALLOWED_EMAIL_DOMAINS:
        field.widget.attrs["data-email-domain"] = ",".join(settings.ALLOWED_EMAIL_DOMAINS)


class LoginForm(AuthenticationForm):
    username = forms.CharField(
        label="Email or username",
        max_length=254,
        widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "username"}),
    )

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Incorrect email/username or password.",
        "inactive": "This account has been deactivated. Please contact the department office.",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        add_email_domain_button(self.fields["username"])

    def clean(self):
        try:
            return super().clean()
        except ValidationError as exc:
            # Someone named as an owner but not added yet: say so, rather than
            # "incorrect password" (they have no password).
            from .backends import find_user
            who = find_user(self.cleaned_data.get("username") or "")
            if who is not None and who.pending:
                raise ValidationError(
                    "You haven't been added to the portal yet (records may already be kept for you). "
                    "Please ask the department office to add you.", code="pending") from exc
            raise


class FirstPasswordChangeForm(PasswordChangeForm):
    """Same as Django's form, with clearer labels for a first-time change."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.user.must_change_password:
            self.fields["old_password"].label = "Temporary password"
