"""Activity page for Admins: changes, sign-ins, who's signed in now, emails."""
import csv
from datetime import datetime, time, timedelta
from functools import wraps
from heapq import merge

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.http import require_POST

from apps.accounts.models import User
from apps.catalog.models import Category, CustomField, FundingSource, ItemType, Vendor, Venue
from apps.purchases.models import Asset, Purchase, PurchaseItem, UnitEvent

from . import outbox
from .models import OutgoingEmail, SignInEvent
from .signals import SESSION_SIGNED_IN

PER_PAGE = 50


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login
            return redirect_to_login(request.get_full_path())
        if not request.user.is_portal_admin:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapper


# ---------------------------------------------------------------- filters
def _filters(request):
    g = request.GET
    start, end = parse_date(g.get("from") or ""), parse_date(g.get("to") or "")
    tz = timezone.get_current_timezone()
    return {
        "person": g.get("person") or "",
        "from": start, "to": end,
        "start": timezone.make_aware(datetime.combine(start, time.min), tz) if start else None,
        "end": timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), tz) if end else None,
    }


def _people():
    return get_user_model().objects.order_by("full_name").only("pk", "full_name", "email")


def _qs_without(request, *keys):
    q = request.GET.copy()
    for k in keys:
        q.pop(k, None)
    return q.urlencode()


def _csv(filename, header, rows):
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    resp.write("﻿")   # so Excel reads the file as UTF-8
    w = csv.writer(resp)
    w.writerow(header)
    w.writerows(rows)
    return resp


# ---------------------------------------------------------------- changes
def _label(h):
    return h.invoice_number or f"Existing asset record #{h.id}"


SOURCES = {
    # key: (history manager, label, name of the record, link)
    "purchase": (Purchase.history, "Invoice / record", _label,
                 lambda h: ("purchases:detail", h.id)),
    "item": (PurchaseItem.history, "Item", lambda h: h.item_name,
             lambda h: ("purchases:detail", h.purchase_id)),
    "unit": (Asset.history, "Unit",
             lambda h: h.serial_number or h.asset_tag or h.hostname or f"Unit #{h.id}",
             lambda h: ("assets:unit", h.id)),
    "log": (UnitEvent.history, "Unit log",
            lambda h: dict(UnitEvent.Kind.choices).get(h.kind, h.kind),
            lambda h: ("assets:unit", h.unit_id)),
    "person": (User.history, "Person", lambda h: f"{h.full_name} ({h.email})",
               lambda h: ("administration:person_edit", h.id)),
    "category": (Category.history, "Category", lambda h: h.name, None),
    "type": (ItemType.history, "Item type", lambda h: h.name, None),
    "vendor": (Vendor.history, "Vendor", lambda h: h.name, None),
    "funding": (FundingSource.history, "Funding source", lambda h: h.name, None),
    "venue": (Venue.history, "Venue", lambda h: h.name, None),
    "field": (CustomField.history, "Custom field", lambda h: h.label, None),
}
SKIP_FIELDS = {"updated_at", "created_at", "password", "last_login", "public_token"}


def _changed_fields(h):
    if h.history_type != "~":
        return []
    prev = h.prev_record
    if prev is None:
        return []
    out = []
    for c in h.diff_against(prev).changes:
        if c.field in SKIP_FIELDS:
            continue
        try:
            label = str(h.instance_type._meta.get_field(c.field).verbose_name)
        except Exception:
            label = c.field
        out.append(label[:1].upper() + label[1:])
    return out


