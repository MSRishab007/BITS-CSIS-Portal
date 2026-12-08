from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from apps.purchases import unit_views

admin.site.site_header = f"{settings.PORTAL_NAME} — Administration"
admin.site.site_title = settings.PORTAL_NAME
admin.site.index_title = settings.DEPARTMENT_NAME

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("apps.accounts.urls")),
    path("purchases/", include("apps.purchases.urls")),
    # Not "assets/": the portal itself is served under /assets on csisdata.
    path("units/", include("apps.purchases.asset_urls")),
    # Units: QR labels open /u/<public code>/; /u/<number>/ is a short link for signed-in users
    path("u/<int:pk>/", unit_views.unit_short, name="unit_short"),
    path("u/<slug:token>/", unit_views.unit_public, name="unit_public"),
    path("scan/", unit_views.scan, name="scan"),
    path("scan/lookup/", unit_views.scan_lookup, name="scan_lookup"),
    path("manage/activity/", include("apps.activity.urls")),
    path("manage/", include("apps.administration.urls")),
    path("analytics/", include("apps.analytics.urls")),
    path("", include("apps.core.urls")),
]
