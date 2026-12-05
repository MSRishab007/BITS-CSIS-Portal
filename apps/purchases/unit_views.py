"""One unit's page: its details, QR label and complete log.

The log ("timeline") merges three sources, newest first:
  * how the unit came to the department (its purchase or existing-asset record)
  * events logged by people: repairs, handovers, moves, verifications…
  * every edit to the unit's own fields, from its change history
Field changes caused by an event (a handover changing "administered by")
are shown under that event rather than as a separate entry.

Printable QR labels live here too. Each label's code opens /u/<public code>/:
people who may see the unit go straight to its full page; anyone else
(including visitors who aren't signed in) sees a short public card with the
basics (what it is, where it is, when it was bought, warranty, condition)
and never the network details, cost, invoice or log. The /scan/ page reads a
label with the camera or from a photo and shows the same card.
"""
import re
import datetime
import os
from dataclasses import dataclass, field

import segno
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.template.loader import render_to_string
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.catalog.models import Venue

from .asset_views import AssetFilter
from .forms import CloseRepairForm, UnitEventForm
from .models import Asset, UnitEvent, can_edit_purchase

UNIT_RELATED = ("item__category", "item__item_type", "item__funding_source", "item__purchase__vendor",
                "item__purchase__owner", "venue")
MAX_LABELS = 500


def _labels_parent(request, units) -> dict:
    """Where the label sheet's Back goes when there is no portal history:
    the unit, the invoice the item is on, or the asset register."""
    first = units[0] if units else None
    if first and request.GET.get("unit"):
        return {"back": reverse("assets:unit", args=[first.pk]), "back_label": unit_code(first)}
    if first and request.GET.get("item"):
        return {"back": reverse("purchases:detail", args=[first.item.purchase_id]), "back_label": first.item.purchase.reference}
    return {"back": reverse("assets:register"), "back_label": "Asset register"}


def unit_code(unit) -> str:
    """Short code printed on the label, e.g. U-00042."""
    return f"U-{unit.pk:05d}"


def _visible_unit(request, pk):
    return get_object_or_404(Asset.objects.visible_to(request.user).select_related(*UNIT_RELATED), pk=pk)


def _can_edit(user, unit) -> bool:
    return can_edit_purchase(user, unit.item.purchase)


# --------------------------------------------------------------------------
# QR codes
# --------------------------------------------------------------------------
def unit_url(request, unit) -> str:
    """Absolute address the QR code opens (/u/<public code>/). PORTAL_BASE_URL
    wins when set, so labels printed from any machine point at the real site."""
    path = reverse("unit_public", args=[unit.public_token])
    base = getattr(settings, "PORTAL_BASE_URL", "").rstrip("/")
    return f"{base}{path}" if base else request.build_absolute_uri(path)


def qr_svg(url: str) -> str:
    """Inline SVG of a QR code, black on white (most reliable to scan)."""
    svg = segno.make(url, error="m").svg_inline(scale=4, border=0, dark="#000", light=None, omitsize=True)
    return mark_safe(svg.replace("<svg ", '<svg class="qr" role="img" aria-label="QR code" ', 1))


# --------------------------------------------------------------------------
# Timeline
# --------------------------------------------------------------------------
@dataclass
class Entry:
    when: datetime.datetime
    kind: str               # css tone: origin | edit | repair | handover | move | verify | note | out
    icon: str
    title: str
    who: object = None
    summary: str = ""
    lines: list = field(default_factory=list)   # "IP address — → 172.24.16.134"
    facts: list = field(default_factory=list)   # [("Reference", "SR-1234"), …]
    event: UnitEvent | None = None


EVENT_STYLE = {
    UnitEvent.Kind.REPAIR: ("repair", "settings"),
    UnitEvent.Kind.HANDOVER: ("handover", "users"),
    UnitEvent.Kind.MOVE: ("move", "arrow-right"),
    UnitEvent.Kind.VERIFICATION: ("verify", "shield"),
    UnitEvent.Kind.UPGRADE: ("note", "box"),
    UnitEvent.Kind.NOTE: ("note", "file"),
    UnitEvent.Kind.TRANSFER: ("out", "external"),
    UnitEvent.Kind.DISPOSAL: ("out", "trash"),
}


