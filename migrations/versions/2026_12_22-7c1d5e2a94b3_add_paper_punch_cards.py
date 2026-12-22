"""add paper punch cards: a card says how many entries it has, and one
entered from paper can be cancelled (requested change 8).

Revision ID: 7c1d5e2a94b3
Revises: 2e86be830c76
Create Date: 2026-12-22 09:00:00.000000+00:00

- ``punch_cards`` is rebuilt with ``entries`` and ``from_paper``. Every
  existing card keeps its id and values and gets 15 entries, not from
  paper: the terms it was sold on. CHECKs keep a bought card at 15, and a
  paper card free and entered by staff.
- ``punch_card_cancellations``: a new, empty, append-only table. A trigger
  refuses cancelling a card that isn't from paper.
- ``checkins_card_entries`` (on ``checkins``) reads the card's own
  ``entries`` instead of the number 15.
- ``checkins_card_not_cancelled`` (on ``checkins``, new) refuses a check-in
  on a cancelled card.

Three triggers on other tables read ``punch_cards``, so they're dropped
around the rebuild and created again (SQLite checks every trigger when the
rebuilt table is renamed into place). ``checkins_same_customer_card`` is
created last: SQLite runs the newest BEFORE trigger first, so a check-in on
someone else's card is refused as that. A later migration that rebuilds
``punch_cards`` or ``punch_card_cancellations`` must do the same with the
triggers that read them.

``downgrade()`` refuses while any paper card exists: without the columns it
would read as a 15-entry card. Without any, it's a full undo.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "7c1d5e2a94b3"
down_revision: str | Sequence[str] | None = "2e86be830c76"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Reflect only the rebuilt table, not the tables its foreign keys name:
# SQLite can't reflect staff_users' expression index and warns on every run.
REFLECT = {"resolve_fks": False}


def _append_only(table: str) -> dict[str, str]:
    return {
        f"{table}_no_{verb.lower()}": (
            f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table}"
            f" BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
        )
        for verb in ("UPDATE", "DELETE")
    }


PUNCH_CARDS_TRIGGERS = _append_only("punch_cards")

# ``punch_card_partners_not_the_buyer``, unchanged since 856e9a06e70d.
NOT_THE_BUYER = (
    "CREATE TRIGGER punch_card_partners_not_the_buyer"
    " BEFORE INSERT ON punch_card_partners"
    " WHEN (SELECT customer_id FROM punch_cards"
    " WHERE id = NEW.punch_card_id) IS NEW.customer_id"
    " BEGIN SELECT RAISE(ABORT,"
    " 'punch_card_partners: the buyer is not their own partner'); END"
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

# ``checkins_card_entries``: as it stands at 0f4d07f7ad5e, and reading the
# card's own number of entries.
OLD_CARD_ENTRIES = (
    "CREATE TRIGGER checkins_card_entries BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND (SELECT count(*) FROM checkins c"
    " WHERE c.punch_card_id = NEW.punch_card_id"
    " AND NOT EXISTS (SELECT 1 FROM checkin_cancellations x"
    " WHERE x.checkin_id = c.id)) >= 15"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: a punch card has 15 entries'); END"
)
NEW_CARD_ENTRIES = (
    "CREATE TRIGGER checkins_card_entries BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND (SELECT count(*) FROM checkins c"
    " WHERE c.punch_card_id = NEW.punch_card_id"
    " AND NOT EXISTS (SELECT 1 FROM checkin_cancellations x"
    " WHERE x.checkin_id = c.id))"
    " >= (SELECT entries FROM punch_cards WHERE id = NEW.punch_card_id)"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: the punch card has no entries left'); END"
)

CARD_NOT_CANCELLED = (
    "CREATE TRIGGER checkins_card_not_cancelled BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND EXISTS (SELECT 1 FROM punch_card_cancellations x"
    " WHERE x.punch_card_id = NEW.punch_card_id)"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: the punch card was cancelled'); END"
)

CANCELLATIONS_TRIGGERS = {
    **_append_only("punch_card_cancellations"),
    "punch_card_cancellations_paper_only": (
        "CREATE TRIGGER punch_card_cancellations_paper_only"
        " BEFORE INSERT ON punch_card_cancellations"
        " WHEN EXISTS (SELECT 1 FROM punch_cards"
        " WHERE id = NEW.punch_card_id AND NOT from_paper)"
        " BEGIN SELECT RAISE(ABORT,"
        " 'punch_card_cancellations: only a card entered from paper'); END"
    ),
}

CHECKS = {
    "entries_from_1_to_15": "typeof(entries) = 'integer' AND entries BETWEEN 1 AND 15",
    "bought_card_is_full": "from_paper OR entries = 15",
    "paper_card_is_free_and_by_staff": (
        "NOT from_paper OR (price_agorot = 0 AND bought_by = 'staff')"
    ),
}


def _drop_triggers_reading_cards() -> None:
    for name in (
        "checkins_card_entries",
        "checkins_same_customer_card",
        "punch_card_partners_not_the_buyer",
        *PUNCH_CARDS_TRIGGERS,
    ):
        op.execute(f"DROP TRIGGER {name}")


def upgrade() -> None:
    _drop_triggers_reading_cards()
    with op.batch_alter_table(
        "punch_cards", schema=None, reflect_kwargs=REFLECT
    ) as batch_op:
        # The defaults only fill the existing rows; the app always says.
        batch_op.add_column(
            sa.Column("entries", sa.Integer(), nullable=False, server_default="15")
        )
        batch_op.add_column(
            sa.Column(
                "from_paper",
                sa.Boolean(create_constraint=True, name="from_paper"),
                nullable=False,
                server_default=sa.false(),
            )
        )
        for name, rule in CHECKS.items():
            batch_op.create_check_constraint(batch_op.f(f"ck_punch_cards_{name}"), rule)
    with op.batch_alter_table(
        "punch_cards", schema=None, reflect_kwargs=REFLECT
    ) as batch_op:
        batch_op.alter_column("entries", server_default=None)
        batch_op.alter_column("from_paper", server_default=None)

    op.create_table(
        "punch_card_cancellations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("punch_card_id", sa.Integer(), nullable=False),
        sa.Column("staff_user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["punch_card_id"],
            ["punch_cards.id"],
            name=op.f("fk_punch_card_cancellations_punch_card_id_punch_cards"),
        ),
        sa.ForeignKeyConstraint(
            ["staff_user_id"],
            ["staff_users.id"],
            name=op.f("fk_punch_card_cancellations_staff_user_id_staff_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_punch_card_cancellations")),
        sa.UniqueConstraint(
            "punch_card_id", name=op.f("uq_punch_card_cancellations_punch_card_id")
        ),
    )
    for statement in (
        *PUNCH_CARDS_TRIGGERS.values(),
        NOT_THE_BUYER,
        *CANCELLATIONS_TRIGGERS.values(),
        NEW_CARD_ENTRIES,
        CARD_NOT_CANCELLED,
        SAME_CUSTOMER_CARD,
    ):
        op.execute(statement)


def downgrade() -> None:
    cards = (
        op.get_bind()
        .exec_driver_sql("SELECT count(*) FROM punch_cards WHERE from_paper")
        .scalar()
    )
    if cards:
        raise RuntimeError(
            f"can't remove paper punch cards: {cards} exist, and the downgrade"
            " would turn them into 15-entry cards"
        )
    op.execute("DROP TRIGGER checkins_card_not_cancelled")
    for name in CANCELLATIONS_TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.drop_table("punch_card_cancellations")
    _drop_triggers_reading_cards()
    with op.batch_alter_table(
        "punch_cards", schema=None, reflect_kwargs=REFLECT
    ) as batch_op:
        for name in (*CHECKS, "from_paper"):
            batch_op.drop_constraint(
                batch_op.f(f"ck_punch_cards_{name}"), type_="check"
            )
        batch_op.drop_column("from_paper")
        batch_op.drop_column("entries")
    for statement in (
        *PUNCH_CARDS_TRIGGERS.values(),
        NOT_THE_BUYER,
        OLD_CARD_ENTRIES,
        SAME_CUSTOMER_CARD,
    ):
        op.execute(statement)
