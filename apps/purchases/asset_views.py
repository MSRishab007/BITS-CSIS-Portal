"""Asset register (every physical unit) and the per-item Units editor.

The register answers "what do we have, where is it, who looks after it and
does it work?", one row per unit, the way the department's inventory
spreadsheet is laid out. It respects the same visibility rule as purchases:
faculty see units of their own purchases, Admin/HoD see everything.
"""
import datetime
import io
from dataclasses import dataclass, field

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from apps.catalog.models import Category, Venue

from .forms import UnitFormSet
from .models import Asset, PurchaseItem, can_edit_purchase, shared_ips


def fy_start(today=None) -> datetime.date:
    """1 April of the current financial year."""
    today = today or timezone.localdate()
    return datetime.date(today.year if today.month >= 4 else today.year - 1, 4, 1)

PAGE_SIZE = 50


def _id_list(values) -> list[int]:
    return sorted({int(v) for v in values if str(v).isdigit()})


@dataclass
class AssetFilter:
    q: str = ""
    category: list[int] = field(default_factory=list)
    condition: str = ""
    status: str = "active"      # active (in service) | all | one Asset.Status value
    venue: int | None = None
    warranty: str = ""          # "" | active | expiring | expired | unknown
    check: str = ""             # "" | unverified (not checked this financial year) | shared_ip

    STATUS_CHOICES = [("active", "In service"), ("all", "All, incl. disposed")] + list(Asset.Status.choices)
    CHECK_CHOICES = [("", "No check"), ("unverified", "Not verified this year"), ("shared_ip", "IP used twice")]
    WARRANTY_CHOICES = [("", "Any warranty"), ("active", "Under warranty"), ("expiring", "Ending in 90 days"),
                        ("expired", "Expired"), ("unknown", "Not recorded")]

    @classmethod
    def from_request(cls, request):
        g = request.GET
        f = cls(q=g.get("q", "").strip()[:100], category=_id_list(g.getlist("category")))
        f.condition = g.get("condition", "") if g.get("condition", "") in Asset.Condition.values else ""
        status = g.get("status", "active")
        f.status = status if status in dict(cls.STATUS_CHOICES) else "active"
        f.venue = int(g["venue"]) if g.get("venue", "").isdigit() else None
        f.warranty = g.get("warranty", "") if g.get("warranty", "") in dict(cls.WARRANTY_CHOICES) else ""
        f.check = g.get("check", "") if g.get("check", "") in dict(cls.CHECK_CHOICES) else ""
        return f

    _user = None

    def units(self, user):
        self._user = user
        qs = Asset.objects.visible_to(user)
        if self.q:
            q = self.q
            qs = qs.filter(Q(serial_number__icontains=q) | Q(asset_tag__icontains=q) | Q(hostname__icontains=q)
                           | Q(ip_address__icontains=q) | Q(mac_address__icontains=q)
                           | Q(operating_system__icontains=q) | Q(administered_by__icontains=q)
                           | Q(role__icontains=q) | Q(rack__icontains=q) | Q(item__item_name__icontains=q)
                           | Q(item__gpu_model__icontains=q) | Q(item__cpu__icontains=q)
                           | Q(venue__name__icontains=q) | Q(item__purchase__invoice_number__icontains=q)
                           | Q(item__purchase__owner__full_name__icontains=q))
        if self.category:
            qs = qs.filter(item__category_id__in=self.category)
        if self.condition:
            qs = qs.filter(condition=self.condition)
        if self.status == "active":
            qs = qs.in_service()
        elif self.status != "all":
            qs = qs.filter(status=self.status)
        if self.venue:
            qs = qs.filter(venue_id=self.venue)
        if self.check == "unverified":
            qs = qs.filter(Q(last_verified_on__isnull=True) | Q(last_verified_on__lt=fy_start()))
        elif self.check == "shared_ip":
            ids = [pk for pks in shared_ips(Asset.objects.visible_to(self._user)).values() for pk in pks] \
                if self._user else []
            qs = qs.filter(pk__in=ids)
        if self.warranty:
            today = timezone.localdate()
            soon = today + datetime.timedelta(days=90)
            qs = {
                "active": qs.filter(item__warranty_end_date__gte=today),
                "expiring": qs.filter(item__warranty_end_date__gte=today, item__warranty_end_date__lte=soon),
                "expired": qs.filter(item__warranty_end_date__lt=today),
                "unknown": qs.filter(item__warranty_end_date__isnull=True),
            }[self.warranty]
        return qs

    def querystring(self, **drop) -> str:
        from urllib.parse import urlencode
        params = []
        if self.q and "q" not in drop:
            params.append(("q", self.q))
        if "category" not in drop:
            params += [("category", c) for c in self.category]
        for name in ("condition", "venue", "warranty", "check"):
            value = getattr(self, name)
            if value and name not in drop:
                params.append((name, value))
        if self.status != "active" and "status" not in drop:
            params.append(("status", self.status))
        return urlencode(params)

    @property
    def is_filtered(self) -> bool:
        return bool(self.q or self.category or self.condition or self.venue or self.warranty or self.check
                    or self.status != "active")

    def describe(self) -> list[tuple[str, str]]:
        rows = []
        if self.q:
            rows.append(("Search", self.q))
        if self.category:
            rows.append(("Category", ", ".join(Category.objects.filter(pk__in=self.category)
                                               .values_list("name", flat=True))))
        if self.condition:
            rows.append(("Condition", Asset.Condition(self.condition).label))
        rows.append(("Status", dict(self.STATUS_CHOICES)[self.status]))
        if self.venue:
            rows.append(("Venue", Venue.objects.filter(pk=self.venue).values_list("name", flat=True).first() or ""))
        if self.warranty:
            rows.append(("Warranty", dict(self.WARRANTY_CHOICES)[self.warranty]))
        if self.check:
            rows.append(("Check", dict(self.CHECK_CHOICES)[self.check]))
        return rows


