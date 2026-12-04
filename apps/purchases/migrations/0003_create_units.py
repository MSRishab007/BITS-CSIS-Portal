"""Give every existing item its units (one Asset per unit of quantity).

* Serial numbers (one per line) go to the units in order.
* The item's asset tag goes to its first unit.
* Item status "Under repair" becomes the units' condition; the other
  statuses carry over as the units' lifecycle status.
"""
from django.db import migrations

STATUS_MAP = {"IN_USE": "IN_USE", "IN_STORE": "IN_STORE", "TRANSFERRED": "TRANSFERRED", "DISPOSED": "DISPOSED"}


def forwards(apps, schema_editor):
    PurchaseItem = apps.get_model("purchases", "PurchaseItem")
    Asset = apps.get_model("purchases", "Asset")
    seen_serials = set()
    for item in PurchaseItem.objects.all().iterator():
        serials = [s.strip() for s in (item.serial_numbers or "").splitlines() if s.strip()]
        quantity = max(item.quantity or 1, len(serials))
        if quantity != item.quantity:
            item.quantity = quantity
            item.save(update_fields=["quantity"])
        units = []
        for i in range(quantity):
            serial = serials[i] if i < len(serials) else ""
            if serial.lower() in seen_serials:
                serial = ""  # a duplicate would break the new uniqueness rule; kept in remarks below
            elif serial:
                seen_serials.add(serial.lower())
            units.append(Asset(
                item_id=item.pk,
                serial_number=serial,
                asset_tag=(item.asset_tag or "") if i == 0 else "",
                venue_id=item.venue_id,
                condition="REPAIR" if item.status == "REPAIR" else "WORKING",
                status=STATUS_MAP.get(item.status, "IN_USE"),
                remarks=(f"Serial {serials[i]} was also recorded on another item." if i < len(serials)
                         and not serial else ""),
                created_at=item.created_at,
                updated_at=item.updated_at,
            ))
        Asset.objects.bulk_create(units)


class Migration(migrations.Migration):

    dependencies = [
        ("purchases", "0002_units_specs_existing_assets"),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
