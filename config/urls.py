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
    path("assets/", include("apps.purchases.asset_urls")),
    # Short address printed in each unit's QR label
    path("u/<int:pk>/", unit_views.unit_short, name="unit_short"),
    path("manage/", include("apps.administration.urls")),
    path("analytics/", include("apps.analytics.urls")),
    path("", include("apps.core.urls")),
]
