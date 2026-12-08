from django.urls import path

from . import google, views

app_name = "accounts"

urlpatterns = [
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", views.LogoutView.as_view(), name="logout"),
    path("google/", google.google_start, name="google"),
    path("google/callback/", google.google_callback, name="google_callback"),
    path("google/token/", google.google_token, name="google_token"),
    path("password/change/", views.PasswordChangeView.as_view(), name="password_change"),
]
