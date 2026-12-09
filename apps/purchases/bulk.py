"""Bulk upload: Excel/CSV template and importer.

One spreadsheet row = one item (a line on an invoice). Rows with the same
invoice number and vendor (and faculty member) are grouped into one invoice.
Rows whose record type is "Existing asset" and that have no invoice number
each become their own record: that's how equipment bought before the portal
is brought in.

Per-unit details (serial numbers, IP addresses, rack positions…) go in the
same row: one value per unit, separated by ";" or line breaks. For columns
such as OS or "Administered by", a single value applies to every unit.

The importer validates by doing the real import inside a database
transaction, using the same model checks as the entry form:
  * preview  -> everything is checked, then the transaction is rolled back
  * confirm  -> the same run, committed only if there are no errors at all
So what the preview shows is exactly what will be saved.
"""
import calendar
import csv
import datetime
import io
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from apps.accounts.pending import OwnerError, resolve_owner
from apps.accounts.backends import find_user
from apps.catalog.models import (
    Category, CustomField, FundingSource, ItemType, Vendor, Venue, normalize_vendor_name,
)

from .models import MAX_UNITS_PER_ITEM, Asset, Purchase, PurchaseItem

MAX_ROWS = 2000
TEMPLATE_ROWS = 1000  # rows that get dropdowns/formatting in the template
SHEET_NAME = "Purchases"
UNIT_SEPARATORS = "Separate units with ; or a line break."


# --------------------------------------------------------------------------
# Columns
# --------------------------------------------------------------------------
@dataclass
class Column:
    key: str            # internal name, e.g. "invoice_number" or "extra_i:rack_position"
    header: str         # text shown in the template (without " *")
    required: bool = False
    help: str = ""
    width: int = 18
    kind: str = "text"  # text | date | money | int
    level: str = "invoice"  # invoice | item | unit | owner
    custom: CustomField | None = None
    purchase_required: bool = False  # required unless the row is an existing asset

    @property
    def title(self):
        return f"{self.header} *" if (self.required or self.purchase_required) else self.header


