"""Special groups: naming them, and which one a customer is in (design doc:
"Special groups").

Groups are the gym's own data: the manager adds and renames them, and none
ship with the system. A group is never deleted. A customer is in at most one
group; a change of group is a new ``customer_group_changes`` row, never an
update, so a past month can still tell who was in a group then.

Every function works inside the caller's transaction and never commits.
Every change is written to the activity log in the same transaction, with
``by`` as the actor; a change that changes nothing writes nothing. Whether
``by`` may make it is the route's check (``require_permission``), not this
module's.
"""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.activity_log import Action, Target, record
from app.core.customers import CustomerInactiveError, clean_name
from app.core.models import Customer, CustomerGroup, CustomerGroupChange, StaffUser


class InvalidGroupNameError(ValueError):
    """Not a name: empty, over 50 characters, or with invisible ones."""


class GroupNameTakenError(ValueError):
    """Another group has this name."""


def list_groups(db: Session) -> list[CustomerGroup]:
    """Every group, by name."""
    return list(
        db.scalars(select(CustomerGroup).order_by(CustomerGroup.name, CustomerGroup.id))
    )


def add_group(db: Session, name: str, *, by: StaffUser) -> CustomerGroup:
    """Raises ``InvalidGroupNameError`` or ``GroupNameTakenError``."""
    group = CustomerGroup(name=_free_name(db, name))
    db.add(group)
    db.flush()
    record(
        db,
        by,
        Action.GROUP_ADD,
        Target.CUSTOMER_GROUP,
        group.id,
        after={"name": group.name},
    )
    return group


def rename_group(
    db: Session, group: CustomerGroup, name: str, *, by: StaffUser
) -> None:
    """Raises ``InvalidGroupNameError`` or ``GroupNameTakenError``."""
    new = _free_name(db, name, besides=group)
    old = group.name
    if new == old:
        return
    group.name = new
    db.flush()
    record(
        db,
        by,
        Action.GROUP_RENAME,
        Target.CUSTOMER_GROUP,
        group.id,
        before={"name": old},
        after={"name": new},
    )


def group_of(db: Session, customer: Customer) -> CustomerGroup | None:
    """The group ``customer`` is in now, or ``None``."""
    change = db.scalar(
        select(CustomerGroupChange)
        .where(CustomerGroupChange.customer_id == customer.id)
        .order_by(CustomerGroupChange.id.desc())
        .limit(1)
    )
    return None if change is None else change.group


def in_a_group(db: Session, customer: Customer) -> bool:
    """Whether ``customer`` is in any special group now: then they pay the
    groups' prices, and have no single entry."""
    return group_of(db, customer) is not None


def group_names_at(db: Session, moment: datetime) -> dict[int, str]:
    """The name of the group each customer was in just before ``moment``, by
    customer id; customers in none are left out. The names are today's: a
    rename isn't kept as history."""
    newest = (
        select(func.max(CustomerGroupChange.id))
        .where(CustomerGroupChange.created_at < moment)
        .group_by(CustomerGroupChange.customer_id)
    )
    rows = db.execute(
        select(CustomerGroupChange.customer_id, CustomerGroup.name)
        .join(CustomerGroup, CustomerGroup.id == CustomerGroupChange.group_id)
        .where(CustomerGroupChange.id.in_(newest))
    ).all()
    return {customer_id: name for customer_id, name in rows}


def set_group(
    db: Session, customer: Customer, group: CustomerGroup | None, *, by: StaffUser
) -> None:
    """Put ``customer`` in ``group`` from now on, in place of any other, or
    in none. Raises ``CustomerInactiveError``.

    A plan or punch card they already have keeps the price it was made
    with."""
    if not customer.active:
        raise CustomerInactiveError("reactivate the customer first")
    old = group_of(db, customer)
    if old is group:
        return
    db.add(
        CustomerGroupChange(
            customer_id=customer.id,
            group_id=None if group is None else group.id,
            staff_user_id=by.id,
        )
    )
    db.flush()
    record(
        db,
        by,
        Action.CUSTOMER_SET_GROUP,
        Target.CUSTOMER,
        customer.id,
        before={"group": None if old is None else old.name},
        after={"group": None if group is None else group.name},
    )


def _free_name(db: Session, name: str, *, besides: CustomerGroup | None = None) -> str:
    """``name`` in its stored form, if no group but ``besides`` has it."""
    try:
        clean = clean_name(name)
    except ValueError as error:
        raise InvalidGroupNameError(str(error)) from error
    owner = db.scalar(select(CustomerGroup).where(CustomerGroup.name == clean))
    if owner is not None and owner is not besides:
        raise GroupNameTakenError("another group has this name")
    return clean
