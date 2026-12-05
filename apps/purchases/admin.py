from django.contrib import admin
from simple_history.admin import SimpleHistoryAdmin

from .models import Asset, Purchase, PurchaseItem, UnitEvent


class PurchaseItemInline(admin.StackedInline):
    model = PurchaseItem
    extra = 0
    autocomplete_fields = ("category", "item_type", "funding_source", "venue")
    fieldsets = (
        (None, {"fields": (("category", "item_type"), "item_name", ("quantity", "amount"))}),
        ("Funding", {"fields": ("funding_source", ("project_number", "principal_investigator"))}),
        ("Placement & warranty", {"fields": ("venue", ("warranty_end_date", "warranty_type"))}),
        ("Hardware", {"classes": ("collapse",), "fields": (
            "cpu", ("ram_gb", "gpus_per_unit"), "gpu_model", "storage", "specifications", "expansion_notes")}),
        (None, {"fields": ("remarks", "extra")}),
    )


@admin.register(Purchase)
class PurchaseAdmin(SimpleHistoryAdmin):
    """Technical admin view. Faculty and HoD use the portal screens instead."""

    list_display = ("__str__", "kind", "owner", "purchase_date", "bill_amount", "item_count")
    list_filter = ("kind", "purchase_date", "items__category", "items__funding_source")
    search_fields = ("invoice_number", "order_number", "vendor__name", "owner__full_name", "items__item_name")
    date_hierarchy = "purchase_date"
    autocomplete_fields = ("owner", "vendor")
    readonly_fields = ("created_by", "created_at", "updated_at")
    inlines = [PurchaseItemInline]
    fieldsets = (
        (None, {"fields": ("kind", "owner", "vendor", ("invoice_number", "invoice_date"),
                           ("order_number", "order_date"))}),
        ("Dates & amount", {"fields": (("purchase_date", "delivery_date"), "bill_amount", "bill_file")}),
        (None, {"fields": ("remarks", "extra")}),
        ("Record", {"classes": ("collapse",), "fields": ("created_by", "created_at", "updated_at")}),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("vendor", "owner").prefetch_related("items")

    @admin.display(description="Items")
    def item_count(self, obj):
        return len(obj.items.all())

    def save_model(self, request, obj, form, change):
        if not change and obj.created_by_id is None:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


class AssetInline(admin.TabularInline):
    model = Asset
    extra = 0
    fields = ("serial_number", "asset_tag", "hostname", "ip_address", "venue", "condition", "status")
    autocomplete_fields = ("venue",)


@admin.register(PurchaseItem)
class PurchaseItemAdmin(SimpleHistoryAdmin):
    list_display = ("item_name", "category", "item_type", "quantity", "funding_source", "venue",
                    "warranty_end_date", "purchase")
    list_filter = ("category", "funding_source", "venue")
    search_fields = ("item_name", "units__serial_number", "units__asset_tag", "project_number",
                     "purchase__invoice_number")
    autocomplete_fields = ("purchase", "category", "item_type", "funding_source", "venue")
    list_select_related = ("category", "item_type", "funding_source", "venue", "purchase__vendor")
    inlines = [AssetInline]

    def save_related(self, request, form, formsets, change):
        """Keep the number of units equal to the quantity."""
        super().save_related(request, form, formsets, change)
        form.instance.sync_units()


@admin.register(Asset)
class AssetAdmin(SimpleHistoryAdmin):
    list_display = ("label", "item", "ip_address", "venue", "administered_by", "condition", "status")
    list_filter = ("condition", "status", "item__category", "venue")
    search_fields = ("serial_number", "asset_tag", "hostname", "ip_address", "item__item_name", "administered_by")
    autocomplete_fields = ("venue",)
    raw_id_fields = ("item",)
    list_select_related = ("item", "venue")


@admin.register(UnitEvent)
class UnitEventAdmin(SimpleHistoryAdmin):
    list_display = ("date", "kind", "unit", "summary", "created_by")
    list_filter = ("kind", "date")
    search_fields = ("summary", "details", "reference", "unit__serial_number", "to_person", "service_by")
    raw_id_fields = ("unit",)
    list_select_related = ("unit__item", "created_by")
