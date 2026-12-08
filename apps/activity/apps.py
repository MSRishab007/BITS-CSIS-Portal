from django.apps import AppConfig


class ActivityConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.activity"
    verbose_name = "Activity"

    def ready(self):
        from . import signals  # noqa: F401  (sign-in / sign-out / failed sign-in records)
