from django.urls import path

from . import asset_views, unit_views

app_name = "assets"

urlpatterns = [
    path("", asset_views.asset_register, name="register"),
    path("export.xlsx", asset_views.asset_export, name="export"),
    path("labels/", unit_views.labels, name="labels"),
    path("<int:pk>/", unit_views.unit_detail, name="unit"),
    path("<int:pk>/log/", unit_views.unit_log, name="log"),
    path("<int:pk>/verify/", unit_views.unit_verify, name="verify"),
    path("events/<int:pk>/close/", unit_views.event_close, name="event_close"),
    path("events/<int:pk>/file/", unit_views.event_file, name="event_file"),
]
