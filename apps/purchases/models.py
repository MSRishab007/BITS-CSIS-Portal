"""Invoices (Purchase), the items on them (PurchaseItem), and the physical
units of each item (Asset).

* Purchase      one invoice/bill, or an "existing asset" record for
                equipment bought before the portal (no bill details needed).
* PurchaseItem  one line: what was bought, how many, funding, warranty and
                (for computers/servers) the hardware specification.
* Asset         one physical unit of an item: its own serial number, asset
                tag, IP address, OS, who administers it, room, rack position,
                working condition and lifecycle status. An item always has
                exactly `quantity` units.
"""
import datetime
import os
import re
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, validate_ipv46_address
from django.db import models
from django.db.models import Q, Sum
from django.db.models.functions import Lower
from django.utils import timezone
from simple_history.models import HistoricalRecords

from apps.catalog.models import Category, CustomField, FundingSource, ItemType, Vendor, Venue, clean_extra
from apps.core.models import TimeStampedModel

from .validators import validate_bill_file


def bill_upload_to(instance, filename):
    """bills/2026/3f2c…e1.pdf — a random name, so file URLs can't be guessed."""
    ext = os.path.splitext(filename)[1].lower()
    return f"bills/{timezone.now():%Y}/{uuid.uuid4().hex}{ext}"


def can_edit_purchase(user, purchase) -> bool:
    """Owner can edit their own invoice; Admin/HoD can edit any."""
    return user.is_authenticated and (user.can_view_all_records or purchase.owner_id == user.pk)


class PurchaseQuerySet(models.QuerySet):
    def visible_to(self, user):
        """Admin/HoD see every invoice; faculty see only their own."""
        if not user.is_authenticated:
            return self.none()
        if user.can_view_all_records:
            return self
        return self.filter(owner=user)

    def owned_by(self, user):
        """Only `user`'s own invoices, whatever their role.

        Used by the "add to one of my past invoices" picker.
        """
        return self.filter(owner=user)


