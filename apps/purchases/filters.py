"""Filters shared by the purchase list, Excel export and analytics.

All three read the same query-string parameters, so a filtered view can be
exported, or analysed, exactly as it is shown:

  q         search text (invoice, PO, vendor, item, serial no., faculty)
  category  category id         funding   funding source id
  owner     faculty id (Admin/HoD only)
  period    this_fy | last_fy | last_12m | all | custom
  from, to  YYYY-MM-DD (used when period is custom, or set directly)
"""
import datetime
import re
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from apps.catalog.models import Category, FundingSource, Vendor, Venue

from .models import Purchase, PurchaseItem

PERIODS = [
    ("this_fy", "This financial year"),
    ("last_fy", "Last financial year"),
    ("last_12m", "Last 12 months"),
    ("all", "All time"),
    ("custom", "Custom dates"),
]


def financial_year_start(day: datetime.date) -> datetime.date:
    """Indian financial year starts on 1 April."""
    return datetime.date(day.year if day.month >= 4 else day.year - 1, 4, 1)


def fy_label(start: datetime.date) -> str:
    return f"FY {start.year}–{str(start.year + 1)[-2:]}"


def period_range(period: str, today: datetime.date | None = None):
    today = today or timezone.localdate()
    if period == "this_fy":
        start = financial_year_start(today)
        return start, datetime.date(start.year + 1, 3, 31)
    if period == "last_fy":
        this_start = financial_year_start(today)
        start = this_start.replace(year=this_start.year - 1)
        return start, datetime.date(start.year + 1, 3, 31)
    if period == "last_12m":
        # From the 1st of the month 11 months ago, through today (12 calendar months).
        y, m = today.year, today.month - 11
        if m <= 0:
            m += 12
            y -= 1
        return datetime.date(y, m, 1), today
    return None, None


def _parse_date(value):
    try:
        return datetime.date.fromisoformat(value) if value else None
    except ValueError:
        return None


def loose_pattern(word: str) -> str | None:
    """Regex matching `word` with optional separators between characters, for
    codes typed without their dashes ('inv55901' -> 'INV-55901'). None when
    not worth it (short, or not a code-like word)."""
    core = re.sub(r"[-\s/._]", "", word)
    if len(core) < 4 or not core.isalnum() or not any(c.isdigit() for c in core):
        return None
    return r"[-\s/._]?".join(re.escape(c) for c in core)


def match_hints(purchases, q: str) -> dict[int, tuple[str, str]]:
    """For rows that matched only through an item or a unit (not something shown
    in the row), say what matched: {purchase_id: ("serial", "8DX3LP3")}."""
    from apps.purchases.models import Asset
    words = q.split()[:6]
    if not words or not purchases:
        return {}
    ids = [p.pk for p in purchases]
    out: dict[int, tuple[str, str]] = {}

    def hit(value: str) -> bool:
        v = (value or "").lower()
        flat = re.sub(r"[-\s/._]", "", v)
        return any(w.lower() in v or (loose_pattern(w) and re.sub(r"[-\s/._]", "", w.lower()) in flat) for w in words)

    shown = {p.pk: " ".join(filter(None, [p.invoice_number, p.order_number, str(p.vendor or ""), p.owner.full_name])) for p in purchases}
    for a in Asset.objects.filter(item__purchase_id__in=ids).values(
            "item__purchase_id", "serial_number", "asset_tag", "ip_address", "hostname"):
        pid = a["item__purchase_id"]
        if pid in out or hit(shown[pid]):
            continue
        for key, label in (("serial_number", "serial"), ("asset_tag", "asset tag"), ("ip_address", "IP"), ("hostname", "host")):
            if hit(a[key] or ""):
                out[pid] = (label, a[key])
                break
    for it in PurchaseItem.objects.filter(purchase_id__in=ids).values("purchase_id", "item_name"):
        pid = it["purchase_id"]
        if pid not in out and not hit(shown[pid]) and hit(it["item_name"]):
            out[pid] = ("item", it["item_name"])
    return out


def _id_list(values) -> list[int]:
    """Unique positive ints from repeated query params, in the order given."""
    out = []
    for v in values:
        for part in str(v).split(","):
            part = part.strip()
            if part.isdigit() and int(part) not in out:
                out.append(int(part))
    return out


