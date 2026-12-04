from django.urls import path

from . import asset_views

app_name = "assets"

urlpatterns = [
    path("", asset_views.asset_register, name="register"),
    path("export.xlsx", asset_views.asset_export, name="export"),
]