def _aware(day: datetime.date, at: datetime.datetime | None) -> datetime.datetime:
    """Sort key for an event dated `day` that was recorded at `at`."""
    t = timezone.localtime(at).timetz() if at else datetime.time(12, tzinfo=timezone.get_current_timezone())
    return datetime.datetime.combine(day, t)


def _change_lines(h) -> list[str]:
    lines = []
    if not h.prev_record:
        return lines
    for c in h.diff_against(h.prev_record).changes:
        if c.field in ("updated_at",):
            continue
        label = str(h.instance_type._meta.get_field(c.field).verbose_name)
        label = label[:1].upper() + label[1:]
        old, new = c.old, c.new
        if c.field == "venue":
            names = dict(Venue.objects.filter(pk__in=[x for x in (old, new) if x]).values_list("pk", "name"))
            old, new = names.get(old), names.get(new)
        elif c.field in ("condition", "status"):
            choices = dict(Asset._meta.get_field(c.field).choices)
            old, new = choices.get(old, old), choices.get(new, new)
        if c.field == "remarks" or len(str(new or "")) > 60:
            lines.append(f"{label} changed")
        else:
            lines.append(f"{label} {old if old not in (None, '') else '—'} → {new if new not in (None, '') else '—'}")
    return lines


def build_timeline(unit) -> list[Entry]:
    entries = []
    item, purchase = unit.item, unit.item.purchase

    # How it arrived
    if purchase.is_existing:
        title = "Recorded as existing equipment"
        when = _aware(purchase.purchase_date or timezone.localtime(purchase.created_at).date(), purchase.created_at)
        summary = "Bought before the portal; no bill on file."
    else:
        title = f"Purchased · {purchase.reference}"
        when = _aware(purchase.purchase_date, purchase.created_at)
        summary = " · ".join(x for x in [purchase.vendor.name if purchase.vendor_id else "",
                                          f"funded by {item.funding_source.name}"] if x)
    facts = [("Recorded by", purchase.created_by.full_name if purchase.created_by_id else "—")]
    if purchase.delivery_date:
        facts.append(("Delivered", f"{purchase.delivery_date:%d %b %Y}"))
    entries.append(Entry(when, "origin", "receipt", title, purchase.owner, summary, facts=facts))

    # Events (with the unit changes each one made)
    events = list(unit.events.select_related("created_by", "to_venue"))
    for ev in events:
        tone, icon = EVENT_STYLE[ev.kind]
        facts = []
        if ev.kind == UnitEvent.Kind.HANDOVER and ev.from_person:
            facts.append(("From", ev.from_person))
        if ev.service_by:
            facts.append(("Serviced by", ev.service_by))
        if ev.reference:
            facts.append(("Reference", ev.reference))
        if ev.cost is not None:
            facts.append(("Cost", f"₹{ev.cost:,.2f}"))
        if ev.condition_found:
            facts.append(("Condition found", ev.get_condition_found_display()))
        if ev.resolved_on:
            facts.append(("Resolved", f"{ev.resolved_on:%d %b %Y} · {ev.get_outcome_display()}"))
        entries.append(Entry(_aware(ev.date, ev.created_at), tone, icon, ev.headline, ev.created_by,
                             ev.summary, facts=facts, event=ev))

    # Direct edits of the unit's fields (not those made by an event)
    event_times = [(ev.created_by_id, ev.created_at) for ev in events] + \
                  [(ev.created_by_id, ev.updated_at) for ev in events if ev.resolved_on]
    for h in unit.history.select_related("history_user").order_by("history_id"):
        if h.history_type != "~":
            continue
        lines = _change_lines(h)
        if not lines:
            continue
        caused = any(uid == h.history_user_id and abs((h.history_date - t).total_seconds()) < 5
                     for uid, t in event_times)
        if caused:
            continue
        entries.append(Entry(timezone.localtime(h.history_date), "edit", "edit", "Details edited",
                             h.history_user, lines=lines))
    entries.sort(key=lambda e: e.when, reverse=True)
    return entries


