"""A 'Not recorded' funding source, for existing equipment whose funding
isn't known. Admin/HoD can rename or hide it like any other entry.
"""
from django.db import migrations


def seed(apps, schema_editor):
    FundingSource = apps.get_model("catalog", "FundingSource")
    if not FundingSource.objects.filter(name__iexact="Not recorded").exists():
        FundingSource.objects.create(name="Not recorded", requires_project_details=False, sort_order=900)


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0002_seed_defaults"),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
