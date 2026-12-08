"""What the Activity page shows besides the record history
(django-simple-history already keeps every change to records, items, units,
logs, people and lists):

* SignInEvent: every sign-in, sign-out, failed attempt and lock-out.
* OutgoingEmail: every email the portal sends through its outbox (item
  acknowledgements), with its delivery state, so failures are visible and
  retried.
"""
from django.conf import settings
from django.db import models


class SignInEvent(models.Model):
    class Kind(models.TextChoices):
        SIGNED_IN = "IN", "Signed in"
        SIGNED_OUT = "OUT", "Signed out"
        FAILED = "FAIL", "Failed sign-in"
        LOCKED = "LOCK", "Locked out"

    class Method(models.TextChoices):
        PASSWORD = "password", "Password"
        GOOGLE = "google", "Google"
        OTHER = "other", ""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    kind = models.CharField(max_length=4, choices=Kind.choices, db_index=True)
    method = models.CharField(max_length=10, choices=Method.choices, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="sign_in_events")
    # What was typed (failed attempts may not match anyone).
    username = models.CharField(max_length=254, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    note = models.CharField(max_length=200, blank=True)   # e.g. "signed out by an Admin"

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "-created_at"])]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.user or self.username} at {self.created_at:%Y-%m-%d %H:%M}"

    @property
    def device(self) -> str:
        """A short "Chrome on Windows" from the user agent."""
        ua = self.user_agent or ""
        browser = next((n for k, n in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                         ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in ua), "")
        system = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                        ("Windows", "Windows"), ("Mac OS X", "Mac"), ("Linux", "Linux"))
                       if k in ua), "")
        if browser and system:
            return f"{browser} on {system}"
        return browser or system or (ua[:40] if ua else "")


class OutgoingEmail(models.Model):
    class State(models.TextChoices):
        PENDING = "PENDING", "Waiting"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"
        SKIPPED = "SKIPPED", "Not sent (email off)"

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    kind = models.CharField(max_length=40, db_index=True)       # e.g. "items_added"
    subject = models.CharField(max_length=300)
    to = models.TextField(help_text="Comma-separated addresses")
    body_text = models.TextField()
    body_html = models.TextField(blank=True)
    state = models.CharField(max_length=8, choices=State.choices, default=State.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)    # being sent right now (stops double sends)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.subject} -> {self.to}"

    @property
    def recipients(self):
        return [a.strip() for a in self.to.split(",") if a.strip()]