# --------------------------------------------------------------------------
# Pages
# --------------------------------------------------------------------------
@login_required
@require_GET
def unit_short(request, pk):
    """Short address by number (/u/42/), for signed-in users."""
    return redirect("assets:unit", pk=pk)


# --------------------------------------------------------------------------
# Public card ("receipt") and the scanner
# --------------------------------------------------------------------------
def _may_see(user, unit) -> bool:
    return Asset.objects.visible_to(user).filter(pk=unit.pk).exists()


def receipt_context(request, unit) -> dict:
    """What the public card shows. Deliberately leaves out IP/MAC/hostname,
    cost, invoice, vendor, owner and the log."""
    full = reverse("assets:unit", args=[unit.pk])
    may_see = request.user.is_authenticated and _may_see(request.user, unit)
    item, purchase = unit.item, unit.item.purchase
    return {
        "unit": unit, "item": item, "purchase": purchase, "code": unit_code(unit),
        "full_url": full if may_see else "",
        "signin_url": "" if request.user.is_authenticated else
                      f"{reverse('accounts:login')}?next={reverse('unit_public', args=[unit.public_token])}",
        "printed_at": timezone.localtime(),
        "barcode": [int(c, 36) % 4 + 1 for c in unit.public_token * 3],
    }


def unit_public(request, token):
    """Where a label's QR code points."""
    unit = get_object_or_404(Asset.objects.select_related(*UNIT_RELATED), public_token=token)
    if request.user.is_authenticated and _may_see(request.user, unit) and request.GET.get("view") != "public":
        return redirect("assets:unit", pk=unit.pk)
    if not request.user.is_authenticated and not settings.PUBLIC_UNIT_PAGES:
        return redirect_to_login(request.get_full_path())
    return render(request, "purchases/unit_public.html", receipt_context(request, unit))


@require_GET
def scan(request):
    return render(request, "purchases/scan.html", {"public": settings.PUBLIC_UNIT_PAGES})


TOKEN_RE = re.compile(r"/u/([a-z0-9]{6,16})/?(?:[?#].*)?$")
NUMBER_RE = re.compile(r"(?:/u/(\d+)/?(?:[?#].*)?$|^U-?(\d{1,9})$)", re.I)


@require_GET
def scan_lookup(request):
    """What a scanned code points at, as the card's HTML (JSON for the page script).
    Accepts a label's URL, its bare public code, or (signed in) a unit code like U-00042."""
    text = request.GET.get("code", "").strip()[:500]
    if re.fullmatch(r"[A-Za-z0-9]{10}", text) and not text.isdigit():
        text = text.lower()          # a public code typed by hand, any case
    unit = None
    m = TOKEN_RE.search(text) or (re.fullmatch(r"[a-z0-9]{10}", text) and re.match(r"(.*)", text))
    if m and not m.group(1).isdigit():
        unit = Asset.objects.select_related(*UNIT_RELATED).filter(public_token=m.group(1)).first()
    elif (n := NUMBER_RE.search(text)):
        if not request.user.is_authenticated:
            return JsonResponse({"ok": False, "message": "Sign in to look up a unit by its number. "
                                 "Labels' QR codes work without signing in."}, status=404)
        unit = Asset.objects.visible_to(request.user).select_related(*UNIT_RELATED).filter(
            pk=int(n.group(1) or n.group(2))).first()
    else:
        return JsonResponse({"ok": False, "message": "That code isn't a CSIS unit label."}, status=404)
    if unit is None:
        return JsonResponse({"ok": False, "message": "No unit matches this label. It may have been removed."},
                            status=404)
    if not request.user.is_authenticated and not settings.PUBLIC_UNIT_PAGES:
        return JsonResponse({"ok": False, "message": "Sign in to see this unit."}, status=403)
    ctx = receipt_context(request, unit)
    return JsonResponse({"ok": True, "code": ctx["code"], "url": ctx["full_url"],
                         "html": render_to_string("purchases/_receipt.html", ctx, request=request)})


