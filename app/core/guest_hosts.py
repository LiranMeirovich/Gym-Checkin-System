"""Whose guest a single-entry customer is: the host's name, kept beside the
month's plan choice (design doc: "Guests"; decision 0074).

A guest is an ordinary customer on single entry, at the ordinary price. The
host's name is free text: nothing checks that they're a member, and they
aren't told. It's typed with the check-in that chooses single entry, on the
phone or at the desk, and counts for that choice's whole month. Changing it
later is ``app.core.guest_host_edits``.

Every function works inside the caller's transaction and never commits.
Nothing is logged here: the caller logs what staff do.
"""

import unicodedata
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.models import GuestHost, Plan, PlanChoice, StaffUser

# The ``guest_hosts`` CHECK holds the same number.
HOST_NAME_MAX_LENGTH = 60


class InvalidHostNameError(ValueError):
    """Empty, or over ``HOST_NAME_MAX_LENGTH`` characters."""


class HostNotAllowedError(ValueError):
    """Only a single entry has a host."""


def clean_host_name(name: str) -> str:
    """``name`` in its stored form: one line, single spaces, and without
    invisible characters (a phone keyboard may add direction marks, and the
    name goes into the report's files). Raises ``InvalidHostNameError``."""
    text = " ".join(unicodedata.normalize("NFC", name).split())
    visible = (c for c in text if not unicodedata.category(c).startswith("C"))
    clean = " ".join("".join(visible).split())
    if not 1 <= len(clean) <= HOST_NAME_MAX_LENGTH:
        raise InvalidHostNameError(
            f"a host's name is 1 to {HOST_NAME_MAX_LENGTH} characters"
        )
    return clean


def add_host(
    db: Session, choice: PlanChoice, name: str | None, *, by: StaffUser | None
) -> str | None:
    """Record ``name`` as ``choice``'s host from now on, or no host when it's
    ``None``: by staff member ``by``, or by the customer when that's
    ``None``. Returns the stored name.

    Raises ``HostNotAllowedError`` or ``InvalidHostNameError``."""
    if choice.plan is not Plan.SINGLE_ENTRY:
        raise HostNotAllowedError(f"plan choice {choice.id} isn't a single entry")
    clean = None if name is None else clean_host_name(name)
    db.add(
        GuestHost(
            plan_choice_id=choice.id,
            host_name=clean,
            staff_user_id=None if by is None else by.id,
        )
    )
    db.flush()
    return clean


def host_of(db: Session, choice: PlanChoice) -> str | None:
    """``choice``'s host now, or ``None``."""
    return hosts_of(db, [choice.id]).get(choice.id)


def hosts_of(db: Session, choice_ids: Iterable[int]) -> dict[int, str]:
    """The host now of each of these plan choices, by choice id; choices
    without one are left out. Only reads."""
    newest = (
        select(func.max(GuestHost.id))
        .where(GuestHost.plan_choice_id.in_(list(choice_ids)))
        .group_by(GuestHost.plan_choice_id)
    )
    rows = db.scalars(
        select(GuestHost).where(
            GuestHost.id.in_(newest), GuestHost.host_name.is_not(None)
        )
    )
    return {row.plan_choice_id: row.host_name for row in rows if row.host_name}
