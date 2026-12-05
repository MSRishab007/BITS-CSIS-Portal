from django import template

register = template.Library()


@register.filter
def get_item(mapping, key):
    """{{ mydict|get_item:key }} — dictionary lookup with a variable key."""
    try:
        return mapping.get(key)
    except AttributeError:
        pass
    try:
        return mapping[key]  # e.g. a form: {{ form|get_item:"field_name" }}
    except (KeyError, TypeError, IndexError):
        return None


@register.filter
def inr(value):
    """Format a number the Indian way: 1234567.5 -> 12,34,567.50"""
    try:
        amount = f"{float(value):.2f}"
    except (TypeError, ValueError):
        return value
    whole, frac = amount.split(".")
    sign = "-" if whole.startswith("-") else ""
    whole = whole.lstrip("-")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups) + "," + tail
    return f"{sign}{whole}.{frac}"


@register.filter
def history_changes(record):
    """Names of fields changed in this history record compared with the previous one."""
    prev = getattr(record, "prev_record", None)
    if prev is None:
        return []
    skip = {"updated_at", "deactivated_at", "name_key"}
    return [c.field.replace("_", " ") for c in record.diff_against(prev).changes if c.field not in skip]


@register.filter
def rupees(value):
    """'₹12,34,567.50', or '—' when there's no amount (e.g. an existing asset)."""
    if value in (None, ""):
        return "—"
    return f"₹{inr(value)}"


@register.filter
def inr_compact(value):
    """Short Indian-style amount for axes and tiles: 950 -> ₹950, 125000 -> ₹1.25L, 23400000 -> ₹2.34Cr."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return value
    sign = "-" if v < 0 else ""
    v = abs(v)
    if v >= 1e7:
        s, unit = v / 1e7, "Cr"
    elif v >= 1e5:
        s, unit = v / 1e5, "L"
    elif v >= 1e3:
        s, unit = v / 1e3, "K"
    else:
        return f"{sign}₹{v:,.0f}"
    text = f"{s:.2f}".rstrip("0").rstrip(".")
    return f"{sign}₹{text}{unit}"


@register.filter
def percent_of(value, total):
    try:
        return 0 if not total else round(float(value) * 100 / float(total), 1)
    except (TypeError, ValueError):
        return 0


@register.simple_tag
def drill_qs(f, param, value):
    """Query string that narrows the current filters to exactly one value.

    {% drill_qs f "category" 3 %} -> same period/search, only category 3.
    """
    return f.drill(param, value)


@register.filter
def condition_class(value):
    """Badge class for a unit's condition."""
    return {"WORKING": "badge-ok", "NOT_WORKING": "badge-error", "REPAIR": "badge-warn"}.get(value, "")


@register.filter
def warranty_class(state):
    return {"active": "badge-ok", "expiring": "badge-warn", "expired": "badge-error"}.get(state, "")


_ASSET_VERSIONS: dict[str, tuple[float, str]] = {}


@register.simple_tag
def asset(path):
    """URL of a static file with a version tag, e.g. /static/css/app.css?v=3f9a1c2b.

    The tag changes whenever the file's content changes, so browsers never pair
    new pages with an old cached stylesheet or script. (With STATIC_MANIFEST
    the file name already carries a hash, so no tag is added.)
    """
    import hashlib
    import os

    from django.conf import settings
    from django.contrib.staticfiles import finders
    from django.templatetags.static import static

    url = static(path)
    if getattr(settings, "STATIC_MANIFEST_ON", False):
        return url
    found = finders.find(path)
    if not found:
        return url
    mtime = os.path.getmtime(found)
    cached = _ASSET_VERSIONS.get(found)
    if not cached or cached[0] != mtime:
        with open(found, "rb") as f:
            cached = (mtime, hashlib.sha1(f.read()).hexdigest()[:8])
        _ASSET_VERSIONS[found] = cached
    return f"{url}?v={cached[1]}"


@register.filter
def split(value, sep=" "):
    """'a b c'|split -> ['a', 'b', 'c']"""
    return str(value).split(sep)


@register.filter
def field_kinds(form, name):
    """Kinds of unit event that use a field (UnitEventForm.field_kinds)."""
    return form.field_kinds(name)
