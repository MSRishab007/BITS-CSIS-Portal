"""Fill an empty database with realistic sample data for a demo.

    python manage.py seed_demo            # only if there are no purchases yet
    python manage.py seed_demo --force    # add the sample data anyway

Creates demo accounts (all with the password in DEMO_PASSWORD, default
"Demo-pass-2026"), about 45 invoices over the last two financial years, the
CSIS GPU cluster as an existing-asset record, and units in a mix of
conditions, so every screen has something to show. The same data every time
(fixed random seed). Never run this on the real college server.
"""
import datetime
import os
import random
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.catalog.models import Category, FundingSource, ItemType, Vendor, Venue
from apps.purchases.models import Asset, Purchase, PurchaseItem, UnitEvent

DOMAIN = "pilani.bits-pilani.ac.in"
# Fictional people: the demo and the public preview must never show real names.
PEOPLE = [  # (username, full name, role)
    ("admin", "Portal Admin", Role.ADMIN),
    ("ira.sundaram", "Prof. Ira Sundaram", Role.HOD),
    ("kabir.malhotra", "Dr. Kabir Malhotra", Role.FACULTY),
    ("leela.nair", "Dr. Leela Nair", Role.FACULTY),
    ("omkar.joshi", "Prof. Omkar Joshi", Role.FACULTY),
    ("tara.fernandes", "Dr. Tara Fernandes", Role.FACULTY),
]
HOD = "ira.sundaram"
VENUES = ["Lab 6105", "Lab 6106", "IPC Server Room (6113)", "ADAPT Lab", "Faculty Block 6120", "Networks Lab 6008"]
VENDORS = ["Dell India Pvt. Ltd.", "Lenovo India", "HP India Sales", "NVIDIA Graphics Pvt Ltd", "TP-Link Distributors",
           "Croma Retail", "Amazon Business", "Logitech India", "Cisco Systems India"]

# (category, type, item name, unit price, specs dict, quantity range)
CATALOGUE = [
    ("Computing Resources", "Workstation", "Dell Precision 3680", 105000,
     {"cpu": "Intel Core i9-14900", "ram_gb": 64, "storage": "1 TB NVMe SSD"}, (1, 3)),
    ("Computing Resources", "Desktop", "HP Pro Tower 400 G9", 62000,
     {"cpu": "Intel Core i7-13700", "ram_gb": 16, "storage": "512 GB SSD"}, (2, 8)),
    ("Computing Resources", "Laptop", "Lenovo ThinkPad T14 Gen 5", 118000,
     {"cpu": "Intel Core Ultra 7 155U", "ram_gb": 32, "storage": "1 TB SSD"}, (1, 2)),
    ("Computing Resources", "Monitor", "Dell P2723QE 27\" 4K", 38000, {}, (2, 6)),
    ("Server/GPU Resources", "GPU", "NVIDIA RTX 6000 Ada", 685000,
     {"gpu_model": "NVIDIA RTX 6000 Ada 48GB", "gpus_per_unit": 1}, (1, 2)),
    ("Server/GPU Resources", "Server", "Dell PowerEdge R760xa", 2350000,
     {"cpu": "2 × Intel Xeon Gold 6430", "ram_gb": 512, "gpu_model": "NVIDIA L40S 48GB", "gpus_per_unit": 2,
      "storage": "4 × 3.84 TB NVMe"}, (1, 1)),
    ("Server/GPU Resources", "Storage Server / NAS", "Synology RS2423+", 410000, {"storage": "12 × 16 TB HDD"}, (1, 1)),
    ("Networking Resources", "Switch", "Cisco Catalyst 9200L 48-port", 265000, {}, (1, 2)),
    ("Networking Resources", "Wireless Access Point", "TP-Link Omada EAP670", 14500, {}, (2, 6)),
    ("Gadgets", "Keyboard", "Logitech MK270 combo", 1900, {}, (5, 20)),
    ("Gadgets", "Webcam", "Logitech C920 HD Pro", 6500, {}, (1, 4)),
    ("Gadgets", "Tablet", "Apple iPad Air 11\"", 59900, {}, (1, 2)),
    ("Research Project Items", "Equipment", "Raspberry Pi 5 kit (8 GB)", 9800, {}, (5, 15)),
    ("Research Project Items", "Components", "Jetson Orin Nano developer kit", 46000,
     {"gpu_model": "NVIDIA Jetson Orin Nano", "gpus_per_unit": 1}, (2, 6)),
]