@dataclass
class PurchaseFilter:
    q: str = ""
    category: list[int] = field(default_factory=list)   # any of these categories
    funding: list[int] = field(default_factory=list)    # any of these funding sources
    vendor: list[int] = field(default_factory=list)     # bought from any of these vendors
    venue: list[int] = field(default_factory=list)      # with an item or unit at any of these locations
    owner: int | None = None
    period: str = "all"
    date_from: datetime.date | None = None
    date_to: datetime.date | None = None
    errors: list = field(default_factory=list)

    @classmethod
    def from_request(cls, request, default_period="all"):
        g = request.GET
        f = cls(q=g.get("q", "").strip())
        # ?category=1&category=3 (also accepts the older single ?category=1)
        f.category = _id_list(g.getlist("category"))
        f.funding = _id_list(g.getlist("funding"))
        f.vendor = _id_list(g.getlist("vendor"))
        f.venue = _id_list(g.getlist("venue"))
        if request.user.can_view_all_records and g.get("owner", "").isdigit():
            f.owner = int(g["owner"])
        f.period = g.get("period") or default_period
        if f.period not in dict(PERIODS):
            f.period = default_period
        if g.get("from") or g.get("to"):
            if "period" not in g:
                f.period = "custom"
        if f.period == "custom":
            f.date_from, f.date_to = _parse_date(g.get("from")), _parse_date(g.get("to"))
        else:
            f.date_from, f.date_to = period_range(f.period)
        return f

    # ---- applying -----------------------------------------------------------
    def purchases(self, user):
        qs = Purchase.objects.visible_to(user)
        if self.q:
            qs = qs.filter(self.search_q())
        if self.vendor:
            qs = qs.filter(vendor_id__in=self.vendor)
        if self.venue:
            qs = qs.filter(Q(items__venue_id__in=self.venue) | Q(items__units__venue_id__in=self.venue))
        if self.category:
            qs = qs.filter(items__category_id__in=self.category)
        if self.funding:
            qs = qs.filter(items__funding_source_id__in=self.funding)
        if self.owner:
            qs = qs.filter(owner_id=self.owner)
        if self.date_from:
            qs = qs.filter(purchase_date__gte=self.date_from)
        if self.date_to:
            qs = qs.filter(purchase_date__lte=self.date_to)
        if self.q or self.category or self.funding or self.venue:
            qs = qs.distinct()
        return qs

    # Fields searched, as (lookup, label shown when a row matched only through it)
    CODE_FIELDS = ("invoice_number", "order_number", "items__units__serial_number", "items__units__asset_tag")

    def search_q(self) -> Q:
        """Every word must match somewhere (invoice, PO, vendor, item, serial, asset
        tag, IP, hostname, faculty). Codes also match ignoring dashes, spaces,
        slashes and dots: 'inv55901' finds 'INV-55901'."""
        out = Q()
        for word in self.q.split()[:6]:
            w = Q(invoice_number__icontains=word) | Q(order_number__icontains=word) \
                | Q(vendor__name__icontains=word) | Q(items__item_name__icontains=word) \
                | Q(items__units__serial_number__icontains=word) | Q(items__units__asset_tag__icontains=word) \
                | Q(items__units__ip_address__icontains=word) | Q(items__units__hostname__icontains=word) \
                | Q(owner__full_name__icontains=word)
            loose = loose_pattern(word)
            if loose:
                for f in self.CODE_FIELDS:
                    w |= Q(**{f + "__iregex": loose})
            out &= w
        return out

    def items(self, user):
        """Items on matching invoices; category/funding filters apply per item."""
        qs = PurchaseItem.objects.visible_to(user).filter(
            purchase__in=self.purchases(user).values("pk"))
        if self.category:
            qs = qs.filter(category_id__in=self.category)
        if self.funding:
            qs = qs.filter(funding_source_id__in=self.funding)
        return qs

    # ---- describing -----------------------------------------------------------
    @property
    def item_level(self) -> bool:
        """True when filtering by item properties (so bill totals would overstate)."""
        return bool(self.category or self.funding)

    @property
    def filter_count(self) -> int:
        """Filters other than the search words (for the phone's Filters button)."""
        return (len(self.category) + len(self.funding) + len(self.vendor) + len(self.venue)
                + bool(self.owner) + bool(self.date_from or self.date_to))

    @property
    def is_filtered(self):
        return bool(self.q or self.category or self.funding or self.vendor or self.venue or self.owner
                    or self.date_from or self.date_to)

    def _names(self, model, ids):
        names = dict(model.objects.filter(pk__in=ids).values_list("pk", "name"))
        return [(i, names.get(i, "?")) for i in ids]

    def period_label(self):
        if not (self.date_from or self.date_to):
            return None
        label = dict(PERIODS).get(self.period, "Dates")
        if self.period in ("this_fy", "last_fy") and self.date_from:
            label = fy_label(self.date_from)
        rng = f"{self.date_from:%d %b %Y}" if self.date_from else "…"
        rng += f" – {self.date_to:%d %b %Y}" if self.date_to else " onwards"
        return f"{label} ({rng})" if self.period != "custom" else rng

    def describe(self) -> list[tuple[str, str]]:
        """Human-readable list of active filters (for exports and headings)."""
        out = []
        if self.period_label():
            out.append(("Period", self.period_label()))
        if self.category:
            out.append(("Category", ", ".join(n for _, n in self._names(Category, self.category))))
        if self.funding:
            out.append(("Funding", ", ".join(n for _, n in self._names(FundingSource, self.funding))))
        if self.vendor:
            out.append(("Vendor", ", ".join(n for _, n in self._names(Vendor, self.vendor))))
        if self.venue:
            out.append(("Location", ", ".join(n for _, n in self._names(Venue, self.venue))))
        if self.owner:
            out.append(("Faculty", get_user_model().objects.filter(pk=self.owner)
                        .values_list("full_name", flat=True).first() or "?"))
        if self.q:
            out.append(("Search", self.q))
        return out

    def chips(self):
        """Active filters as removable chips: [(label, value, querystring without it)].

        Each selected category / funding source is its own chip.
        """
        out = []
        if self.period != "all" and self.period_label():
            out.append(("Period", self.period_label(), self.querystring(period="all", drop_dates=True)))
        for pk, name in self._names(Category, self.category):
            out.append(("Category", name, self.querystring(category=[c for c in self.category if c != pk])))
        for pk, name in self._names(FundingSource, self.funding):
            out.append(("Funding", name, self.querystring(funding=[x for x in self.funding if x != pk])))
        for pk, name in self._names(Vendor, self.vendor):
            out.append(("Vendor", name, self.querystring(vendor=[x for x in self.vendor if x != pk])))
        for pk, name in self._names(Venue, self.venue):
            out.append(("Location", name, self.querystring(venue=[x for x in self.venue if x != pk])))
        if self.owner:
            name = get_user_model().objects.filter(pk=self.owner).values_list("full_name", flat=True).first() or "?"
            out.append(("Faculty", name, self.querystring(owner=None)))
        if self.q:
            out.append(("Search", self.q, self.querystring(q="")))
        return out

    _KEEP = object()

    def querystring(self, period=None, category=_KEEP, funding=_KEEP, owner=_KEEP, q=_KEEP, drop_dates=False,
                    vendor=_KEEP, venue=_KEEP) -> str:
        """Query string for these filters, optionally with some values changed.

        querystring(category=[3]) -> same filters but only category 3 (chart drill-down).
        """
        from urllib.parse import urlencode
        keep = PurchaseFilter._KEEP
        params = [("period", period or self.period)]
        if params[0][1] == "custom" and not drop_dates:
            if self.date_from:
                params.append(("from", self.date_from.isoformat()))
            if self.date_to:
                params.append(("to", self.date_to.isoformat()))
        qv = self.q if q is keep else q
        if qv:
            params.append(("q", qv))
        for c in (self.category if category is keep else category or []):
            params.append(("category", c))
        for x in (self.funding if funding is keep else funding or []):
            params.append(("funding", x))
        for x in (self.vendor if vendor is keep else vendor or []):
            params.append(("vendor", x))
        for x in (self.venue if venue is keep else venue or []):
            params.append(("venue", x))
        ov = self.owner if owner is keep else owner
        if ov:
            params.append(("owner", ov))
        return urlencode(params)

    def drill(self, param: str, value) -> str:
        """Query string that narrows to exactly one category / funding source / faculty."""
        return self.querystring(**{param: [value] if param in ("category", "funding") else value})

    def form_context(self, user):
        visible = Purchase.objects.visible_to(user)
        # Short, specific labels for the period picker: "FY 2026–27", "FY 2025–26"
        this_start = period_range("this_fy")[0]
        last_start = period_range("last_fy")[0]
        names = {"this_fy": fy_label(this_start), "last_fy": fy_label(last_start)}
        return {
            "f": self,
            "periods": [(v, names.get(v, label)) for v, label in PERIODS],
            "categories": Category.objects.active(),
            "funding_sources": FundingSource.objects.active(),
            # Only vendors and locations that appear on invoices this person can see
            "vendors": Vendor.objects.filter(Q(pk__in=visible.values("vendor_id")) | Q(pk__in=self.vendor)).order_by("name"),
            "venues": Venue.objects.filter(Q(pk__in=PurchaseItem.objects.filter(purchase__in=visible).values("venue_id"))
                                           | Q(units__item__purchase__in=visible) | Q(pk__in=self.venue)).distinct().order_by("name"),
            "owners": get_user_model().objects.filter(purchases__isnull=False).distinct().order_by("full_name")
            if user.can_view_all_records else None,
        }
