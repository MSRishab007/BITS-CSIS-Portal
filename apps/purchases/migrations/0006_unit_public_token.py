"""Give every unit a random public code for its QR label.

Done in three steps so existing units each get their own code: add the column
without the unique rule, fill it row by row, then make it unique.
"""
from django.db import migrations, models

from apps.purchases.models import new_public_token


def fill_tokens(apps, schema_editor):
    Asset = apps.get_model("purchases", "Asset")
    seen = set()
    for asset in Asset.objects.filter(public_token__isnull=True).only("pk"):
        token = new_public_token()
        while token in seen:
            token = new_public_token()
        seen.add(token)
        Asset.objects.filter(pk=asset.pk).update(public_token=token)



class Migration(migrations.Migration):
    dependencies = [("purchases", "0005_unit_events")]

    operations = [
        migrations.AddField(
            model_name="asset", name="public_token",
            field=models.CharField(max_length=16, null=True, editable=False),
        ),
        migrations.RunPython(fill_tokens, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="asset", name="public_token",
            field=models.CharField(
                max_length=16, unique=True, editable=False,
                default=new_public_token,
                help_text="Random code in the unit's QR label; opens its public card.",
            ),
        ),
    ]