class Purchase(TimeStampedModel):
    """One invoice/bill, or a record of equipment that has no bill on file."""

    class Kind(models.TextChoices):
        PURCHASE = "PURCHASE", "Purchase"
        EXISTING = "EXISTING", "Existing asset"

    kind = models.CharField(
        "record type", max_length=10, choices=Kind.choices, default=Kind.PURCHASE,
        help_text="'Existing asset' is for equipment already in the department whose bill details "
                  "aren't available. Vendor, invoice, date and amount are then optional.",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="purchases",
        help_text="Faculty member this purchase belongs to.",
    )
    vendor = models.ForeignKey(Vendor, on_delete=models.PROTECT, related_name="purchases", null=True, blank=True)
    invoice_number = models.CharField(max_length=60, blank=True)
    invoice_date = models.DateField(null=True, blank=True)
    order_number = models.CharField("order / PO number", max_length=60, blank=True)
    order_date = models.DateField("PO date", null=True, blank=True)
    purchase_date = models.DateField(
        null=True, blank=True,
        help_text="Used for financial-year reports. Usually the invoice date.",
    )
    delivery_date = models.DateField(null=True, blank=True)
    bill_amount = models.DecimalField(
        "bill amount (₹)", max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Total amount on the bill, including tax.",
    )
    bill_file = models.FileField(
        upload_to=bill_upload_to, blank=True, validators=[validate_bill_file],
        help_text="Optional. PDF, JPG, PNG or WEBP.",
    )
    remarks = models.TextField(blank=True)
    extra = models.JSONField(default=dict, blank=True, help_text="Values of admin-defined custom fields.")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", editable=False,
    )

    history = HistoricalRecords()
    objects = PurchaseQuerySet.as_manager()

    class Meta:
        ordering = ["-purchase_date", "-id"]
        constraints = [
            # The same bill can't be recorded twice (case-insensitive).
            models.UniqueConstraint("vendor", Lower("invoice_number"), condition=~Q(invoice_number=""),
                                    name="unique_invoice_per_vendor_ci"),
        ]
        indexes = [models.Index(fields=["owner", "-purchase_date"])]

    def __str__(self):
        parts = [self.reference]
        if self.vendor_id:
            parts.append(str(self.vendor))
        if self.purchase_date:
            parts.append(f"{self.purchase_date:%d %b %Y}")
        return " · ".join(parts)

    @property
    def is_existing(self) -> bool:
        return self.kind == self.Kind.EXISTING

    @property
    def reference(self) -> str:
        """Invoice number, or a stand-in for an existing asset without one."""
        if self.invoice_number:
            return self.invoice_number
        return f"Existing asset #{self.pk}" if self.pk else "Existing asset"

    def clean(self):
        super().clean()
        self.invoice_number = (self.invoice_number or "").strip()
        self.order_number = (self.order_number or "").strip()
        today = timezone.localdate()
        errors = {}
        if self.kind == self.Kind.PURCHASE:
            required = {"vendor": self.vendor_id, "invoice_number": self.invoice_number,
                        "purchase_date": self.purchase_date, "bill_amount": self.bill_amount}
            for name, value in required.items():
                if value in (None, ""):
                    errors[name] = "This is required for a purchase (choose 'Existing asset' if there's no bill)."
        for name in ("purchase_date", "invoice_date", "order_date"):
            value = getattr(self, name)
            if value and value > today:
                errors[name] = f"{self._meta.get_field(name).verbose_name.capitalize()} can't be in the future."
        if self.purchase_date and self.delivery_date and self.delivery_date < self.purchase_date:
            errors["delivery_date"] = "Delivery date can't be before the purchase date."
        if self.order_date and self.invoice_date and self.invoice_date < self.order_date:
            errors["invoice_date"] = "Invoice date can't be before the PO date."
        if self.vendor_id and self.invoice_number:
            clash = (Purchase.objects.filter(vendor_id=self.vendor_id, invoice_number__iexact=self.invoice_number)
                     .exclude(pk=self.pk).select_related("owner").first())
            if clash:
                who = "you" if clash.owner_id == self.owner_id else clash.owner.full_name
                errors["invoice_number"] = (
                    f"Invoice {clash.invoice_number} from {self.vendor} is already recorded by {who}."
                )
        # Skipped when a portal form has already checked (and reported) these.
        if not getattr(self, "_extra_checked_by_form", False):
            try:
                self.extra = clean_extra(CustomField.AppliesTo.PURCHASE, self.extra)
            except ValidationError as e:
                errors["extra"] = e.messages
        if errors:
            raise ValidationError(errors)

    @property
    def items_total(self) -> Decimal:
        return self.items.aggregate(t=Sum("amount"))["t"] or Decimal("0")


class PurchaseItemQuerySet(models.QuerySet):
    def visible_to(self, user):
        if not user.is_authenticated:
            return self.none()
        if user.can_view_all_records:
            return self
        return self.filter(purchase__owner=user)

    def warranty_expiring(self, within_days=30):
        today = timezone.localdate()
        return self.filter(
            warranty_end_date__gte=today,
            warranty_end_date__lte=today + datetime.timedelta(days=within_days),
        )


MAX_UNITS_PER_ITEM = 500


