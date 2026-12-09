# Hosting the portal at csisdata.bits-pilani.ac.in

> **On CSIS-WEB (no sudo, IT runs Nginx):** follow
> [With Podman](#with-podman-csis-web-no-sudo). Parts A and the
> systemd parts below are for a server where you have `sudo`. The path (`/assets`,
> `/inventory`, …) is a single setting, `URL_PREFIX`; this guide uses `/assets` in its examples.

This guide installs the CSIS Asset Inventory on the department server so that it
opens at **https://csisdata.bits-pilani.ac.in/assets/**, next to whatever
`csisdata.bits-pilani.ac.in` already serves. Nothing else on that server changes:
the portal runs as its own service, and Nginx passes it only the addresses that
start with `/assets/`.

| Part | What | Time |
|---|---|---|
| [A](#part-a-install) | Install and put it at `/assets` | 30 min |
| [B](#part-b-accounts-and-passwords) | First Admin, adding people, passwords, lock-outs | 10 min |
| [C](#part-c-sign-in-with-google) | Sign in with Google (BITS accounts) | 15 min |
| [D](#part-d-warranty-reminder-emails) | Warranty reminder emails | 15 min |
| [E](#part-e-running-it) | Backups (nightly, weekly email, Google Drive), updates, logs, troubleshooting | reference |
| [With Podman](#with-podman-csis-web-no-sudo) | **CSIS-WEB (current):** rootless containers as `inventory`, auto-restart; IT forwards `/inventory` to `127.0.0.1:8081` | 20 min |
| [Without sudo](#without-sudo-csis-web-it-runs-the-web-server) | The same without containers (Python + cron) | 20 min |
| [Docker](#running-with-docker-instead-of-part-a) | The same, with Docker containers instead of part A | 30 min |

```
                                     ┌─ /assets/static/…  CSS, JS, logo (Nginx, cached)
Browser ─HTTPS─▶ Nginx (csisdata) ───┼─ /assets/…        ──socket──▶ Gunicorn (Django) ─▶ SQLite + bills
                                     └─ everything else   the existing csisdata site, untouched
```

| On the server | What's there |
|---|---|
| `/srv/asset-portal/app/` | the code (this repository) and `.env`, the settings file |
| `/srv/asset-portal/venv/` | Python packages |
| `/srv/asset-portal/data/` | **the database and uploaded bills: the only irreplaceable data** |
| `/srv/asset-portal/backups/` | nightly backups (14 days kept) |
| `/srv/asset-portal/logs/` | application log (`portal.log`) |

Everything runs as a dedicated `portal` user that can't log in.

---

## Before you start

Check, or ask whoever runs `csisdata.bits-pilani.ac.in`:

1. **You can `sudo`** on the machine that serves csisdata (Ubuntu 22.04 or 24.04).
   Run `lsb_release -d`.
2. **It uses Nginx**: `systemctl status nginx` says *active (running)*. If it says
   `could not be found`, run `systemctl status apache2`; for Apache, see
   [If the server uses Apache](#if-the-server-uses-apache) at the end of part A.
3. **HTTPS already works** for `https://csisdata.bits-pilani.ac.in/`. The portal uses
   that certificate; nothing new is needed.
4. **Nothing else uses `/assets`** on that site. Open
   https://csisdata.bits-pilani.ac.in/assets/ now: it should give *404 Not Found*.
   If something is already there, choose another path (e.g. `/inventory`) and use it
   everywhere this guide says `/assets`.
5. **Disk:** about 1 GB for the program, plus room for bills (typically 0.2–1 MB each).
   Check with `df -h /srv`.
6. *(Part D)* **A mailbox to send from**, e.g. `csis.assets@pilani.bits-pilani.ac.in`,
   or SMTP relay details from IT.

---

## Part A: Install

### A1. Get the code

```bash
ssh you@csisdata.bits-pilani.ac.in
sudo mkdir -p /srv/asset-portal
sudo git clone https://github.com/MSRishab007/BITS-CSIS-Portal.git /srv/asset-portal/app
cd /srv/asset-portal/app
```

(If the repository is private, ask the owner for a deploy key or a read-only access token.)

### A2. Run the setup script with the full address

```bash
sudo bash deploy/scripts/setup.sh https://csisdata.bits-pilani.ac.in/assets
```

The script is safe to run again. It:

- installs Python 3, its venv module, Nginx (already there) and Git
- creates the `portal` user and the folders above, with tight permissions
- installs the Python packages into `/srv/asset-portal/venv`
- writes `/srv/asset-portal/app/.env` with a new random `SECRET_KEY` and these lines
  (an existing `.env` is never overwritten):

  ```ini
  ALLOWED_HOSTS=csisdata.bits-pilani.ac.in
  CSRF_TRUSTED_ORIGINS=https://csisdata.bits-pilani.ac.in,http://csisdata.bits-pilani.ac.in
  SECURE_COOKIES=True
  URL_PREFIX=/assets
  PORTAL_BASE_URL=https://csisdata.bits-pilani.ac.in/assets
  ```

- creates the database (with the default categories, types and funding sources)
  and collects the static files
- starts three services: `asset-portal` (the site), a nightly backup timer and a
  daily warranty reminder timer
- copies two Nginx files into place **without enabling anything on the existing site**:
  - `/etc/nginx/conf.d/asset-portal-upstream.conf`: where the portal listens
  - `/etc/nginx/snippets/asset-portal-locations.conf`: the `/assets/` rules

It ends with **"Done. Next:"** and tells you which file to edit in the next step.

### A3. Add one line to the csisdata site

Find the csisdata site's Nginx file (the script prints its likely name):

```bash
grep -l "csisdata" /etc/nginx/sites-enabled/* /etc/nginx/conf.d/*.conf
```

Open it (`sudo nano /etc/nginx/sites-enabled/<that file>`). Find the `server { … }`
block that has `listen 443 ssl` and `server_name csisdata.bits-pilani.ac.in`. Inside it
(for example, just after the `server_name` line), add:

```nginx
    include snippets/asset-portal-locations.conf;
```

Then test and reload. Reloading doesn't interrupt the existing site:

```bash
sudo nginx -t                    # must say "syntax is ok" and "test is successful"
sudo systemctl reload nginx
```

If `nginx -t` complains, remove the line again and reload; the existing site is
back exactly as before. Common causes are in [Troubleshooting](#troubleshooting).

> **Why only `/assets/`?** The snippet's locations all start with `/assets/`.
> Requests for them go to the portal, with `/assets` removed; the portal puts it back
> into every link (`URL_PREFIX`). The portal's cookies are limited to `/assets/` and
> have their own names (`assets_sessionid`, `assets_csrftoken`), so they never mix
> with another application on csisdata.

### A4. Check it works

```bash
systemctl status asset-portal --no-pager                  # "active (running)"
curl -s https://csisdata.bits-pilani.ac.in/assets/healthz/ # {"status": "ok", …}
```

Open **https://csisdata.bits-pilani.ac.in/assets/** in a browser. You should see the sign-in
page with the BITS logo. Next, create the first account (part B).

### If the server uses Apache

The portal works behind Apache too. Bills are then streamed by the portal itself, so add
`SERVE_BILLS_WITH_NGINX=False` to `.env`. Run the setup script as above (it also
installs Nginx; you can `sudo systemctl disable --now nginx` afterwards if Apache owns
ports 80/443). Then enable the modules with `sudo a2enmod proxy proxy_http headers` and add
these lines inside the csisdata `<VirtualHost *:443>`:

```apache
    # CSIS Asset Inventory at /assets
    RedirectMatch 301 ^/assets$ /assets/
    Alias /assets/static/ /srv/asset-portal/app/staticfiles/
    <Directory /srv/asset-portal/app/staticfiles>
        Require all granted
    </Directory>
    ProxyPass        /assets/static/ !
    ProxyPass        /assets/media/  !
    ProxyPass        /assets/ unix:/run/asset-portal/gunicorn.sock|http://localhost/ timeout=120
    ProxyPassReverse /assets/ http://localhost/
    ProxyPreserveHost On
    RequestHeader set X-Forwarded-Proto "https"
    LimitRequestBody 57671680
```

Apache's user (`www-data`) must be in the `portal` group: run `sudo usermod -aG portal www-data`,
then `sudo apachectl configtest && sudo systemctl restart apache2`.
The Nginx setup above is the tested one; ask IT to review the Apache lines.

### The portal at its own address instead

If IT later gives the portal its own host name (e.g. `https://assets.csis.bits-pilani.ac.in`),
run `sudo bash deploy/scripts/setup.sh https://assets.csis.bits-pilani.ac.in`
on a fresh server. Without a path, the script installs a complete server block
(`deploy/nginx/asset-portal.conf`) instead of the snippet. Set up HTTPS for it with
`sudo apt install -y certbot python3-certbot-nginx && sudo certbot --nginx -d <host> --redirect`,
or with a certificate from IT (uncomment the `listen 443` lines in that file).

---

## Part B: Accounts and passwords

Everyone signs in with their **BITS email address** (or the short username before the `@`).
Only addresses at the domain in `ALLOWED_EMAIL_DOMAINS` (`pilani.bits-pilani.ac.in`) can have
accounts.

| Role | Can do |
|---|---|
| **Faculty** | add and edit their own items, units and logs; see only their own records |
| **HoD** | see every record and analytics; view the People list and the drop-down lists (read only) |
| **Admin** | everything: add people and reset passwords, edit drop-down lists and custom fields |

### B1. Create the first Admin (once, on the server)

```bash
cd /srv/asset-portal/app
sudo -u portal /srv/asset-portal/venv/bin/python manage.py createsuperuser
```

It asks for the **email address** (this is the sign-in name), **full name** and a **password**
twice. The password needs at least 10 characters and can't be too common or too similar to
the name. Sign in at https://csisdata.bits-pilani.ac.in/assets/ with that email and password.

### B2. Add the HoD and faculty (in the portal)

As Admin, go to **People**:

- **Add person:** email, full name, role (Faculty / HoD / Admin).
- **Add many:** paste one person per line, e.g. `Ravi Kumar, ravi.kumar@pilani.bits-pilani.ac.in`
  (add `, HoD` for the HoD). Two columns pasted from Excel work too.

The portal creates a **temporary password** for each person, such as `Kx7m-Qp4t-Wr9z`, and
shows it **once**. Copy it, or print the page, and give each person their own. Only a
hash is stored, so nobody can look a password up later, the Admin included.

At their first sign-in each person **must choose their own password** before they can do
anything else. With Google sign-in on (part C), people can skip passwords entirely and
use **Continue with Google**.

### B2a. Records for people not in the portal yet

A **HoD or Admin** can record items for a faculty member who hasn't been added yet:

- **New item:** under *Purchased by*, choose **Not in the portal yet?** and type their BITS email
  (and name, optionally).
- **Bulk upload:** put their BITS email in the *Faculty email or username* column (and optionally their
  name in *Faculty name (if not in the portal)*). The preview lists who isn't in the portal yet.

The portal keeps them under **People → Status: Not yet added**. They **can't sign in**, by
password or Google, and aren't emailed (the person who recorded the items gets the
confirmation instead). To give them access, an **Admin** opens their **⋯** menu and chooses
**Add to portal**, or simply adds them with **Add person** / **Add many** using the same email.
That creates their account with a temporary password, and every record kept for them is already theirs.

### B3. Forgotten passwords

- **In the portal (usual way):** Admin → **People** → the person's **⋯** menu → **Reset
  password**. A new temporary password is shown once; they choose their own at the next sign-in.
- **On the server**, e.g. when the only Admin forgot theirs:

  ```bash
  cd /srv/asset-portal/app
  sudo -u portal /srv/asset-portal/venv/bin/python manage.py changepassword ravi.kumar@pilani.bits-pilani.ac.in
  ```

  Use the **email address**; `changepassword admin` fails with *user does not exist*.
- **Make someone an Admin from the server:**

  ```bash
  sudo -u portal /srv/asset-portal/venv/bin/python manage.py shell -c "from apps.accounts.models import User; User.objects.filter(email='ravi.kumar@pilani.bits-pilani.ac.in').update(role='ADMIN', is_staff=True, is_superuser=True)"
  ```

### B4. Locked out

After **5 wrong passwords** an account is locked for **15 minutes** (per account, so one person
can't lock out the whole campus network). It unlocks by itself. To unlock it now:

```bash
cd /srv/asset-portal/app
sudo -u portal /srv/asset-portal/venv/bin/python manage.py axes_reset_username ravi.kumar@pilani.bits-pilani.ac.in
```

### B5. People leaving

**People → ⋯ → Deactivate.** They can't sign in (by password or Google), but their records
keep their name. Accounts are never deleted. **Reactivate** brings them back.

### B6. Server-side secrets

These are all in `/srv/asset-portal/app/.env`, which only the `portal` user can read (`chmod 600`):

| Secret | Notes |
|---|---|
| `SECRET_KEY` | made by the setup script. Never share or commit it. Changing it signs everyone out |
| `GOOGLE_CLIENT_SECRET` | part C |
| `EMAIL_HOST_PASSWORD` | part D (an app password, not anyone's real password) |

Edit it with `sudo nano /srv/asset-portal/app/.env`, then **always** run
`sudo systemctl restart asset-portal`. `.env` is not in Git and not in the portal's backups;
keep a copy somewhere safe (e.g. the department's password manager).

---

## Part C: Sign in with Google

People click Google's **Continue with Google** button on the sign-in page and pick their
BITS account. The rules:

- Only people **already added in People** can get in; Google sign-in never creates accounts,
  and their role still comes from the portal.
- The account must be a **BITS Google Workspace account** at `pilani.bits-pilani.ac.in`.
  A personal Gmail address is refused, and so is a personal Google account that was
  registered with a BITS address.
- Deactivated people are refused. Passwords keep working alongside Google.
- The portal signs people in with its own session cookie (`inventory_sessionid`: httpOnly,
  `Path=/inventory/`, no `Domain`), separate from any other site on csisdata.

**How it works:** Google's button (Google Identity Services) gives the page a signed ID token.
The page posts it to `/inventory/accounts/google/token/`, which checks the token's
signature, audience, expiry and one-time nonce with Google's `google-auth` library. Then
the rules above apply. Only the **Client ID** is needed: no client secret, no redirect URI.

### C1. The Google client (IT)

A separate OAuth client for the portal, in Google Cloud → **Google Auth Platform → Clients**:

- **Application type:** Web application
- **Authorised JavaScript origins:** `https://csisdata.bits-pilani.ac.in` (the site, no path)
- **Authorised redirect URIs:** not needed for the button
- Audience **Internal** (BITS accounts only) if the project is in the BITS organisation

### C2. Settings

In `.env`:

```ini
GOOGLE_CLIENT_ID=85055524751-4m0juuig50epviilb6e0hmag0l8l3u1a.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=
```

Then restart (`podmanctl restart`, `portalctl restart` or `sudo systemctl restart asset-portal`).
The server must be able to reach `https://www.googleapis.com`, where Google's public keys are
fetched to check tokens, and people's browsers must reach `https://accounts.google.com`.

Optional settings (normally leave them out):

| Setting | Default | Meaning |
|---|---|---|
| `GOOGLE_REQUIRE_WORKSPACE` | `True` | refuse Google accounts that aren't managed by a Workspace (institute) |
| `GOOGLE_HOSTED_DOMAINS` | empty | if set, the Workspace domain(s) allowed. Leave empty unless the institute's Workspace uses several domains |
| `GOOGLE_CLIENT_SECRET` | empty | **only** to use the older redirect flow instead of Google's button. Then the client also needs the redirect URI `https://csisdata.bits-pilani.ac.in/inventory/accounts/google/callback/` |

### C3. Test

Open the sign-in page in a private window. Google's button appears under the password form.
Click it, choose your BITS account, and you land on the dashboard. Errors are shown under the
button; Google's own errors are in the [troubleshooting table](#troubleshooting).

---

## Part D: Warranty reminder emails

Every morning at **09:00** the server checks warranties:

- **Owners** get one email listing their items whose warranty ends in **60, 30 or 7 days**:
  item, units, end date, warranty type, invoice, vendor and a link to the record.
- **The HoD** gets one summary of the same items, with owner names.
- Each reminder goes **once**. If the server was off, the missed reminder is sent the next
  morning, never twice. If someone extends a warranty and updates the end date in the
  portal, reminders start again for the new date.
- Items whose units have all been disposed of or transferred out are skipped.

Until email is set up, nothing is sent **and nothing is marked as sent**, so no reminder
is lost.

### D1. Choose how to send

**Option 1: a BITS Google mailbox with an app password** (simplest)

1. Use a department mailbox such as `csis.assets@pilani.bits-pilani.ac.in`, rather than a
   person's own account.
2. Sign in to it, turn on **2-Step Verification** (https://myaccount.google.com/security),
   then open **https://myaccount.google.com/apppasswords**, name it `Asset portal` and
   **Create**. Copy the 16-letter password and remove the spaces.
   If the page says app passwords aren't available, the BITS Workspace admin has switched them
   off. Ask IT to allow them for this mailbox, or use option 2.
3. Settings:

   ```ini
   EMAIL_HOST=smtp.gmail.com
   EMAIL_PORT=587
   EMAIL_USE_TLS=True
   EMAIL_HOST_USER=csis.assets@pilani.bits-pilani.ac.in
   EMAIL_HOST_PASSWORD=abcdefghijklmnop
   DEFAULT_FROM_EMAIL=CSIS Asset Inventory <csis.assets@pilani.bits-pilani.ac.in>
   ```

   The app password stops working if the mailbox's password is changed; then make a new one.

**Option 2: the institute's SMTP relay** (IT's preferred route for servers)

Ask IT to allow this server's IP address on the Google Workspace **SMTP relay**
(`smtp-relay.gmail.com`) or the campus mail relay. They'll give you a host and port.
Usually no username or password is needed:

```ini
EMAIL_HOST=smtp-relay.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=
DEFAULT_FROM_EMAIL=CSIS Asset Inventory <csis.assets@pilani.bits-pilani.ac.in>
```

For port 465, use `EMAIL_PORT=465`, `EMAIL_USE_SSL=True` and `EMAIL_USE_TLS=False` instead.

### D2. Optional settings

| Setting | Default | Meaning |
|---|---|---|
| `WARRANTY_REMINDER_DAYS` | `60,30,7` | days before the end date that reminders go out |
| `WARRANTY_DIGEST_TO` | every active HoD | who gets the summary, e.g. `hod.csis@pilani.bits-pilani.ac.in,office.csis@pilani.bits-pilani.ac.in` |
| `PORTAL_BASE_URL` | set by the setup script | the address used in the emails' links |

### D3. Test

```bash
sudo systemctl restart asset-portal
cd /srv/asset-portal/app
PY="sudo -u portal /srv/asset-portal/venv/bin/python"

$PY manage.py sendtestemail you@pilani.bits-pilani.ac.in   # 1. does email work at all?
$PY manage.py send_warranty_reminders --dry-run            # 2. what would go out today (sends nothing)
sudo systemctl start asset-portal-reminders                # 3. send today's reminders now (optional)
journalctl -u asset-portal-reminders -n 20 --no-pager      #    …and see what it did
systemctl list-timers asset-portal-reminders.timer         # next scheduled run
```

To see what a future day would send: `$PY manage.py send_warranty_reminders --dry-run --today 2027-03-01`.

---

### D4. Emails when items are added

When someone adds items (a new record, **Add items**, new rows while editing, or a bulk
upload), the portal emails:

- **the owner** (and whoever added them, if someone else) a list of the items with links;
- **HoDs and Admins** one notice for the whole addition, unless they already got the owner's
  email. Set `ITEM_ADDED_NOTIFY_TO=office@…,…` to send the notice to other addresses instead.

These go out in the background a moment after saving. If Gmail is unreachable, the server
retries every 5 minutes for 48 hours. Every email, sent or not, is listed on
**Manage → Activity → Emails**, where an Admin can also **Send again**. Turn them off with
`ITEM_ADDED_EMAILS=False`.

---

## Part E: Running it

### Settings in `.env`

After any change: `sudo systemctl restart asset-portal`.

| Setting | Meaning |
|---|---|
| `URL_PREFIX` | the path the portal lives under: `/assets`. Must match the Nginx snippet |
| `PORTAL_BASE_URL` | full address: `https://csisdata.bits-pilani.ac.in/assets`. Used in QR labels and emails; set it before printing labels |
| `ALLOWED_HOSTS` | host name(s) the site answers to |
| `CSRF_TRUSTED_ORIGINS` | the same with `https://` |
| `SECURE_COOKIES` | `True` (the site is HTTPS-only) |
| `SECURE_HSTS_SECONDS` | keep `0`: HSTS is the main csisdata site's decision, not the portal's |
| `ALLOWED_EMAIL_DOMAINS` | only these email domains can have accounts |
| `PUBLIC_UNIT_PAGES` | `True`: scanning a label shows anyone the unit's basic card. `False`: sign-in first |
| `MAX_UPLOAD_MB` / `BULK_UPLOAD_MAX_MB` | largest bill or attachment (50) / bulk spreadsheet (10). Nginx allows 55 MB (`client_max_body_size` in the snippet) |
| `BACKUP_KEEP_DAYS` | nightly backups kept (14) |
| `BACKUP_EMAIL_TO`, `BACKUP_EMAIL_MAX_MB` | weekly email backup recipients (empty = off); attachment limit (18) |
| `DEPARTMENT_NAME`, `DEPARTMENT_SHORT` | shown in the sidebar, page titles and emails |
| `ITEM_ADDED_EMAILS`, `ITEM_ADDED_NOTIFY_TO` | emails when items are added (D4): on/off; who gets the notice (empty = HoDs + Admins) |
| `ACTIVITY_KEEP_DAYS` | sign-in and email records on the Activity page are kept this many days (730) |
| `GOOGLE_*` | part C |
| `EMAIL_*`, `DEFAULT_FROM_EMAIL`, `WARRANTY_*` | part D |

### Backups

- **Automatic:** every night at 02:30 into `/srv/asset-portal/backups/`
  (`portal-backup-<date>.tar.gz`: database and every bill; 14 days kept, owner-only).
- **Now:** `sudo systemctl start asset-portal-backup`
- **Check:** `systemctl list-timers asset-portal-backup.timer` and `ls -lh /srv/asset-portal/backups/`
- **Off-server copy (strongly recommended):** a backup on the same disk doesn't survive a disk
  failure. Ask IT to include `/srv/asset-portal/backups/` in their backups, or copy them
  nightly to another machine:

  ```bash
  sudo -u portal mkdir -p -m 700 /srv/asset-portal/.ssh
  sudo -u portal ssh-keygen -t ed25519 -N "" -f /srv/asset-portal/.ssh/id_ed25519
  sudo -u portal ssh-copy-id -i /srv/asset-portal/.ssh/id_ed25519 backupuser@10.1.2.3
  # then add to the portal user's crontab (sudo crontab -u portal -e):
  # 30 3 * * * bash /srv/asset-portal/app/deploy/scripts/offsite-copy.sh backupuser@10.1.2.3:/backups/asset-portal/
  ```

**Restoring:**

```bash
sudo systemctl stop asset-portal
cd /srv/asset-portal/app
sudo -u portal /srv/asset-portal/venv/bin/python manage.py portal_restore /srv/asset-portal/backups/portal-backup-2026-12-01_023000.tar.gz
sudo systemctl start asset-portal
```

The current database is kept as `db.sqlite3.before-restore-<time>`, and the backup is
checked before anything is replaced.

### Weekly email backup

Every **Monday at 07:30** the portal can email a copy of all its records, so a copy
exists away from the server even if nobody has set up anything else. To turn it on, set up email
(part D), add the recipients to `.env` and restart:

```ini
BACKUP_EMAIL_TO=hod.csis@pilani.bits-pilani.ac.in,csis.assets@pilani.bits-pilani.ac.in
```

Each email has two attachments:

| File | What it is |
|---|---|
| `csis-assets-<date>.xlsx` | every item with its invoice, units, warranty and custom fields; opens in Excel |
| `csis-assets-data-<date>.tar.gz` | a copy of the database that `portal_restore` can load. **Passwords and sign-in sessions are removed** from it, so the email is safe to keep in a mailbox |

**Bills are not attached:** together they're far bigger than an email allows. They're in
the nightly backups on the server (and in the Google Drive copy below, if you set it up).
If the database copy ever grows past `BACKUP_EMAIL_MAX_MB` (18 MB; Gmail's limit is 25 MB
per email), only the Excel file is sent and the email says so.

Try it straight away: `sudo systemctl start asset-portal-email-backup`, or send it to yourself with
`sudo -u portal /srv/asset-portal/venv/bin/python manage.py email_backup --to you@pilani.bits-pilani.ac.in`.

**Restoring from an emailed copy** (e.g. the server was lost and there's no other backup):
install the portal on a new server (part A), save the `.tar.gz` attachment there, then:

```bash
sudo systemctl stop asset-portal
sudo -u portal /srv/asset-portal/venv/bin/python manage.py portal_restore csis-assets-data-2026-12-14.tar.gz
sudo systemctl start asset-portal
sudo -u portal /srv/asset-portal/venv/bin/python manage.py changepassword your.email@pilani.bits-pilani.ac.in
```

Everyone else then gets a new temporary password from **People → Reset password** (or signs
in with Google). All records come back; only the bill files are missing.

### Full backups to Google Drive (bills included)

For a complete off-server copy without a second machine, copy the nightly archives to a
Google Drive folder with [rclone](https://rclone.org):

1. Install rclone: `sudo -v ; curl https://rclone.org/install.sh | sudo bash`
2. Connect it to Drive, as the `portal` user. Use a department account, not a personal one:

   ```bash
   sudo -u portal rclone config
   ```

   Choose `n` (new remote) and name it `gdrive`. For the storage type choose `drive`, leave the client ID and
   secret empty, and choose scope `drive.file`. Then answer **`n`** to *"Use web browser to
   automatically authenticate?"*. rclone prints a command like `rclone authorize "drive" "…"`:
   run that on **your PC** (download rclone for Windows from rclone.org) and sign in with the
   department account there. Paste the long code it gives back into the server.
3. Test it: `sudo -u portal rclone copy /srv/asset-portal/backups gdrive:csis-asset-backups --max-age 2d -v`
4. Make it nightly. Run `sudo crontab -u portal -e` and add:

   ```
   15 4 * * * rclone copy /srv/asset-portal/backups gdrive:csis-asset-backups --max-age 2d
   ```

The Drive folder then keeps every nightly archive (delete old ones there now and then). If
the BITS Workspace blocks rclone's access to Drive, ask IT to allow it, or use the
SSH copy to another machine above.

### Updating to a new version

After new code is pushed to GitHub:

```bash
sudo bash /srv/asset-portal/app/deploy/scripts/update.sh
```

It takes a backup, pulls, installs packages, migrates the database, collects static files,
installs any new timers, restarts without dropping requests and checks that the portal
answers. If you add or change a path, re-run `setup.sh` with the new address too;
it refreshes the Nginx snippet and keeps your `.env`.

### Day-to-day

| Task | Command |
|---|---|
| Is it running? | `systemctl status asset-portal` |
| Live log | `journalctl -u asset-portal -f` |
| App log file | `tail -f /srv/asset-portal/logs/portal.log` |
| Nginx errors | `sudo tail -f /var/log/nginx/error.log` |
| Restart | `sudo systemctl restart asset-portal` |
| Timers | `systemctl list-timers 'asset-portal*'` |
| Reminder log | `journalctl -u asset-portal-reminders -n 50` |
| Disk space | `df -h /srv` and `du -sh /srv/asset-portal/*` |
| Django shell | `cd /srv/asset-portal/app && sudo -u portal /srv/asset-portal/venv/bin/python manage.py shell` |

### Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `/assets/` gives **404** from the csisdata site | the `include snippets/asset-portal-locations.conf;` line is missing or in the wrong `server` block (it must be the `listen 443` one). Fix, then `sudo nginx -t && sudo systemctl reload nginx` |
| `nginx -t`: **duplicate location "/assets/"** | the csisdata site already has an `/assets` location: remove it, or use another path (re-run `setup.sh https://…/inventory`) |
| `nginx -t`: **duplicate upstream "asset_portal"** | both the snippet setup and the full-site file are installed: `sudo rm /etc/nginx/sites-enabled/asset-portal.conf` |
| **502 Bad Gateway** | the portal isn't running: `systemctl status asset-portal`, then `journalctl -u asset-portal -n 50` |
| Page has **no styling** | `/assets/static/` isn't served: check the snippet is included, then `ls /srv/asset-portal/app/staticfiles/` (else run `collectstatic`) and `sudo tail /var/log/nginx/error.log` |
| Links or sign-in go to `csisdata…/accounts/…` (without `/assets`) | `URL_PREFIX=/assets` is missing from `.env`: add it and restart |
| **400 Bad Request** | the host name isn't in `ALLOWED_HOSTS` |
| **403 CSRF verification failed** | `https://csisdata.bits-pilani.ac.in` isn't in `CSRF_TRUSTED_ORIGINS` |
| Signed out straight after signing in | `SECURE_COOKIES=True` but the page was opened over `http://`: use `https://` |
| Bills give **404** for everyone | Nginx can't read `data/media`: `id www-data` must list `portal`, then `sudo systemctl restart nginx` |
| **413 Request Entity Too Large** | the file is over 55 MB (`client_max_body_size` in the snippet) |
| Google: **The given origin is not allowed for the given client ID** | `https://csisdata.bits-pilani.ac.in` is missing from the client's **Authorised JavaScript origins** (it can take a few minutes to apply) |
| Google button missing: *Google sign-in couldn't load* | the browser can't reach `accounts.google.com` (network filter or ad blocker) |
| *The portal couldn't reach Google just now* | the server can't reach `www.googleapis.com` to fetch Google's keys: ask IT to allow outbound HTTPS to it |
| Google: **Error 400: redirect_uri_mismatch** | only with `GOOGLE_CLIENT_SECRET` set (redirect flow): add `https://csisdata.bits-pilani.ac.in/inventory/accounts/google/callback/` to the client |
| Google: **Access blocked … can only be used within its organisation** | the account picked isn't a BITS account (the app is *Internal*) |
| Google: *There is no portal account for …* | add the person in **People** with that exact email |
| Google button says *coming soon* | `GOOGLE_CLIENT_ID` is empty, or the portal wasn't restarted |
| `sendtestemail`: **Username and Password not accepted** | use an **app password**, not the mailbox password; check 2-Step Verification is on |
| `sendtestemail` hangs or **Connection refused** | the server can't reach port 587 outside: ask IT to open it, or use their relay |
| Reminders: *Email isn't set up* | `EMAIL_HOST` is empty in `.env` |
| Phone camera doesn't start on *Scan a label* | the page must be opened over `https://`; uploading a photo of the label always works |

### Files in `deploy/`

| File | Installed to |
|---|---|
| `nginx/asset-portal-upstream.conf` | `/etc/nginx/conf.d/` (where the portal listens) |
| `nginx/asset-portal-locations.conf` | `/etc/nginx/snippets/` (the `/assets/` rules; included in the csisdata site) |
| `nginx/asset-portal.conf` | `/etc/nginx/sites-available/`: only when the portal has its own host name |
| `gunicorn.conf.py` | used in place by the service |
| `systemd/asset-portal.service` | the site |
| `systemd/asset-portal-backup.service`, `.timer` | nightly backup, 02:30 |
| `systemd/asset-portal-reminders.service`, `.timer` | warranty emails, 09:00 |
| `systemd/asset-portal-email-backup.service`, `.timer` | weekly email backup, Monday 07:30 |
| `nginx/asset-portal-docker.conf` | the `/assets/` snippet for the Docker setup |
| `docker/entrypoint.sh`, `docker/scheduler.sh` | the containers' start and job scripts |
| `scripts/setup.sh` | first-time setup (`setup.sh https://host/path`) |
| `scripts/update.sh` | install a new version |
| `scripts/offsite-copy.sh` | copy backups to another machine |

---

## Without sudo (CSIS-WEB: IT runs the web server)

Use this when you log in as an ordinary user (e.g. `inventory`) without `sudo`, and IT
forwards the portal's path to a local port, e.g. **`/inventory` → `http://127.0.0.1:8081`**.
Everything lives in your home folder. No admin rights are needed at any step:

| In `~/asset-portal/` | What |
|---|---|
| `app/` | the code and `.env` (settings) |
| `venv/` | Python packages |
| `data/` | **database and bills: the irreplaceable part** |
| `backups/`, `logs/`, `run/` | nightly backups, logs, process id |

The portal serves its own CSS/JS and checks permission before sending each bill, so IT's
web server only forwards requests. The scheduled jobs go in your crontab:
- a check every 5 minutes that restarts the portal if it stopped (this also covers reboots);
- the backup at 02:30;
- the warranty reminders at 09:00;
- the weekly email backup on Monday at 07:30.

### 1. Check the server

```bash
ssh inventory@172.24.16.207
python3 --version     # 3.10 or newer
git --version
crontab -l            # "no crontab for inventory" is fine; "not allowed" means ask IT
```

If Python is older than 3.10, install a newer one without admin rights:
`curl -LsSf https://astral.sh/uv/install.sh | sh && source ~/.local/bin/env && uv python install 3.12`.

### 2. Install

```bash
mkdir -p ~/asset-portal
git clone https://github.com/MSRishab007/BITS-CSIS-Portal.git ~/asset-portal/app
bash ~/asset-portal/app/deploy/user/install.sh https://csisdata.bits-pilani.ac.in/inventory 8081
```

The first argument is the address people will open. Its path (`/inventory`) must match the
path IT forwards. The second argument is the port IT forwards to (8081). The script:
- installs the packages;
- writes `.env` with every setting (see *All settings* in part E);
- creates the database;
- installs the cron jobs;
- starts the portal.

It's safe to run again.

### 3. Create the first Admin

```bash
cd ~/asset-portal/app
~/asset-portal/venv/bin/python manage.py createsuperuser
```

### 4. Ask IT to forward the path

Send IT the file `deploy/user/nginx-for-it.conf`. It contains these lines for the csisdata
`server { listen 443 … }` block:

```nginx
location = /inventory { return 301 /inventory/; }
location ^~ /inventory/ {
    proxy_pass http://127.0.0.1:8081;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_redirect off;
    client_max_body_size 55m;
    proxy_read_timeout 120s;
}
```

The three things that matter:
- **`Host`** must be passed through;
- **`X-Forwarded-Proto`** tells the portal the page is HTTPS;
- **`client_max_body_size 55m`**: Nginx's default of 1 MB would reject most bill uploads.

`proxy_pass` with or without a trailing slash both work.

Until IT has done this, you can check the portal from the server itself:
`curl -s -H "Host: csisdata.bits-pilani.ac.in" http://127.0.0.1:8081/healthz/`.

### 5. Day to day

`~/asset-portal/app/deploy/user/portalctl` does everything (tip: `alias portalctl=~/asset-portal/app/deploy/user/portalctl`):

| Command | What |
|---|---|
| `portalctl status` | running? answering? address, data size |
| `portalctl restart` | after editing `.env` (reloads without dropping requests) |
| `portalctl update` | after pushing new code: backup, pull, packages, database, static files, reload |
| `portalctl logs` | follow the logs |
| `portalctl backup` | full backup now |
| `portalctl stop` / `start` | stop or start it (cron restarts a stopped portal within 5 minutes; to keep it stopped, comment out the `ensure` lines with `crontab -e`) |
| `portalctl manage <command>` | any `manage.py` command, e.g. `portalctl manage changepassword you@pilani.bits-pilani.ac.in`, `portalctl manage axes_reset_username …`, `portalctl manage sendtestemail …` |

Google sign-in (part C), email (part D) and the weekly email backup work exactly as described
there. Edit `~/asset-portal/app/.env`, then run `portalctl restart`. The Google redirect URI becomes
`https://csisdata.bits-pilani.ac.in/inventory/accounts/google/callback/`.
Restoring: `portalctl stop`, then `portalctl manage portal_restore ~/asset-portal/backups/<file>.tar.gz`, then `portalctl start`.
For off-server copies, use `~/asset-portal/backups`: the Google Drive (rclone) steps work without sudo.


---

## With Podman (CSIS-WEB, no sudo)

The portal runs as two rootless Podman containers owned by the `inventory` user. They're
managed as systemd **user** services (Podman "Quadlet" units), so:
- **they restart by themselves** if they crash, or if the health check finds the portal not
  answering for three minutes;
- **they start again after a reboot.**

IT's Nginx forwards `/inventory/` to `127.0.0.1:8081`.

| In `/home/inventory/csis-inventory/` | What |
|---|---|
| `app/` | the code and `.env` (settings) |
| `data/` | **database, bills, backups, logs: keep this safe** |

| Container | What it does |
|---|---|
| `csis-inventory` | the website, published on `127.0.0.1:8081` |
| `csis-inventory-scheduler` | 02:30 backup, 09:00 warranty reminders, Monday 07:30 email backup |

### 1. Check the server

```bash
podman --version                              # 4.4 or newer (Ubuntu 24.04 has 4.9)
podman info >/dev/null && echo "rootless podman: OK"
loginctl show-user $USER -p Linger            # Linger=yes is needed
```

If `Linger=no`, try `loginctl enable-linger $USER`. If that's refused, ask IT to run
`sudo loginctl enable-linger inventory` once. Without linger, the containers stop when you log
out and don't start after a reboot.

### 2. Get the code and settings

```bash
cd /home/inventory/csis-inventory
git clone https://github.com/MSRishab007/BITS-CSIS-Portal.git app      # skip if app/ is already there
cp -n app/.env.docker.example app/.env                                  # skip if app/.env already exists
python3 -c "import secrets; print(secrets.token_urlsafe(50))"           # put this in SECRET_KEY
nano app/.env
chmod 600 app/.env
```

An `.env` from the earlier non-container install works as it is. Its file paths are
ignored inside the container.

### 3. Install and start

```bash
bash app/deploy/podman/podmanctl install
```

This builds the image (a few minutes the first time) and writes the two services. It also
stops and removes the earlier non-container install if there is one, keeping its `data/`.
Then it starts everything and waits until the portal answers.

### 4. First Admin (if there isn't one yet)

```bash
alias podmanctl=/home/inventory/csis-inventory/app/deploy/podman/podmanctl   # also add it to ~/.bashrc
podmanctl manage createsuperuser
```

### Day to day

| Command | What |
|---|---|
| `podmanctl status` | both containers, health, address, data size, linger |
| `podmanctl logs` / `podmanctl jobs-logs` | follow the website / scheduler logs |
| `podmanctl restart` | after editing `app/.env` |
| `podmanctl update` | after pushing new code: backup, `git pull`, rebuild, restart |
| `podmanctl backup` | full backup now (into `data/backups/`) |
| `podmanctl manage <command>` | any admin command, e.g. `changepassword you@pilani.bits-pilani.ac.in`, `axes_reset_username …`, `sendtestemail …`, `send_warranty_reminders --dry-run` |
| `podmanctl stop` / `start` | stop or start (it starts again at the next reboot) |
| Email backup every day instead of Mondays | in `app/.env`: `BACKUP_EMAIL_TO=…`, `EMAIL_BACKUP_DAY=daily` (or `1,4` = Mon and Thu), `EMAIL_BACKUP_AT=07:30`; then `podmanctl restart` |
| `systemctl --user status csis-inventory` | the service as systemd sees it |

**Restore:** run `podmanctl stop`, then
`podman run --rm --userns keep-id:uid=1000,gid=1000 -v $PWD/data:/data -v $PWD/app/.env:/app/.env:ro localhost/csis-inventory:latest python manage.py portal_restore /data/backups/<file>.tar.gz --yes`,
then `podmanctl start`.

**If the image build can't download the Python base image** (`docker.io/library/python`), the
server can't reach Docker Hub. Ask IT to allow it, or to tell you which registry mirror to use.


---

## Running with Docker (instead of part A)

If IT prefers containers, the same portal runs with Docker. Parts B–E still apply; only
the commands are run through `docker compose`. Everything is in this repository:

| File | What |
|---|---|
| `Dockerfile` | the image: Python 3.12, the portal, static files built in |
| `docker-compose.yml` | two containers: `web` (the portal on `127.0.0.1:8000`) and `scheduler` (backups, reminders, weekly email) |
| `.env.docker.example` | the settings to copy to `.env` |
| `deploy/nginx/asset-portal-docker.conf` | the Nginx snippet for the csisdata site |

Differences from the standard setup: the container serves its own CSS/JS and streams bills
itself (no Nginx file hand-off), and the jobs run in the `scheduler` container instead of
systemd timers. All data is in the `data/` folder next to `docker-compose.yml`:
`data/db.sqlite3`, `data/media/` (bills), `data/backups/` and `data/logs/`.

### Install

Docker Engine with the Compose plugin must be installed (`docker compose version` works).
If it isn't, see https://docs.docker.com/engine/install/ubuntu/.

```bash
sudo git clone https://github.com/MSRishab007/BITS-CSIS-Portal.git /srv/asset-portal-docker
cd /srv/asset-portal-docker

sudo cp .env.docker.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(50))"   # copy this into SECRET_KEY
sudo nano .env                                                  # set SECRET_KEY; check the address lines
sudo chmod 600 .env

sudo mkdir -p data && sudo chown 1000:1000 data                 # the container's user owns the data
sudo docker compose up -d --build                               # first build takes 2–5 minutes
sudo docker compose ps                                          # web should become "healthy"
```

Then connect `/assets` in Nginx: copy the snippet and add one line to the csisdata
`server { listen 443 … }` block, as in A3:

```bash
sudo cp deploy/nginx/asset-portal-docker.conf /etc/nginx/snippets/
sudo nano /etc/nginx/sites-enabled/<csisdata file>
#   add:   include snippets/asset-portal-docker.conf;
sudo nginx -t && sudo systemctl reload nginx
```

Create the first Admin:

```bash
sudo docker compose exec web python manage.py createsuperuser
```

### Everyday commands (run in `/srv/asset-portal-docker`)

| Task | Command |
|---|---|
| Status | `sudo docker compose ps` |
| Logs | `sudo docker compose logs -f web` / `… logs -f scheduler` |
| Restart after editing `.env` | `sudo docker compose up -d` |
| Any `manage.py` command | `sudo docker compose exec web python manage.py <command>`, e.g. `changepassword you@pilani.bits-pilani.ac.in`, `axes_reset_username …`, `sendtestemail …` |
| Backup now | `sudo docker compose exec web python manage.py portal_backup` |
| Update to a new version | `sudo git pull && sudo docker compose up -d --build` (back up first) |
| Restore | `sudo docker compose stop` then `sudo docker compose run --rm web python manage.py portal_restore /data/backups/<file>.tar.gz --yes` then `sudo docker compose up -d` |

Scheduled times are Indian time and can be changed in `.env` (`BACKUP_AT`, `REMINDERS_AT`,
`EMAIL_BACKUP_DAY`: `daily`, a day 1–7 or a list like `1,4`, and `EMAIL_BACKUP_AT`). A job missed while the containers were stopped runs
at its next time. For off-server copies, copy `data/backups/` (rclone or the SSH copy work the
same way; use the host path `/srv/asset-portal-docker/data/backups`).


---

## Demo on Render (before the college server)

`render.yaml` describes a demo deployment on [Render](https://render.com).

1. Push the repository to GitHub (already done).
2. In Render: **New → Blueprint**, connect GitHub, pick `BITS-CSIS-Portal`, then **Apply**.
3. Wait for the first deploy (about 3–5 minutes). The site is at
   `https://bits-csis-portal.onrender.com` (or the name Render shows). The department's
   demo is live there now.
4. The sign-in page shows one-click buttons for the demo accounts
   (`ira.sundaram` HoD, `kabir.malhotra` faculty, `admin`; all names fictional; password `Demo-pass-2026`, set by
   `DEMO_PASSWORD`).

What happens on each start (`deploy/render/start.sh`): migrations run, and with
`DEMO_MODE=true`, `manage.py seed_demo` fills an *empty* database with sample
data (45 invoices, ~300 units, the CSIS GPU cluster). Python version comes from
`.python-version`.

**Free plan limits:** the service sleeps after 15 minutes without visitors (the
next visit waits about a minute), and its files are temporary, so the database
and any uploaded bills are reset on every restart or deploy. Don't enter real data.

**To keep data:** in `render.yaml` change `plan: free` to `plan: starter`,
uncomment the `disk:` block and the `DATABASE_PATH` / `MEDIA_ROOT` lines, and
re-apply the Blueprint. The sample data is then added only once.

`DEMO_MODE` must stay **off** on the college server (it shows demo passwords on
the sign-in page).

---

## Static preview on GitHub Pages

A read-only copy of the portal with sample data, rebuilt on every push to `main`
by `.github/workflows/pages.yml`.

1. On GitHub: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
2. Push to `main` (or run the workflow from the **Actions** tab).
3. The site appears at `https://<owner>.github.io/BITS-CSIS-Portal/`.

Optional: **Settings → Secrets and variables → Actions → Variables**, add
`LIVE_DEMO_URL` (e.g. the Render address) to show a link to the live demo.

To build it locally:

```bash
export DATABASE_PATH=/tmp/preview.sqlite3
python manage.py migrate && python manage.py seed_demo
python manage.py build_static_site --out _site --base /
python -m http.server --directory _site 8080      # open http://localhost:8080/
```

The preview never contains real data: it is built from a fresh sample database
on GitHub's servers.