@login_required
@require_GET
def unit_detail(request, pk):
    unit = _visible_unit(request, pk)
    siblings = list(unit.item.units.order_by("id").values_list("pk", flat=True))
    index = siblings.index(unit.pk)
    open_repair = unit.events.filter(kind=UnitEvent.Kind.REPAIR, resolved_on__isnull=True).first()
    repair_cost = sum(ev.cost or 0 for ev in unit.events.all() if ev.cost and ev.kind == UnitEvent.Kind.REPAIR)
    return render(request, "purchases/unit.html", {
        "unit": unit, "item": unit.item, "purchase": unit.item.purchase,
        "code": unit_code(unit), "qr": qr_svg(unit_url(request, unit)), "scan_url": unit_url(request, unit),
        "timeline": build_timeline(unit), "can_edit": _can_edit(request.user, unit),
        "open_repair": open_repair, "repair_cost": repair_cost,
        "position": (index + 1, len(siblings)),
        "prev_id": siblings[index - 1] if index > 0 else None,
        "next_id": siblings[index + 1] if index + 1 < len(siblings) else None,
        "kinds": UnitEvent.Kind.choices,
        "today": timezone.localdate(),
    })


def _people_suggestions():
    names = set(get_user_model().objects.filter(is_active=True).values_list("full_name", flat=True))
    names |= set(Asset.objects.exclude(administered_by="").values_list("administered_by", flat=True).distinct()[:200])
    return sorted(names, key=str.lower)


@login_required
@require_http_methods(["GET", "POST"])
def unit_log(request, pk):
    unit = _visible_unit(request, pk)
    if not _can_edit(request.user, unit):
        raise PermissionDenied
    kind = request.GET.get("kind")
    initial = {"kind": kind if kind in UnitEvent.Kind.values else UnitEvent.Kind.NOTE}
    form = UnitEventForm(request.POST or None, request.FILES or None, unit=unit, initial=initial)
    if request.method == "POST":
        with transaction.atomic():
            if form.is_valid():
                event = form.save(commit=False)
                event.unit = unit
                event.created_by = request.user
                event.save()
                changed = event.apply()
                note = " The unit's details were updated." if changed else ""
                messages.success(request, f"{event.get_kind_display()} logged.{note}")
                return redirect("assets:unit", pk=unit.pk)
            transaction.set_rollback(True)  # undo a venue typed on a form that failed
    return render(request, "purchases/unit_log.html", {
        "unit": unit, "code": unit_code(unit), "form": form,
        "venues": list(Venue.objects.active().order_by("name").values_list("name", flat=True)),
        "people": _people_suggestions(),
    })


@login_required
@require_POST
def unit_verify(request, pk):
    """One-tap "verified today" (e.g. right after scanning the label)."""
    unit = _visible_unit(request, pk)
    if not _can_edit(request.user, unit):
        raise PermissionDenied
    found = request.POST.get("condition", "")
    with transaction.atomic():
        event = UnitEvent.objects.create(unit=unit, kind=UnitEvent.Kind.VERIFICATION, created_by=request.user,
                                         condition_found=found if found in Asset.Condition.values else "",
                                         summary=request.POST.get("summary", "")[:200])
        event.apply()
    messages.success(request, f"{unit_code(unit)} marked as verified today.")
    return redirect("assets:unit", pk=unit.pk)


@login_required
@require_http_methods(["GET", "POST"])
def event_close(request, pk):
    event = get_object_or_404(UnitEvent.objects.select_related("unit__item__purchase"), pk=pk,
                              unit__in=Asset.objects.visible_to(request.user), kind=UnitEvent.Kind.REPAIR)
    unit = event.unit
    if not _can_edit(request.user, unit):
        raise PermissionDenied
    if event.resolved_on:
        messages.info(request, "That repair is already closed.")
        return redirect("assets:unit", pk=unit.pk)
    form = CloseRepairForm(request.POST or None, request.FILES or None, instance=event)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            event = form.save()
            event.apply()
        messages.success(request, f"Repair closed: {event.get_outcome_display().lower()}.")
        return redirect("assets:unit", pk=unit.pk)
    return render(request, "purchases/event_close.html", {"event": event, "unit": unit, "code": unit_code(unit),
                                                           "form": form})


