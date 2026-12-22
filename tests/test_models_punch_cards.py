"""The punch_cards table model, and check-ins charged to a card: types, the
checks the database itself enforces, that cards can't be changed or
deleted, the two check-in triggers (the buyer or the card's partner, at
most ``CARD_ENTRIES``), and the partner tables' own triggers (decision
0057). Names and amounts are made up."""

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.models import CARD_ENTRIES, CheckIn, ChosenBy, PunchCard
from app.core.months import Month

FAKE_PIN_HASH = "$argon2id$v=19$m=65536,t=3,p=4$fake"

# A card staff entered from a paper one with 6 entries left.
PAPER: dict[str, object] = {
    "price_agorot": 0,
    "bought_by": "staff",
    "staff_user_id": 1,
    "entries": 6,
    "from_paper": 1,
}


@pytest.fixture
def db(migrated_db: Path) -> Iterator[Session]:
    with Session(get_engine()) as db_session:
        for phone in ("+972501234567", "+972507654321", "+972521112233"):
            db_session.execute(
                text(
                    "INSERT INTO customers (first_name, last_name, phone,"
                    " date_of_birth, notes, created_at, active) VALUES"
                    " ('Dana', 'Levi', :phone, '1990-05-01', '',"
                    " '2026-10-30 09:00:00.000000', 1)"
                ),
                {"phone": phone},
            )
        db_session.execute(
            text(
                "INSERT INTO staff_users (display_name, role, pin_hash,"
                " failed_attempts, active, created_at) VALUES ('Noa', 'manager',"
                " :hash, 0, 1, '2026-10-30 09:00:00.000000')"
            ),
            {"hash": FAKE_PIN_HASH},
        )
        db_session.commit()
        yield db_session


def insert_card(db: Session, **values: object) -> int:
    """Insert a card with plain SQL, past the model's own types. Customer
    1's, bought by them in November 2026, by default. Returns its id."""
    row = {
        "customer_id": 1,
        "price_agorot": 50000,
        "bought_month": "2026-11",
        "expires_on": "2027-02-01",
        "bought_at": "2026-11-05 09:00:00.000000",
        "bought_by": "customer",
        "staff_user_id": None,
        "entries": 15,
        "from_paper": 0,
        **values,
    }
    return db.execute(
        text(
            "INSERT INTO punch_cards (customer_id, price_agorot, bought_month,"
            " expires_on, bought_at, bought_by, staff_user_id, entries,"
            " from_paper) VALUES"
            " (:customer_id, :price_agorot, :bought_month, :expires_on,"
            " :bought_at, :bought_by, :staff_user_id, :entries,"
            " :from_paper) RETURNING id"
        ),
        row,
    ).scalar_one()


def insert_checkin(db: Session, card_id: int | None, customer_id: int = 1) -> int:
    """A manual check-in by staff member 1, charged to ``card_id``. Returns
    its id."""
    return db.execute(
        text(
            "INSERT INTO checkins (customer_id, checked_in_at, method,"
            " staff_user_id, punch_card_id) VALUES (:customer_id,"
            " '2026-11-05 09:00:00.000000', 'manual', 1, :card_id) RETURNING id"
        ),
        {"customer_id": customer_id, "card_id": card_id},
    ).scalar_one()


def cancel_checkin(db: Session, checkin_id: int) -> None:
    """Staff member 1 cancels the check-in (requested change 7)."""
    db.execute(
        text(
            "INSERT INTO checkin_cancellations (checkin_id, staff_user_id,"
            " created_at) VALUES (:id, 1, '2026-11-05 10:00:00.000000')"
        ),
        {"id": checkin_id},
    )


def test_a_row_reads_back_with_its_types_and_timestamp(db: Session) -> None:
    db.add(
        PunchCard(
            customer_id=1,
            price_agorot=50000,
            bought_month=Month(2026, 11),
            expires_on=date(2027, 2, 1),
            bought_by=ChosenBy.STAFF,
            staff_user_id=1,
        )
    )
    db.commit()
    db.expire_all()

    row = db.query(PunchCard).one()
    assert row.bought_month == Month(2026, 11)
    assert row.expires_on == date(2027, 2, 1)
    assert row.bought_by is ChosenBy.STAFF
    assert row.staff is not None and row.staff.id == 1
    assert row.bought_at.tzinfo is not None


@pytest.mark.parametrize(
    "good",
    [
        {},
        {"bought_by": "staff", "staff_user_id": 1},
        {"price_agorot": 0},
        PAPER,
        {**PAPER, "entries": 1},
        {**PAPER, "entries": 15},
        # December's card runs to the end of February (decision 0059).
        {"bought_month": "2026-12", "expires_on": "2027-03-01"},
    ],
)
def test_the_database_accepts_good_rows(db: Session, good: dict[str, object]) -> None:
    insert_card(db, **good)
    db.commit()