class PurchaseItem(TimeStampedModel):
    purchase = models.ForeignKey(Purchase, on_delete=models.CASCADE, related_name="items")
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="items")
    item_type = models.ForeignKey(ItemType, on_delete=models.PROTECT, related_name="items", verbose_name="type")
    item_name = models.CharField(max_length=200, help_text="Make and model, e.g. 'Dell Precision 3660'.")
    quantity = models.PositiveIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(MAX_UNITS_PER_ITEM)],
        help_text="Number of units. Each unit gets its own record (serial number, IP, location…).",
    )
    amount = models.DecimalField(
        "amount (₹)", max_digits=12, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal("0"))],
        help_text="Optional: this item's total cost (all units).",
    )

    funding_source = models.ForeignKey(FundingSource, on_delete=models.PROTECT, related_name="items")
    project_number = models.CharField("project / grant no.", max_length=60, blank=True)
    principal_investigator = models.CharField("PI name", max_length=120, blank=True)

    venue = models.ForeignKey(
        Venue, on_delete=models.SET_NULL, null=True, blank=True, related_name="items",
        help_text="Where the units are placed. Individual units can be moved on the Units page.",
    )
    warranty_end_date = models.DateField(null=True, blank=True)
    warranty_type = models.CharField(
        max_length=60, blank=True, help_text="e.g. ProSupport, Basic, Next business day, AMC.",
    )

    # Hardware specification (mainly for computers, servers and GPUs). Same
    # for every unit of the item; a unit's own remarks can note differences.
    cpu = models.CharField("CPU", max_length=160, blank=True, help_text="e.g. AMD EPYC 7502, 32 cores.")
    ram_gb = models.PositiveIntegerField("RAM (GB per unit)", null=True, blank=True)
    gpu_model = models.CharField("GPU model", max_length=80, blank=True, help_text="e.g. NVIDIA A100 80GB.")
    gpus_per_unit = models.PositiveSmallIntegerField("GPUs per unit", null=True, blank=True)
    storage = models.CharField(max_length=160, blank=True, help_text="e.g. 2 × 2.4 TB HDD + 4 × 1.2 TB SSD.")
    specifications = models.TextField("other specifications", blank=True)
    expansion_notes = models.TextField(
        "expansion / upgrade options", blank=True, help_text="Free slots, supported upgrades, extensibility.",
    )

    remarks = models.TextField(blank=True)
    extra = models.JSONField(default=dict, blank=True, help_text="Values of admin-defined custom fields.")

    history = HistoricalRecords()
    objects = PurchaseItemQuerySet.as_manager()

    class Meta:
        ordering = ["purchase", "id"]
        indexes = [
            models.Index(fields=["category"]),
            models.Index(fields=["warranty_end_date"]),
        ]

    def __str__(self):
        return f"{self.item_name} × {self.quantity}"

    def clean(self):
        super().clean()
        errors = {}
        if self.item_type_id and self.category_id and self.item_type.category_id != self.category_id:
            errors["item_type"] = f"'{self.item_type.name}' is not a type under {self.category.name}."
        if self.funding_source_id and self.funding_source.requires_project_details and not self.project_number.strip():
            errors["project_number"] = f"Project / grant number is required for {self.funding_source.name}."
        # getattr: works for a purchase that is still being created (not saved yet)
        purchase = getattr(self, "purchase", None)
        if (self.warranty_end_date and purchase is not None and purchase.purchase_date
                and self.warranty_end_date < purchase.purchase_date):
            errors["warranty_end_date"] = "Warranty can't end before the purchase date."
        if self.gpus_per_unit and not self.gpu_model.strip():
            errors["gpu_model"] = "Enter the GPU model."
        if not getattr(self, "_extra_checked_by_form", False):
            try:
                self.extra = clean_extra(
                    CustomField.AppliesTo.ITEM, self.extra,
                    category=self.category if self.category_id else None,
                )
            except ValidationError as e:
                errors["extra"] = e.messages
        if errors:
            raise ValidationError(errors)

    @property
    def has_hardware_specs(self) -> bool:
        return bool(self.cpu or self.ram_gb or self.gpu_model or self.storage or self.specifications)

    @property
    def spec_summary(self) -> str:
        """One line, e.g. 'AMD EPYC 7502 · 256 GB RAM · 1 × NVIDIA A100 80GB · 2 × 2.4 TB HDD'."""
        parts = [self.cpu]
        if self.ram_gb:
            parts.append(f"{self.ram_gb} GB RAM")
        if self.gpu_model:
            parts.append(f"{self.gpus_per_unit or 1} × {self.gpu_model}")
        parts.append(self.storage)
        return " · ".join(p for p in parts if p)

    @property
    def warranty_state(self) -> str:
        """'active', 'expiring' (within 90 days), 'expired' or '' (unknown)."""
        if not self.warranty_end_date:
            return ""
        days = (self.warranty_end_date - timezone.localdate()).days
        return "expired" if days < 0 else "expiring" if days <= 90 else "active"

    # ---- units ------------------------------------------------------------
    def sync_units(self, serials=None, old_venue_id=None):
        """Make the item have exactly `quantity` units.

        * New units are created at the item's venue.
        * Extra units (from the end) are removed. Forms check first that
          those units have no details recorded.
        * `serials`: list of serial numbers, given to the units in order.
        * When the item's venue changed, units that were still at the old
          venue (or had none) move with it; units moved individually stay.
        """
        units = list(self.units.order_by("id"))
        for unit in units[self.quantity:]:
            unit.delete()
        units = units[:self.quantity]
        for _ in range(len(units), self.quantity):
            units.append(Asset.objects.create(item=self, venue_id=self.venue_id))
        venue_changed = old_venue_id is not None and old_venue_id != self.venue_id
        for i, unit in enumerate(units):
            changed = False
            if serials is not None:
                serial = serials[i] if i < len(serials) else ""
                if unit.serial_number != serial:
                    unit.serial_number = serial
                    changed = True
            if venue_changed and unit.venue_id in (old_venue_id, None):
                unit.venue_id = self.venue_id
                changed = True
            if changed:
                unit.save()
        return units

    def removable_units_problem(self, new_quantity: int) -> str:
        """Why the quantity can't be lowered to `new_quantity` ('' if it can)."""
        if not self.pk:
            return ""
        dropped = list(self.units.order_by("id")[new_quantity:])
        busy = [u for u in dropped if u.has_details]
        if not busy:
            return ""
        names = ", ".join(u.label for u in busy[:3])
        return (f"Can't reduce to {new_quantity}: the last {len(dropped)} unit(s) include {names}, which "
                f"{'has' if len(busy) == 1 else 'have'} details recorded. Remove the right units on the "
                f"Units page instead.")


