"""Units (one record per physical unit), existing-asset records and the asset register."""
import datetime
import io

from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from apps.accounts.models import Role, User
from apps.catalog.models import Category, FundingSource, ItemType, Vendor, Venue
from apps.purchases.models import Asset, Purchase, PurchaseItem

DOMAIN = "pilani.bits-pilani.ac.in"


@override_settings(ALLOWED_EMAIL_DOMAINS=[DOMAIN])
class UnitTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.f1 = User.objects.create_user(f"f1@{DOMAIN}", "x", full_name="Faculty One")
        cls.f2 = User.objects.create_user(f"f2@{DOMAIN}", "x", full_name="Faculty Two")
        cls.hod = User.objects.create_user(f"hod@{DOMAIN}", "x", full_name="The HoD", role=Role.HOD)
        cls.dell, _ = Vendor.get_or_create_by_name("Dell India Pvt. Ltd.")
        cls.servers = Category.objects.get(name="Server/GPU Resources")
        cls.server = ItemType.objects.get(category=cls.servers, name="Server")
        cls.fund = FundingSource.objects.get(name="Departmental Fund")

    def make_item(self, owner=None, quantity=2, serials=None, invoice="INV-1", **kw):
        p = Purchase.objects.create(owner=owner or self.f1, vendor=self.dell, invoice_number=invoice,
                                    purchase_date=datetime.date(2026, 2, 1), bill_amount=100000)
        item = PurchaseItem.objects.create(purchase=p, category=self.servers, item_type=self.server,
                                           item_name="Dell PowerEdge R7525", quantity=quantity,
                                           funding_source=self.fund, **kw)
        item.sync_units(serials=serials or [])
        return item

    def form_data(self, quantity=2, serials="", venue="", kind="PURCHASE", **invoice):
        data = {"kind": kind, "invoice_number": "INV-9", "vendor": "", "vendor_name": "Dell India Pvt. Ltd.",
                "invoice_date": "", "order_number": "", "order_date": "", "purchase_date": "2026-03-01",
                "delivery_date": "", "bill_amount": "2400", "remarks": "",
                "items-TOTAL_FORMS": "1", "items-INITIAL_FORMS": "0", "items-MIN_NUM_FORMS": "1",
                "items-MAX_NUM_FORMS": "1000"}
        item = {"category": self.servers.pk, "item_type": self.server.pk, "item_name": "Dell PowerEdge R7525",
                "quantity": quantity, "amount": "", "funding_source": self.fund.pk, "project_number": "",
                "principal_investigator": "", "venue": "", "venue_name": venue, "serials": serials,
                "warranty_end_date": "", "warranty_type": "", "cpu": "AMD EPYC 7502", "ram_gb": "256",
                "gpu_model": "NVIDIA A100 80GB", "gpus_per_unit": "1", "storage": "", "specifications": "",
                "expansion_notes": "", "remarks": ""}
        data.update({f"items-0-{k}": v for k, v in item.items()})
        data.update(invoice)
        return data


