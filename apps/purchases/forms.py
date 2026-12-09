"""Forms for entering invoices and items.

* Vendor: pick an existing one (hidden `vendor` id) or type a new name
  (`vendor_name`). A typed name that matches an existing vendor (ignoring
  case, spaces and punctuation) uses that vendor instead of a duplicate.
* Custom fields: one form field per active CustomField, named
  `extra__<key>`. Values are validated and stored in the `extra` column.
"""
from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone
from django.forms import inlineformset_factory

from apps.accounts.forms import add_email_domain_button
from apps.accounts.pending import OwnerError, resolve_owner
from apps.catalog.models import (
    Category, CustomField, FundingSource, ItemType, Vendor, Venue, clean_extra, normalize_vendor_name,
)

from .models import MAX_UNITS_PER_ITEM, Asset, Purchase, PurchaseItem, UnitEvent

EXTRA_PREFIX = "extra__"
DATE_WIDGET = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def active_or_current(queryset, current_id):
    """Active entries, plus the one already chosen (even if now inactive)."""
    qs = queryset.filter(is_active=True)
    if current_id:
        qs = queryset.filter(pk=current_id) | qs
    return qs.distinct()


def custom_form_field(cf: CustomField) -> forms.Field:
    """Build a form field for a CustomField.

    Always optional here: whether it's required can depend on the item's
    category, so `clean_extra` enforces that.
    """
    common = {"label": cf.label, "required": False, "help_text": cf.help_text}
    t = CustomField.FieldType
    if cf.field_type == t.NUMBER:
        return forms.DecimalField(**common)
    if cf.field_type == t.DATE:
        return forms.DateField(widget=DATE_WIDGET, **common)
    if cf.field_type == t.CHOICE:
        return forms.ChoiceField(choices=[("", "—")] + [(c, c) for c in cf.choice_list], **common)
    if cf.field_type == t.BOOLEAN:
        return forms.ChoiceField(choices=[("", "—"), ("yes", "Yes"), ("no", "No")], **common)
    return forms.CharField(max_length=500, **common)


class CustomFieldsMixin:
    """Adds `extra__<key>` fields and copies their values into `extra`."""

    applies_to: str = ""

    def add_custom_fields(self):
        self.custom_fields = list(
            CustomField.objects.active().filter(applies_to=self.applies_to).prefetch_related("categories")
        )
        stored = self.instance.extra or {}
        for cf in self.custom_fields:
            name = EXTRA_PREFIX + cf.key
            self.fields[name] = custom_form_field(cf)
            value = stored.get(cf.key)
            if cf.field_type == CustomField.FieldType.BOOLEAN and value is not None:
                value = "yes" if value else "no"
            self.initial.setdefault(name, value)

    def extra_bound_fields(self):
        """[(bound field, CustomField)] for templates."""
        return [(self[EXTRA_PREFIX + cf.key], cf) for cf in self.custom_fields]

    def clean_custom_fields(self, category=None):
        raw = {cf.key: self.cleaned_data.get(EXTRA_PREFIX + cf.key) for cf in self.custom_fields}
        # Errors are attached to each extra__<key> field here, so the model
        # doesn't need to check (and report) the same values again.
        self.instance._extra_checked_by_form = True
        try:
            self.instance.extra = clean_extra(self.applies_to, raw, category=category)
        except ValidationError as e:
            for key, messages in e.message_dict.items():
                self.add_error(EXTRA_PREFIX + key, messages)


