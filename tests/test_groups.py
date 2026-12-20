"""Special groups: naming them, a customer's group and its history, and the
activity-log entries. Names and phone numbers are made up."""

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.customers import (
    CustomerInactiveError,
    add_customer,
    deactivate_customer,
)
from app.core.db import get_engine
from app.core.groups import (
    GroupNameTakenError,
    InvalidGroupNameError,
    add_group,
    group_of,
    list_groups,
    rename_group,
    set_group,
)
from app.core.models import (
    ActivityLogEntry,
    Customer,
    CustomerGroupChange,
    StaffUser,
)
from app.core.permissions import Role

FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


@pytest.fixture
def staff(db: Session) -> StaffUser:
    member = StaffUser(display_name="Dana", role=Role.MANAGER, pin_hash=FAKE_PIN_HASH)
    db.add(member)
    db.flush()
    return member


@pytest.fixture
def noa(db: Session, staff: StaffUser) -> Customer:
    return add_customer(
        db,
        first_name="Noa",
        last_name="Levi",
        phone="050-123 4567",
        date_of_birth=date(2001, 5, 17),
        by=staff,
    ).customer


def log(db: Session) -> list[tuple]:
    """Every entry about groups, as (action, target id, before, after)."""
    return [
        (
            entry.action,
            entry.target_id,
            entry.before_json and json.loads(entry.before_json),
            entry.after_json and json.loads(entry.after_json),
        )
        for entry in db.scalars(select(ActivityLogEntry).order_by(ActivityLogEntry.id))
        if "group" in entry.action
    ]


def changes(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(CustomerGroupChange)) or 0


def test_there_are_no_groups_to_start_with(db: Session) -> None:
    assert list_groups(db) == []


def test_groups_are_added_with_a_clean_name_and_listed_by_name(
    db: Session, staff: StaffUser
) -> None:
    students = add_group(db, "  Students  of   art ", by=staff)
    drivers = add_group(db, "Drivers", by=staff)

    assert [g.name for g in list_groups(db)] == ["Drivers", "Students of art"]
    assert log(db) == [
        ("group.add", students.id, None, {"name": "Students of art"}),
        ("group.add", drivers.id, None, {"name": "Drivers"}),
    ]


@pytest.mark.parametrize("name", ["", "   ", "x" * 51, "Dri\u200bvers"])
def test_a_bad_name_is_refused(db: Session, staff: StaffUser, name: str) -> None:
    with pytest.raises(InvalidGroupNameError):
        add_group(db, name, by=staff)
    assert list_groups(db) == []


def test_two_groups_cannot_share_a_name(db: Session, staff: StaffUser) -> None:
    add_group(db, "Drivers", by=staff)
    other = add_group(db, "Students", by=staff)

    with pytest.raises(GroupNameTakenError):
        add_group(db, " Drivers", by=staff)
    with pytest.raises(GroupNameTakenError):
        rename_group(db, other, "Drivers", by=staff)
    assert other.name == "Students"


def test_renaming_is_logged_and_the_same_name_is_not(
    db: Session, staff: StaffUser
) -> None:
    group = add_group(db, "Drivers", by=staff)

    rename_group(db, group, "Drivers ", by=staff)
    rename_group(db, group, "Bus drivers", by=staff)

    assert log(db)[1:] == [
        ("group.rename", group.id, {"name": "Drivers"}, {"name": "Bus drivers"})
    ]


def test_a_customer_has_the_newest_group_and_every_change_stays(
    db: Session, staff: StaffUser, noa: Customer
) -> None:
    drivers = add_group(db, "Drivers", by=staff)
    students = add_group(db, "Students", by=staff)
    assert group_of(db, noa) is None

    set_group(db, noa, drivers, by=staff)
    assert group_of(db, noa) is drivers
    set_group(db, noa, students, by=staff)
    assert group_of(db, noa) is students
    set_group(db, noa, None, by=staff)
    assert group_of(db, noa) is None

    assert changes(db) == 3
    assert log(db)[2:] == [
        ("customer.set_group", noa.id, {"group": None}, {"group": "Drivers"}),
        ("customer.set_group", noa.id, {"group": "Drivers"}, {"group": "Students"}),
        ("customer.set_group", noa.id, {"group": "Students"}, {"group": None}),
    ]


def test_setting_the_same_group_again_adds_nothing(
    db: Session, staff: StaffUser, noa: Customer
) -> None:
    drivers = add_group(db, "Drivers", by=staff)
    set_group(db, noa, None, by=staff)
    assert changes(db) == 0
    set_group(db, noa, drivers, by=staff)
    set_group(db, noa, drivers, by=staff)

    assert changes(db) == 1
    assert len(log(db)) == 2


def test_an_inactive_customers_group_cannot_change(
    db: Session, staff: StaffUser, noa: Customer
) -> None:
    drivers = add_group(db, "Drivers", by=staff)
    deactivate_customer(db, noa, by=staff)

    with pytest.raises(CustomerInactiveError):
        set_group(db, noa, drivers, by=staff)
    assert changes(db) == 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE customer_group_changes SET group_id = NULL",
        "DELETE FROM customer_group_changes",
    ],
)
def test_the_history_cannot_be_changed(
    db: Session, staff: StaffUser, noa: Customer, statement: str
) -> None:
    set_group(db, noa, add_group(db, "Drivers", by=staff), by=staff)
    db.commit()

    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text(statement))


def test_a_group_with_customers_cannot_be_deleted(
    db: Session, staff: StaffUser, noa: Customer
) -> None:
    set_group(db, noa, add_group(db, "Drivers", by=staff), by=staff)
    db.commit()

    with pytest.raises(IntegrityError):
        db.execute(text("DELETE FROM customer_groups"))
