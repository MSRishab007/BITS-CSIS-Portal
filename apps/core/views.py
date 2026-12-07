import datetime

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.purchases.models import Asset, Purchase, PurchaseItem


def csrf_failure(request, reason=""):
    """Friendly handling of an expired form token (instead of Django's 403 page).

    Happens when a page was loaded before someone signed in/out in another tab
    (the token changes at every sign-in/out), after pressing Back, or on a
    double-submitted form.
    """
    from django.contrib import messages
    from django.shortcuts import redirect
    from django.urls import reverse

    login_url = reverse("accounts:login")
    if request.path == login_url:
        if request.user.is_authenticated:
            messages.info(request, f"You're already signed in as {request.user.full_name} in this browser. "
                                   "To use another account, sign out first or open a private window.")
            return redirect("core:home")
        messages.info(request, "That sign-in page had expired (you may have signed in or out in another tab). "
                               "Please sign in again.")
        return redirect(login_url)
    return render(request, "403_csrf.html", status=403)


@require_GET
def healthz(request):
    """Lightweight check for monitoring: confirms the app and database respond."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        return JsonResponse({"status": "ok"})
    except Exception:  # pragma: no cover - only reached if the DB is down
        return JsonResponse({"status": "error"}, status=503)


@require_GET
@login_required
def home(request):
    """Dashboard: this financial year at a glance."""
    from apps.analytics.charts import donut, monthly, rows
    from apps.purchases.filters import fy_label, period_range

    user = request.user
    today = timezone.localdate()
    fy_start, fy_end = period_range("this_fy", today)
    purchases = Purchase.objects.visible_to(user)
    items = PurchaseItem.objects.visible_to(user)
    fy_purchases = purchases.filter(purchase_date__gte=fy_start, purchase_date__lte=fy_end)
    fy_items = items.filter(purchase__in=fy_purchases.values("pk"))

    totals = fy_purchases.aggregate(count=Count("id"), spend=Sum("bill_amount"))
    bars, ticks = monthly(fy_purchases, "purchase_date", "bill_amount", fy_start, fy_end, today)
    by_category = rows(fy_items, "category__name", "amount", id_field="category_id")
    invoice_count = totals["count"] or 0
    spend = totals["spend"] or 0
    return render(request, "core/home.html", {
        "fy_label": fy_label(fy_start),
        "spend": spend,
        "invoice_count": invoice_count,
        "avg_invoice": (spend / invoice_count) if invoice_count else None,
        "units": fy_items.aggregate(u=Sum("quantity"))["u"] or 0,
        "item_count": fy_items.count(),
        "item_amount": fy_items.aggregate(a=Sum("amount"))["a"] or 0,
        "monthly": bars,
        "ticks": ticks,
        "by_category": by_category,
        "donut_category": donut(by_category),
        "attention": _attention(user, today),
        "expiring": items.warranty_expiring(60).select_related("purchase").order_by("warranty_end_date")[:5],
        "expiring_30": items.warranty_expiring(30).count(),
        "recent": purchases.select_related("vendor", "owner").annotate(item_count=Count("items"))
        .order_by("-created_at")[:6],
        "querystring": "period=this_fy",
    })


def _attention(user, today):
    """Things on the dashboard that need someone to act, each linking to the asset register."""
    from apps.purchases.asset_views import fy_start
    from apps.purchases.models import shared_ips

    units = Asset.objects.visible_to(user)
    live = units.in_service()
    register = reverse("assets:register")
    counts = dict(live.values_list("condition").annotate(n=Count("pk")))
    soon = today + datetime.timedelta(days=90)
    expiring_units = live.filter(item__warranty_end_date__gte=today, item__warranty_end_date__lte=soon).count()
    unverified = live.filter(Q(last_verified_on__isnull=True) | Q(last_verified_on__lt=fy_start(today))).count()
    shared = shared_ips(units)
    rows = [
        ("error", "Not working", counts.get(Asset.Condition.NOT_WORKING, 0), "units", f"{register}?condition=NOT_WORKING"),
        ("warn", "Under repair", counts.get(Asset.Condition.REPAIR, 0), "units", f"{register}?condition=REPAIR"),
        ("warn", "Warranty ending in 90 days", expiring_units, "units", f"{register}?warranty=expiring"),
        ("warn", "IP address used twice", len(shared), "addresses", f"{register}?check=shared_ip"),
        ("accent", "Condition not checked", counts.get(Asset.Condition.UNKNOWN, 0), "units",
         f"{register}?condition=UNKNOWN"),
        ("accent", "Not verified this year", unverified, "units", f"{register}?check=unverified"),
    ]
    return {
        "rows": [{"tone": t, "label": label, "n": n, "unit": u, "url": url} for t, label, n, u, url in rows if n],
        "total_units": live.count(),
    }


@require_GET
@login_required
def help_page(request):
    from apps.accounts import google
    return render(request, "core/help.html", {
        "GOOGLE_SIGNIN": google.enabled(),
        "EMAIL_ON": not settings.EMAIL_BACKEND.endswith("console.EmailBackend"),
    })


@require_GET
@login_required
def search_api(request):
    """Results for the Ctrl+K command menu. Respects who can see what."""
    from django.db.models import Q
    from django.urls import reverse

    from apps.accounts.models import User
    from apps.catalog.models import Vendor
    from apps.core.templatetags.portal_tags import inr

    q = request.GET.get("q", "").strip()
    results = []
    if len(q) < 2:
        return JsonResponse({"results": results})
    user = request.user

    invoices = (Purchase.objects.visible_to(user)
                .filter(Q(invoice_number__icontains=q) | Q(order_number__icontains=q) | Q(vendor__name__icontains=q))
                .select_related("vendor").order_by("-purchase_date")[:6])
    for p in invoices:
        sub = [p.vendor.name if p.vendor_id else "", f"{p.purchase_date:%d %b %Y}" if p.purchase_date else "",
               f"₹{inr(p.bill_amount)}" if p.bill_amount is not None else ""]
        results.append({"group": "Invoices", "icon": "receipt", "label": p.reference,
                        "sub": " · ".join(x for x in sub if x),
                        "url": reverse("purchases:detail", args=[p.pk])})

    units = (Asset.objects.visible_to(user)
             .filter(Q(serial_number__icontains=q) | Q(asset_tag__icontains=q) | Q(hostname__icontains=q)
                     | Q(ip_address__icontains=q) | Q(mac_address__icontains=q))
             .select_related("item", "venue")[:6])
    for u in units:
        sub = [u.item.item_name, u.ip_address, u.location]
        results.append({"group": "Units", "icon": "server", "label": u.label,
                        "sub": " · ".join(x for x in sub if x),
                        "url": reverse("assets:unit", args=[u.pk])})

    items = (PurchaseItem.objects.visible_to(user)
             .filter(Q(item_name__icontains=q) | Q(gpu_model__icontains=q) | Q(cpu__icontains=q))
             .select_related("purchase").order_by("-purchase__purchase_date")[:6])
    for it in items:
        results.append({"group": "Items", "icon": "box", "label": it.item_name,
                        "sub": f"{it.purchase.reference} · ×{it.quantity}",
                        "url": reverse("purchases:detail", args=[it.purchase_id])})

    vendor_url = reverse("purchases:list")
    for v in Vendor.objects.active().filter(name__icontains=q).order_by("name")[:4]:
        results.append({"group": "Vendors", "icon": "list", "label": v.name, "sub": "Show purchases",
                        "url": f"{vendor_url}?period=all&q={v.name}"})

    if user.can_view_people:
        people = User.objects.filter(Q(full_name__icontains=q) | Q(email__icontains=q) | Q(username__icontains=q))[:4]
        people_url = reverse("administration:people")
        for u in people:
            # Admin opens the person; the HoD (view only) gets the People list filtered to them.
            url = (reverse("administration:person_edit", args=[u.pk]) if user.can_manage_faculty
                   else f"{people_url}?status=all&q={u.username}")
            results.append({"group": "People", "icon": "users", "label": u.full_name,
                            "sub": f"{u.get_role_display()} · {u.username}", "url": url})
    return JsonResponse({"results": results})
