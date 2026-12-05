"""Render the portal into a static, read-only website (for GitHub Pages).

    python manage.py build_static_site --out _site --base /BITS-CSIS-Portal/

Run it against a database filled by `seed_demo`. The command signs in as the
HoD (who can see everything), follows every link from the dashboard and saves
each page as a file. Links are rewritten to point at the saved files. Links
that can't work without a server (saving, exports, sign-out…) are marked so
the page shows a "static preview" notice instead.

Only GET pages are rendered; nothing in the database is changed.
"""
import hashlib
import logging
import json
import re
import shutil
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from django.contrib.staticfiles import finders
from django.core.management.base import BaseCommand, CommandError
from django.test import Client, override_settings
from django.urls import reverse

from apps.accounts.models import User

# Never follow these (they change data, download files or leave the portal).
SKIP = re.compile(r"^/(admin/|accounts/logout|accounts/password|healthz|search/|static/|media/)"
                  r"|/delete/|/toggle/|/reset|/bill/|export\.xlsx|template\.csv|/api/")
MAX_PAGES = 3000
MAX_VARIANTS_PER_PATH = 150  # different query strings of one page (filters, drill-downs, pages)
HREF = re.compile(r"""(?<![:\w@.-])(?P<attr>(?:href|action|data-url|hx-get))=(?P<q>["'])(?P<url>[^"'<>]*)(?P=q)""")
QUOTED_PATH = re.compile(r"""(?P<q>['"])(?P<url>/(?:purchases|assets|analytics|manage|help)/[^'"\s<>]*)(?P=q)""")


def static_name(url: str) -> str:
    """Path of the file a URL is saved as, e.g. /purchases/12/ -> purchases/12/index.html."""
    parts = urlsplit(url)
    path = parts.path.strip("/")
    if parts.query:
        path = f"{path}/_q{hashlib.sha1(parts.query.encode()).hexdigest()[:10]}".strip("/")
    if path.endswith((".xlsx", ".csv")):
        return path
    return f"{path}/index.html" if path else "index.html"


