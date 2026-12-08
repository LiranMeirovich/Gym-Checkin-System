"""punch cards have 15 entries for three months (decision 0059).

Revision ID: 4877dd9d28d1
Revises: 367f6f49463b
Create Date: 2026-12-08 10:37:09.857538+00:00

The gym changed the card's terms: 15 entries instead of 20, valid through
the end of month X+2 for a card bought in month X (it was X+1).

- ``punch_cards``: the expiry CHECK becomes the 1st of month X+3
  (``+3 months``), renamed ``expires_after_two_more_months``. The table is
  rebuilt (batch mode); its two append-only triggers are dropped first and
  created again unchanged.
- ``checkins``: the ``checkins_card_entries`` trigger refuses a 16th
  check-in on a card instead of a 21st. Only the trigger changes; the
  table isn't rebuilt. ``checkins_same_customer_card`` names
  ``punch_cards`` too, so it's dropped around the rebuild and created
  again unchanged (SQLite checks every trigger when the rebuilt table is
  renamed into place).

An existing card would break the new CHECK, and its terms were sold as
they were. The system isn't live yet, so rather than rewrite history the
upgrade refuses to run while any card exists; such a database (dev, demo,
the test server) is recreated instead. ``downgrade()`` puts the old terms
back, and refuses for the same reason while any card exists.
"""

from collections.abc import Sequence

from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "4877dd9d28d1"
down_revision: str | Sequence[str] | None = "367f6f49463b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Reflect only the rebuilt table, not the tables its foreign keys name:
# SQLite can't reflect staff_users' expression index and warns on every run.
REFLECT = {"resolve_fks": False}

# punch_cards' triggers as they stand at 8e3f21ab05b0, unchanged.
PUNCH_CARDS_TRIGGERS = {
    "punch_cards_no_update": (
        "CREATE TRIGGER punch_cards_no_update BEFORE UPDATE ON punch_cards"
        " BEGIN SELECT RAISE(ABORT, 'punch_cards is append-only'); END"
    ),
    "punch_cards_no_delete": (
        "CREATE TRIGGER punch_cards_no_delete BEFORE DELETE ON punch_cards"
        " BEGIN SELECT RAISE(ABORT, 'punch_cards is append-only'); END"
    ),
}

# checkins' trigger naming punch_cards, as it stands at 8e3f21ab05b0.
SAME_CUSTOMER_CARD = (
    "CREATE TRIGGER checkins_same_customer_card BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND (SELECT customer_id FROM punch_cards"
    " WHERE id = NEW.punch_card_id) IS NOT NEW.customer_id"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: a check-in uses the same customer''s punch card'); END"
)


# The ``checkins_card_entries`` trigger: as it stands at 8e3f21ab05b0 (20
# entries), and with 15.
OLD_CARD_ENTRIES = (
    "CREATE TRIGGER checkins_card_entries BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND (SELECT count(*) FROM checkins"
    " WHERE punch_card_id = NEW.punch_card_id) >= 20"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: a punch card has 20 entries'); END"
)
NEW_CARD_ENTRIES = (
    "CREATE TRIGGER checkins_card_entries BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND (SELECT count(*) FROM checkins"
    " WHERE punch_card_id = NEW.punch_card_id) >= 15"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: a punch card has 15 entries'); END"
)

# The expiry CHECK's name and how far after the month bought it expires.
OLD_EXPIRY = ("expires_after_next_month", "+2 months")
NEW_EXPIRY = ("expires_after_two_more_months", "+3 months")


def _refuse_cards(direction: str) -> None:
    cards = op.get_bind().exec_driver_sql("SELECT count(*) FROM punch_cards").scalar()
    if cards:
        raise RuntimeError(
            f"can't {direction} the punch card terms: {cards} card(s) exist,"
            " sold on the other terms. Recreate this database instead"
            " (decision 0059)"
        )


def _set_terms(old: tuple[str, str], new: tuple[str, str], card_entries: str) -> None:
    for name in ("checkins_card_entries", "checkins_same_customer_card"):
        op.execute(f"DROP TRIGGER {name}")
    for name in PUNCH_CARDS_TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")

    with op.batch_alter_table(
        "punch_cards", schema=None, reflect_kwargs=REFLECT
    ) as batch_op:
        batch_op.drop_constraint(batch_op.f(f"ck_punch_cards_{old[0]}"), type_="check")
        batch_op.create_check_constraint(
            batch_op.f(f"ck_punch_cards_{new[0]}"),
            f"expires_on IS date(bought_month || '-01', '{new[1]}')",
        )

    for statement in PUNCH_CARDS_TRIGGERS.values():
        op.execute(statement)
    op.execute(SAME_CUSTOMER_CARD)
    op.execute(card_entries)


def upgrade() -> None:
    _refuse_cards("change")
    _set_terms(OLD_EXPIRY, NEW_EXPIRY, NEW_CARD_ENTRIES)


def downgrade() -> None:
    _refuse_cards("undo")
    _set_terms(NEW_EXPIRY, OLD_EXPIRY, OLD_CARD_ENTRIES)
