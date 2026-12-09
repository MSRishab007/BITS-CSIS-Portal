"""People named as owners before they're added to the portal.

A HoD or Admin can record items for a faculty member by email even if that
person has no account yet. The portal then keeps a "not yet added" person
(pending=True, inactive, no usable password): records can belong to them, but
they can't sign in, by password or Google, and aren't emailed. When an Admin
adds them (People -> Add to portal, or Add person / Add many with that email),
the same entry becomes a normal account, so the records are already theirs.
"""
import re

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .models import Role, User
from .validators import validate_allowed_email_domain


class OwnerError(ValueError):
    """Shown next to the owner field / bulk row."""


def name_from_email(email: str) -> str:
    """ravi.kumar@… -> "Ravi Kumar"; f2020123@… -> "F2020123"."""
    local = email.split("@", 1)[0]
    words = [w for w in re.split(r"[._\-+]+", local) if w]
    return " ".join(w[:1].upper() + w[1:] for w in words) or local


def check_owner_email(email: str) -> str:
    email = (email or "").strip().lower()
    try:
        validate_email(email)
        validate_allowed_email_domain(email)
    except ValidationError as exc:
        raise OwnerError(" ".join(exc.messages)) from exc
    return email


def resolve_owner(email: str, name: str = "", created_by=None, create=True):
    """The person who owns a record, by email.

    Returns (user, is_new). An existing active person or an earlier "not yet
    added" one is used as is; a deactivated person is refused. Otherwise a
    "not yet added" person is created (or, with create=False, returned unsaved
    for a preview).
    """
    email = check_owner_email(email)
    user = User.objects.filter(email__iexact=email).first()
    if user is not None:
        if not user.is_active and not user.pending:
            raise OwnerError(f"{user.full_name} ({email}) is deactivated. Reactivate them first, or choose someone else.")
        return user, False
    user = User(email=email, full_name=(name or "").strip()[:150] or name_from_email(email),
                role=Role.FACULTY, is_active=False, pending=True, created_by=created_by)
    user.set_unusable_password()
    if create:
        user.save()
    return user, True


def add_to_portal(user, role=None, full_name=None):
    """Turn a "not yet added" person into a normal account. The caller sets the
    temporary password (generate_password) and shows it once."""
    user.pending = False
    user.is_active = True
    user.deactivated_at = None
    if role:
        user.role = role
    if full_name:
        user.full_name = full_name
    user.must_change_password = True
    return user