@pytest.mark.parametrize(
    "bad",
    [
        # Expiry is the 1st of the third month after, nothing else.
        {"expires_on": "2027-01-31"},
        {"expires_on": "2027-02-02"},
        {"expires_on": "2026-12-01"},
        # The old terms (decisions 0042, 0043): the month after next.
        {"expires_on": "2027-01-01"},
        {"expires_on": None},
        {"bought_month": "2026-13"},
        {"bought_month": "2026-11-01"},
        {"price_agorot": -1},
        {"price_agorot": 100.5},
        # Who bought it and the staff member named must agree.
        {"bought_by": "staff"},
        {"staff_user_id": 1},
        {"bought_by": "desk"},
        {"customer_id": 99},
        # A bought card has 15 entries; a paper one 1 to 15, free, by staff.
        {"entries": 6},
        {"entries": 16},
        {**PAPER, "entries": 0},
        {**PAPER, "entries": 16},
        {**PAPER, "entries": 2.5},
        {**PAPER, "entries": None},
        {**PAPER, "price_agorot": 100},
        {**PAPER, "bought_by": "customer", "staff_user_id": None},
        {"customer_id": None},
    ],
)
def test_the_database_refuses_bad_rows(db: Session, bad: dict[str, object]) -> None:
    with pytest.raises(IntegrityError):
        insert_card(db, **bad)


def test_cards_cannot_be_updated_or_deleted(db: Session) -> None:
    card_id = insert_card(db)
    db.commit()

    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(
            text("UPDATE punch_cards SET price_agorot = 0 WHERE id = :id"),
            {"id": card_id},
        )
    db.rollback()
    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text("DELETE FROM punch_cards WHERE id = :id"), {"id": card_id})
    db.rollback()
    assert db.query(PunchCard).count() == 1


def test_a_card_has_at_most_its_entries(db: Session) -> None:
    card_id = insert_card(db)
    for _ in range(CARD_ENTRIES):
        insert_checkin(db, card_id)
    db.commit()

    assert CARD_ENTRIES == 15  # decision 0059
    with pytest.raises(IntegrityError, match="no entries left"):
        insert_checkin(db, card_id)
    db.rollback()
    # Check-ins not charged to the card are unaffected.
    insert_checkin(db, None)
    db.commit()
    assert db.query(CheckIn).filter_by(punch_card_id=card_id).count() == CARD_ENTRIES


def test_a_cancelled_check_in_gives_its_entry_back(db: Session) -> None:
    card_id = insert_card(db)
    first = insert_checkin(db, card_id)
    for _ in range(CARD_ENTRIES - 1):
        insert_checkin(db, card_id)
    db.commit()

    cancel_checkin(db, first)
    # The 15 entries are 14 used and one free again.
    insert_checkin(db, card_id)
    db.commit()
    with pytest.raises(IntegrityError, match="no entries left"):
        insert_checkin(db, card_id)


def test_a_paper_card_has_only_the_entries_it_had_left(db: Session) -> None:
    card_id = insert_card(db, **PAPER)
    for _ in range(6):
        insert_checkin(db, card_id)
    db.commit()
    with pytest.raises(IntegrityError, match="no entries left"):
        insert_checkin(db, card_id)


def cancel_card(db: Session, card_id: int) -> None:
    db.execute(
        text(
            "INSERT INTO punch_card_cancellations (punch_card_id, staff_user_id,"
            " created_at) VALUES (:id, 1, '2026-11-05 10:00:00.000000')"
        ),
        {"id": card_id},
    )


def test_a_cancelled_card_takes_no_more_check_ins(db: Session) -> None:
    card_id = insert_card(db, **PAPER)
    insert_checkin(db, card_id)
    cancel_card(db, card_id)
    db.commit()

    with pytest.raises(IntegrityError, match="card was cancelled"):
        insert_checkin(db, card_id)
    db.rollback()
    with pytest.raises(IntegrityError):
        cancel_card(db, card_id)


def test_a_bought_card_cannot_be_cancelled(db: Session) -> None:
    card_id = insert_card(db)
    with pytest.raises(IntegrityError, match="only a card entered from paper"):
        cancel_card(db, card_id)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE punch_card_cancellations SET staff_user_id = 1",
        "DELETE FROM punch_card_cancellations",
    ],
)
def test_card_cancellations_cannot_be_updated_or_deleted(
    db: Session, statement: str
) -> None:
    cancel_card(db, insert_card(db, **PAPER))
    db.commit()
    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text(statement))


def test_the_entries_trigger_counts_per_card(db: Session) -> None:
    full = insert_card(db)
    for _ in range(CARD_ENTRIES):
        insert_checkin(db, full)
    other = insert_card(db, customer_id=2)
    insert_checkin(db, other, customer_id=2)
    db.commit()


def test_a_check_in_uses_its_customers_own_or_shared_card(db: Session) -> None:
    card_id = insert_card(db)
    with pytest.raises(IntegrityError, match="own or shared punch card"):
        insert_checkin(db, card_id, customer_id=2)