class AssetQuerySet(models.QuerySet):
    def visible_to(self, user):
        if not user.is_authenticated:
            return self.none()
        if user.can_view_all_records:
            return self
        return self.filter(item__purchase__owner=user)

    def in_service(self):
        """Units still with the department (not disposed or transferred out)."""
        return self.exclude(status__in=[Asset.Status.DISPOSED, Asset.Status.TRANSFERRED])


def shared_ips(units) -> dict[str, list[int]]:
    """IP addresses used by more than one unit in service: {ip: [unit ids]}.

    Two machines on one address is usually a typo or a stale record. It's a
    warning rather than an error, since a cluster can share a virtual IP.
    """
    seen: dict[str, list[int]] = {}
    for pk, value in units.in_service().exclude(ip_address="").values_list("pk", "ip_address"):
        for ip in re.split(r"[,\s]+", value.strip()):
            if ip:
                seen.setdefault(ip, []).append(pk)
    return {ip: ids for ip, ids in seen.items() if len(ids) > 1}


def validate_ip_list(value: str):
    """One or more IPv4/IPv6 addresses separated by commas or spaces."""
    for part in re.split(r"[,\s]+", value.strip()):
        if part:
            try:
                validate_ipv46_address(part)
            except ValidationError:
                raise ValidationError(f"'{part}' is not a valid IP address.")


MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")


def validate_mac_list(value: str):
    for part in re.split(r"[,\s]+", value.strip()):
        if part and not MAC_RE.match(part):
            raise ValidationError(f"'{part}' is not a MAC address (like 3C:EC:EF:12:34:56).")


TOKEN_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: easy to read aloud


def new_public_token() -> str:
    """Random code for a unit's QR label, e.g. 'k7mq2xv9da' (31^10 ≈ 8 × 10^14 possibilities,
    so codes can't be guessed or listed). Always contains a letter, so it never
    looks like a plain number."""
    import secrets
    while True:
        token = "".join(secrets.choice(TOKEN_ALPHABET) for _ in range(10))
        if any(c.isalpha() for c in token):
            return token