class PurchaseForm(CustomFieldsMixin, forms.ModelForm):
    applies_to = CustomField.AppliesTo.PURCHASE

    vendor = forms.ModelChoiceField(queryset=Vendor.objects.all(), required=False, widget=forms.HiddenInput)
    vendor_name = forms.CharField(label="Vendor", max_length=200, required=False)
    # HoD/Admin: the owner may be a faculty member who isn't in the portal yet.
    new_owner_email = forms.CharField(label="Their BITS email", max_length=254, required=False,
                                      widget=forms.EmailInput(attrs={"autocomplete": "off"}))
    new_owner_name = forms.CharField(label="Their name", max_length=150, required=False,
                                     help_text="Optional; taken from the email if left blank.")

    class Meta:
        model = Purchase
        fields = ("kind", "owner", "vendor", "invoice_number", "invoice_date", "order_number", "order_date",
                  "purchase_date", "delivery_date", "bill_amount", "bill_file", "remarks")
        widgets = {
            "kind": forms.RadioSelect,
            "purchase_date": DATE_WIDGET,
            "delivery_date": DATE_WIDGET,
            "invoice_date": DATE_WIDGET,
            "order_date": DATE_WIDGET,
            "remarks": forms.Textarea(attrs={"rows": 2}),
            "invoice_number": forms.TextInput(attrs={"autocomplete": "off"}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if user.can_view_all_records:
            # Admin/HoD can record a purchase on behalf of a faculty member.
            User = get_user_model()
            people = User.objects.filter(Q(is_active=True) | Q(pending=True))
            if self.instance.owner_id:
                people = people | User.objects.filter(pk=self.instance.owner_id)
            self.fields["owner"].queryset = people.distinct().order_by("full_name")
            self.fields["owner"].label = "Purchased by"
            self.fields["owner"].required = False      # or a new email below
            self.fields["owner"].label_from_instance = (
                lambda u: f"{u.full_name} ({u.username})" + (" · not yet added" if u.pending else ""))
            if not self.instance.pk and not self.initial.get("owner"):
                self.initial["owner"] = user.pk
            add_email_domain_button(self.fields["new_owner_email"])
        else:
            del self.fields["owner"]
            del self.fields["new_owner_email"]
            del self.fields["new_owner_name"]
            if not self.instance.pk:
                self.instance.owner = user
        self.fields["vendor"].queryset = active_or_current(Vendor.objects.all(), self.instance.vendor_id)
        if self.instance.vendor_id:
            self.initial.setdefault("vendor_name", self.instance.vendor.name)
        self.fields["bill_amount"].widget.attrs.update({"step": "0.01", "min": "0", "inputmode": "decimal"})
        self.fields["kind"].widget.attrs["x-model"] = "kind"
        self.add_custom_fields()

    def clean(self):
        cleaned = super().clean()
        vendor = cleaned.get("vendor")
        name = (cleaned.get("vendor_name") or "").strip()

        if vendor is not None and normalize_vendor_name(name) not in ("", vendor.name_key):
            # The user picked a vendor, then edited the text: treat as typed name.
            vendor = None
        existing = cleaned.get("kind") == Purchase.Kind.EXISTING
        if vendor is None:
            if not normalize_vendor_name(name):
                if not existing:  # vendor is optional for an existing asset
                    self.add_error("vendor_name", "Choose a vendor or type a new vendor name.")
            else:
                # Uses the existing vendor if the name matches one; otherwise
                # creates it. The view runs inside a transaction, so if the
                # form has other errors this new vendor is rolled back.
                vendor, created = Vendor.get_or_create_by_name(name, user=self.user)
                self.vendor_created = created
        cleaned["vendor"] = vendor
        self.instance.vendor = vendor
        self.resolve_owner_field(cleaned)
        self.clean_custom_fields()
        return cleaned

    def resolve_owner_field(self, cleaned):
        """HoD/Admin: a person from the list, or a BITS email of someone not in
        the portal yet (kept as "not yet added"; the view's transaction rolls it
        back if the form has other errors)."""
        if "owner" not in self.fields:
            return
        email = (cleaned.get("new_owner_email") or "").strip()
        self.owner_created = False
        if email:
            try:
                owner, self.owner_created = resolve_owner(email, cleaned.get("new_owner_name") or "",
                                                          created_by=self.user)
            except OwnerError as exc:
                self.add_error("new_owner_email", str(exc))
                return
            cleaned["owner"] = owner
            self.instance.owner = owner
        elif cleaned.get("owner") is None:
            self.add_error("owner", "Choose who it belongs to, or enter the email of someone not in the portal yet.")

    def _post_clean(self):
        super()._post_clean()
        # The model reports a missing vendor on `vendor`, which is hidden:
        # show it on the visible vendor box instead.
        if "vendor" in self._errors:
            for e in self._errors.pop("vendor"):
                if not self.has_error("vendor_name"):
                    self.add_error("vendor_name", e)


def split_lines(text: str) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


class PurchaseItemForm(CustomFieldsMixin, forms.ModelForm):
    applies_to = CustomField.AppliesTo.ITEM

    venue_name = forms.CharField(
        label="Venue (where it's placed)", max_length=120, required=False,
        help_text="Pick a lab or room, or type a new one.",
    )
    serials = forms.CharField(
        label="Serial numbers / service tags", required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "One per line, one per unit"}),
        help_text="One per line. They're given to the units in order.",
    )

    SPEC_FIELDS = ("cpu", "ram_gb", "gpu_model", "gpus_per_unit", "storage", "specifications", "expansion_notes")

    class Meta:
        model = PurchaseItem
        fields = ("category", "item_type", "item_name", "quantity", "amount", "funding_source", "project_number",
                  "principal_investigator", "venue", "warranty_end_date", "warranty_type",
                  "cpu", "ram_gb", "gpu_model", "gpus_per_unit", "storage", "specifications", "expansion_notes",
                  "remarks")
        widgets = {
            "warranty_end_date": DATE_WIDGET,
            "remarks": forms.Textarea(attrs={"rows": 2}),
            "specifications": forms.Textarea(attrs={"rows": 2, "placeholder": "Anything else: NICs, PSU, form factor…"}),
            "expansion_notes": forms.Textarea(attrs={"rows": 2}),
            "warranty_type": forms.TextInput(attrs={"list": "warranty-types", "placeholder": "e.g. ProSupport"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        inst = self.instance
        self.fields["category"].queryset = active_or_current(Category.objects.all(), inst.category_id)
        self.fields["item_type"].queryset = active_or_current(
            ItemType.objects.select_related("category"), inst.item_type_id)
        self.fields["funding_source"].queryset = active_or_current(FundingSource.objects.all(),
                                                                   inst.funding_source_id)
        # Venue is chosen or typed by name (see venue_name); the id field is not shown.
        self.fields["venue"].queryset = Venue.objects.all()
        self.fields["venue"].required = False
        self.fields["venue"].widget = forms.HiddenInput()
        self._old_venue_id = inst.venue_id
        if inst.pk and not self.is_bound:
            if inst.venue_id:
                self.initial.setdefault("venue_name", inst.venue.name)
            self.initial.setdefault("serials", "\n".join(s for s in inst.units.values_list("serial_number", flat=True) if s))
        self.fields["amount"].widget.attrs.update({"step": "0.01", "min": "0", "inputmode": "decimal"})
        self.fields["quantity"].widget.attrs.update({"min": "1", "max": str(MAX_UNITS_PER_ITEM)})
        self.fields["ram_gb"].widget.attrs.update({"min": "0", "placeholder": "e.g. 256"})
        self.fields["gpus_per_unit"].widget.attrs.update({"min": "0"})
        # Bind to the row's Alpine.js state (see static/js/purchase-form.js).
        self.fields["category"].widget.attrs["x-model"] = "category"
        self.fields["funding_source"].widget.attrs["x-model"] = "funding"
        self.fields["item_name"].widget.attrs["x-model"] = "name"
        self.add_custom_fields()

    @property
    def has_spec_values(self) -> bool:
        return any(self[name].value() not in (None, "") for name in self.SPEC_FIELDS)

    def clean(self):
        cleaned = super().clean()
        # Typed venue: use the existing one with that name, or add it. The view
        # runs inside a transaction, so it's undone if the form has errors.
        name = (cleaned.get("venue_name") or "").strip()
        venue = Venue.get_or_create_by_name(name)[0] if name else None
        cleaned["venue"] = venue
        self.instance.venue = venue

        quantity = cleaned.get("quantity")
        serials = split_lines(cleaned.get("serials"))
        cleaned["serial_list"] = serials
        if quantity and len(serials) > quantity:
            self.add_error("serials", f"{len(serials)} serial numbers for {quantity} unit(s). "
                                      f"Increase the quantity or remove some.")
        lowered = [s.lower() for s in serials]
        dupes = sorted({s for s in serials if lowered.count(s.lower()) > 1})
        if dupes:
            self.add_error("serials", "Listed twice: " + ", ".join(dupes))
        elif serials:
            clash = (Asset.objects.exclude(item_id=self.instance.pk or 0)
                     .filter(any_iexact("serial_number", serials))
                     .select_related("item__purchase").first())
            if clash:
                self.add_error("serials", f"Serial {clash.serial_number} is already recorded on "
                                          f"{clash.item.item_name} ({clash.item.purchase.reference}).")
        if quantity and self.instance.pk:
            problem = self.instance.removable_units_problem(quantity)
            if problem:
                self.add_error("quantity", problem)
        self.clean_custom_fields(category=cleaned.get("category"))
        return cleaned

    def save(self, commit=True):
        item = super().save(commit=commit)
        if commit:
            item.sync_units(serials=self.cleaned_data.get("serial_list", []), old_venue_id=self._old_venue_id)
        return item


def any_iexact(field_name: str, values) -> Q:
    """Q matching any of `values`, ignoring case."""
    q = Q(pk__in=[])
    for v in values:
        q |= Q(**{f"{field_name}__iexact": v})
    return q


class BaseItemFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        seen = {}
        for f in self.forms:
            if not f.cleaned_data or self._should_delete_form(f):
                continue
            for serial in f.cleaned_data.get("serial_list", []):
                if serial.lower() in seen:
                    raise ValidationError(f"Serial number {serial} is listed on two items.")
                seen[serial.lower()] = True


ItemFormSet = inlineformset_factory(
    Purchase, PurchaseItem, form=PurchaseItemForm, formset=BaseItemFormSet,
    extra=0, min_num=1, validate_min=True, can_delete=True,
)


# --------------------------------------------------------------------------
# Units (one row per physical unit, edited as a grid)
# --------------------------------------------------------------------------
class UnitForm(forms.ModelForm):
    venue_name = forms.CharField(label="Venue", max_length=120, required=False)

    class Meta:
        model = Asset
        fields = ("serial_number", "asset_tag", "hostname", "ip_address", "mac_address", "operating_system",
                  "administered_by", "venue", "rack", "rack_position", "role", "condition", "status",
                  "last_verified_on", "remarks")
        widgets = {
            "last_verified_on": DATE_WIDGET,
            "operating_system": forms.TextInput(attrs={"list": "os-options"}),
            "administered_by": forms.TextInput(attrs={"list": "admin-options"}),
            "role": forms.TextInput(attrs={"list": "role-options"}),
            "rack": forms.TextInput(attrs={"list": "rack-options"}),
            "remarks": forms.TextInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["venue"].queryset = Venue.objects.all()
        self.fields["venue"].required = False
        self.fields["venue"].widget = forms.HiddenInput()
        self.fields["venue_name"].widget.attrs["list"] = "venue-options"
        row = (self.prefix or "").rsplit("-", 1)[-1]
        for f in self.fields.values():  # grid cells use the portal's input style
            css = f.widget.attrs.get("class", "")
            f.widget.attrs["class"] = (css + " input").strip()
            # Cells have no <label>: name each for screen readers ("IP address, unit 3").
            if row.isdigit():
                f.widget.attrs["aria-label"] = f"{str(f.label)[:1].upper()}{str(f.label)[1:]}, unit {int(row) + 1}"
        if self.instance.venue_id and not self.is_bound:
            self.initial.setdefault("venue_name", self.instance.venue.name)

    def clean(self):
        cleaned = super().clean()
        name = (cleaned.get("venue_name") or "").strip()
        venue = Venue.get_or_create_by_name(name)[0] if name else None
        cleaned["venue"] = venue
        self.instance.venue = venue
        return cleaned


class BaseUnitFormSet(forms.BaseModelFormSet):
    def clean(self):
        super().clean()
        kept = [f for f in self.forms if not self._should_delete_form(f)]
        if not kept:
            raise ValidationError("An item needs at least one unit. To remove the whole item, edit the invoice.")
        for field, label in (("serial_number", "Serial number"), ("asset_tag", "Asset tag")):
            seen = set()
            for f in kept:
                value = (f.cleaned_data.get(field) or "").strip().lower() if f.cleaned_data else ""
                if value:
                    if value in seen:
                        raise ValidationError(f"{label} {f.cleaned_data[field]} is entered on two units.")
                    seen.add(value)


UnitFormSet = forms.modelformset_factory(Asset, form=UnitForm, formset=BaseUnitFormSet, extra=0, can_delete=True)


# --------------------------------------------------------------------------
# Unit log
# --------------------------------------------------------------------------
class UnitEventForm(forms.ModelForm):
    """One form for every kind of event; the page shows the fields that apply."""

    to_venue_name = forms.CharField(label="To venue", max_length=120, required=False,
                                    widget=forms.TextInput(attrs={"list": "venue-options"}))

    # Fields each kind uses (besides date, summary, details, reference, attachment)
    KIND_FIELDS = {
        "REPAIR": ("service_by", "cost"),
        "HANDOVER": ("from_person", "to_person"),
        "MOVE": ("to_venue_name", "to_rack", "to_position"),
        "VERIFICATION": ("condition_found",),
        "UPGRADE": ("service_by", "cost"),
        "NOTE": (),
        "TRANSFER": ("from_person", "to_person"),
        "DISPOSAL": ("cost",),
    }

    class Meta:
        model = UnitEvent
        fields = ("kind", "date", "summary", "details", "reference", "service_by", "cost", "from_person", "to_person",
                  "to_rack", "to_position", "condition_found", "attachment")
        widgets = {
            "kind": forms.RadioSelect,
            "date": DATE_WIDGET,
            "details": forms.Textarea(attrs={"rows": 3}),
            "from_person": forms.TextInput(attrs={"list": "people-options"}),
            "to_person": forms.TextInput(attrs={"list": "people-options"}),
        }

    def __init__(self, *args, unit=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.unit = unit
        self.fields["kind"].widget.attrs["x-model"] = "kind"
        self.fields["attachment"].widget.attrs["data-max-mb"] = settings.MAX_UPLOAD_MB
        self.fields["attachment"].help_text = (f"Optional: service report, handover note, approval "
                                               f"(PDF or image, up to {settings.MAX_UPLOAD_MB} MB).")
        # A radio list of the kinds only: no blank "---------" choice.
        self.fields["kind"].choices = UnitEvent.Kind.choices
        self.fields["cost"].widget.attrs.update({"step": "0.01", "min": "0", "inputmode": "decimal"})
        self.fields["condition_found"].choices = [("", "Unchanged")] + list(Asset.Condition.choices)
        if unit is not None and not self.is_bound:
            self.initial.setdefault("from_person", unit.administered_by)
        self.instance.unit = unit

    def field_kinds(self, name) -> str:
        """Kinds that show a field, for the template's x-show."""
        return " ".join(k for k, names in self.KIND_FIELDS.items() if name in names)

    def clean(self):
        cleaned = super().clean()
        name = (cleaned.get("to_venue_name") or "").strip()
        if cleaned.get("kind") == UnitEvent.Kind.MOVE and name:
            self.instance.to_venue = Venue.get_or_create_by_name(name)[0]
        # Drop values typed into fields of another kind before switching.
        keep = set(self.KIND_FIELDS.get(cleaned.get("kind"), ()))
        for f in ("service_by", "cost", "from_person", "to_person", "to_rack", "to_position", "condition_found"):
            if f not in keep and f in cleaned:
                cleaned[f] = None if f == "cost" else ""
                setattr(self.instance, f, cleaned[f])
        return cleaned


    def add_error(self, field, error):
        # The model reports a missing destination on `to_venue`; the form shows
        # that as the typed "To venue" box.
        if field == "to_venue":
            field = "to_venue_name"
        elif isinstance(error, ValidationError) and hasattr(error, "error_dict") and "to_venue" in error.error_dict:
            error.error_dict["to_venue_name"] = error.error_dict.pop("to_venue")
        super().add_error(field, error)


class CloseRepairForm(forms.ModelForm):
    class Meta:
        model = UnitEvent
        fields = ("resolved_on", "outcome", "service_by", "cost", "reference", "details", "attachment")
        widgets = {"resolved_on": DATE_WIDGET, "details": forms.Textarea(attrs={"rows": 3})}
        labels = {"details": "What was done"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["resolved_on"].required = True
        self.fields["outcome"].required = True
        self.fields["cost"].widget.attrs.update({"step": "0.01", "min": "0", "inputmode": "decimal"})
        if not self.is_bound and not self.initial.get("resolved_on"):
            self.initial["resolved_on"] = timezone.localdate()