def link_partner(db: Session, card_id: int, customer_id: int = 2) -> int:
    """Staff member 1 links ``customer_id`` to the card. Returns the link's
    id."""
    return db.execute(
        text(
            "INSERT INTO punch_card_partners (punch_card_id, customer_id,"
            " staff_user_id, created_at) VALUES (:card_id, :customer_id, 1,"
            " '2026-11-06 09:00:00.000000') RETURNING id"
        ),
        {"card_id": card_id, "customer_id": customer_id},
    ).scalar_one()


def remove_partner(db: Session, link_id: int) -> None:
    db.execute(
        text(
            "INSERT INTO punch_card_partner_removals (partner_id, staff_user_id,"
            " created_at) VALUES (:link_id, 1, '2026-11-06 10:00:00.000000')"
        ),
        {"link_id": link_id},
    )


def test_the_partner_may_use_the_card_and_shares_its_entries(db: Session) -> None:
    card_id = insert_card(db)
    link_partner(db, card_id)
    for _ in range(CARD_ENTRIES - 1):
        insert_checkin(db, card_id)
    insert_checkin(db, card_id, customer_id=2)
    db.commit()

    with pytest.raises(IntegrityError, match="no entries left"):
        insert_checkin(db, card_id, customer_id=2)
    db.rollback()
    # Someone else still can't.
    with pytest.raises(IntegrityError, match="own or shared punch card"):
        insert_checkin(db, card_id, customer_id=3)


def test_a_removed_partner_may_not_use_the_card(db: Session) -> None:
    card_id = insert_card(db)
    remove_partner(db, link_partner(db, card_id))
    with pytest.raises(IntegrityError, match="own or shared punch card"):
        insert_checkin(db, card_id, customer_id=2)


def test_the_buyer_is_not_their_own_partner(db: Session) -> None:
    card_id = insert_card(db)
    with pytest.raises(IntegrityError, match="not their own partner"):
        link_partner(db, card_id, customer_id=1)


def test_a_card_has_one_partner_at_a_time(db: Session) -> None:
    card_id = insert_card(db)
    db.commit()
    link_partner(db, card_id)
    with pytest.raises(IntegrityError, match="one partner at a time"):
        link_partner(db, card_id, customer_id=3)
    db.rollback()

    # Once removed, another may be linked; the removed link stays on record.
    first = link_partner(db, card_id)
    remove_partner(db, first)
    link_partner(db, card_id, customer_id=3)
    db.commit()
    # Another card's partner is unaffected.
    other = insert_card(db, customer_id=3)
    link_partner(db, other)
    db.commit()


def test_a_partner_who_used_the_card_cannot_be_removed(db: Session) -> None:
    card_id = insert_card(db)
    db.commit()
    link_id = link_partner(db, card_id)
    # The buyer's own check-ins don't count.
    insert_checkin(db, card_id)
    remove_partner(db, link_id)
    db.rollback()

    link_id = link_partner(db, card_id)
    insert_checkin(db, card_id, customer_id=2)
    with pytest.raises(IntegrityError, match="partner has used the card"):
        remove_partner(db, link_id)


def test_a_partner_whose_check_ins_were_cancelled_can_be_removed(
    db: Session,
) -> None:
    card_id = insert_card(db)
    link_id = link_partner(db, card_id)
    cancel_checkin(db, insert_checkin(db, card_id, customer_id=2))
    db.commit()

    remove_partner(db, link_id)
    db.commit()

    # One check-in left standing is enough to fix the link.
    link_id = link_partner(db, card_id, customer_id=3)
    cancel_checkin(db, insert_checkin(db, card_id, customer_id=3))
    insert_checkin(db, card_id, customer_id=3)
    with pytest.raises(IntegrityError, match="partner has used the card"):
        remove_partner(db, link_id)


def test_a_link_is_removed_at_most_once(db: Session) -> None:
    card_id = insert_card(db)
    link_id = link_partner(db, card_id)
    remove_partner(db, link_id)
    with pytest.raises(IntegrityError):
        remove_partner(db, link_id)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE punch_card_partners SET customer_id = 3",
        "DELETE FROM punch_card_partners",
        "UPDATE punch_card_partner_removals SET staff_user_id = 1",
        "DELETE FROM punch_card_partner_removals",
    ],
)
def test_partner_rows_cannot_be_updated_or_deleted(db: Session, statement: str) -> None:
    remove_partner(db, link_partner(db, insert_card(db)))
    db.commit()
    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text(statement))


def test_a_check_in_names_a_real_card(db: Session) -> None:
    with pytest.raises(IntegrityError):
        insert_checkin(db, 99)


def test_the_triggers_exist_at_head(db: Session) -> None:
    triggers = db.scalars(
        text(
            "SELECT name FROM sqlite_master"
            " WHERE type = 'trigger' AND tbl_name = 'punch_cards'"
        )
    ).all()
    assert sorted(triggers) == ["punch_cards_no_delete", "punch_cards_no_update"]