UNIT_RELATED = ("item__category", "item__item_type", "item__funding_source", "item__purchase__vendor",
                "item__purchase__owner", "venue")


@login_required
@require_GET
def asset_register(request):
    f = AssetFilter.from_request(request)
    units = f.units(request.user)
    counts = {c: 0 for c in Asset.Condition.values}
    for row in units.order_by().values("condition").annotate(n=Count("pk")):
        counts[row["condition"]] = row["n"]
    page = Paginator(units.select_related(*UNIT_RELATED)
                     .order_by("item__category__sort_order", "item__item_name", "item_id", "id"),
                     PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "purchases/assets.html", {
        "f": f,
        "page": page,
        "querystring": f.querystring(),
        "querystring_without_condition": f.querystring(condition=True),
        "total": sum(counts.values()),
        "condition_counts": [(value, label, counts[value]) for value, label in Asset.Condition.choices],
        "categories": Category.objects.active(),
        "venues": Venue.objects.filter(units__in=Asset.objects.visible_to(request.user)).distinct().order_by("name"),
        "conditions": Asset.Condition.choices,
        "shared": set(shared_ips(Asset.objects.visible_to(request.user))),
    })


# --------------------------------------------------------------------------
# Excel export, laid out like the department's inventory sheet
# --------------------------------------------------------------------------
HEADER_FILL = PatternFill("solid", fgColor="101040")


def _warranty_text(item) -> str:
    """e.g. 'ProSupport ended 05 May 2025' or 'Warranty until 13 Oct 2029'."""
    if not item.warranty_end_date:
        return item.warranty_type
    verb = "ended" if item.warranty_end_date < timezone.localdate() else "until"
    return f"{item.warranty_type or 'Warranty'} {verb} {item.warranty_end_date:%d %b %Y}"


def _specs_text(item) -> str:
    lines = [item.spec_summary, item.specifications]
    return "\n".join(line for line in lines if line)


