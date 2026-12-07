from django.conf import settings
from django.urls import reverse


def portal(request):
    """Portal names everywhere, plus the command-menu page list for signed-in users."""
    context = {
        "PORTAL_NAME": settings.PORTAL_NAME,
        "DEPARTMENT_NAME": settings.DEPARTMENT_NAME,
        "DEPARTMENT_SHORT": getattr(settings, "DEPARTMENT_SHORT", ""),
        "DEMO_MODE": getattr(settings, "DEMO_MODE", False),
        "STATIC_PREVIEW": getattr(settings, "STATIC_PREVIEW", False),
        "MAX_UPLOAD_MB": settings.MAX_UPLOAD_MB,
        "BULK_UPLOAD_MAX_MB": settings.BULK_UPLOAD_MAX_MB,
        "STATIC_PREVIEW_LIVE": getattr(settings, "STATIC_PREVIEW_LIVE", ""),
    }
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        pages = [
            {"label": "Dashboard", "url": reverse("core:home"), "icon": "home", "keywords": "home"},
            {"label": "New item", "url": reverse("purchases:create"), "icon": "plus", "keywords": "add invoice record new purchase"},
            {"label": "All items" if user.can_view_all_records else "My items", "url": reverse("purchases:list"),
             "icon": "list", "keywords": "invoices list purchases"},
            {"label": "Analytics", "url": reverse("analytics:overview"), "icon": "chart", "keywords": "charts reports spend"},
            {"label": "Asset register", "url": reverse("assets:register"), "icon": "server",
             "keywords": "inventory units servers serial ip stock verification"},
            {"label": "Bulk upload", "url": reverse("purchases:bulk_upload"), "icon": "file", "keywords": "excel import csv"},
            {"label": "Scan a unit label", "url": reverse("scan"), "icon": "scan", "keywords": "qr code camera label unit"},
            {"label": "Help: how to use the portal", "url": reverse("core:help"), "icon": "file",
             "keywords": "guide how to faq manual"},
            {"label": "Change password", "url": reverse("accounts:password_change"), "icon": "key", "keywords": "password"},
        ]
        if user.can_manage_faculty:
            pages += [{"label": "Add person", "url": reverse("administration:person_add"), "icon": "plus", "keywords": "faculty user new"}]
        if user.can_view_people:
            pages += [
                {"label": "People", "url": reverse("administration:people"), "icon": "users", "keywords": "faculty users"},
                {"label": "Categories & types", "url": reverse("administration:lookups", args=["categories"]),
                 "icon": "settings", "keywords": "lists"},
                {"label": "Vendors", "url": reverse("administration:lookups", args=["vendors"]), "icon": "settings",
                 "keywords": "lists"},
                {"label": "Custom fields", "url": reverse("administration:lookups", args=["fields"]), "icon": "settings",
                 "keywords": "lists"},
            ]
        context["CMDK_PAGES"] = pages
    return context
