# CSIS Asset Inventory

**Department of Computer Science & Information Systems (CSIS), BITS Pilani**

A web-based system for recording, auditing and analysing the equipment purchased
by a university department, from the invoice down to each physical unit.

**In use:** <https://csisdata.bits-pilani.ac.in/inventory/>, the department's live portal.
It is reachable **only from the BITS Pilani network** (campus Wi-Fi or LAN, or the BITS VPN
when off campus); sign in with your BITS account. Accounts are added by the portal's Admins.

**Live demonstration:** <https://bits-csis-portal.onrender.com/>, with fictional sample
data; sign in with one of the demo accounts shown on the sign-in page (see [§13.2](#132-render)).
It sleeps when idle, so the first visit may take about a minute.

**Preview:** a read-only copy with sample data is published at
<https://msrishab007.github.io/BITS-CSIS-Portal/> (see [§13.3](#133-github-pages-static-preview)).

---

## Contents

1. [Abstract](#1-abstract)
2. [Background and motivation](#2-background-and-motivation)
3. [Objectives](#3-objectives)
4. [Functional overview](#4-functional-overview)
5. [System architecture](#5-system-architecture)
6. [Data model](#6-data-model)
7. [Design decisions](#7-design-decisions)
8. [Security and privacy](#8-security-and-privacy)
9. [User interface](#9-user-interface)
10. [Installation](#10-installation)
11. [Configuration](#11-configuration)
12. [Testing](#12-testing)
13. [Deployment](#13-deployment)
14. [Repository structure](#14-repository-structure)
15. [Limitations and future work](#15-limitations-and-future-work)

---

## 1. Abstract

Academic departments buy a steady stream of equipment, such as workstations,
GPU servers, networking hardware, peripherals and research components. The
money comes from departmental, institute and sponsored-research budgets.
Records of these purchases are commonly kept in spreadsheets maintained by hand,
which drift apart over time, carry no history of changes, and cannot easily
answer simple administrative questions: *what do we own, where is it, who looks
after it, does it work, and how much did it cost?*

This portal replaces such spreadsheets with a single, role-aware record. Faculty
record invoices and their items. Every physical unit receives its own record
(serial number, network identity, location, custodian, condition), and the
department obtains live analytics, warranty tracking and an asset register
suitable for annual stock verification. Every change is recorded with its author
and time. The system is deliberately small in footprint: one Python process and
a single SQLite file, deployable on a modest college server.

## 2. Background and motivation

Before this portal, the department's server inventory was maintained as a
multi-sheet Excel workbook. An analysis of that workbook found:

- **Inconsistent duplicates.** The same machines appear on several sheets with
  conflicting values (memory size, operating system, GPU count and custodian).
- **No provenance.** Most rows lack purchase order, invoice or vendor details,
  and nothing records who changed a value or when.
- **Mixed concepts.** A single "status" column combines working condition
  ("Not working") with deployment role ("Cluster node").
- **Aggregates kept by hand.** Totals such as GPU capacity are typed, not computed.

The portal addresses each of these issues structurally rather than procedurally.
Uniqueness constraints prevent the same machine from being recorded twice. An
audit trail is kept for every change. Condition is stored separately from
lifecycle status and role. All aggregates are derived from the records themselves.

## 3. Objectives

1. Record every purchase once, with its bill and funding source, at the level of
   detail required for audit.
2. Track each physical unit through its life: location, custodian, network
   identity, condition and disposal.
3. Enforce visibility rules: faculty see their own records; the Head of
   Department (HoD) and administrators see the whole department.
4. Support migration of existing records through validated bulk import.
5. Provide analytics aligned with the Indian financial year (1 April to 31 March).
6. Remain simple to operate on institutional infrastructure without external
   services.

## 4. Functional overview

### 4.1 Roles

| Role | Visibility | Administrative rights |
|---|---|---|
| **Admin** | All records | People (including Admins), lookup lists, custom fields, the Activity page; records for any faculty member, including those not yet in the portal |
| **HoD** | All records | Views People and the lookup lists / custom fields (read-only); records for any faculty member, including those not yet in the portal |
| **Faculty** | Own records only | Own records |

All permission decisions are made by role helpers on the user model
(`can_view_all_records`, `can_manage_faculty`, …) and query-set methods
(`visible_to(user)`), so that every screen and export applies the same rule.

### 4.2 Capabilities

| Area | Description |
|---|---|
| **Purchases** | An invoice with any number of items, each with category, type, quantity, amount, funding source (with project number and PI for research grants), warranty and venue. The bill (PDF or image) is optional. |
| **Existing assets** | Equipment acquired before the portal can be recorded without bill details. These records are excluded from spend figures. |
| **Units** | Each item has exactly *quantity* units. Each unit records serial number, asset tag, hostname, IP and MAC addresses, installed OS, custodian ("administered by"), venue, rack and position, role, condition, lifecycle status and date of last physical verification. |
| **Hardware specification** | For computing and server categories: CPU, memory, GPU model and count, storage and expansion options, which feed the compute-capacity analytics. |
| **Unit log** | Every unit has its own page and a complete log, newest first: how it arrived, each edit to its details, and logged events (repairs with service reference, cost and outcome; handovers; moves; physical verifications; upgrades; notes; transfers; disposal). Logging an event also updates the unit: a handover changes its custodian, an open repair marks it under repair, closing the repair marks it working or not working. Attachments such as service reports are stored privately. |
| **QR labels** | Printable label sheets (standard A4 label stock, or plain paper with cut lines) for one unit, one item or any asset-register selection, with a start position to reuse part-used sheets. Each code carries a random, unguessable public code for the unit. |
| **Scanning and public cards** | A *Scan a label* page, open without signing in, reads a label with the phone camera or from an uploaded, dropped or pasted photo (decoded in the browser), and prints the unit's card as an animated receipt. Anyone sees only the basics: item, serial, location, purchase date, warranty, condition and status. The unit's owner, the HoD and administrators go straight to the full record and log, where a unit can be marked verified with one tap. Public cards can be switched off with `PUBLIC_UNIT_PAGES`. |
| **Asset register** | Every unit in one filterable view (condition, status, venue, warranty, verification), exportable to Excel in the department's established column order. |
| **Bulk import** | Excel/CSV template with drop-down lists; per-unit values in a single row; header aliases for the legacy inventory sheet; validated by a full dry run before an atomic commit. |
| **Analytics** | Spend by month, category, funding source, vendor and faculty; units by condition; compute capacity; warranty expiry. All figures follow the active filters, and charts drill down on click. |
| **Audit trail** | Every addition, edit and deletion of invoices, items, units, users and lookup entries is stored with its author and timestamp, and shown as a readable history ("IP address — → 172.24.16.134"). |
| **Activity (Admins)** | One page for the whole department: every change with the fields it touched; sign-ins, sign-outs, failed attempts and lock-outs with IP address and device; who is signed in now (with remote sign-out); and every email sent or failed (with *Send again*). Filters and CSV export. |
| **Emails** | Confirmation to the owner when items are added (and a notice to HoDs and Admins); warranty reminders 60, 30 and 7 days before expiry, with a daily summary for the HoD; a data backup by email (Excel plus a restorable database copy without passwords) on chosen days. Sent in the background and retried if the mail server is unreachable. |
| **Owners not yet in the portal** | A HoD or Admin can record items for a faculty member by BITS email before they have an account (form or bulk upload). The person is kept as *Not yet added*: they cannot sign in and are not emailed until an Admin adds them, and their records are then already theirs. |
| **Sign-in** | BITS email (or short username) and password, or Google's *Continue with Google* button for BITS Workspace accounts; only people already in the portal can sign in either way. |
| **Administration** | People management with generated one-time passwords; lookup lists (categories, types, funding sources, venues, vendors) and custom fields, all extensible without code changes. |

## 5. System architecture

### 5.1 Technology

| Layer | Choice | Rationale |
|---|---|---|
| Language and framework | Python 3.10+ (3.12 recommended), Django 5.2 LTS | Long-term support until April 2028; mature ORM, admin and security defaults |
| Database | SQLite (WAL mode) | Single file, zero administration, adequate for tens of concurrent users |
| Interaction | Server-rendered templates, htmx 2, Alpine.js 3 | Single-page-application smoothness with no build step and no client-side state to keep in sync |
| Styling and charts | Hand-written CSS design system; charts in HTML/CSS/SVG | No external chart or CSS dependency; accessible tables behind every chart |
| Spreadsheets | openpyxl | Template generation, import and export |
| Audit | django-simple-history | Version history for every model |
| Authentication hardening | Argon2 password hashing, django-axes | Strong hashing; lockout after repeated failures |
| Google sign-in | Google Identity Services button; ID tokens verified with `google-auth` | Signature, audience, expiry and one-time nonce checked on the server |
| Serving | Gunicorn with WhiteNoise in a rootless Podman container, behind the department's Nginx (production); Gunicorn behind Nginx with systemd, or Docker, also supported | No root access needed on the shared server; restarts by itself |

All third-party JavaScript and fonts are vendored in the repository. The only
outside services the portal uses are optional: Google (for the sign-in button,
when `GOOGLE_CLIENT_ID` is set) and the mail server (when `EMAIL_HOST` is set).

### 5.2 Request flow

```mermaid
flowchart LR
    B["Browser<br/>htmx + Alpine.js"] -->|"HTTPS: csisdata.bits-pilani.ac.in/inventory/"| N["Nginx<br/>department web server"]
    N -->|"/inventory/ to 127.0.0.1:8081"| G["Podman container<br/>Gunicorn + Django + WhiteNoise"]
    G --> D[("SQLite, WAL mode<br/>+ private bills")]
    J["Scheduler container<br/>backups, reminders, email outbox"] --> D
    G -.->|email| E["SMTP"]
    J -.->|email| E
```

In production the portal runs as two rootless Podman containers managed as
systemd user services (`deploy/podman/podmanctl`): the website and a scheduler.
They restart automatically if they stop and start again after a reboot. The
department's Nginx forwards `/inventory/` to the website container; the portal
puts the `/inventory` prefix back into every link (`URL_PREFIX`), serves its own
static files, and sends bills only after a permission check. The database,
bills, backups and logs live in one data folder outside the container.

Navigation inside the portal replaces only the main content area (htmx
"boosting"), while the sidebar persists. When only the filters change,
numbers and charts are animated from their previous values instead of being
redrawn from scratch.

### 5.3 Applications

| Django app | Responsibility |
|---|---|
| `accounts` | Custom user model (email or username sign-in, roles), password policy, forced first-login password change |
| `catalog` | Lookup lists and admin-defined custom fields |
| `purchases` | Invoices, items, units; forms, bulk import, exports, asset register |
| `analytics` | Aggregations and chart data |
| `administration` | People and list management (Admin); read-only view for the HoD; adding people kept as *Not yet added* |
| `activity` | Sign-in records, the email outbox (background sending with retries), item-added emails, the Activity page |
| `core` | Dashboard, search, help, health check; commands for backup, restore, sample data and the static preview |

## 6. Data model

```mermaid
erDiagram
    USER ||--o{ PURCHASE : owns
    VENDOR |o--o{ PURCHASE : issues
    PURCHASE ||--|{ PURCHASE_ITEM : contains
    CATEGORY ||--o{ ITEM_TYPE : groups
    ITEM_TYPE ||--o{ PURCHASE_ITEM : classifies
    FUNDING_SOURCE ||--o{ PURCHASE_ITEM : funds
    PURCHASE_ITEM ||--|{ ASSET : "has quantity units"
    VENUE |o--o{ ASSET : locates

    PURCHASE {
        enum kind "Purchase | Existing asset"
        string invoice_number
        date invoice_date
        string order_number
        date order_date
        date purchase_date
        decimal bill_amount
        file bill_file
        json extra "custom fields"
    }
    PURCHASE_ITEM {
        string item_name
        int quantity
        decimal amount
        date warranty_end_date
        string warranty_type
        string cpu
        int ram_gb
        string gpu_model
        int gpus_per_unit
        json extra "custom fields"
    }
    ASSET ||--o{ UNIT_EVENT : "has a log of"
    UNIT_EVENT {
        enum kind "Repair | Handover | Move | Verification | Upgrade | Note | Transfer | Disposal"
        date date
        string reference
        decimal cost
        date resolved_on
        file attachment
    }
    ASSET {
        string serial_number "unique"
        string asset_tag "unique"
        string ip_address
        string operating_system
        string administered_by
        string rack_position
        enum condition "Working | Not working | Under repair | Not checked"
        enum status "In use | In store | Transferred | Disposed"
        date last_verified_on
    }
```

Every table carries `created_at` and `updated_at`. Each audited model has a
parallel history table holding every past version. Two further tables support
the Activity page: `SignInEvent` (sign-ins, sign-outs, failures, lock-outs) and
`OutgoingEmail` (every email and its delivery state). A user flagged `pending`
is a faculty member named as an owner but not yet added: inactive, without a
usable password.

## 7. Design decisions

**Unit-level records.** Inventory questions (which IP, which rack, which machine
is broken) concern individual units, while financial questions concern invoice
lines. The model therefore separates `PurchaseItem` (financial) from `Asset`
(physical), and keeps the number of units equal to the item's quantity.
Reducing a quantity is refused when the units that would be removed carry
recorded details.

**Condition versus lifecycle.** Whether a unit works (*condition*) and where it
stands in its life (*status*) are independent facts. The legacy spreadsheet
merged them; the portal stores them separately and records the deployment role
in a third field.

**Atomic, previewable import.** A bulk upload is executed in full inside a
database transaction and then rolled back, so the preview reports exactly what
would be saved, using the same validation as the entry forms. Confirmation
repeats the run and commits only if no row fails. A file is therefore imported
entirely or not at all.

**Deactivate, never delete.** Users and lookup entries are hidden rather than
deleted, so historical records always resolve to the correct owner, vendor or
category.

**Uniqueness as data quality.** Serial numbers and asset tags are unique across
the portal (case-insensitive), and an invoice number is unique per vendor. These
rules prevent the most common inventory errors at the point of entry. Duplicate
IP addresses produce a warning rather than an error, because clusters may share
a virtual address legitimately.

**SQLite in WAL mode.** Write-ahead logging, a busy timeout and immediate
transactions give safe concurrent use at departmental scale. Backups use
SQLite's online backup API, so a consistent copy is taken while the site runs.

**Financial-year semantics.** Periods follow the Indian financial year. When
filtering by category or funding source, spend is computed from item amounts
rather than bill totals, because a single bill may span several categories.

## 8. Security and privacy

- **Network.** The production portal is reachable only from the BITS Pilani
  network (campus or VPN).
- **Sign-in restriction.** Accounts are limited to the configured email domain
  (`pilani.bits-pilani.ac.in`). Because students share that domain, the list of
  people maintained by the Admin is the effective gatekeeper: Google sign-in
  never creates accounts, accepts only institute-managed (Workspace) accounts,
  and admits only existing, active people. People kept as *Not yet added*
  cannot sign in.
- **Credentials.** Argon2 hashing is used. Initial passwords are generated, shown
  once and must be changed at first sign-in. An account is locked for 15 minutes
  after five failed attempts.
- **Authorisation.** Every query passes through `visible_to(user)`; edit rights
  are checked server-side on every request.
- **Private documents.** Bills are stored under unguessable names outside the
  web root, and are served only after a permission check (streamed by the
  portal in the container; via Nginx `X-Accel-Redirect` on a systemd install).
- **Transport and headers.** HTTPS with secure cookies scoped to `/inventory/`
  under their own names (`inventory_sessionid`, `inventory_csrftoken`), so they
  never mix with other applications on the same host; `nosniff`, strict
  referrer policy and frame protection. CSRF protection applies to every form.
- **Accountability.** The audit trail attributes every change to a user, and
  the Activity page records every sign-in attempt with its IP address.
- **Backups by email** carry no passwords or sign-in sessions.

## 9. User interface

The interface follows a restrained, neutral style inspired by contemporary
developer dashboards, and uses the BITS Pilani identity sparingly: the
tri-colour of the institute emblem (yellow, light blue, red, in that order)
marks navigation and emphasis, and red is reserved for errors unless it appears
with the other two colours. The interface provides:

- persistent navigation with animated page transitions and loading skeletons;
- values and charts that animate between filter states rather than reloading;
- a light/dark switch (day-and-night style), remembered per browser and following
  the operating system's setting until changed, with the new theme spreading
  from the switch;
- a command palette (`Ctrl + K`) to search invoices, units (by serial or IP),
  vendors, people and pages;
- an in-portal help guide (`/help/`);
- keyboard accessibility, visible focus states and a table view behind every
  chart; all motion is disabled when the operating system requests reduced motion.

The chart palette was validated for colour-vision deficiency.

## 10. Installation

**Requirements:** Python 3.10 or newer (3.12 recommended), Git.

### Windows (PowerShell)

```powershell
git clone https://github.com/MSRishab007/BITS-CSIS-Portal.git
cd BITS-CSIS-Portal
py -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt

Copy-Item .env.example .env
$key = python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
(Get-Content .env) -replace '^SECRET_KEY=.*', "SECRET_KEY=$key" | Set-Content .env

python manage.py migrate
python manage.py createsuperuser      # use an @pilani.bits-pilani.ac.in address
python manage.py runserver
```

### Linux and macOS

```bash
git clone https://github.com/MSRishab007/BITS-CSIS-Portal.git
cd BITS-CSIS-Portal
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                  # then set SECRET_KEY
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

The portal is then available at <http://localhost:8000/>. After pulling a new
version, run `python manage.py migrate` before `runserver`.

### Sample data

To explore the portal with realistic data, use a separate database so that
existing records are not affected. The demo accounts (`ira.sundaram` as HoD,
`kabir.malhotra` as faculty, `admin`) share the password `Demo-pass-2026`.
All names in the sample data are fictional.

```powershell
# Windows (PowerShell)
$env:DATABASE_PATH="demo.sqlite3"; $env:DEMO_MODE="true"
python manage.py migrate
python manage.py seed_demo            # demo accounts, ~45 invoices, ~300 units
python manage.py runserver
```

```bash
# Linux and macOS
export DATABASE_PATH=demo.sqlite3 DEMO_MODE=true
python manage.py migrate && python manage.py seed_demo && python manage.py runserver
```

### Account recovery (local)

```bash
python manage.py changepassword <email>      # set a new password (accounts are identified by email,
                                             # e.g. admin@pilani.bits-pilani.ac.in, not the short username)
python manage.py axes_reset                  # clear lockouts
```

## 11. Configuration

Settings are read from environment variables or a `.env` file (see
`.env.example`).

| Variable | Purpose | Default |
|---|---|---|
| `SECRET_KEY` | Cryptographic signing key | *required* |
| `DEBUG` | Development mode; must be `False` in production | `False` |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | Host names and origins served | empty |
| `ALLOWED_EMAIL_DOMAINS` | Domains permitted to hold accounts | empty (any) |
| `DATABASE_PATH`, `MEDIA_ROOT` | Database file and private uploads | `db.sqlite3`, `media` |
| `SECURE_COOKIES`, `BEHIND_PROXY`, `SECURE_HSTS_SECONDS` | HTTPS settings | off |
| `STATIC_MANIFEST` | Content-hashed static file names | off |
| `SERVE_BILLS_WITH_NGINX` | Serve bills via `X-Accel-Redirect` | off |
| `SERVE_STATIC` | Serve static files from the application (hosts without Nginx) | off |
| `BACKUP_DIR`, `BACKUP_KEEP_DAYS`, `LOG_DIR` | Operations | `backups`, `14`, `logs` |
| `URL_PREFIX` | Path the portal is served under, e.g. `/inventory` | empty (host root) |
| `PORTAL_BASE_URL` | Full address used in QR labels and emails, e.g. `https://csisdata.bits-pilani.ac.in/inventory` | the address in use |
| `PORTAL_PORT` | Local port the container (or the no-sudo install) listens on, for the web server to forward to | `8081` |
| `MAX_UPLOAD_MB`, `BULK_UPLOAD_MAX_MB` | Upload limits per file | `50`, `10` |
| `GOOGLE_CLIENT_ID` | Sign in with Google (Google's button); off while empty | empty |
| `GOOGLE_CLIENT_SECRET` | Only for the older redirect flow instead of the button | empty |
| `GOOGLE_REQUIRE_WORKSPACE`, `GOOGLE_HOSTED_DOMAINS` | Accept only institute-managed Google accounts | `True`, any Workspace domain |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `DEFAULT_FROM_EMAIL` | SMTP for reminders; off while `EMAIL_HOST` is empty | empty, `587`, TLS |
| `WARRANTY_REMINDER_DAYS`, `WARRANTY_DIGEST_TO` | Reminder stages; summary recipients | `60,30,7`; every active HoD |
| `BACKUP_EMAIL_TO`, `BACKUP_EMAIL_MAX_MB` | Backup by email (Excel + database without passwords); off while empty | empty, `18` |
| `EMAIL_BACKUP_DAY`, `EMAIL_BACKUP_AT` | When the backup email is sent: `daily`, a day 1–7 (1 = Monday) or a list like `1,4`; time | `1`, `07:30` |
| `BACKUP_AT`, `REMINDERS_AT` | Times of the nightly full backup and the warranty reminders (container scheduler) | `02:30`, `09:00` |
| `ITEM_ADDED_EMAILS`, `ITEM_ADDED_NOTIFY_TO` | Email the owner, HoDs and Admins when items are added | `True`; HoDs + Admins |
| `ACTIVITY_KEEP_DAYS` | Days of sign-in and email records kept for the Activity page | `730` |
| `PUBLIC_UNIT_PAGES` | Whether scanning a label shows its basic card without sign-in | `True` |
| `DEMO_MODE`, `DEMO_PASSWORD` | Demonstration banner and sign-in helpers; **never enable in production** | off |
| `DEPARTMENT_NAME`, `DEPARTMENT_SHORT` | Names shown in the interface | the CSIS department |

## 12. Testing

```bash
python manage.py test
```

The suite of 330 automated tests covers:

- authentication and lockout, Google sign-in (button and redirect flows);
- role-based visibility and editing rights;
- form and model validation;
- unit synchronisation and uniqueness;
- the bulk-import pipeline, including legacy header aliases and merged cells;
- analytics aggregates and exports;
- the audit trail and the unit log;
- QR label generation, public unit cards and the scanner lookup;
- backup and restore, the backup email and warranty reminders;
- item-added emails, the email outbox and its retries;
- the Activity page and sign-in records;
- owners not yet in the portal, from the form and bulk upload;
- running under a path prefix behind a proxy;
- generation of the static preview;
- template hygiene, and page scrolling over tables.

The suite runs on Linux and Windows.

## 13. Deployment

| Target | Purpose | Guide |
|---|---|---|
| **CSIS-WEB:** <https://csisdata.bits-pilani.ac.in/inventory/> (BITS network only) | Production: rootless Podman, behind the department's Nginx | [DEPLOYMENT.md § With Podman](DEPLOYMENT.md#with-podman-csis-web-no-sudo) |
| A server where you have `sudo` | Production alternative: Nginx, Gunicorn, systemd | [DEPLOYMENT.md, parts A–E](DEPLOYMENT.md) |
| Render | Working demonstration with sample data | [DEPLOYMENT.md § Demo on Render](DEPLOYMENT.md#demo-on-render-before-the-college-server), `render.yaml` |
| GitHub Pages | Read-only preview with sample data | `.github/workflows/pages.yml` |

Versions are tagged (`v1.0.0`, `v1.1.0`, …), with notes on the repository's
**Releases** page.

### 13.1 College server (CSIS-WEB)

The portal runs as the `inventory` user without `sudo`, in rootless Podman:

```bash
bash ~/csis-inventory/app/deploy/podman/podmanctl install   # once: build, write the services, start
podmanctl update                                            # each new version: backup, pull, rebuild, restart
podmanctl status                                            # containers, health, address
```

The department's Nginx forwards `/inventory/` to `127.0.0.1:8081`
(`deploy/user/nginx-for-it.conf`). The portal accepts requests with or without
the prefix, adds `/inventory` back to every link, redirect and static file
(`URL_PREFIX`, `FORCE_SCRIPT_NAME`), and scopes its cookies to `/inventory/`.
Two containers run as systemd user services (Podman Quadlet units): the
website, with a health check that restarts it if it stops answering, and a
scheduler for the nightly backup (02:30), warranty reminders (09:00), the
backup email and the email outbox (every 5 minutes). Settings are in
`~/csis-inventory/app/.env`; data in `~/csis-inventory/data/`.

Other ways to run it are scripted too: `sudo bash deploy/scripts/setup.sh <address>`
(systemd, with `sudo`), `deploy/user/install.sh` (no containers, no `sudo`) and
`docker compose up -d --build`.

Sign-in with Google (Google's button: a signed ID token checked with
`google-auth`; BITS Workspace accounts only, existing users only) is turned on by
`GOOGLE_CLIENT_ID` alone; with `GOOGLE_CLIENT_SECRET` too it uses the redirect flow
instead. Warranty reminders go to owners at 60, 30 and 7 days before the end date,
with a summary for the HoD; each stage is recorded so nothing is sent twice.
DEPLOYMENT.md, parts B–D, covers accounts, passwords, Google and email.

Backups run nightly (`manage.py portal_backup`), producing one archive containing
a consistent database copy and all bills; 14 days are kept. `manage.py
portal_restore <archive>` restores it, also from a backup email's database copy.
The database file must never be copied while the site is running.

### 13.2 Render

Live at <https://bits-csis-portal.onrender.com/>. `render.yaml` defines a demonstration service that migrates the database and
loads the sample data on start. On Render's free plan the service sleeps when
idle and its storage is temporary, so the sample data is restored on every
restart. A paid plan with a persistent disk keeps entered data (see
DEPLOYMENT.md).

### 13.3 GitHub Pages (static preview)

GitHub Pages serves only static files, so the preview is a snapshot rather than
a running application. On every push to `main`, a GitHub Actions workflow:

1. creates a sample database (`manage.py seed_demo`);
2. renders the portal's pages as the Head of Department sees them
   (`manage.py build_static_site`);
3. publishes the result.

Navigation, charts, period and drill-down links, the invoice preview drawer and
search (`Ctrl + K`) work in the preview. Saving, filter forms and exports
require the live application, and the preview says so when they are used. To
enable the preview, set the repository's **Settings → Pages → Source** to
**GitHub Actions** once. An optional repository variable `LIVE_DEMO_URL` adds a
link from the preview to the live (Render) demonstration.

## 14. Repository structure

```
config/                 settings, URL routing, WSGI
apps/
  accounts/             users, roles, authentication
  catalog/              lookup lists, custom fields
  purchases/            invoices, items, units, import/export, asset register
  analytics/            aggregations and chart data
  administration/       people and list management
  activity/             sign-in records, email outbox, item-added emails, Activity page
  core/                 dashboard, search, help, operations commands
templates/              server-rendered pages and partials
static/                 CSS design system, JavaScript, vendored libraries, fonts
deploy/
  podman/podmanctl      production on CSIS-WEB: rootless Podman services
  user/                 no-sudo install, and the Nginx lines for the web server
  docker/               container entry point and scheduler
  nginx/, systemd/, scripts/   install with sudo (setup.sh, update.sh, backups)
Dockerfile, docker-compose.yml   container image and Docker setup
.github/workflows/      static preview build and publication (GitHub Pages)
DEPLOYMENT.md           installation and operations guide
render.yaml             Render Blueprint (demonstration)
```

## 15. Limitations and future work

**Current limitations**

- SQLite suits a single department. Institute-wide use would call for PostgreSQL,
  which the ORM supports without changes to application code.
- Warranty and AMC renewals overwrite the previous end date; there is no
  renewal history.
- Each purchase holds a single bill attachment (unit-log entries carry their own).
- The production portal is reachable only on the BITS network; QR labels scanned
  off campus need the BITS VPN.

**Planned work**

- approval steps for handover and disposal (currently recorded, not approved in the portal)
- multiple attachments per purchase

---

*Developed for the Department of Computer Science & Information Systems,
Birla Institute of Technology and Science, Pilani.*