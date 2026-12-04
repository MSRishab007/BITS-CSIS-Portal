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
from dataclasses import dataclass, field

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from apps.catalog.models import Category, FundingSource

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
            qs = qs.filter(Q(invoice_number__icontains=self.q) | Q(order_number__icontains=self.q)
                           | Q(vendor__name__icontains=self.q) | Q(items__item_name__icontains=self.q)
                           | Q(items__units__serial_number__icontains=self.q)
                           | Q(items__units__asset_tag__icontains=self.q)
                           | Q(items__units__ip_address__icontains=self.q)
                           | Q(items__units__hostname__icontains=self.q)
                           | Q(owner__full_name__icontains=self.q))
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
        if self.q or self.category or self.funding:
            qs = qs.distinct()
        return qs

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
    def is_filtered(self):
        return bool(self.q or self.category or self.funding or self.owner or self.date_from or self.date_to)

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
        if self.owner:
            name = get_user_model().objects.filter(pk=self.owner).values_list("full_name", flat=True).first() or "?"
            out.append(("Faculty", name, self.querystring(owner=None)))
        if self.q:
            out.append(("Search", self.q, self.querystring(q="")))
        return out

    _KEEP = object()

    def querystring(self, period=None, category=_KEEP, funding=_KEEP, owner=_KEEP, q=_KEEP, drop_dates=False) -> str:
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
        ov = self.owner if owner is keep else owner
        if ov:
            params.append(("owner", ov))
        return urlencode(params)

    def drill(self, param: str, value) -> str:
        """Query string that narrows to exactly one category / funding source / faculty."""
        return self.querystring(**{param: [value] if param in ("category", "funding") else value})

    def form_context(self, user):
        return {
            "f": self,
            "periods": PERIODS,
            "categories": Category.objects.active(),
            "funding_sources": FundingSource.objects.active(),
            "owners": get_user_model().objects.filter(purchases__isnull=False).distinct().order_by("full_name")
            if user.can_view_all_records else None,
        }