class Command(BaseCommand):
    help = "Render the portal as a static read-only site (GitHub Pages)."

    def add_arguments(self, parser):
        parser.add_argument("--out", default="_site")
        parser.add_argument("--base", default="/", help="URL prefix the site is served under, e.g. /BITS-CSIS-Portal/")
        parser.add_argument("--live-demo", default="", help="Optional link to a live (Render) demo.")
        parser.add_argument("--user", default="ira.sundaram")

    def handle(self, *args, out, base, live_demo, user, **opts):
        base = "/" + base.strip("/") + "/" if base.strip("/") else "/"
        out = Path(out)
        viewer = User.objects.filter(username=user).first()
        if viewer is None:
            raise CommandError(f"No user '{user}'. Run `manage.py seed_demo` first.")
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)

        logging.getLogger("django.request").setLevel(logging.ERROR)  # skipped pages aren't problems here
        with override_settings(STATIC_PREVIEW=True, STATIC_PREVIEW_LIVE=live_demo, DEBUG=False,
                               ALLOWED_HOSTS=["testserver"], SECURE_COOKIES=False,
                               SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False, SECURE_SSL_REDIRECT=False):
            client = Client()
            client.force_login(viewer)
            pages = self._crawl(client)

        mapping = {url: base + static_name(url) for url in pages}
        mapping = {url: (target[:-len("index.html")] if target.endswith("/index.html") else target)
                   for url, target in mapping.items()}
        for url, (content, is_html) in pages.items():
            path = out / static_name(url)
            path.parent.mkdir(parents=True, exist_ok=True)
            if is_html:
                path.write_text(self._rewrite(content.decode("utf-8"), url, mapping, base), encoding="utf-8")
            else:
                path.write_bytes(content)

        self._copy_static(out / "static")
        self._search_index(out, mapping, viewer)
        (out / "404.html").write_text(self._not_found(base), encoding="utf-8")
        self.stdout.write(self.style.SUCCESS(f"Static site: {len(pages)} pages in {out}/ (base {base})"))

    # ------------------------------------------------------------------
    def _crawl(self, client):
        from apps.purchases.models import Purchase
        start = [reverse("core:home"), reverse("core:help"), reverse("purchases:bulk_template", args=["xlsx"])]
        start += [reverse("purchases:peek", args=[pk]) for pk in Purchase.objects.values_list("pk", flat=True)]
        queue, seen, pages, variants = deque(start), set(start), {}, {}
        while queue and len(pages) < MAX_PAGES:
            url = queue.popleft()
            response = client.get(url)
            if response.status_code != 200:
                continue
            is_html = response["Content-Type"].startswith("text/html")
            pages[url] = (response.content, is_html)
            if not is_html:
                continue
            for link in self._links(response.content.decode("utf-8"), url):
                path, query = urlsplit(link).path, urlsplit(link).query
                if link in seen or SKIP.search(link):
                    continue
                if query:
                    variants[path] = variants.get(path, 0) + 1
                    if variants[path] > MAX_VARIANTS_PER_PATH:
                        continue
                seen.add(link)
                queue.append(link)
        return pages

    @staticmethod
    def _links(html, page_url):
        for m in HREF.finditer(html):
            if m["attr"] != "href":
                continue
            raw = m["url"].replace("&amp;", "&")
            if not raw or raw.startswith(("#", "mailto:", "javascript:", "http://", "https://")):
                continue
            yield urljoin(page_url, raw)
        for m in QUOTED_PATH.finditer(html):
            yield m["url"].replace("&amp;", "&")

    @staticmethod
    def _rewrite(html, page_url, mapping, base):
        def fix(url):
            if url.startswith("/static/"):
                return base + url[1:]
            if not url or url.startswith(("#", "mailto:", "javascript:", "http://", "https://")):
                return None
            absolute = urljoin(page_url, url.replace("&amp;", "&"))
            return mapping.get(absolute)

        def href(m):
            url = m["url"]
            if m["attr"] in ("action", "data-url", "hx-get") and not url.startswith("/static/"):
                return m.group(0)  # forms are stopped by app.js in preview mode
            target = fix(url)
            if target is None:
                if url.startswith(("#", "mailto:", "http")) or not url:
                    return m.group(0)
                # A page that needs the live server: keep it from navigating.
                return f'{m["attr"]}={m["q"]}#static-preview{m["q"]} data-static-blocked="1"'
            return f'{m["attr"]}={m["q"]}{target}{m["q"]}'

        html = HREF.sub(href, html)
        html = re.sub(r"""=(["'])/static/""", lambda m: f"={m[1]}{base}static/", html)  # src, href, data-*
        html = QUOTED_PATH.sub(lambda m: f"{m['q']}{mapping.get(m['url'].replace('&amp;', '&'), m['url'])}{m['q']}",
                               html)
        return html

    @staticmethod
    def _copy_static(dest):
        seen = set()
        for finder in finders.get_finders():
            for path, storage in finder.list([]):
                if path in seen or path.startswith("admin/"):  # the technical admin isn't in the preview
                    continue
                seen.add(path)
                target = dest / path
                target.parent.mkdir(parents=True, exist_ok=True)
                with storage.open(path) as src:
                    target.write_bytes(src.read())

    @staticmethod
    def _search_index(out, mapping, viewer):
        """What the Ctrl+K menu searches in the static site (it can't call the server)."""
        from apps.purchases.models import Asset, Purchase
        entries = []
        for p in Purchase.objects.visible_to(viewer).select_related("vendor"):
            url = mapping.get(reverse("purchases:detail", args=[p.pk]))
            if url:
                entries.append({"group": "Invoices", "icon": "receipt", "label": p.reference,
                                "sub": " · ".join(x for x in [p.vendor.name if p.vendor_id else "",
                                                               f"{p.purchase_date:%d %b %Y}" if p.purchase_date else ""] if x),
                                "url": url})
        for u in Asset.objects.visible_to(viewer).select_related("item", "venue"):
            url = mapping.get(reverse("purchases:units", args=[u.item.purchase_id, u.item_id]))
            if url:
                entries.append({"group": "Units", "icon": "server", "label": u.label,
                                "sub": " · ".join(x for x in [u.item.item_name, u.ip_address, u.location] if x),
                                "url": url})
        (out / "static" / "search-index.json").write_text(json.dumps(entries), encoding="utf-8")

    @staticmethod
    def _not_found(base):
        return (f'<!doctype html><meta charset="utf-8"><title>Not in the preview</title>'
                f'<meta http-equiv="refresh" content="4; url={base}">'
                f'<body style="font-family:system-ui;padding:48px;text-align:center">'
                f'<h1>Not part of the static preview</h1><p>This page needs the live portal. '
                f'Taking you back to the <a href="{base}">dashboard</a>…</p></body>')