def norm_header(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


# Other names a column may have, e.g. when columns are copied from the
# department's existing inventory sheet. Compared after norm_header().
HEADER_ALIASES = {
    "type of record": "record_type", "record": "record_type",
    "invoice no": "invoice_number", "invoice details": "invoice_number",
    "vendor details": "vendor", "supplier": "vendor",
    "po number": "order_number", "po no": "order_number", "po details": "order_number", "order number": "order_number",
    "oem make model": "item_name", "make model": "item_name", "make and model": "item_name", "item": "item_name",
    "qty": "quantity",
    "budget fund type reference": "funding_source", "fund type": "funding_source", "funding": "funding_source",
    "room no": "venue", "room": "venue", "location": "venue",
    "oem s n or service tag": "serial_numbers", "serial number": "serial_numbers", "serial no": "serial_numbers",
    "service tag": "serial_numbers", "s n": "serial_numbers",
    "asset tag": "asset_tags",
    "hostname": "hostnames",
    "ip address": "ip_addresses", "ip": "ip_addresses",
    "mac address": "mac_addresses",
    "installed os": "operating_system", "os": "operating_system", "operating system": "operating_system",
    "administered by": "administered_by", "administrated by": "administered_by",
    "rack no": "rack", "rack number": "rack", "rack name": "rack",
    "stacked order": "rack_positions", "position in rack": "rack_positions", "rack position": "rack_positions",
    "working status": "condition", "deployment functional status": "condition",
    "working status remark": "condition", "functional status": "condition",
    "technical specifications": "specifications", "specifications": "specifications",
    "extensibility": "expansion_notes", "advantages extensibility": "expansion_notes",
    "initial warranty in years": "warranty_years", "warranty years": "warranty_years",
    "any other remark": "item_remarks", "remarks": "item_remarks", "remark": "item_remarks",
}

# Unit columns whose values must differ per unit (given to units in order);
# the others may hold one value for all units.
PER_UNIT_KEYS = ("serial_numbers", "asset_tags", "hostnames", "ip_addresses", "mac_addresses", "rack_positions")
UNIT_FIELD = {"serial_numbers": "serial_number", "asset_tags": "asset_tag", "hostnames": "hostname",
              "ip_addresses": "ip_address", "mac_addresses": "mac_address", "rack_positions": "rack_position",
              "operating_system": "operating_system", "administered_by": "administered_by", "rack": "rack",
              "role": "role", "condition": "condition", "status": "status", "venue": "venue"}


def build_columns(user) -> list[Column]:
    cols = []
    if user.can_view_all_records:
        cols.append(Column("owner", "Faculty email or username", level="owner", width=26,
                           help="Who the purchase belongs to. Leave blank for yourself. Someone not in the "
                                "portal yet: their BITS email (they're added as 'not yet added')."))
        cols.append(Column("owner_name", "Faculty name (if not in the portal)", level="owner", width=24,
                           help="Optional. Only used for someone not in the portal yet; otherwise taken "
                                "from their email."))
    need = "Required for a purchase; optional for an existing asset."
    cols += [
        Column("record_type", "Record type", help="Blank = Purchase. Choose 'Existing asset' for equipment "
                                                  "bought earlier whose bill details aren't available.", width=16),
        Column("invoice_number", "Invoice number", help="Same number + vendor on several rows = one invoice. " + need,
               width=18, purchase_required=True),
        Column("vendor", "Vendor", help="Pick from the list or type a new vendor name. " + need, width=28,
               purchase_required=True),
        Column("invoice_date", "Invoice date", help="DD-MM-YYYY, optional.", width=14, kind="date"),
        Column("order_number", "Order / PO number", help="Optional.", width=16),
        Column("order_date", "PO date", help="DD-MM-YYYY, optional.", width=13, kind="date"),
        Column("purchase_date", "Purchase date", help="DD-MM-YYYY. Used for financial-year reports. " + need,
               width=15, kind="date", purchase_required=True),
        Column("delivery_date", "Delivery date", help="DD-MM-YYYY, optional.", width=15, kind="date"),
        Column("bill_amount", "Bill amount", help="Total on the bill in ₹, incl. tax. Same on every row of an "
                                                  "invoice. " + need, width=14, kind="money", purchase_required=True),
        Column("invoice_remarks", "Invoice remarks", width=24),
    ]
    taken = {norm_header(c.header) for c in cols}
    for cf in CustomField.objects.active().filter(applies_to=CustomField.AppliesTo.PURCHASE):
        header = cf.label if norm_header(cf.label) not in taken else f"{cf.label} (invoice)"
        taken.add(norm_header(header))
        cols.append(Column(f"extra_p:{cf.key}", header, cf.required, cf.help_text, 18,
                           "date" if cf.field_type == "DATE" else "text", "invoice", cf))
    item_cols = [
        Column("category", "Category", True, "Choose from the list.", 22, level="item"),
        Column("item_type", "Type", True, "Must be a type of the chosen category.", 20, level="item"),
        Column("item_name", "Item name", True, "Make and model.", 28, level="item"),
        Column("quantity", "Quantity", help=f"Number of units (1 to {MAX_UNITS_PER_ITEM}). Blank = the number of "
                                            "serial numbers given, or 1.", width=10, kind="int", level="item"),
        Column("amount", "Item amount", help="₹ for all units of this item. Optional.", width=13, kind="money",
               level="item"),
        Column("funding_source", "Funding source", True, "Choose from the list.", 20, level="item"),
        Column("project_number", "Project / grant no.", help="Required for Research Grant.", width=20, level="item"),
        Column("principal_investigator", "PI name", width=18, level="item"),
        Column("warranty_end_date", "Warranty end date", help="DD-MM-YYYY, optional.", width=17, kind="date",
               level="item"),
        Column("warranty_years", "Warranty (years)", help="Instead of an end date: years from the invoice "
                                                          "(or purchase) date, e.g. 3.", width=12, level="item"),
        Column("warranty_type", "Warranty type", help="e.g. ProSupport, Basic, AMC. Optional.", width=16,
               level="item"),
        Column("cpu", "CPU", help="Hardware specification, optional. e.g. AMD EPYC 7502 32-core.", width=24,
               level="item"),
        Column("ram_gb", "RAM (GB per unit)", help="Whole number, e.g. 256.", width=12, kind="int", level="item"),
        Column("gpu_model", "GPU model", help="e.g. NVIDIA A100 80GB.", width=20, level="item"),
        Column("gpus_per_unit", "GPUs per unit", width=10, kind="int", level="item"),
        Column("storage", "Storage", help="e.g. 2 × 2.4 TB HDD.", width=22, level="item"),
        Column("specifications", "Other specifications", width=26, level="item"),
        Column("expansion_notes", "Expansion options", help="Free slots, possible upgrades.", width=24, level="item"),
        Column("item_remarks", "Item remarks", width=24, level="item"),
        # ---- per unit ----
        Column("serial_numbers", "Serial numbers", help="One per unit. " + UNIT_SEPARATORS + " Commas also work.",
               width=22, level="unit"),
        Column("asset_tags", "Asset tags", help="One per unit. " + UNIT_SEPARATORS, width=16, level="unit"),
        Column("hostnames", "Hostnames", help="One per unit. " + UNIT_SEPARATORS, width=16, level="unit"),
        Column("ip_addresses", "IP addresses", help="One per unit. " + UNIT_SEPARATORS + " Commas separate several "
                                                    "addresses of the same unit.", width=18, level="unit"),
        Column("mac_addresses", "MAC addresses", help="One per unit. " + UNIT_SEPARATORS, width=19, level="unit"),
        Column("venue", "Venue", help="Lab or room. Pick from the list or type a new one. One for all units, "
                                      "or one per unit.", width=20, level="unit"),
        Column("rack", "Rack", help="e.g. Rack 9 (CSIS). One for all units, or one per unit.", width=14, level="unit"),
        Column("rack_positions", "Position in rack", help="Slot / U per unit. " + UNIT_SEPARATORS, width=12,
               level="unit"),
        Column("operating_system", "Installed OS", help="One for all units, or one per unit.", width=16, level="unit"),
        Column("administered_by", "Administered by", help="Who looks after it. One for all units, or one per unit.",
               width=22, level="unit"),
        Column("role", "Role", help="e.g. Cluster master node. One for all units, or one per unit.", width=18,
               level="unit"),
        Column("condition", "Condition", help="Working, Not working, Under repair or Not checked. Blank = Working. "
                                              "One for all units, or one per unit.", width=14, level="unit"),
        Column("status", "Status", help="In use, In store / spare, Transferred out or Disposed. Blank = In use. "
                                        "One for all units, or one per unit.", width=16, level="unit"),
        Column("last_verified_on", "Last verified", help="Date of the last physical check, DD-MM-YYYY. Applies to "
                                                         "all units.", width=13, kind="date", level="unit"),
    ]
    taken |= {norm_header(c.header) for c in item_cols}
    cols += item_cols
    for cf in CustomField.objects.active().filter(applies_to=CustomField.AppliesTo.ITEM).prefetch_related("categories"):
        header = cf.label if norm_header(cf.label) not in taken else f"{cf.label} (item)"
        taken.add(norm_header(header))
        cats = ", ".join(c.name for c in cf.categories.all())
        help_text = " ".join(filter(None, [cf.help_text, f"Only for: {cats}." if cats else ""]))
        # Required-ness can depend on category, so it's checked per row, not marked in the header.
        cols.append(Column(f"extra_i:{cf.key}", header, False, help_text, 18,
                           "date" if cf.field_type == "DATE" else "text", "item", cf))
    return cols


# Model field -> column key, to put validation errors under the right column
FIELD_TO_COLUMN = {
    "remarks": None,  # resolved per level below
    "owner": "owner", "vendor": "vendor", "invoice_number": "invoice_number", "order_number": "order_number",
    "invoice_date": "invoice_date", "order_date": "order_date", "kind": "record_type",
    "purchase_date": "purchase_date", "delivery_date": "delivery_date", "bill_amount": "bill_amount",
    "category": "category", "item_type": "item_type", "item_name": "item_name", "quantity": "quantity",
    "amount": "amount", "funding_source": "funding_source", "project_number": "project_number",
    "principal_investigator": "principal_investigator", "venue": "venue",
    "warranty_end_date": "warranty_end_date", "warranty_type": "warranty_type", "cpu": "cpu", "ram_gb": "ram_gb",
    "gpu_model": "gpu_model", "gpus_per_unit": "gpus_per_unit", "storage": "storage",
    "specifications": "specifications", "expansion_notes": "expansion_notes",
}
UNIT_FIELD_TO_COLUMN = {v: k for k, v in UNIT_FIELD.items()} | {"last_verified_on": "last_verified_on"}


# --------------------------------------------------------------------------
# Template
# --------------------------------------------------------------------------
REQ_FILL = PatternFill("solid", fgColor="101040")        # always required (BITS navy)
PREQ_FILL = PatternFill("solid", fgColor="2F6F9F")       # required for purchases, optional for existing assets
OPT_FILL = PatternFill("solid", fgColor="E5E7EB")        # optional
UNIT_FILL = PatternFill("solid", fgColor="D9EEF8")       # per-unit columns (light BITS blue)
EXAMPLE_FILL = PatternFill("solid", fgColor="FFF7E6")


def _lookup_lists():
    return OrderedDict([
        ("Categories", [c.name for c in Category.objects.active()]),
        ("Types", sorted({t.name for t in ItemType.objects.active().filter(category__is_active=True)})),
        ("Funding sources", [f.name for f in FundingSource.objects.active()]),
        ("Venues", [v.name for v in Venue.objects.active()]),
        ("Record types", [label for _, label in Purchase.Kind.choices]),
        ("Conditions", [label for _, label in Asset.Condition.choices]),
        ("Statuses", [label for _, label in Asset.Status.choices]),
        ("Warranty types", ["ProSupport", "ProSupport Plus", "Basic hardware", "Next business day", "AMC", "Onsite"]),
        ("Vendors", [v.name for v in Vendor.objects.active().order_by("name")]),
    ])


def _write_headers(ws, cols):
    for i, col in enumerate(cols, start=1):
        cell = ws.cell(row=1, column=i, value=col.title)
        dark = col.required or col.purchase_required
        cell.font = Font(bold=True, color="FFFFFF" if dark else "1F2937")
        cell.fill = (REQ_FILL if col.required else PREQ_FILL if col.purchase_required
                     else UNIT_FILL if col.level == "unit" else OPT_FILL)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        if col.help:
            cell.comment = Comment(col.help, "Portal")
        ws.column_dimensions[get_column_letter(i)].width = col.width
    ws.row_dimensions[1].height = 32
    ws.freeze_panes = "A2"


def build_template_xlsx(user) -> bytes:
    cols = build_columns(user)
    lists = _lookup_lists()
    wb = Workbook()

    # Instructions
    info = wb.active
    info.title = "Instructions"
    lines = [
        ("How to fill this template", True),
        ("1. Fill the 'Purchases' sheet: one row per item (a line on the invoice).", False),
        ("2. For an invoice with several items, repeat the invoice number, vendor, dates and bill amount on each row.", False),
        ("3. Header colours: navy = always required; steel blue = required for purchases (optional for existing "
         "assets); light blue = per-unit details; grey = optional. Hover over a header for a hint.", False),
        ("4. Equipment bought earlier, without bill details: set 'Record type' to 'Existing asset'. Invoice number, "
         "vendor, purchase date and bill amount then become optional, and each row becomes its own record.", False),
        ("5. Several units of an item: put the quantity, then one serial number / IP / rack position per unit in the "
         "light-blue columns, separated by ; or a line break (Alt+Enter), in the same order.", False),
        ("   Example: Serial numbers '8DX3LP3; 7DX3LP3'   IP addresses '172.24.16.134; 172.24.16.133'.", False),
        ("   For OS, Administered by, Venue, Rack, Role, Condition and Status, one value applies to every unit.", False),
        ("6. Hardware columns (CPU, RAM, GPU, storage) describe one unit; they feed the compute-capacity analytics.", False),
        ("7. Warranty: give an end date, or the number of years from the invoice (or purchase) date.", False),
        ("8. Dates as DD-MM-YYYY. Amounts in rupees without the ₹ sign. Vendor and Venue accept new names.", False),
        ("9. Bills (PDF/images) can't go in the spreadsheet: attach them afterwards from each invoice's Edit page.", False),
        ("10. Upload the file on the Bulk upload page. You'll see a preview and any errors before anything is saved.", False),
        ("", False),
        ("Columns copied from the department inventory sheet (e.g. 'OEM Make & Model', 'Room No.', 'IP Address', "
         "'Administered By') are recognised too.", False),
        ("See the 'Example' sheet for filled-in samples. Don't upload the Example sheet: only 'Purchases' is read.", False),
    ]
    for r, (text, bold) in enumerate(lines, start=1):
        info.cell(row=r, column=1, value=text).font = Font(bold=bold, size=14 if bold else 11)
    info.column_dimensions["A"].width = 110

    # Data sheet
    ws = wb.create_sheet(SHEET_NAME)
    _write_headers(ws, cols)
    last = TEMPLATE_ROWS + 1

    # Hidden sheet with dropdown values
    ls = wb.create_sheet("Lists")
    ls.sheet_state = "hidden"
    list_ranges = {}
    col_idx = 1
    for name, values in lists.items():
        ls.cell(row=1, column=col_idx, value=name).font = Font(bold=True)
        for r, v in enumerate(values, start=2):
            ls.cell(row=r, column=col_idx, value=v)
        letter = get_column_letter(col_idx)
        list_ranges[name] = f"Lists!${letter}$2:${letter}${max(len(values), 1) + 1}"
        col_idx += 1
    for col in cols:  # dropdown custom fields
        if col.custom and col.custom.field_type in ("CHOICE", "BOOLEAN"):
            values = col.custom.choice_list if col.custom.field_type == "CHOICE" else ["Yes", "No"]
            ls.cell(row=1, column=col_idx, value=col.header).font = Font(bold=True)
            for r, v in enumerate(values, start=2):
                ls.cell(row=r, column=col_idx, value=v)
            letter = get_column_letter(col_idx)
            list_ranges[col.key] = f"Lists!${letter}$2:${letter}${len(values) + 1}"
            col_idx += 1

    dropdowns = {"category": "Categories", "item_type": "Types", "funding_source": "Funding sources",
                 "venue": "Venues", "status": "Statuses", "vendor": "Vendors", "record_type": "Record types",
                 "condition": "Conditions", "warranty_type": "Warranty types"}
    free_text = ("vendor", "venue", "status", "condition", "warranty_type")  # list is a suggestion only
    for i, col in enumerate(cols, start=1):
        letter = get_column_letter(i)
        source = dropdowns.get(col.key) or (col.key if col.key in list_ranges else None)
        if source and source in list_ranges:
            dv = DataValidation(type="list", formula1=f"={list_ranges[source]}", allow_blank=True)
            if col.key in free_text:
                dv.showErrorMessage = False  # allow new names, or several values for several units
            else:
                dv.error = "Choose a value from the list."
                dv.errorTitle = "Not in the list"
            ws.add_data_validation(dv)
            dv.add(f"{letter}2:{letter}{last}")
        if col.kind == "date":
            for r in range(2, last + 1):
                ws.cell(row=r, column=i).number_format = "DD-MM-YYYY"
        elif col.kind == "money":
            for r in range(2, last + 1):
                ws.cell(row=r, column=i).number_format = "#,##0.00"

    # Example sheet
    ex = wb.create_sheet("Example")
    _write_headers(ex, cols)
    cats = {c.name: c for c in Category.objects.active().prefetch_related("types")}
    def first_type(cat_name, preferred):
        c = cats.get(cat_name)
        if not c:
            return ""
        names = [t.name for t in c.types.all()]
        return preferred if preferred in names else (names[0] if names else "")
    funding = lists["Funding sources"]
    grant = next((f.name for f in FundingSource.objects.active() if f.requires_project_details), funding[0] if funding else "")
    plain = next((f.name for f in FundingSource.objects.active() if not f.requires_project_details), grant)
    unknown = next((f.name for f in FundingSource.objects.active() if f.name.lower() == "not recorded"), plain)
    existing_label = Purchase.Kind.EXISTING.label
    examples = [
        {"invoice_number": "DL/2026/0412", "vendor": "Dell India Pvt. Ltd.", "purchase_date": datetime.date(2026, 10, 14),
         "invoice_date": datetime.date(2026, 10, 14), "order_number": "PO/CSIS/2026/77",
         "order_date": datetime.date(2026, 9, 20),
         "bill_amount": 214000, "category": "Computing Resources",
         "item_type": first_type("Computing Resources", "Workstation"), "item_name": "Dell Precision 3680",
         "quantity": 2, "amount": 210000, "funding_source": plain, "serial_numbers": "7XK2P34; 7XK2P35",
         "warranty_years": 3, "warranty_type": "ProSupport", "cpu": "Intel Core i9-14900", "ram_gb": 64,
         "storage": "1 TB NVMe SSD", "venue": "Lab 6105", "operating_system": "Ubuntu 24.04",
         "administered_by": "Dr. Kabir Malhotra"},
        {"invoice_number": "DL/2026/0412", "vendor": "Dell India Pvt. Ltd.", "purchase_date": datetime.date(2026, 10, 14),
         "invoice_date": datetime.date(2026, 10, 14), "order_number": "PO/CSIS/2026/77",
         "order_date": datetime.date(2026, 9, 20),
         "bill_amount": 214000, "category": "Gadgets", "item_type": first_type("Gadgets", "Keyboard"),
         "item_name": "Dell KB216 keyboard", "quantity": 2, "amount": 4000, "funding_source": plain},
        {"invoice_number": "NV-88213", "vendor": "NVIDIA Graphics Pvt Ltd", "purchase_date": datetime.date(2026, 9, 2),
         "bill_amount": 1185000, "category": "Server/GPU Resources",
         "item_type": first_type("Server/GPU Resources", "GPU"), "item_name": "NVIDIA RTX 6000 Ada", "quantity": 1,
         "amount": 1185000, "funding_source": grant, "project_number": "DST/ICPS/2025/118",
         "principal_investigator": "Dr. Kabir Malhotra", "gpu_model": "NVIDIA RTX 6000 Ada 48GB", "gpus_per_unit": 1},
        {"record_type": existing_label, "category": "Server/GPU Resources",
         "item_type": first_type("Server/GPU Resources", "Server"), "item_name": "Dell PowerEdge R7525",
         "quantity": 5, "funding_source": unknown, "cpu": "AMD EPYC 7502 32-core", "ram_gb": 256,
         "gpu_model": "NVIDIA A100 80GB", "gpus_per_unit": 1, "storage": "2 × 2.4 TB HDD",
         "warranty_end_date": datetime.date(2025, 5, 5), "warranty_type": "ProSupport",
         "serial_numbers": "8DX3LP3; 7DX3LP3; 9DX3LP3; BDX3LP3; 6DX3LP3",
         "ip_addresses": "172.24.16.134; 172.24.16.133; 172.24.16.132; 172.24.16.131; 172.24.16.130",
         "venue": "IPC Server Room (6113)", "rack": "Rack 9 (CSIS)", "rack_positions": "2; 3; 4; 5; 6",
         "operating_system": "Rocky Linux", "administered_by": "CSIS Technical Staff",
         "role": "Cluster worker node; Cluster worker node; Cluster worker node; Cluster worker node; "
                 "Cluster master node",
         "condition": "Working", "item_remarks": "Nodes of the CSIS GPU cluster."},
        {"record_type": existing_label, "category": "Server/GPU Resources",
         "item_type": first_type("Server/GPU Resources", "Server"), "item_name": "Dell PowerEdge T710",
         "quantity": 1, "funding_source": unknown, "ram_gb": 64, "storage": "4 × 900 GB",
         "serial_numbers": "BL06VQ1", "venue": "ADAPT Lab", "condition": "Not working"},
    ]
    for r, row in enumerate(examples, start=2):
        for i, col in enumerate(cols, start=1):
            cell = ex.cell(row=r, column=i, value=row.get(col.key))
            cell.fill = EXAMPLE_FILL
            if col.kind == "date":
                cell.number_format = "DD-MM-YYYY"
            elif col.kind == "money":
                cell.number_format = "#,##0.00"

    wb.active = wb.index(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_template_csv(user) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerow([c.title for c in build_columns(user)])
    return "﻿" + buf.getvalue()  # BOM so Excel opens it as UTF-8


# --------------------------------------------------------------------------
# Reading an uploaded file
# --------------------------------------------------------------------------
class FileError(Exception):
    """The file itself can't be used (wrong type, unreadable, too big…)."""


def _cell_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def read_file(path: str, filename: str) -> tuple[list[str], list[tuple[int, list]]]:
    """Return (headers, [(row_number, values)]) from an .xlsx or .csv file."""
    name = filename.lower()
    if name.endswith(".xlsx"):
        try:
            wb = load_workbook(path, data_only=True)
        except Exception:
            raise FileError("This doesn't look like a valid Excel (.xlsx) file.")
        ws = wb[SHEET_NAME] if SHEET_NAME in wb.sheetnames else wb.active
        if ws.max_row > MAX_ROWS + 1:
            raise FileError(f"Too many rows: the limit is {MAX_ROWS} per upload.")
        # Merged cells (e.g. one 'Room No.' spanning several rows) count for every row they cover.
        for merged in list(ws.merged_cells.ranges):
            value = ws.cell(row=merged.min_row, column=merged.min_col).value
            ws.unmerge_cells(str(merged))
            for row in ws.iter_rows(min_row=merged.min_row, max_row=merged.max_row,
                                    min_col=merged.min_col, max_col=merged.max_col):
                for c in row:
                    c.value = value
        rows = ws.iter_rows(values_only=True)
        try:
            headers = [_cell_str(h) for h in next(rows)]
        except StopIteration:
            raise FileError("The sheet is empty.")
        data = []
        for n, values in enumerate(rows, start=2):
            if n > MAX_ROWS + 1:
                raise FileError(f"Too many rows: the limit is {MAX_ROWS} per upload.")
            data.append((n, list(values)))
        wb.close()
        return headers, data
    if name.endswith(".csv"):
        raw = open(path, "rb").read()
        for enc in ("utf-8-sig", "cp1252"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise FileError("Couldn't read the CSV file's text encoding. Save it as 'CSV UTF-8'.")
        reader = csv.reader(io.StringIO(text))
        try:
            headers = [h.strip() for h in next(reader)]
        except StopIteration:
            raise FileError("The file is empty.")
        data = []
        for n, values in enumerate(reader, start=2):
            if n > MAX_ROWS + 1:
                raise FileError(f"Too many rows: the limit is {MAX_ROWS} per upload.")
            data.append((n, values))
        return headers, data
    raise FileError("Upload an .xlsx or .csv file.")


# --------------------------------------------------------------------------
# Value parsing
# --------------------------------------------------------------------------
class CellError(Exception):
    pass


def parse_date(v):
    if v in (None, ""):
        return None
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    s = str(v).strip()
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise CellError(f"'{s}' is not a date. Use DD-MM-YYYY.")


def parse_money(v):
    if v in (None, ""):
        return None
    try:
        d = Decimal(str(v).replace(",", "").replace("₹", "").replace("Rs.", "").replace("Rs", "").strip())
    except InvalidOperation:
        raise CellError(f"'{v}' is not an amount.")
    return d.quantize(Decimal("0.01"))


def parse_int(v):
    if v in (None, ""):
        return None
    try:
        d = Decimal(str(v).strip())
    except InvalidOperation:
        raise CellError(f"'{v}' is not a whole number.")
    if d != d.to_integral_value():
        raise CellError(f"'{v}' is not a whole number.")
    return int(d)


class Lookups:
    """Case-insensitive name -> object maps, loaded once per import."""

    def __init__(self):
        self.categories = {c.name.lower(): c for c in Category.objects.active()}
        self.types = {}
        for t in ItemType.objects.active().select_related("category"):
            self.types[(t.category_id, t.name.lower())] = t
        self.funding = {f.name.lower(): f for f in FundingSource.objects.active()}
        self.new_venues = []
        self.statuses = {}
        for value, label in Asset.Status.choices:
            self.statuses[value.lower()] = value
            self.statuses[label.lower()] = value
        self.statuses |= {"in store": "IN_STORE", "spare": "IN_STORE", "transferred": "TRANSFERRED",
                          "disposed": "DISPOSED", "written off": "DISPOSED"}

    @staticmethod
    def _get(mapping, value, what):
        obj = mapping.get(str(value).strip().lower())
        if obj is None:
            raise CellError(f"'{value}' is not a known {what}.")
        return obj

    def category(self, v):
        return self._get(self.categories, v, "category")

    def item_type(self, category, v):
        t = self.types.get((category.id, str(v).strip().lower()))
        if t is None:
            raise CellError(f"'{v}' is not a type under {category.name}.")
        return t

    def funding_source(self, v):
        return self._get(self.funding, v, "funding source")

    def venue(self, v):
        """Existing venue, or a new one (added inside the import transaction)."""
        venue, created = Venue.get_or_create_by_name(str(v))
        if created:
            self.new_venues.append(venue.name)
        return venue

    def status(self, v):
        return self._get(self.statuses, v, "status")

    @staticmethod
    def condition(v):
        """(condition, role) from text like 'Working', 'Not Working' or 'Working (Master Node)'.

        Words in brackets, or after the condition, are returned as the role.
        Text with no condition word at all ('Cluster Node') becomes the role,
        with the condition 'Not checked'.
        """
        text = " ".join(str(v).split())
        low = text.lower()
        patterns = [
            (Asset.Condition.NOT_WORKING, r"not\s*working|non[\s-]*functional|faulty|dead|defective|not\s*ok"),
            (Asset.Condition.REPAIR, r"under\s*repair|repair"),
            (Asset.Condition.UNKNOWN, r"not\s*checked|unknown"),
            (Asset.Condition.WORKING, r"working|functional|\bok\b|\bfine\b"),
        ]
        for value, pattern in patterns:
            m = re.search(pattern, low)
            if m:
                rest = (text[:m.start()] + " " + text[m.end():]).strip(" ()-,:")
                rest = re.sub(r"^\(|\)$", "", rest).strip()
                return value, rest
        # No condition word (e.g. 'Cluster Node'): keep the text as the role and
        # mark the condition as not checked, rather than guessing it works.
        return Asset.Condition.UNKNOWN, text

    @staticmethod
    def record_type(v):
        low = str(v).strip().lower()
        if low in ("", "purchase", "new purchase", "purchase with bill", "add item", "new item", "item"):
            return Purchase.Kind.PURCHASE
        if low in ("existing asset", "existing", "legacy", "no bill", "existing asset (no bill)"):
            return Purchase.Kind.EXISTING
        raise CellError(f"'{v}' is not a record type. Use Purchase or Existing asset.")


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------
@dataclass
class RowError:
    row: int
    column: str
    message: str


@dataclass
class ImportResult:
    errors: list[RowError] = field(default_factory=list)
    invoices: list[dict] = field(default_factory=list)
    new_vendors: list[str] = field(default_factory=list)
    new_owners: list[str] = field(default_factory=list)     # "not yet added" people this upload creates
    new_venues: list[str] = field(default_factory=list)
    row_count: int = 0
    committed: bool = False

    @property
    def item_count(self):
        return sum(len(i["items"]) for i in self.invoices)

    @property
    def unit_count(self):
        return sum(it["quantity"] or 0 for i in self.invoices for it in i["items"])

    @property
    def existing_count(self):
        return sum(1 for i in self.invoices if i.get("existing"))

    @property
    def ok(self):
        return not self.errors

    @property
    def total_amount(self):
        return sum((i["bill_amount"] or 0) for i in self.invoices)


def run_import(headers: list[str], data: list[tuple[int, list]], user, commit: bool) -> ImportResult:
    result = ImportResult()
    cols = build_columns(user)
    by_header = {norm_header(c.header): c for c in cols}

    # ---- match header row --------------------------------------------------
    keys = {c.key for c in cols}
    index = {}  # column key -> position in row
    for pos, h in enumerate(headers):
        col = by_header.get(norm_header(h))
        key = col.key if col else HEADER_ALIASES.get(norm_header(h))
        if key in keys and key not in index:
            index[key] = pos
    missing = [c.header for c in cols if c.required and c.key not in index]
    if missing:
        result.errors.append(RowError(1, "", "Missing required column(s): " + ", ".join(missing)
                                      + ". Download a fresh template."))
        return result
    col_by_key = {c.key: c for c in cols}

    def cell(values, key):
        pos = index.get(key)
        if pos is None or pos >= len(values):
            return None
        v = values[pos]
        return v.strip() if isinstance(v, str) else v

    seen = set()

    def err(row, key, message):
        """Record an error; only the first one per cell is kept.

        message=None silences a cell (e.g. Type, when the category is wrong).
        """
        header = col_by_key[key].header if key in col_by_key else ""
        if header and (row, header) in seen:
            return
        seen.add((row, header))
        if message is None:
            return
        result.errors.append(RowError(row, header, message))

    lookups = Lookups()
    invoice_keys = ("owner", "owner_name", "record_type", "invoice_number", "vendor", "invoice_date", "order_number", "order_date",
                    "purchase_date", "delivery_date", "bill_amount", "invoice_remarks") + tuple(
        c.key for c in cols if c.key.startswith("extra_p:"))

    # ---- group rows into invoices ------------------------------------------
    groups: "OrderedDict[tuple, dict]" = OrderedDict()
    for row_no, values in data:
        if all(_cell_str(v) == "" for v in values):
            continue  # blank row
        result.row_count += 1
        owner_raw = _cell_str(cell(values, "owner"))
        inv = _cell_str(cell(values, "invoice_number"))
        vendor_raw = _cell_str(cell(values, "vendor"))
        try:
            kind = Lookups.record_type(_cell_str(cell(values, "record_type")))
        except CellError as e:
            err(row_no, "record_type", str(e))
            kind = "?"
        if kind != Purchase.Kind.PURCHASE and not inv:
            key = ("row", row_no)  # an existing asset without an invoice number: a record of its own
        else:
            key = (owner_raw.lower(), normalize_vendor_name(vendor_raw), inv.lower())
        g = groups.setdefault(key, {"rows": [], "header": {}, "header_row": {}})
        g["rows"].append((row_no, values))
        for k in invoice_keys:
            v = cell(values, k)
            if _cell_str(v) == "":
                continue
            if k not in g["header"]:
                g["header"][k] = v
                g["header_row"][k] = row_no
            elif _cell_str(g["header"][k]) != _cell_str(v):
                err(row_no, k, f"Differs from row {g['header_row'][k]} for the same invoice "
                               f"('{_cell_str(g['header'][k])}' vs '{_cell_str(v)}').")

    if result.row_count == 0:
        result.errors.append(RowError(2, "", "The file has no data rows."))
        return result

    # ---- validate & save, inside one transaction ---------------------------
    with transaction.atomic():
        for g in groups.values():
            first_row = g["rows"][0][0]
            h = g["header"]
            hrow = lambda k: g["header_row"].get(k, first_row)  # noqa: E731

            # Owner
            owner = user
            owner_raw = _cell_str(h.get("owner"))
            if owner_raw:
                found = find_user(owner_raw)
                if found is None and "@" in owner_raw:
                    # Someone not in the portal yet: keep them as "not yet added".
                    try:
                        found, created = resolve_owner(owner_raw, _cell_str(h.get("owner_name")), created_by=user)
                    except OwnerError as exc:
                        err(hrow("owner"), "owner", str(exc))
                        continue
                    if created:
                        result.new_owners.append(f"{found.full_name} ({found.email})")
                if found is None:
                    err(hrow("owner"), "owner", f"No user '{owner_raw}'. For someone not in the portal yet, "
                                                "use their BITS email.")
                    continue
                if not found.is_active and not found.pending:
                    err(hrow("owner"), "owner", f"{found.full_name} is deactivated.")
                    continue
                owner = found

            try:
                kind = Lookups.record_type(_cell_str(h.get("record_type")))
            except CellError:
                kind = None  # already reported while grouping
            existing = kind == Purchase.Kind.EXISTING

            # Vendor (existing, or created inside this transaction); optional for existing assets
            vendor_raw = _cell_str(h.get("vendor"))
            vendor = None
            if not normalize_vendor_name(vendor_raw):
                if not existing:
                    err(first_row, "vendor", "Vendor is required for a purchase (or set Record type to "
                                             "'Existing asset').")
            else:
                vendor, created = Vendor.get_or_create_by_name(vendor_raw, user=user)
                if created:
                    result.new_vendors.append(vendor.name)

            # Invoice values
            p = Purchase(owner=owner, vendor=vendor, created_by=user, kind=kind or Purchase.Kind.PURCHASE,
                         invoice_number=_cell_str(h.get("invoice_number")),
                         order_number=_cell_str(h.get("order_number")),
                         remarks=_cell_str(h.get("invoice_remarks")))
            ok = kind is not None and (vendor is not None or existing)
            for k, parser in (("purchase_date", parse_date), ("delivery_date", parse_date),
                              ("invoice_date", parse_date), ("order_date", parse_date),
                              ("bill_amount", parse_money)):
                try:
                    setattr(p, k, parser(h.get(k)))
                except CellError as e:
                    err(hrow(k), k, str(e))
                    ok = False
            p.extra = {c.key.split(":", 1)[1]: (h.get(c.key) if c.kind == "date" else _cell_str(h.get(c.key)))
                       for c in cols if c.key.startswith("extra_p:")}

            if kind is not None:
                # Checked even when something is already wrong, so every problem is listed at once.
                try:
                    p.full_clean()
                    if ok:
                        p.save()
                except ValidationError as e:
                    _map_errors(e, err, hrow, level="invoice", fallback_row=first_row)
                    ok = False

            summary = {"row": first_row, "invoice_number": p.invoice_number or ("Existing asset" if existing else ""),
                       "existing": existing,
                       "vendor": vendor.name if vendor else vendor_raw,
                       "vendor_new": bool(vendor and vendor.name in result.new_vendors),
                       "owner": owner.full_name, "purchase_date": p.purchase_date,
                       "bill_amount": p.bill_amount, "items": []}

            # Items
            for row_no, values in g["rows"]:
                row_err = lambda k, m, r=row_no: err(r, k, m)  # noqa: E731
                item, units, item_ok = _build_item(values, cell, cols, lookups, row_err)
                if ok:
                    item.purchase = p
                    if item_ok and item.warranty_end_date is None and units.warranty_years is not None:
                        base = p.invoice_date or p.purchase_date
                        if base is None:
                            row_err("warranty_years", "Needs an invoice or purchase date to count from, "
                                                      "or give the warranty end date instead.")
                            item_ok = False
                        else:
                            item.warranty_end_date = add_months(base, round(units.warranty_years * 12)) \
                                - datetime.timedelta(days=1)
                try:
                    item.full_clean(exclude=None if ok else ["purchase"])
                except ValidationError as e:
                    _map_errors(e, err, lambda k, r=row_no: r, level="item", fallback_row=row_no)
                    item_ok = False
                if ok and item_ok:
                    item.save()
                    _save_units(item, units, row_err)
                else:
                    _check_units(units, row_err)
                summary["items"].append({"row": row_no, "id": item.pk if (ok and item_ok) else None,
                                         "name": item.item_name, "quantity": item.quantity,
                                         "amount": item.amount,
                                         "category": item.category.name if item.category_id else "",
                                         "type": item.item_type.name if item.item_type_id else "",
                                         "funding": item.funding_source.name if item.funding_source_id else ""})
            result.invoices.append(summary)

        result.new_venues = lookups.new_venues
        if result.errors or not commit:
            transaction.set_rollback(True)
        else:
            result.committed = True

    result.errors.sort(key=lambda e: (e.row, e.column))
    return result


@dataclass
class UnitValues:
    """Per-unit values read from one row, ready to apply to the item's units."""
    values: dict = field(default_factory=dict)   # unit field -> list of values (one per unit) or [one for all]
    verified: datetime.date | None = None
    warranty_years: float | None = None
    role_from_condition: list = field(default_factory=list)

    def for_unit(self, i: int) -> dict:
        out = {}
        for name, vals in self.values.items():
            if name in ("serial_number", "asset_tag", "hostname", "ip_address", "mac_address", "rack_position"):
                out[name] = vals[i] if i < len(vals) else ""
            else:
                out[name] = vals[0] if len(vals) == 1 else (vals[i] if i < len(vals) else None)
        if self.verified:
            out["last_verified_on"] = self.verified
        return out


def split_units(raw, allow_comma=False) -> list[str]:
    text = _cell_str(raw)
    if not text:
        return []
    pattern = r"[;\n]+" if not allow_comma else r"[;,\n]+"
    return [part.strip() for part in re.split(pattern, text) if part.strip()]


def add_months(day: datetime.date, months: int) -> datetime.date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))


def _build_item(values, cell, cols, lookups, err):
    """An unsaved PurchaseItem and its per-unit values from a row. Returns (item, units, ok)."""
    item = PurchaseItem()
    ok = True

    def parse(key, fn, *args):
        nonlocal ok
        raw = cell(values, key)
        if _cell_str(raw) == "":
            return None
        try:
            return fn(*args, raw)
        except CellError as e:
            err(key, str(e))
            ok = False
            return None

    # Blank required cells are reported by the model's own checks (full_clean).
    category = parse("category", lookups.category)
    item.category = category
    if category is not None:
        item.item_type = parse("item_type", lookups.item_type, category)
    elif _cell_str(cell(values, "category")):
        err("item_type", None)  # can't check the type until the category is fixed
    item.item_name = _cell_str(cell(values, "item_name"))
    quantity = parse("quantity", lambda v: parse_int(v))
    item.amount = parse("amount", lambda v: parse_money(v))
    item.funding_source = parse("funding_source", lookups.funding_source)
    item.project_number = _cell_str(cell(values, "project_number"))
    item.principal_investigator = _cell_str(cell(values, "principal_investigator"))
    item.warranty_end_date = parse("warranty_end_date", lambda v: parse_date(v))
    item.warranty_type = _cell_str(cell(values, "warranty_type"))
    for name in ("cpu", "gpu_model", "storage", "specifications", "expansion_notes"):
        setattr(item, name, _cell_str(cell(values, name)))
    item.ram_gb = parse("ram_gb", lambda v: parse_int(v))
    item.gpus_per_unit = parse("gpus_per_unit", lambda v: parse_int(v))
    item.remarks = _cell_str(cell(values, "item_remarks"))
    item.extra = {c.key.split(":", 1)[1]: (cell(values, c.key) if c.kind == "date" else _cell_str(cell(values, c.key)))
                  for c in cols if c.key.startswith("extra_i:")}

    units = UnitValues()
    units.warranty_years = parse("warranty_years", lambda v: _parse_years(v))
    units.verified = parse("last_verified_on", lambda v: parse_date(v))

    # ---- per-unit columns -------------------------------------------------
    raw_lists = {key: split_units(cell(values, key), allow_comma=key == "serial_numbers") for key in UNIT_FIELD}
    if quantity is None:
        quantity = max([len(raw_lists[k]) for k in PER_UNIT_KEYS] + [1])
    item.quantity = quantity
    n = quantity or 0
    for key, vals in raw_lists.items():
        if not vals:
            continue
        name = UNIT_FIELD[key]
        if key in PER_UNIT_KEYS:
            if n and len(vals) > n:
                err(key, f"{len(vals)} values for {n} unit(s). Give one per unit, separated by ;")
                ok = False
                continue
        elif len(vals) not in (1, n):
            err(key, f"{len(vals)} values for {n} unit(s). Give one value for all units, or exactly one per unit.")
            ok = False
            continue
        try:
            if key == "venue":
                vals = [lookups.venue(v) for v in vals]
            elif key == "status":
                vals = [lookups.status(v) for v in vals]
            elif key == "condition":
                pairs = [lookups.condition(v) for v in vals]
                vals = [c for c, _ in pairs]
                units.role_from_condition = [r for _, r in pairs]
        except CellError as e:
            err(key, str(e))
            ok = False
            continue
        units.values[name] = vals
    # 'Working (Master Node)': the bracketed part becomes the role, unless a Role column is filled.
    if any(units.role_from_condition) and "role" not in units.values:
        units.values["role"] = units.role_from_condition
    if units.values.get("venue") and len(units.values["venue"]) == 1:
        item.venue = units.values["venue"][0]  # one venue for all: also the item's venue
    return item, units, ok


def _parse_years(v):
    try:
        years = float(str(v).strip().lower().replace("years", "").replace("year", "").strip())
    except ValueError:
        raise CellError(f"'{v}' is not a number of years.")
    if not 0 < years <= 20:
        raise CellError("Warranty years should be between 0 and 20.")
    return years


def _apply_unit_values(unit, values: dict):
    for name, value in values.items():
        if value is None:
            continue
        if name == "venue":
            unit.venue = value
        else:
            setattr(unit, name, value)


def _save_units(item, units: UnitValues, err):
    """Create the item's units with their values (one history entry each); report problems per column."""
    for i in range(item.quantity):
        unit = Asset(item=item, venue=item.venue)
        _apply_unit_values(unit, units.for_unit(i))
        try:
            unit.full_clean(exclude=["item"])
        except ValidationError as e:
            _report_unit_errors(e, i, item.quantity, err)
            continue
        unit.save()


def _check_units(units: UnitValues, err):
    """Format checks (IP, MAC…) when the item itself couldn't be saved."""
    count = max((len(v) for v in units.values.values()), default=0)
    for i in range(count):
        unit = Asset()
        _apply_unit_values(unit, units.for_unit(i))
        try:
            unit.clean_fields(exclude=["item", "venue"])
        except ValidationError as e:
            _report_unit_errors(e, i, count, err)


def _report_unit_errors(exc, index, total, err):
    for fld, messages in exc.message_dict.items():
        key = UNIT_FIELD_TO_COLUMN.get(fld, "")
        for m in messages:
            err(key or "serial_numbers", f"Unit {index + 1}: {m}" if total > 1 else m)


def _map_errors(exc: ValidationError, err, row_for, level, fallback_row):
    """Send each model validation message to the right row and column."""
    for fld, messages in exc.message_dict.items():
        if fld == "remarks":
            key = "invoice_remarks" if level == "invoice" else "item_remarks"
        elif fld == "extra":
            key = ""
        else:
            key = FIELD_TO_COLUMN.get(fld, "")
        for m in messages:
            if "cannot be null" in m or "cannot be blank" in m or m == "This field is required.":
                m = "This is required."
            err(row_for(key) if key else fallback_row, key, m)
