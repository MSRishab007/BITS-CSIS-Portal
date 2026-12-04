"""Serial numbers, asset tag and status now live on each unit (Asset).

Migration 0003 copied them across before they're removed here.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("purchases", "0003_create_units"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="purchaseitem",
            name="unique_asset_tag_when_set",
        ),
        migrations.RemoveField(
            model_name="historicalpurchaseitem",
            name="asset_tag",
        ),
        migrations.RemoveField(
            model_name="historicalpurchaseitem",
            name="serial_numbers",
        ),
        migrations.RemoveField(
            model_name="historicalpurchaseitem",
            name="status",
        ),
        migrations.RemoveField(
            model_name="purchaseitem",
            name="asset_tag",
        ),
        migrations.RemoveField(
            model_name="purchaseitem",
            name="serial_numbers",
        ),
        migrations.RemoveField(
            model_name="purchaseitem",
            name="status",
        ),
    ]