class UnitsFromPurchaseFormTests(UnitTestBase):
    def test_quantity_creates_units_with_serials_in_order(self):
        self.client.force_login(self.f1)
        r = self.client.post(reverse("purchases:create"),
                             self.form_data(quantity=3, serials="SN-A\nSN-B", venue="IPC Server Room (6113)"))
        self.assertEqual(r.status_code, 302)
        item = PurchaseItem.objects.get()
        units = list(item.units.order_by("id"))
        self.assertEqual([u.serial_number for u in units], ["SN-A", "SN-B", ""])
        self.assertTrue(all(u.venue.name == "IPC Server Room (6113)" for u in units))
        self.assertEqual(item.spec_summary, "AMD EPYC 7502 · 256 GB RAM · 1 × NVIDIA A100 80GB")

    def test_more_serials_than_units_is_an_error(self):
        self.client.force_login(self.f1)
        r = self.client.post(reverse("purchases:create"), self.form_data(quantity=1, serials="A\nB"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "2 serial numbers for 1 unit(s)")
        self.assertFalse(Purchase.objects.exists())

    def test_serial_already_recorded_elsewhere(self):
        self.make_item(serials=["8DX3LP3"])
        self.client.force_login(self.f2)
        r = self.client.post(reverse("purchases:create"), self.form_data(quantity=1, serials="8dx3lp3"))
        self.assertContains(r, "Serial 8DX3LP3 is already recorded")

    def test_lowering_quantity_drops_blank_units_only(self):
        item = self.make_item(quantity=3, serials=["S1"])
        self.client.force_login(self.f1)
        url = reverse("purchases:edit", args=[item.purchase_id])
        data = self.form_data(quantity=2, serials="S1", invoice_number="INV-1")
        data.update({"items-INITIAL_FORMS": "1", "items-0-id": item.pk, "items-0-purchase": item.purchase_id})
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(item.units.count(), 2)

        last = item.units.order_by("id").last()
        last.ip_address = "172.24.16.10"
        last.save()
        data["items-0-quantity"] = 1
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Can&#x27;t reduce to 1")
        self.assertEqual(item.units.count(), 2)

    def test_units_follow_item_venue_unless_moved(self):
        lab = Venue.objects.create(name="Lab A")
        item = self.make_item(quantity=2, venue=lab)
        item.sync_units()
        moved = item.units.order_by("id").first()
        moved.venue = Venue.objects.create(name="ADAPT Lab")
        moved.save()
        old = item.venue_id
        item.venue = Venue.objects.create(name="Server Room")
        item.save()
        item.sync_units(old_venue_id=old)
        names = [u.venue.name for u in item.units.order_by("id")]
        self.assertEqual(names, ["ADAPT Lab", "Server Room"])


class ExistingAssetTests(UnitTestBase):
    def test_existing_asset_needs_no_bill_details(self):
        self.client.force_login(self.f1)
        data = self.form_data(kind="EXISTING", invoice_number="", vendor_name="", purchase_date="", bill_amount="")
        r = self.client.post(reverse("purchases:create"), data)
        self.assertEqual(r.status_code, 302, r.context and "form" in r.context and r.context["form"].errors)
        p = Purchase.objects.get()
        self.assertTrue(p.is_existing)
        self.assertIsNone(p.vendor)
        self.assertEqual(p.reference, f"Existing asset #{p.pk}")
        r = self.client.get(reverse("purchases:detail", args=[p.pk]))
        self.assertContains(r, "No bill on file")
        self.assertContains(self.client.get(reverse("purchases:list") + "?period=all"), "Existing asset")

    def test_purchase_still_needs_bill_details(self):
        self.client.force_login(self.f1)
        data = self.form_data(invoice_number="", vendor_name="", purchase_date="", bill_amount="")
        r = self.client.post(reverse("purchases:create"), data)
        self.assertEqual(r.status_code, 200)
        form = r.context["form"]
        for name in ("invoice_number", "vendor_name", "purchase_date", "bill_amount"):
            self.assertIn(name, form.errors)
        self.assertFalse(Purchase.objects.exists())

    def test_existing_asset_prefill_from_register_button(self):
        self.client.force_login(self.f1)
        r = self.client.get(reverse("purchases:create") + "?kind=EXISTING")
        self.assertEqual(r.context["form"]["kind"].value(), "EXISTING")


class UnitEditorTests(UnitTestBase):
    def grid(self, item, changes=None, delete=()):
        units = list(item.units.order_by("id"))
        data = {"units-TOTAL_FORMS": str(len(units)), "units-INITIAL_FORMS": str(len(units)),
                "units-MIN_NUM_FORMS": "0", "units-MAX_NUM_FORMS": "1000"}
        for i, u in enumerate(units):
            row = {"id": u.pk, "serial_number": u.serial_number, "asset_tag": u.asset_tag, "hostname": u.hostname,
                   "ip_address": u.ip_address, "mac_address": u.mac_address, "operating_system": u.operating_system,
                   "administered_by": u.administered_by, "venue_name": u.venue.name if u.venue_id else "",
                   "rack": u.rack, "rack_position": u.rack_position, "role": u.role, "condition": u.condition,
                   "status": u.status, "last_verified_on": "", "remarks": u.remarks}
            row.update((changes or {}).get(i, {}))
            if i in delete:
                row["DELETE"] = "on"
            data.update({f"units-{i}-{k}": v for k, v in row.items()})
        return data

    def url(self, item):
        return reverse("purchases:units", args=[item.purchase_id, item.pk])

    def test_edit_units_and_history_records_the_change(self):
        item = self.make_item(quantity=2, serials=["A1", "A2"])
        self.client.force_login(self.f1)
        r = self.client.post(self.url(item), self.grid(item, {
            0: {"ip_address": "172.24.16.134", "operating_system": "Rocky Linux", "role": "Cluster master node",
                "administered_by": "CSIS Technical Staff", "venue_name": "IPC Server Room (6113)",
                "rack": "Rack 9", "rack_position": "6", "last_verified_on": "2026-04-01"},
            1: {"condition": "NOT_WORKING"},
        }))
        self.assertRedirects(r, reverse("purchases:detail", args=[item.purchase_id]))
        first, second = item.units.order_by("id")
        self.assertEqual(first.location, "IPC Server Room (6113) · Rack 9 · 6")
        self.assertEqual(second.condition, Asset.Condition.NOT_WORKING)
        page = self.client.get(reverse("purchases:detail", args=[item.purchase_id]))
        self.assertContains(page, "172.24.16.134")
        self.assertContains(page, "IP address — → 172.24.16.134")
        self.assertContains(page, "Condition Working → Not working")

    def test_invalid_ip_and_duplicate_serials(self):
        item = self.make_item(quantity=2)
        self.client.force_login(self.f1)
        r = self.client.post(self.url(item), self.grid(item, {0: {"ip_address": "172.24.16.999"}}))
        self.assertContains(r, "is not a valid IP address")
        r = self.client.post(self.url(item), self.grid(item, {0: {"serial_number": "X"}, 1: {"serial_number": "x"}}))
        self.assertContains(r, "is entered on two units.")

    def test_remove_and_add_units_keep_quantity_in_step(self):
        item = self.make_item(quantity=3)
        self.client.force_login(self.f1)
        self.client.post(self.url(item), self.grid(item, delete=[2]))
        item.refresh_from_db()
        self.assertEqual((item.quantity, item.units.count()), (2, 2))
        self.client.post(self.url(item), {"action": "add"})
        item.refresh_from_db()
        self.assertEqual((item.quantity, item.units.count()), (3, 3))
        r = self.client.post(self.url(item), self.grid(item, delete=[0, 1, 2]))
        self.assertContains(r, "An item needs at least one unit")

    def test_faculty_cannot_open_someone_elses_units(self):
        item = self.make_item(owner=self.f2)
        self.client.force_login(self.f1)
        self.assertEqual(self.client.get(self.url(item)).status_code, 404)
        self.client.force_login(self.hod)
        self.assertEqual(self.client.get(self.url(item)).status_code, 200)


class AssetRegisterTests(UnitTestBase):
    def test_visibility_filters_and_export(self):
        mine = self.make_item(owner=self.f1, serials=["MINE-1", "MINE-2"], invoice="I-1")
        self.make_item(owner=self.f2, serials=["THEIRS-1"], quantity=1, invoice="I-2")
        broken = mine.units.order_by("id").last()
        broken.condition = Asset.Condition.NOT_WORKING
        broken.save()

        self.client.force_login(self.f1)
        r = self.client.get(reverse("assets:register"))
        self.assertContains(r, "MINE-1")
        self.assertNotContains(r, "THEIRS-1")
        r = self.client.get(reverse("assets:register"), {"condition": "NOT_WORKING"})
        self.assertContains(r, "MINE-2")
        self.assertNotContains(r, "MINE-1")

        self.client.force_login(self.hod)
        r = self.client.get(reverse("assets:register"), {"q": "theirs"})
        self.assertContains(r, "THEIRS-1")
        r = self.client.get(reverse("assets:export"))
        ws = load_workbook(io.BytesIO(r.content))["Asset register"]
        headers = [c.value for c in ws[1]]
        self.assertIn("Serial no. / service tag", headers)
        self.assertIn("Administered by", headers)
        self.assertEqual(ws.max_row, 1 + 3)

    def test_disposed_units_hidden_by_default(self):
        item = self.make_item(serials=["OLD-1"], quantity=1)
        unit = item.units.get()
        unit.status = Asset.Status.DISPOSED
        unit.save()
        self.client.force_login(self.f1)
        self.assertNotContains(self.client.get(reverse("assets:register")), "OLD-1")
        self.assertContains(self.client.get(reverse("assets:register"), {"status": "all"}), "OLD-1")

    def test_search_finds_units_by_ip(self):
        item = self.make_item(quantity=1)
        unit = item.units.get()
        unit.ip_address = "172.24.16.88"
        unit.save()
        self.client.force_login(self.f1)
        found = self.client.get(reverse("core:search"), {"q": "172.24.16.88"}).json()["results"]
        self.assertIn("Units", [r["group"] for r in found])

    def test_analytics_compute_capacity(self):
        self.make_item(quantity=5, gpu_model="NVIDIA A100 80GB", gpus_per_unit=1, ram_gb=256)
        self.client.force_login(self.f1)
        r = self.client.get(reverse("analytics:overview"), {"period": "all"})
        cap = r.context["capacity"]
        self.assertEqual(cap["gpu_total"], 5)
        self.assertEqual(cap["machines"], 5)
        self.assertAlmostEqual(cap["ram_tb"], 1.25)


class UndatedRecordsTests(UnitTestBase):
    def test_pages_work_with_undated_existing_assets(self):
        p = Purchase.objects.create(owner=self.f1, kind=Purchase.Kind.EXISTING)
        PurchaseItem.objects.create(purchase=p, category=self.servers, item_type=self.server, item_name="Old server",
                                    funding_source=self.fund).sync_units()
        self.client.force_login(self.f1)
        for url in (reverse("analytics:overview") + "?period=all", reverse("core:home"),
                    reverse("purchases:list") + "?period=all", reverse("assets:register"),
                    reverse("purchases:detail", args=[p.pk]), reverse("purchases:peek", args=[p.pk])):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        r = self.client.get(reverse("purchases:api_my_invoices"))
        self.assertEqual(r.json()["results"][0]["date"], "No date")
        self.client.force_login(self.hod)
        self.assertEqual(self.client.get(reverse("purchases:export") + "?period=all").status_code, 200)
        self.assertEqual(self.client.get(reverse("assets:export")).status_code, 200)

    def test_history_ignores_a_deleted_record_with_the_same_id(self):
        from unittest import mock

        from django.utils import timezone
        # Freeze the clock so every timestamp ties, as happens on Windows when
        # things occur within the same clock tick.
        frozen = timezone.now()
        with mock.patch("django.utils.timezone.now", return_value=frozen):
            old = self.make_item(invoice="OLD-1")
            old_id = old.purchase_id
            old.purchase.delete()
            # SQLite hands out the same id again after the newest row is deleted; do it explicitly here.
            new = Purchase.objects.create(pk=old_id, owner=self.f1, vendor=self.dell, invoice_number="NEW-1",
                                          purchase_date=datetime.date(2026, 2, 1), bill_amount=1)
            PurchaseItem.objects.create(purchase=new, category=self.servers, item_type=self.server,
                                        item_name="New server", funding_source=self.fund).sync_units()
        self.client.force_login(self.f1)
        r = self.client.get(reverse("purchases:detail", args=[new.pk]))
        self.assertNotContains(r, "Removed")
        self.assertNotContains(r, "Dell PowerEdge R7525")   # the old invoice's item
        self.assertContains(r, "Added</strong> item “New server”")


class AttentionAndChecksTests(UnitTestBase):
    def test_shared_ip_is_flagged_not_blocked(self):
        from apps.purchases.models import shared_ips
        a = self.make_item(quantity=1, invoice="A")
        b = self.make_item(quantity=1, invoice="B")
        for item in (a, b):
            u = item.units.get()
            u.ip_address = "172.24.16.88"
            u.save()
        self.assertEqual(list(shared_ips(Asset.objects.all())), ["172.24.16.88"])
        self.client.force_login(self.f1)
        r = self.client.get(reverse("assets:register"), {"check": "shared_ip"})
        self.assertContains(r, "title=\"Another unit in service has 172.24.16.88\"", count=2)
        r = self.client.get(reverse("purchases:units", args=[a.purchase_id, a.pk]))
        self.assertContains(r, "IP address used by more than one unit")
        # a disposed unit no longer counts
        u = b.units.get()
        u.status = Asset.Status.DISPOSED
        u.save()
        self.assertEqual(shared_ips(Asset.objects.all()), {})

    def test_dashboard_attention_panel(self):
        item = self.make_item(quantity=3)
        first, second, third = item.units.order_by("id")
        first.condition = Asset.Condition.NOT_WORKING
        first.save()
        second.last_verified_on = datetime.date.today()
        second.save()
        self.client.force_login(self.f1)
        r = self.client.get(reverse("core:home"))
        rows = {row["label"]: row["n"] for row in r.context["attention"]["rows"]}
        self.assertEqual(rows["Not working"], 1)
        self.assertEqual(rows["Not verified this year"], 2)
        self.assertContains(r, "Needs attention")
        r = self.client.get(reverse("assets:register"), {"check": "unverified"})
        self.assertEqual(r.context["page"].paginator.count, 2)

    def test_help_page(self):
        self.client.force_login(self.f1)
        r = self.client.get(reverse("core:help"))
        self.assertContains(r, "How to use the portal")
        self.assertNotContains(r, "For HoD &amp; Admin")
        self.client.force_login(self.hod)
        self.assertContains(self.client.get(reverse("core:help")), "For HoD &amp; Admin")


class DemoTests(TestCase):
    def test_seed_demo_fills_an_empty_database_once(self):
        from django.core.management import call_command
        call_command("seed_demo", stdout=io.StringIO())
        self.assertEqual(Purchase.objects.count(), 46)  # 45 invoices + the cluster record
        self.assertTrue(Asset.objects.filter(serial_number="8DX3LP3").exists())
        call_command("seed_demo", stdout=io.StringIO())
        self.assertEqual(Purchase.objects.count(), 46)
        self.assertTrue(User.objects.get(username="ira.sundaram").check_password("Demo-pass-2026"))

    @override_settings(DEMO_MODE=True)
    def test_demo_mode_sign_in_helpers(self):
        r = self.client.get(reverse("accounts:login"))
        self.assertContains(r, "Demo accounts")
        self.assertContains(r, "Demo-pass-2026")

    def test_no_demo_helpers_normally(self):
        self.assertNotContains(self.client.get(reverse("accounts:login")), "Demo accounts")


class StaticSiteTests(UnitTestBase):
    def test_build_static_site(self):
        import tempfile
        from pathlib import Path

        from django.core.management import call_command
        item = self.make_item(owner=self.f1, serials=["SN-STATIC-1"], quantity=1)
        out = Path(tempfile.mkdtemp()) / "site"
        call_command("build_static_site", out=str(out), base="/Portal/", user="hod", stdout=io.StringIO())
        home = (out / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-preview="static"', home)
        self.assertIn('href="/Portal/static/css/', home)
        self.assertIn('href="/Portal/purchases/"', home)
        self.assertNotIn('href="/purchases/', home)                  # every app link points into the site
        detail = (out / "purchases" / str(item.purchase_id) / "index.html").read_text(encoding="utf-8")
        self.assertIn("SN-STATIC-1", detail)
        self.assertIn('data-static-blocked="1"', detail)              # e.g. Delete: needs the live portal
        self.assertTrue((out / "static" / "search-index.json").exists())
        self.assertTrue((out / "purchases" / "bulk" / "template.xlsx").exists())
