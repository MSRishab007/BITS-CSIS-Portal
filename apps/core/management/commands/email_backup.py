"""Email a copy of the portal's records: weekly by default, or daily
(EMAIL_BACKUP_DAY in .env for the containers' scheduler; the
asset-portal-email-backup timer on a systemd install).

    python manage.py email_backup              # send to BACKUP_EMAIL_TO
    python manage.py email_backup --to a@x.in  # send somewhere else (e.g. to test)
    python manage.py email_backup --dry-run    # build the attachments, report sizes, send nothing

Attached:

1. csis-assets-<date>.xlsx: every item with its invoice, units, warranty and
   custom fields. Opens anywhere, readable without the portal.
2. csis-assets-data-<date>.tar.gz: a copy of the database that
   `manage.py portal_restore` can load to rebuild the portal. For safety,
   **passwords and sign-in sessions are removed** from this copy: after a
   restore from it, the Admin sets a password with `changepassword` and
   resets everyone else's (or they use Google sign-in).

Bills (PDFs and photos) are NOT attached; together they're usually far
bigger than an email allows. They are in the nightly on-server backups
(and the off-site copy). If the database copy is bigger than
BACKUP_EMAIL_MAX_MB, only the Excel file is sent.
"""
import io
import json
import os
import sqlite3
import tarfile
import tempfile
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

from apps.accounts.models import User
from apps.activity.outbox import record_sent
from apps.purchases import exports
from apps.purchases.filters import PurchaseFilter
from apps.purchases.models import Asset, Purchase, PurchaseItem

from .portal_backup import PREFIX as FULL_BACKUP_PREFIX

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# Tables whose rows are only about sign-ins, never records.
SIGN_IN_TABLES = ("django_session", "axes_accessattempt", "axes_accesslog", "axes_accessfailurelog")


