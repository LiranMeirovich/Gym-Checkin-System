"""add checkin cancellations: a check-in made by mistake is cancelled by a
new row, never changed (requested change 7).

Revision ID: 0f4d07f7ad5e
Revises: a4a5fe7c79f3
Create Date: 2026-12-17 11:50:26.046648+00:00

A new, empty table; no existing rows are touched and nothing is rebuilt.

Autogenerate can't see triggers, so these are written by hand:

- ``checkin_cancellations``: two new triggers refuse UPDATE and DELETE
  (who cancelled a check-in stays on record).
- ``checkins_card_entries`` (on ``checkins``): counts only check-ins that
  weren't cancelled, so a cancelled entry comes back to the card.
- ``punch_card_partner_removals_before_use`` (on
  ``punch_card_partner_removals``): a partner whose every check-in on the
  card was cancelled hasn't used it, so the link can still be removed.
- ``checkins_same_customer_card``: unchanged, but dropped and created
  again after ``checkins_card_entries``. SQLite runs the newest BEFORE
  trigger first, so this keeps the order: a check-in on someone else's
  card is refused as that, not as a full card.

The two rewritten triggers now read ``checkin_cancellations``: a later
migration that rebuilds that table must drop them first and create them
again (SQLite checks every trigger when a rebuilt table is renamed into
place).

``downgrade()`` refuses while any cancellation exists: dropping them would
make those visits count again (single entry, card entries, reports).
Without any, it puts both triggers back and drops the table, a full undo.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "0f4d07f7ad5e"
down_revision: str | Sequence[str] | None = "a4a5fe7c79f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPEND_ONLY = {
    f"checkin_cancellations_no_{verb.lower()}": (
        f"CREATE TRIGGER checkin_cancellations_no_{verb.lower()}"
        f" BEFORE {verb} ON checkin_cancellations"
        " BEGIN SELECT RAISE(ABORT, 'checkin_cancellations is append-only'); END"
    )
    for verb in ("UPDATE", "DELETE")
}

# ``checkins_card_entries``: as it stands at 4877dd9d28d1, and counting
# only check-ins that weren't cancelled.
OLD_CARD_ENTRIES = (
    "CREATE TRIGGER checkins_card_entries BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND (SELECT count(*) FROM checkins"
    " WHERE punch_card_id = NEW.punch_card_id) >= 15"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: a punch card has 15 entries'); END"
)
NEW_CARD_ENTRIES = (
    "CREATE TRIGGER checkins_card_entries BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND (SELECT count(*) FROM checkins c"
    " WHERE c.punch_card_id = NEW.punch_card_id"
    " AND NOT EXISTS (SELECT 1 FROM checkin_cancellations x"
    " WHERE x.checkin_id = c.id)) >= 15"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: a punch card has 15 entries'); END"
)

# ``punch_card_partner_removals_before_use``: as it stands at 856e9a06e70d,
# and ignoring cancelled check-ins.
OLD_REMOVALS_BEFORE_USE = (
    "CREATE TRIGGER punch_card_partner_removals_before_use"
    " BEFORE INSERT ON punch_card_partner_removals"
    " WHEN EXISTS (SELECT 1 FROM punch_card_partners p"
    " JOIN checkins c ON c.punch_card_id = p.punch_card_id"
    " AND c.customer_id = p.customer_id"
    " WHERE p.id = NEW.partner_id)"
    " BEGIN SELECT RAISE(ABORT,"
    " 'punch_card_partner_removals: the partner has used the card'); END"
)
NEW_REMOVALS_BEFORE_USE = (
    "CREATE TRIGGER punch_card_partner_removals_before_use"
    " BEFORE INSERT ON punch_card_partner_removals"
    " WHEN EXISTS (SELECT 1 FROM punch_card_partners p"
    " JOIN checkins c ON c.punch_card_id = p.punch_card_id"
    " AND c.customer_id = p.customer_id"
    " WHERE p.id = NEW.partner_id"
    " AND NOT EXISTS (SELECT 1 FROM checkin_cancellations x"
    " WHERE x.checkin_id = c.id))"
    " BEGIN SELECT RAISE(ABORT,"
    " 'punch_card_partner_removals: the partner has used the card'); END"
)


# ``checkins_same_customer_card``, unchanged since 856e9a06e70d.
SAME_CUSTOMER_CARD = (
    "CREATE TRIGGER checkins_same_customer_card BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND (SELECT customer_id FROM punch_cards"
    " WHERE id = NEW.punch_card_id) IS NOT NEW.customer_id"
    " AND NOT EXISTS (SELECT 1 FROM punch_card_partners p"
    " WHERE p.punch_card_id = NEW.punch_card_id"
    " AND p.customer_id = NEW.customer_id"
    " AND NOT EXISTS (SELECT 1 FROM punch_card_partner_removals r"
    " WHERE r.partner_id = p.id))"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: a check-in uses its customer''s own or shared punch card');"
    " END"
)


def _replace_card_entries(statement: str) -> None:
    """Put ``statement`` in place of ``checkins_card_entries``, then create
    ``checkins_same_customer_card`` again so it still runs first."""
    op.execute("DROP TRIGGER checkins_card_entries")
    op.execute(statement)
    op.execute("DROP TRIGGER checkins_same_customer_card")
    op.execute(SAME_CUSTOMER_CARD)


def upgrade() -> None:
    op.create_table(
        "checkin_cancellations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("checkin_id", sa.Integer(), nullable=False),
        sa.Column("staff_user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["checkin_id"],
            ["checkins.id"],
            name=op.f("fk_checkin_cancellations_checkin_id_checkins"),
        ),
        sa.ForeignKeyConstraint(
            ["staff_user_id"],
            ["staff_users.id"],
            name=op.f("fk_checkin_cancellations_staff_user_id_staff_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_checkin_cancellations")),
        sa.UniqueConstraint(
            "checkin_id", name=op.f("uq_checkin_cancellations_checkin_id")
        ),
    )
    for statement in APPEND_ONLY.values():
        op.execute(statement)
    _replace_card_entries(NEW_CARD_ENTRIES)
    op.execute("DROP TRIGGER punch_card_partner_removals_before_use")
    op.execute(NEW_REMOVALS_BEFORE_USE)


def downgrade() -> None:
    cancellations = (
        op.get_bind()
        .exec_driver_sql("SELECT count(*) FROM checkin_cancellations")
        .scalar()
    )
    if cancellations:
        raise RuntimeError(
            f"can't remove check-in cancellations: {cancellations} exist, and"
            " the downgrade would make those visits count again"
            " (requested change 7)"
        )
    op.execute("DROP TRIGGER punch_card_partner_removals_before_use")
    op.execute(OLD_REMOVALS_BEFORE_USE)
    _replace_card_entries(OLD_CARD_ENTRIES)
    for name in APPEND_ONLY:
        op.execute(f"DROP TRIGGER {name}")
    op.drop_table("checkin_cancellations")