def _change_rows(request, f, kind, action, before, limit):
    keys = [kind] if kind in SOURCES else list(SOURCES)
    streams = []
    for key in keys:
        qs = SOURCES[key][0].all()
        if f["person"]:
            qs = qs.filter(history_user_id=f["person"])
        if action in ("+", "~", "-"):
            qs = qs.filter(history_type=action)
        if f["start"]:
            qs = qs.filter(history_date__gte=f["start"])
        if f["end"]:
            qs = qs.filter(history_date__lt=f["end"])
        if before:
            qs = qs.filter(history_date__lt=before)
        recs = []
        # Edits that changed nothing worth showing (e.g. only a timestamp) are skipped,
        # so read a few more than needed.
        for r in qs.select_related("history_user").order_by("-history_date", "-history_id")[:limit * 3]:
            if r.history_type == "~":
                r._fields = _changed_fields(r)
                if not r._fields:
                    continue
            recs.append(r)
            if len(recs) >= limit:
                break
        streams.append([(r.history_date, key, r) for r in recs])
    merged = list(merge(*streams, key=lambda t: t[0], reverse=True))[:limit]

    # Which records still exist (deleted ones get no link)
    targets = {}
    for _, key, h in merged:
        link = SOURCES[key][3]
        if link:
            targets.setdefault(link(h)[0], set()).add(link(h)[1])
    exists = {}
    for name, ids in targets.items():
        model = {"purchases:detail": Purchase, "assets:unit": Asset,
                 "administration:person_edit": get_user_model()}[name]
        exists[name] = set(model.objects.filter(pk__in=ids).values_list("pk", flat=True))

    rows = []
    for when, key, h in merged:
        _, type_label, name, link = SOURCES[key]
        url = None
        if link:
            view, pk = link(h)
            if pk in exists.get(view, ()):
                try:
                    url = reverse(view, args=[pk])
                except NoReverseMatch:
                    url = None
        rows.append({
            "when": when, "who": h.history_user, "action": h.history_type,
            "action_label": {"+": "Added", "~": "Edited", "-": "Removed"}[h.history_type],
            "type": type_label, "name": name(h), "url": url, "fields": getattr(h, "_fields", []),
        })
    return rows


@admin_required
def changes(request):
    f = _filters(request)
    kind, action = request.GET.get("kind", ""), request.GET.get("action", "")
    if request.GET.get("format") == "csv":
        rows = _change_rows(request, f, kind, action, None, 5000)
        return _csv("changes.csv", ["When", "Who", "Action", "Type", "Record", "Fields changed"],
                    [[timezone.localtime(r["when"]).strftime("%Y-%m-%d %H:%M:%S"),
                      r["who"].full_name if r["who"] else "", r["action_label"], r["type"], r["name"],
                      "; ".join(r["fields"])] for r in rows])
    before = parse_datetime(request.GET.get("before") or "")
    rows = _change_rows(request, f, kind, action, before, PER_PAGE + 1)
    more = len(rows) > PER_PAGE
    rows = rows[:PER_PAGE]
    return render(request, "activity/changes.html", {
        "keep_days": settings.ACTIVITY_KEEP_DAYS, "tab": "changes", "rows": rows, "f": f, "people": _people(), "kind": kind, "action": action,
        "kinds": [(k, v[1]) for k, v in SOURCES.items()],
        "next_before": rows[-1]["when"].isoformat() if more and rows else "",
        "qs_page": _qs_without(request, "before", "format"), "paged": bool(before),
        "qs_csv": _qs_without(request, "before", "format"),
    })


# ---------------------------------------------------------------- sign-ins
@admin_required
def signins(request):
    f = _filters(request)
    kind = request.GET.get("kind", "")
    qs = SignInEvent.objects.select_related("user")
    if f["person"]:
        qs = qs.filter(user_id=f["person"])
    if kind in SignInEvent.Kind.values:
        qs = qs.filter(kind=kind)
    if f["start"]:
        qs = qs.filter(created_at__gte=f["start"])
    if f["end"]:
        qs = qs.filter(created_at__lt=f["end"])
    if request.GET.get("format") == "csv":
        return _csv("sign-ins.csv", ["When", "Person", "Typed", "Event", "Method", "IP address", "Device", "Note"],
                    [[timezone.localtime(e.created_at).strftime("%Y-%m-%d %H:%M:%S"),
                      e.user.full_name if e.user else "", e.username, e.get_kind_display(),
                      e.get_method_display(), e.ip_address or "", e.device, e.note] for e in qs[:20000]])
    page = Paginator(qs, PER_PAGE).get_page(request.GET.get("page"))
    since = timezone.now() - timedelta(days=30)
    return render(request, "activity/signins.html", {
        "keep_days": settings.ACTIVITY_KEEP_DAYS, "tab": "signins", "page": page, "f": f, "people": _people(), "kind": kind,
        "kinds": SignInEvent.Kind.choices, "qs_page": _qs_without(request, "page", "format"),
        "qs_csv": _qs_without(request, "page", "format"),
        "failed_30": SignInEvent.objects.filter(kind=SignInEvent.Kind.FAILED, created_at__gte=since).count(),
        "locked_30": SignInEvent.objects.filter(kind=SignInEvent.Kind.LOCKED, created_at__gte=since).count(),
    })