class Asset(TimeStampedModel):
    """One physical unit of a purchased item."""

    class Condition(models.TextChoices):
        WORKING = "WORKING", "Working"
        NOT_WORKING = "NOT_WORKING", "Not working"
        REPAIR = "REPAIR", "Under repair"
        UNKNOWN = "UNKNOWN", "Not checked"

    class Status(models.TextChoices):
        IN_USE = "IN_USE", "In use"
        IN_STORE = "IN_STORE", "In store / spare"
        TRANSFERRED = "TRANSFERRED", "Transferred out"
        DISPOSED = "DISPOSED", "Disposed / written off"

    item = models.ForeignKey(PurchaseItem, on_delete=models.CASCADE, related_name="units")
    serial_number = models.CharField("serial no. / service tag", max_length=80, blank=True)
    asset_tag = models.CharField(max_length=60, blank=True, help_text="Department or institute stock/asset number.")
    hostname = models.CharField(max_length=80, blank=True)
    ip_address = models.CharField(
        "IP address", max_length=200, blank=True, validators=[validate_ip_list],
        help_text="Several can be separated with commas.",
    )
    mac_address = models.CharField("MAC address", max_length=120, blank=True, validators=[validate_mac_list])
    operating_system = models.CharField("installed OS", max_length=80, blank=True)
    administered_by = models.CharField(
        max_length=120, blank=True, help_text="Who looks after it day to day, e.g. 'CSIS Technical Staff'.",
    )
    venue = models.ForeignKey(Venue, on_delete=models.SET_NULL, null=True, blank=True, related_name="units")
    rack = models.CharField(max_length=60, blank=True, help_text="Rack number or name, e.g. 'Rack 9 (CSIS)'.")
    rack_position = models.CharField("position in rack", max_length=20, blank=True, help_text="Slot or U, e.g. 'U12'.")
    role = models.CharField(max_length=80, blank=True, help_text="e.g. Cluster master node, Standalone server.")
    condition = models.CharField(max_length=12, choices=Condition.choices, default=Condition.WORKING)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.IN_USE)
    last_verified_on = models.DateField(
        "last physically verified", null=True, blank=True,
        help_text="Date of the last stock verification / physical check.",
    )
    remarks = models.TextField(blank=True)
    public_token = models.CharField(
        max_length=16, unique=True, default=new_public_token, editable=False,
        help_text="Random code in the unit's QR label; opens its public card.",
    )

    history = HistoricalRecords(excluded_fields=["public_token"])
    objects = AssetQuerySet.as_manager()

    class Meta:
        ordering = ["item", "id"]
        verbose_name = "unit"
        indexes = [models.Index(fields=["condition"]), models.Index(fields=["status"])]
        constraints = [
            models.UniqueConstraint(Lower("serial_number"), condition=~Q(serial_number=""),
                                    name="unique_unit_serial_ci"),
            models.UniqueConstraint(Lower("asset_tag"), condition=~Q(asset_tag=""), name="unique_unit_asset_tag_ci"),
        ]

    def __str__(self):
        return f"{self.item.item_name} · {self.label}"

    @property
    def label(self) -> str:
        return self.serial_number or self.asset_tag or self.hostname or f"unit #{self.pk}"

    @property
    def has_details(self) -> bool:
        """Anything recorded beyond the defaults (used before removing a unit)."""
        return bool(
            self.serial_number or self.asset_tag or self.hostname or self.ip_address or self.mac_address
            or self.operating_system or self.administered_by or self.rack or self.rack_position or self.role
            or self.remarks or self.last_verified_on
            or self.condition != self.Condition.WORKING or self.status != self.Status.IN_USE
        )

    @property
    def ip_list(self) -> list[str]:
        return [p for p in re.split(r"[,\s]+", self.ip_address.strip()) if p]

    @property
    def location(self) -> str:
        parts = [self.venue.name if self.venue_id else ""]
        if self.rack:
            parts.append(self.rack + (f" · {self.rack_position}" if self.rack_position else ""))
        elif self.rack_position:
            parts.append(f"position {self.rack_position}")
        return " · ".join(p for p in parts if p)

    def clean(self):
        super().clean()
        for name in ("serial_number", "asset_tag", "hostname", "ip_address", "mac_address", "operating_system",
                     "administered_by", "rack", "rack_position", "role"):
            setattr(self, name, " ".join((getattr(self, name) or "").split()))
        errors = {}
        others = Asset.objects.exclude(pk=self.pk).select_related("item__purchase")
        if self.serial_number:
            clash = others.filter(serial_number__iexact=self.serial_number).first()
            if clash:
                errors["serial_number"] = (f"Serial {clash.serial_number} is already recorded on "
                                           f"{clash.item.item_name} ({clash.item.purchase.reference}).")
        if self.asset_tag:
            clash = others.filter(asset_tag__iexact=self.asset_tag).first()
            if clash:
                errors["asset_tag"] = (f"Asset tag {clash.asset_tag} is already used by "
                                       f"{clash.item.item_name} ({clash.item.purchase.reference}).")
        if self.last_verified_on and self.last_verified_on > timezone.localdate():
            errors["last_verified_on"] = "Verification date can't be in the future."
        if errors:
            raise ValidationError(errors)