@login_required
@require_GET
def event_file(request, pk):
    """Stream an event's attachment only to people who can see the unit."""
    event = get_object_or_404(UnitEvent, pk=pk, unit__in=Asset.objects.visible_to(request.user))
    if not event.attachment:
        raise Http404
    ext = os.path.splitext(event.attachment.name)[1].lower()
    filename = f"{unit_code(event.unit)}-{event.kind.lower()}-{event.date:%Y%m%d}{ext}"
    if settings.SERVE_BILLS_WITH_NGINX:
        from .views import BILL_CONTENT_TYPES
        response = HttpResponse(content_type=BILL_CONTENT_TYPES.get(ext, "application/octet-stream"))
        response["X-Accel-Redirect"] = settings.NGINX_PROTECTED_PREFIX + event.attachment.name
        response["Content-Disposition"] = f'inline; filename="{filename}"'
    else:
        try:
            response = FileResponse(event.attachment.open("rb"), filename=filename)
        except FileNotFoundError:
            raise Http404
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


# --------------------------------------------------------------------------
# Printable labels
# --------------------------------------------------------------------------
# Standard A4 label sheets. Measurements in millimetres.
LABEL_LAYOUTS = {
    "l7160": {"name": "21 per sheet · 63.5 × 38.1 mm (e.g. Avery L7160)", "cols": 3, "rows": 7, "w": 63.5,
              "h": 38.1, "top": 15.15, "left": 7.25, "gap_x": 2.5, "gap_y": 0},
    "l7159": {"name": "24 per sheet · 63.5 × 33.9 mm (e.g. Avery L7159)", "cols": 3, "rows": 8, "w": 63.5,
              "h": 33.9, "top": 13.05, "left": 6.45, "gap_x": 2.5, "gap_y": 0},
    "plain": {"name": "Plain A4 paper · 3 × 7, with cut lines", "cols": 3, "rows": 7, "w": 63.5, "h": 38.1,
              "top": 15.15, "left": 7.25, "gap_x": 2.5, "gap_y": 0},
}


@login_required
@require_GET
def labels(request):
    """Label sheets for: one unit (?unit=), one item (?item=) or the asset register's filters."""
    qs = Asset.objects.visible_to(request.user).select_related("item", "venue")
    title = "Labels"
    if request.GET.getlist("unit"):
        ids = [int(x) for x in request.GET.getlist("unit") if x.isdigit()]
        units = list(qs.filter(pk__in=ids).order_by("id"))
        title = f"Label for {unit_code(units[0])}" if len(units) == 1 else f"{len(units)} labels"
    elif request.GET.get("item", "").isdigit():
        units = list(qs.filter(item_id=int(request.GET["item"])).order_by("id"))
        title = f"Labels: {units[0].item.item_name}" if units else title
    else:
        f = AssetFilter.from_request(request)
        units = list(f.units(request.user).select_related("item", "venue")
                     .order_by("item__category__sort_order", "item__item_name", "item_id", "id")[:MAX_LABELS + 1])
        title = "Labels: asset register"
    if not units:
        raise Http404("No units to label.")
    truncated = len(units) > MAX_LABELS
    units = units[:MAX_LABELS]

    layout_key = request.GET.get("layout", "l7160")
    layout = LABEL_LAYOUTS.get(layout_key, LABEL_LAYOUTS["l7160"])
    per_sheet = layout["cols"] * layout["rows"]
    try:
        skip = max(0, min(per_sheet - 1, int(request.GET.get("start", "1")) - 1))
    except ValueError:
        skip = 0
    cells = [None] * skip + [
        {"unit": u, "code": unit_code(u), "qr": qr_svg(unit_url(request, u))} for u in units
    ]
    sheets = [cells[i:i + per_sheet] for i in range(0, len(cells), per_sheet)]
    params = request.GET.copy()
    return render(request, "purchases/labels.html", {
        "title": title, "sheets": sheets, "layout": layout, "layout_key": layout_key, "layouts": LABEL_LAYOUTS,
        "count": len(units), "truncated": truncated, "start": skip + 1, "per_sheet": per_sheet,
        "positions": range(1, per_sheet + 1),
        "hidden_params": [(k, v) for k in params for v in params.getlist(k) if k not in ("layout", "start")],
        **_labels_parent(request, units),
    })