# ---------------------------------------------------------------- signed in now
def _live_sessions():
    """(session, user, info) for every unexpired signed-in session."""
    out = []
    users = {}
    for s in Session.objects.filter(expire_date__gt=timezone.now()):
        data = s.get_decoded()
        uid = data.get("_auth_user_id")
        if not uid:
            continue
        out.append((s, uid, data.get(SESSION_SIGNED_IN) or {}))
        users[str(uid)] = None
    for u in get_user_model().objects.filter(pk__in=list(users)):
        users[str(u.pk)] = u
    rows = []
    for s, uid, info in out:
        user = users.get(str(uid))
        if user is None:
            continue
        since = parse_datetime(info.get("at") or "") if info.get("at") else None
        rows.append({"key": s.session_key, "user": user, "since": since, "expires": s.expire_date,
                     "ip": info.get("ip") or "", "method": info.get("method") or "",
                     "device": SignInEvent(user_agent=info.get("ua") or "").device})
    rows.sort(key=lambda r: r["since"] or r["expires"], reverse=True)
    return rows


@admin_required
def sessions(request):
    return render(request, "activity/sessions.html", {
        "keep_days": settings.ACTIVITY_KEEP_DAYS, "tab": "sessions", "rows": _live_sessions(), "mine": request.session.session_key,
    })


@admin_required
@require_POST
def session_end(request, key):
    if key == request.session.session_key:
        messages.error(request, "That's your own session; use Sign out instead.")
        return redirect("activity:sessions")
    s = get_object_or_404(Session, session_key=key)
    uid = s.get_decoded().get("_auth_user_id")
    user = get_user_model().objects.filter(pk=uid).first() if uid else None
    s.delete()
    if user is not None:
        SignInEvent.objects.create(kind=SignInEvent.Kind.SIGNED_OUT, method=SignInEvent.Method.OTHER, user=user,
                                   username=user.email, note=f"Signed out by {request.user.full_name}")
        messages.success(request, f"{user.full_name} has been signed out on that device.")
    return redirect("activity:sessions")


# ---------------------------------------------------------------- emails
@admin_required
def emails(request):
    qs = OutgoingEmail.objects.all()
    state = request.GET.get("state", "")
    if state in OutgoingEmail.State.values:
        qs = qs.filter(state=state)
    f = _filters(request)
    if f["start"]:
        qs = qs.filter(created_at__gte=f["start"])
    if f["end"]:
        qs = qs.filter(created_at__lt=f["end"])
    page = Paginator(qs, PER_PAGE).get_page(request.GET.get("page"))
    return render(request, "activity/emails.html", {
        "keep_days": settings.ACTIVITY_KEEP_DAYS, "tab": "emails", "page": page, "f": f, "state": state, "states": OutgoingEmail.State.choices,
        "qs_page": _qs_without(request, "page"), "email_on": outbox.email_enabled(),
        "waiting": OutgoingEmail.objects.filter(state__in=["PENDING", "FAILED"],
                                                created_at__gte=timezone.now() - timedelta(hours=48)).count(),
    })


@admin_required
@require_POST
def email_retry(request, pk):
    row = get_object_or_404(OutgoingEmail, pk=pk)
    if not outbox.email_enabled():
        messages.error(request, "Email isn't set up on this server (EMAIL_HOST in .env).")
        return redirect("activity:emails")
    if not row.body_text and row.kind == "backup":
        messages.error(request, "Backup emails can't be resent from here; run the backup again.")
        return redirect("activity:emails")
    OutgoingEmail.objects.filter(pk=pk).update(state=OutgoingEmail.State.PENDING, claimed_at=None)
    sent, failed = outbox.send_pending(ids=[pk], any_age=True)
    if sent:
        messages.success(request, "Sent.")
    else:
        row.refresh_from_db()
        messages.error(request, f"Still couldn't send it: {row.last_error or 'unknown error'}")
    return redirect("activity:emails")
