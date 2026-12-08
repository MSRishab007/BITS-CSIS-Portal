from django.urls import path

from . import views

app_name = "activity"

urlpatterns = [
    path("", views.changes, name="changes"),
    path("sign-ins/", views.signins, name="signins"),
    path("signed-in-now/", views.sessions, name="sessions"),
    path("signed-in-now/<str:key>/sign-out/", views.session_end, name="session_end"),
    path("emails/", views.emails, name="emails"),
    path("emails/<int:pk>/retry/", views.email_retry, name="email_retry"),
]
