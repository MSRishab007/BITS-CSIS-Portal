"""Acknowledgement emails when items are added (form, "Add items", edit, bulk upload).

* The owner of each invoice, and whoever added the items if that was someone
  else, gets one email listing them.
* HoDs and Admins (or ITEM_ADDED_NOTIFY_TO) get one notice for the whole
  addition, unless they already got the owner's email.

Sent through the outbox (background, retried). Off with ITEM_ADDED_EMAILS=False.
"""
from collections import OrderedDict

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse

from apps.core.links import absolute_url

from . import outbox


def _staff_addresses():
    if settings.ITEM_ADDED_NOTIFY_TO:
        return list(settings.ITEM_ADDED_NOTIFY_TO)
    from apps.accounts.models import Role
    return list(get_user_model().objects.filter(is_active=True)
                .filter(Q(role__in=[Role.HOD, Role.ADMIN]) | Q(is_superuser=True))
                .exclude(email="").values_list("email", flat=True))


def _link(request, name, *args):
    path = reverse(name, args=args)
    try:
        return absolute_url(path, request)
    except ValueError:
        return path


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def notify_items_added(items, actor, request=None, how="form"):
    """`items`: the PurchaseItems just created. `how`: "form" or "bulk"."""
    if not getattr(settings, "ITEM_ADDED_EMAILS", True):
        return
    items = [i for i in items if i is not None and i.pk]
    if not items:
        return
    from apps.purchases.models import PurchaseItem
    items = list(PurchaseItem.objects.filter(pk__in=[i.pk for i in items])
                 .select_related("purchase__owner", "purchase__vendor", "category", "item_type")
                 .order_by("purchase_id", "id"))

    # invoice -> its new items, kept in order
    by_purchase = OrderedDict()
    for it in items:
        by_purchase.setdefault(it.purchase, []).append(it)

    def groups_for(purchases):
        out = []
        for p in purchases:
            its = by_purchase[p]
            out.append({
                "purchase": p, "items": its, "url": _link(request, "purchases:detail", p.pk),
                "total": sum((i.amount or 0) for i in its),
            })
        return out

    base = {"PORTAL_NAME": settings.PORTAL_NAME, "DEPARTMENT_SHORT": settings.DEPARTMENT_SHORT,
            "portal_url": _link(request, "core:home"), "actor": actor, "how": how}
    short = settings.DEPARTMENT_SHORT

    # 1. Each owner (and the person who added them, if different)
    by_owner = OrderedDict()
    for p in by_purchase:
        by_owner.setdefault(p.owner, []).append(p)
    told = set()
    for owner, purchases in by_owner.items():
        to = []
        # People who can't sign in (not yet added, or deactivated) aren't emailed.
        owner_reachable = owner.is_active and bool(owner.email)
        if owner_reachable:
            to.append(owner.email)
        if actor is not None and actor.pk != owner.pk and actor.email:
            to.append(actor.email)
        if not to:
            continue
        groups = groups_for(purchases)
        n = sum(len(g["items"]) for g in groups)
        where = groups[0]["purchase"].reference if len(groups) == 1 else _plural(len(groups), "record")
        ctx = {**base, "person": owner if owner_reachable else actor, "owner": owner, "groups": groups, "count": n,
               "by_other": actor is not None and actor.pk != owner.pk and owner_reachable,
               "owner_not_emailed": not owner_reachable}
        outbox.queue("items_added", f"[{short} Assets] Recorded: {_plural(n, 'item')} on {where}", to,
                     render_to_string("email/items_added.txt", ctx), render_to_string("email/items_added.html", ctx))
        told.update(a.lower() for a in to)

    # 2. HoDs and Admins: one notice for the whole addition
    staff = [a for a in _staff_addresses() if a.lower() not in told]
    if staff:
        groups = groups_for(by_purchase.keys())
        n = sum(len(g["items"]) for g in groups)
        owners = sorted({p.owner.full_name for p in by_purchase})
        who = actor.full_name if actor is not None else ", ".join(owners)
        where = groups[0]["purchase"].reference if len(groups) == 1 else _plural(len(groups), "record")
        pending = sorted({p.owner.full_name for p in by_purchase if p.owner.pending})
        ctx = {**base, "groups": groups, "count": n, "owners": owners, "show_owner": True, "pending_owners": pending}
        outbox.queue("items_added_notice", f"[{short} Assets] {who} added {_plural(n, 'item')} ({where})", staff,
                     render_to_string("email/items_notice.txt", ctx), render_to_string("email/items_notice.html", ctx))