# --------------------------------------------------------------------------
# Unit log: things that happen to a unit after it's bought
# --------------------------------------------------------------------------
def event_upload_to(instance, filename):
    """unit-docs/2026/3f2c…e1.pdf: random names, like bills."""
    ext = os.path.splitext(filename)[1].lower()
    return f"unit-docs/{timezone.now():%Y}/{uuid.uuid4().hex}{ext}"


class UnitEvent(TimeStampedModel):
    """One entry in a unit's log: a repair, a handover, a move, a check…

    Saving an event also updates the unit where it should (see apply()):
    a handover changes "administered by", a repair marks it under repair,
    a disposal sets its status, and so on. The unit's own change history
    records those updates too.
    """

    class Kind(models.TextChoices):
        REPAIR = "REPAIR", "Repair / service"
        HANDOVER = "HANDOVER", "Handover"
        MOVE = "MOVE", "Moved"
        VERIFICATION = "VERIFICATION", "Physical verification"
        UPGRADE = "UPGRADE", "Upgrade / part change"
        NOTE = "NOTE", "Note"
        TRANSFER = "TRANSFER", "Transferred out"
        DISPOSAL = "DISPOSAL", "Disposed / written off"

    class Outcome(models.TextChoices):
        FIXED = "FIXED", "Fixed"
        REPLACED = "REPLACED", "Replaced by vendor"
        NOT_REPAIRABLE = "NOT_REPAIRABLE", "Not repairable"

    unit = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="events")
    kind = models.CharField(max_length=14, choices=Kind.choices)
    date = models.DateField(default=timezone.localdate, help_text="When it happened.")
    summary = models.CharField(max_length=200, blank=True, help_text="One line, e.g. 'PSU failed, sent to Dell'.")
    details = models.TextField(blank=True)
    reference = models.CharField(
        "reference no.", max_length=80, blank=True,
        help_text="Service ticket, office order, approval or letter number.",
    )
    # Repairs
    service_by = models.CharField("serviced by", max_length=120, blank=True, help_text="Vendor or technician.")
    cost = models.DecimalField("cost (₹)", max_digits=12, decimal_places=2, null=True, blank=True,
                               validators=[MinValueValidator(Decimal("0"))])
    resolved_on = models.DateField(null=True, blank=True)
    outcome = models.CharField(max_length=16, choices=Outcome.choices, blank=True)
    # Handover / transfer
    from_person = models.CharField("from", max_length=120, blank=True)
    to_person = models.CharField("to", max_length=120, blank=True)
    # Move
    to_venue = models.ForeignKey(Venue, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                                 verbose_name="to venue")
    to_rack = models.CharField("to rack", max_length=60, blank=True)
    to_position = models.CharField("to position", max_length=20, blank=True)
    # Verification
    condition_found = models.CharField("condition found", max_length=12, choices=Asset.Condition.choices, blank=True)

    attachment = models.FileField(upload_to=event_upload_to, blank=True, validators=[validate_bill_file],
                                  help_text="Optional: service report, handover note, approval (PDF or image).")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")

    history = HistoricalRecords()

    class Meta:
        ordering = ["-date", "-created_at"]
        indexes = [models.Index(fields=["unit", "-date"]), models.Index(fields=["kind"])]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.unit.label} · {self.date:%d %b %Y}"

    @property
    def is_open_repair(self) -> bool:
        return self.kind == self.Kind.REPAIR and not self.resolved_on

    @property
    def headline(self) -> str:
        """What the timeline shows in bold."""
        k = self.Kind
        if self.kind == k.HANDOVER:
            return f"Handed over to {self.to_person}" if self.to_person else "Handover"
        if self.kind == k.TRANSFER:
            return f"Transferred to {self.to_person}" if self.to_person else "Transferred out"
        if self.kind == k.MOVE:
            where = " · ".join(x for x in [self.to_venue.name if self.to_venue_id else "", self.to_rack,
                                           self.to_position] if x)
            return f"Moved to {where}" if where else "Moved"
        if self.kind == k.REPAIR:
            return f"Repair · {self.get_outcome_display()}" if self.resolved_on else "Sent for repair"
        return self.get_kind_display()

    def clean(self):
        super().clean()
        k, errors = self.Kind, {}
        today = timezone.localdate()
        if self.date and self.date > today:
            errors["date"] = "The date can't be in the future."
        if self.kind in (k.HANDOVER, k.TRANSFER) and not self.to_person.strip():
            errors["to_person"] = "Say who it went to."
        if self.kind == k.MOVE and not (self.to_venue_id or self.to_rack or self.to_position):
            errors["to_venue"] = "Give the new venue, rack or position."
        if self.kind in (k.NOTE, k.UPGRADE) and not (self.summary.strip() or self.details.strip()):
            errors["summary"] = "Write what happened."
        if self.resolved_on:
            if self.kind != k.REPAIR:
                self.resolved_on = None
            elif self.date and self.resolved_on < self.date:
                errors["resolved_on"] = "It can't be resolved before it was reported."
            elif not self.outcome:
                errors["outcome"] = "Choose the outcome."
        if errors:
            raise ValidationError(errors)

    def apply(self):
        """Update the unit to match this event. Returns the fields changed."""
        u, k = self.unit, self.Kind
        changes = {}
        if self.kind == k.HANDOVER:
            changes["administered_by"] = self.to_person.strip()
        elif self.kind == k.MOVE:
            if self.to_venue_id:
                changes["venue_id"] = self.to_venue_id
            if self.to_rack:
                changes["rack"] = self.to_rack
            if self.to_position:
                changes["rack_position"] = self.to_position
        elif self.kind == k.VERIFICATION:
            if not u.last_verified_on or self.date >= u.last_verified_on:
                changes["last_verified_on"] = self.date
            if self.condition_found:
                changes["condition"] = self.condition_found
        elif self.kind == k.REPAIR:
            if not self.resolved_on:
                changes["condition"] = Asset.Condition.REPAIR
            else:
                changes["condition"] = (Asset.Condition.NOT_WORKING if self.outcome == self.Outcome.NOT_REPAIRABLE
                                        else Asset.Condition.WORKING)
        elif self.kind == k.TRANSFER:
            changes["status"] = Asset.Status.TRANSFERRED
        elif self.kind == k.DISPOSAL:
            changes["status"] = Asset.Status.DISPOSED
        changed = {f: v for f, v in changes.items() if getattr(u, f) != v}
        if changed:
            for f, v in changed.items():
                setattr(u, f, v)
            u.save()
        return changed


class WarrantyReminder(models.Model):
    """One warranty reminder that was emailed (send_warranty_reminders).

    `days_before` is the reminder stage (e.g. 60, 30 or 7 days before the end
    date). Keyed on the end date too, so if a warranty is extended, its
    reminders start again for the new date. Never edited by hand.
    """

    item = models.ForeignKey(PurchaseItem, on_delete=models.CASCADE, related_name="warranty_reminders")
    warranty_end_date = models.DateField()
    days_before = models.PositiveSmallIntegerField()
    sent_to = models.CharField(max_length=254)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sent_at"]
        constraints = [models.UniqueConstraint(fields=["item", "warranty_end_date", "days_before"],
                                               name="one_reminder_per_stage")]

    def __str__(self):
        return f"{self.item} · {self.days_before} days before {self.warranty_end_date}"