class Command(BaseCommand):
    help = "Fill an empty database with sample data for a demo."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Add sample data even if purchases exist.")

    def handle(self, *args, force=False, **options):
        if Purchase.objects.exists() and not force:
            self.stdout.write("Purchases already exist; nothing added (use --force to add anyway).")
            return
        password = os.environ.get("DEMO_PASSWORD", "Demo-pass-2026")
        rng = random.Random(2026)
        with transaction.atomic():
            people = self._people(password)
            venues = [Venue.get_or_create_by_name(v)[0] for v in VENUES]
            vendors = [Vendor.get_or_create_by_name(v)[0] for v in VENDORS]
            n_invoices, n_units = self._purchases(rng, people, venues, vendors)
            n_units += self._cluster(people)
        self.stdout.write(self.style.SUCCESS(
            f"Demo data: {len(people)} accounts (password {password!r}), {n_invoices} invoices, {n_units} units."))

    # ------------------------------------------------------------------
    def _people(self, password):
        out = {}
        for username, name, role in PEOPLE:
            user = User.objects.filter(username=username).first()
            if user is None:
                extra = {"is_staff": True, "is_superuser": True} if role == Role.ADMIN else {}
                user = User.objects.create_user(f"{username}@{DOMAIN}", password, full_name=name, role=role, **extra)
            user.must_change_password = False
            user.set_password(password)
            user.save()
            out[username] = user
        return out

    def _purchases(self, rng, people, venues, vendors):
        today = timezone.localdate()
        faculty = [u for u in people.values() if u.role == Role.FACULTY] + [people[HOD]]
        funding = {f.name: f for f in FundingSource.objects.all()}
        types = {(t.category.name, t.name): t for t in ItemType.objects.select_related("category")}
        cats = {c.name: c for c in Category.objects.all()}
        admins = ["CSIS Technical Staff", "Mr. Dev Prakash (lab staff)"]
        n_invoices = n_units = 0
        serial_no = 1000
        for i in range(45):
            owner = rng.choice(faculty)
            day = today - datetime.timedelta(days=rng.randint(3, 700))
            vendor = rng.choice(vendors)
            p = Purchase.objects.create(
                owner=owner, vendor=vendor, created_by=owner, invoice_number=f"{vendor.name[:3].upper()}/{day:%y}/{4100 + i}",
                invoice_date=day, order_number=f"CSIS/{day:%Y}/{200 + i}", order_date=day - datetime.timedelta(days=rng.randint(7, 30)),
                purchase_date=day, delivery_date=day + datetime.timedelta(days=rng.randint(2, 15)), bill_amount=Decimal("0"))
            total = Decimal("0")
            for _ in range(rng.choice([1, 1, 2, 2, 3])):
                cat, typ, name, price, specs, (lo, hi) = rng.choice(CATALOGUE)
                qty = rng.randint(lo, hi)
                fund_name = rng.choice(["Departmental Fund", "Departmental Fund", "Institute Fund", "Research Grant"])
                amount = Decimal(price * qty) * Decimal(rng.choice(["0.95", "1.0", "1.04"]))
                warranty_years = 3 if cat in ("Computing Resources", "Server/GPU Resources") else 1
                item = PurchaseItem.objects.create(
                    purchase=p, category=cats[cat], item_type=types[(cat, typ)], item_name=name, quantity=qty,
                    amount=amount.quantize(Decimal("0.01")), funding_source=funding[fund_name],
                    project_number=f"DST/ICPS/{day:%Y}/{rng.randint(10, 99)}" if fund_name == "Research Grant" else "",
                    principal_investigator=owner.full_name if fund_name == "Research Grant" else "",
                    venue=rng.choice(venues), warranty_end_date=day + datetime.timedelta(days=365 * warranty_years),
                    warranty_type="ProSupport" if "Dell" in name else ("Onsite" if warranty_years == 3 else ""),
                    **specs)
                total += item.amount
                serials = []
                for _ in range(qty):
                    serial_no += 1
                    serials.append(f"{name.split()[0][:2].upper()}{serial_no}")
                units = item.sync_units(serials=serials)
                for u in units:
                    u.condition = rng.choices(list(Asset.Condition.values), weights=[88, 4, 3, 5])[0]
                    if cat in ("Computing Resources", "Server/GPU Resources", "Networking Resources"):
                        u.administered_by = rng.choice([owner.full_name, owner.full_name, *admins])
                        if cat != "Computing Resources" or typ == "Workstation":
                            u.ip_address = f"172.24.{rng.choice([16, 17, 18])}.{rng.randint(20, 250)}"
                            u.operating_system = rng.choice(["Ubuntu 24.04", "Ubuntu 22.04", "Rocky Linux 9"])
                    if rng.random() < 0.55:
                        u.last_verified_on = today - datetime.timedelta(days=rng.randint(0, 400))
                    if rng.random() < 0.03:
                        u.status = Asset.Status.DISPOSED
                    u.save()
                n_units += qty
            p.bill_amount = (total * Decimal("1.18")).quantize(Decimal("0.01"))  # with GST
            p.save(update_fields=["bill_amount"])
            n_invoices += 1
        return n_invoices, n_units

    def _cluster(self, people):
        """The department's GPU cluster, as it appears in the old inventory sheet."""
        servers = Category.objects.get(name="Server/GPU Resources")
        p = Purchase.objects.create(owner=people[HOD], created_by=people["admin"], kind=Purchase.Kind.EXISTING,
                                    remarks="Imported from the department inventory sheet (as on 25-06-2025).")
        room = Venue.get_or_create_by_name("IPC Server Room (6113)")[0]
        item = PurchaseItem.objects.create(
            purchase=p, category=servers, item_type=ItemType.objects.get(category=servers, name="Server"),
            item_name="Dell PowerEdge R7525", quantity=5, funding_source=FundingSource.objects.get(name="Not recorded"),
            venue=room, warranty_end_date=datetime.date(2025, 5, 5), warranty_type="ProSupport",
            cpu="AMD EPYC 7502 32-core", ram_gb=256, gpu_model="NVIDIA A100 80GB", gpus_per_unit=1,
            storage="2 × 2.4 TB HDD", remarks="Nodes of the CSIS GPU cluster.")
        serials = ["8DX3LP3", "7DX3LP3", "9DX3LP3", "BDX3LP3", "6DX3LP3"]
        for i, unit in enumerate(item.sync_units(serials=serials)):
            unit.ip_address = f"172.24.16.{134 - i}"
            unit.operating_system = "Rocky Linux"
            unit.administered_by = "CSIS Technical Staff"
            unit.rack, unit.rack_position = "Rack 9 (CSIS)", str(i + 2)
            unit.role = "Cluster master node" if i == 4 else "Cluster worker node"
            unit.condition = Asset.Condition.WORKING
            unit.save()
        self._cluster_log(item, people)
        return 5

    def _cluster_log(self, item, people):
        """A believable history for the cluster nodes, so the unit log has something to show."""
        today = timezone.localdate()
        units = list(item.units.order_by("id"))
        admin, hod = people["admin"], people[HOD]
        log = [
            # (unit index, kind, days ago, fields)
            (0, UnitEvent.Kind.HANDOVER, 400, {"from_person": "Mr. Dev Prakash (lab staff)",
                                              "to_person": "CSIS Technical Staff", "reference": "CSIS/OO/2025/031"}),
            (0, UnitEvent.Kind.VERIFICATION, 240, {"summary": "Annual stock verification 2025–26"}),
            (2, UnitEvent.Kind.REPAIR, 190, {"summary": "Memory errors on DIMM B2", "service_by": "Dell ProSupport",
                                            "reference": "SR-1987766", "cost": Decimal("0"),
                                            "resolved_on": today - datetime.timedelta(days=183),
                                            "outcome": UnitEvent.Outcome.REPLACED,
                                            "details": "DIMM replaced under warranty."}),
            (4, UnitEvent.Kind.UPGRADE, 120, {"summary": "Added 2 × 1.92 TB NVMe for scratch space",
                                             "service_by": "CSIS Technical Staff", "cost": Decimal("68400")}),
            (1, UnitEvent.Kind.REPAIR, 9, {"summary": "PSU fan noisy; node shuts down under load",
                                          "service_by": "Dell India", "reference": "SR-2041187"}),
        ]
        for index, kind, days, fields in log:
            ev = UnitEvent.objects.create(unit=units[index], kind=kind, created_by=hod if index != 4 else admin,
                                          date=today - datetime.timedelta(days=days), **fields)
            ev.apply()