def scrubbed_database_copy(dest: Path) -> None:
    """Consistent copy of the live database without passwords or sessions."""
    name = str(connection.settings_dict["NAME"])
    src = sqlite3.connect(name, uri=name.startswith("file:"), timeout=30)
    out = sqlite3.connect(dest)
    with out:
        src.backup(out)
    src.close()
    with out:
        tables = [r[0] for r in out.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            if table in SIGN_IN_TABLES:
                out.execute(f'DELETE FROM "{table}"')
                continue
            columns = [r[1] for r in out.execute(f'PRAGMA table_info("{table}")')]
            if "password" in columns:   # the user table and its change history
                out.execute(f'UPDATE "{table}" SET password = ?', ("!removed-from-email-backup",))
    out.execute("VACUUM")   # really drop the removed values from the file
    ok = out.execute("PRAGMA integrity_check").fetchone()[0]
    out.close()
    if ok != "ok":
        raise CommandError(f"Database copy failed its integrity check: {ok}")


class Command(BaseCommand):
    help = "Email a copy of all records (Excel + restorable database without passwords)."

    def add_arguments(self, parser):
        parser.add_argument("--to", nargs="+", help="Send to these addresses instead of BACKUP_EMAIL_TO.")
        parser.add_argument("--dry-run", action="store_true", help="Build everything, report sizes, send nothing.")

    def handle(self, *args, to=None, dry_run=False, **opts):
        recipients = to or settings.BACKUP_EMAIL_TO
        if not recipients:
            self.stdout.write("BACKUP_EMAIL_TO is empty: the email backup is off.")
            return
        if settings.EMAIL_BACKEND.endswith("console.EmailBackend") and not dry_run:
            self.stdout.write("Email isn't set up (EMAIL_HOST in .env is empty), so nothing was sent.")
            return

        today = timezone.localdate()
        short = settings.DEPARTMENT_SHORT.lower().replace(" ", "-") or "portal"
        attachments, notes = [], []

        # 1. Excel of every item (as an Admin would export it with no filters).
        everyone = SimpleNamespace(is_authenticated=True, can_view_all_records=True,
                                   full_name="Email backup", email="", pk=None)
        xlsx = exports.build_items_xlsx(PurchaseFilter(q="", period="all"), everyone)
        attachments.append((f"{short}-assets-{today}.xlsx", xlsx, XLSX))

        # 2. Restorable database copy, without passwords.
        limit = settings.BACKUP_EMAIL_MAX_MB * 1024 * 1024
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "db.sqlite3"
            scrubbed_database_copy(db)
            manifest = {"created": timezone.localtime().isoformat(), "kind": "email-backup",
                        "passwords_removed": True, "media_files": 0,
                        "note": "Database only. Bills are in the on-server backups."}
            (Path(tmp) / "manifest.json").write_text(json.dumps(manifest, indent=2))
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                tar.add(db, arcname="db.sqlite3")
                tar.add(Path(tmp) / "manifest.json", arcname="manifest.json")
            data = buf.getvalue()
        if len(xlsx) + len(data) <= limit:
            attachments.append((f"{short}-assets-data-{today}.tar.gz", data, "application/gzip"))
        else:
            notes.append(f"The database copy ({len(data) / 1048576:.1f} MB) is over the "
                         f"{settings.BACKUP_EMAIL_MAX_MB} MB email limit, so only the Excel file is attached. "
                         "Use the on-server backups to restore.")

        body = self.body(today, attachments, notes)
        sizes = ", ".join(f"{n} ({len(b) / 1048576:.2f} MB)" for n, b, _ in attachments)
        if dry_run:
            self.stdout.write(f"Would email {', '.join(recipients)}: {sizes}")
            self.stdout.write(body)
            return

        msg = EmailMessage(f"[{settings.DEPARTMENT_SHORT} Assets] Data backup, {today:%d %b %Y}",
                           body, settings.DEFAULT_FROM_EMAIL, recipients)
        for name, content, mime in attachments:
            msg.attach(name, content, mime)
        try:
            msg.send()
        except Exception as exc:
            record_sent("backup", msg.subject, recipients, False, exc)
            raise CommandError(f"Could not send the backup email: {exc}") from exc
        record_sent("backup", msg.subject, recipients, True, text=f"Attached: {sizes}")
        self.stdout.write(self.style.SUCCESS(f"Backup emailed to {', '.join(recipients)}: {sizes}"))

    def body(self, today, attachments, notes):
        media = Path(settings.MEDIA_ROOT)
        bills = [p for p in media.rglob("*") if p.is_file() and "bulk_tmp" not in p.parts] if media.exists() else []
        latest = sorted(Path(settings.BACKUP_DIR).glob(f"{FULL_BACKUP_PREFIX}*.tar.gz"), key=os.path.getmtime)
        latest_line = (f"{latest[-1].name} ({latest[-1].stat().st_size / 1048576:.1f} MB)"
                       if latest else "none found: check the backup timer")
        lines = [
            f"Copy of the {settings.PORTAL_NAME} records, {today:%d %B %Y}.",
            "",
            f"  Invoices / records : {Purchase.objects.count()}",
            f"  Items              : {PurchaseItem.objects.count()}",
            f"  Units              : {Asset.objects.count()}",
            f"  People             : {User.objects.filter(is_active=True).count()} active",
            f"  Bills on server    : {len(bills)} files, {sum(p.stat().st_size for p in bills) / 1048576:.1f} MB (not attached)",
            "",
            "Attached:",
        ]
        for name, content, _ in attachments:
            what = ("every item with invoice, units and warranty; opens in Excel" if name.endswith(".xlsx")
                    else "restorable database copy, passwords and sessions removed")
            lines.append(f"  - {name} ({len(content) / 1048576:.2f} MB): {what}")
        lines += [""] + notes + ([""] if notes else []) + [
            f"Latest full backup on the server (with bills): {latest_line}",
            "",
            "To rebuild the portal from the database copy (DEPLOYMENT.md, Backups):",
            "  manage.py portal_restore <file>.tar.gz   then   manage.py changepassword <admin email>",
            "",
            "Keep this email: it contains the department's records. Automatic message; replies are not read.",
        ]
        return "\n".join(lines)