def build_register_xlsx(units, user, description) -> bytes:
    columns = [
        # (header, width, number format, getter)
        ("Category", 20, None, lambda u: u.item.category.name),
        ("Type", 16, None, lambda u: u.item.item_type.name),
        ("Make & model", 28, None, lambda u: u.item.item_name),
        ("Serial no. / service tag", 20, None, lambda u: u.serial_number),
        ("Asset tag", 14, None, lambda u: u.asset_tag),
        ("Technical specifications", 40, None, lambda u: _specs_text(u.item)),
        ("Installed OS", 16, None, lambda u: u.operating_system),
        ("Hostname", 16, None, lambda u: u.hostname),
        ("IP address", 16, None, lambda u: u.ip_address),
        ("MAC address", 19, None, lambda u: u.mac_address),
        ("Administered by", 22, None, lambda u: u.administered_by),
        ("Venue / room", 20, None, lambda u: u.venue.name if u.venue_id else ""),
        ("Rack", 12, None, lambda u: u.rack),
        ("Position in rack", 10, None, lambda u: u.rack_position),
        ("Role", 20, None, lambda u: u.role),
        ("Condition", 13, None, lambda u: u.get_condition_display()),
        ("Status", 16, None, lambda u: u.get_status_display()),
        ("Funding", 20, None, lambda u: u.item.funding_source.name),
        ("Project / grant no.", 18, None, lambda u: u.item.project_number),
        ("PO number", 16, None, lambda u: u.item.purchase.order_number),
        ("PO date", 12, "DD-MM-YYYY", lambda u: u.item.purchase.order_date),
        ("Invoice number", 16, None, lambda u: u.item.purchase.invoice_number),
        ("Invoice date", 12, "DD-MM-YYYY", lambda u: u.item.purchase.invoice_date or u.item.purchase.purchase_date),
        ("Vendor", 24, None, lambda u: u.item.purchase.vendor.name if u.item.purchase.vendor_id else ""),
        ("Warranty", 26, None, lambda u: _warranty_text(u.item)),
        ("Warranty end date", 13, "DD-MM-YYYY", lambda u: u.item.warranty_end_date),
        ("Expansion options", 30, None, lambda u: u.item.expansion_notes),
        ("Last verified", 12, "DD-MM-YYYY", lambda u: u.last_verified_on),
        ("Purchased by", 20, None, lambda u: u.item.purchase.owner.full_name),
        ("Record type", 14, None, lambda u: u.item.purchase.get_kind_display()),
        ("Remarks", 30, None, lambda u: "\n".join(x for x in (u.remarks, u.item.remarks) if x)),
    ]
    wb = Workbook()
    ws = wb.active
    ws.title = "Asset register"
    for c, (header, width, _, _) in enumerate(columns, start=1):
        cell = ws.cell(row=1, column=c, value=header)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(c)].width = width
    ws.row_dimensions[1].height = 32
    wrap = Alignment(vertical="top", wrap_text=True)
    r = 1
    for r, unit in enumerate(units.iterator(chunk_size=500), start=2):
        for c, (_, _, fmt, getter) in enumerate(columns, start=1):
            cell = ws.cell(row=r, column=c, value=getter(unit))
            cell.alignment = wrap
            if fmt:
                cell.number_format = fmt
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{max(r, 1)}"

    info = wb.create_sheet("About")
    rows = [("Exported", timezone.localtime().strftime("%d %b %Y, %H:%M")), ("Exported by", user.full_name),
            ("Units", r - 1)] + description
    rows.append(("Note", "One row per physical unit. Item details (specification, funding, invoice) repeat "
                         "for every unit of the same item."))
    for i, (k, v) in enumerate(rows, start=1):
        info.cell(row=i, column=1, value=k).font = Font(bold=True)
        info.cell(row=i, column=2, value=v)
    info.column_dimensions["A"].width = 16
    info.column_dimensions["B"].width = 90
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@login_required
@require_GET
def asset_export(request):
    f = AssetFilter.from_request(request)
    units = (f.units(request.user).select_related(*UNIT_RELATED)
             .order_by("item__category__sort_order", "item__item_name", "item_id", "id"))
    data = build_register_xlsx(units, request.user, f.describe())
    stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
    response = HttpResponse(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="asset-register-{stamp}.xlsx"'
    return response


# --------------------------------------------------------------------------
# Units editor: every unit of one item, as an editable grid
# --------------------------------------------------------------------------
def _suggestions(user):
    """Values offered in the grid's type-ahead lists."""
    def distinct(field_name):
        return sorted({v for v in Asset.objects.exclude(**{field_name: ""})
                       .values_list(field_name, flat=True).distinct()[:200]}, key=str.lower)
    people = list(get_user_model().objects.filter(is_active=True).order_by("full_name")
                  .values_list("full_name", flat=True))
    admins = sorted(set(distinct("administered_by")) | set(people), key=str.lower)
    return {
        "os": distinct("operating_system"),
        "admins": admins,
        "roles": sorted(set(distinct("role")) | {"Standalone server", "Cluster master node", "Cluster worker node",
                                                 "Storage server", "Workstation", "Spare"}, key=str.lower),
        "racks": distinct("rack"),
        "venues": list(Venue.objects.active().order_by("name").values_list("name", flat=True)),
    }


def _ip_clashes(item, user) -> list[str]:
    """'172.24.16.88 (also on Dell R740 XD D42G153)' for this item's units whose IP is used elsewhere."""
    shared = shared_ips(Asset.objects.all())
    mine = set(item.units.values_list("pk", flat=True))
    out = []
    for ip, ids in shared.items():
        if mine & set(ids):
            others = Asset.objects.filter(pk__in=set(ids) - mine).select_related("item")[:2]
            where = ", ".join(f"{o.item.item_name} {o.label}" for o in others) or "another unit of this item"
            out.append(f"{ip} (also on {where})")
    return out


GRID_COLUMNS = [  # (field, width class) in the order shown
    ("serial_number", "w-md"), ("asset_tag", "w-sm"), ("hostname", "w-sm"), ("ip_address", "w-md"),
    ("mac_address", "w-md"), ("operating_system", "w-md"), ("administered_by", "w-lg"), ("venue_name", "w-lg"),
    ("rack", "w-md"), ("rack_position", "w-xs"), ("role", "w-lg"), ("condition", "w-sm"), ("status", "w-md"),
    ("last_verified_on", "w-md"), ("remarks", "w-lg"),
]


@login_required
@require_http_methods(["GET", "POST"])
def item_units(request, pk, item_pk):
    item = get_object_or_404(
        PurchaseItem.objects.visible_to(request.user)
        .select_related("purchase__vendor", "purchase__owner", "category", "item_type", "venue"),
        pk=item_pk, purchase_id=pk)
    purchase = item.purchase
    can_edit = can_edit_purchase(request.user, purchase)
    if request.method == "POST" and not can_edit:
        raise PermissionDenied
    queryset = item.units.select_related("venue").order_by("id")

    if request.method == "POST" and request.POST.get("action") == "add":
        with transaction.atomic():
            item.quantity += 1
            item.save(update_fields=["quantity", "updated_at"])
            item.sync_units()
        messages.success(request, "Added a unit. Fill in its details below.")
        return redirect("purchases:units", pk=purchase.pk, item_pk=item.pk)

    formset = UnitFormSet(request.POST or None, queryset=queryset, prefix="units")
    if request.method == "POST":
        with transaction.atomic():
            if formset.is_valid():
                formset.save()  # saves changed units, deletes the ticked ones
                remaining = item.units.count()
                if remaining != item.quantity:
                    item.quantity = remaining
                    item.save(update_fields=["quantity", "updated_at"])
                messages.success(request, f"Saved {remaining} unit{'s' * (remaining != 1)} of {item.item_name}.")
                clashes = _ip_clashes(item, request.user)
                if clashes:
                    messages.warning(request, "IP address also used by another unit in service: " + "; ".join(clashes)
                                     + ". Check it isn't a typo or an old record.")
                return redirect("purchases:detail", pk=purchase.pk)
            transaction.set_rollback(True)  # undo venues typed on rows that failed

    if not can_edit:
        for form in formset:
            for bound in form.fields.values():
                bound.disabled = True
    return render(request, "purchases/units.html", {
        "ip_clashes": _ip_clashes(item, request.user) if request.method == "GET" else [],
        "grid_columns": GRID_COLUMNS,
        "item": item, "purchase": purchase, "formset": formset, "can_edit": can_edit,
        "suggestions": _suggestions(request.user), "today": timezone.localdate(),
    })
