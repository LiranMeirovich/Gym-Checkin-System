"""add punch card partners (decision 0057).

Revision ID: 856e9a06e70d
Revises: 4877dd9d28d1
Create Date: 2026-12-08 11:27:18.297000+00:00

A punch card can be shared with one partner, linked by staff at the desk.

- ``punch_card_partners``: one row per link (card, partner, who, when).
  Triggers refuse the card's own buyer as partner, and a second link while
  the card has one that isn't removed.
- ``punch_card_partner_removals``: a link removed by mistake, at most once
  per link (unique). A trigger refuses it once the partner has checked in
  on the card: from then on the link is fixed.
- Both tables are append-only (triggers refuse UPDATE and DELETE).
- ``checkins_same_customer_card`` is dropped and created again so a
  check-in may also use a card whose current partner is its customer.
  ``checkins`` itself isn't rebuilt.

No existing row changes and nothing is rebuilt. ``downgrade()`` drops both
tables and puts the old check-in trigger back; it refuses while any link
exists, since it would lose them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "856e9a06e70d"
down_revision: str | Sequence[str] | None = "4877dd9d28d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# checkins' trigger naming punch_cards, as it stands at 4877dd9d28d1.
OLD_SAME_CUSTOMER_CARD = (
    "CREATE TRIGGER checkins_same_customer_card BEFORE INSERT ON checkins"
    " WHEN NEW.punch_card_id IS NOT NULL"
    " AND (SELECT customer_id FROM punch_cards"
    " WHERE id = NEW.punch_card_id) IS NOT NEW.customer_id"
    " BEGIN SELECT RAISE(ABORT,"
    " 'checkins: a check-in uses the same customer''s punch card'); END"
)
# The buyer's card, or one whose link to this customer isn't removed.
NEW_SAME_CUSTOMER_CARD = (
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

NEW_TRIGGERS = {
    **{
        f"{table}_no_{verb.lower()}": (
            f"CREATE TRIGGER {table}_no_{verb.lower()} BEFORE {verb} ON {table}"
            f" BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
        )
        for table in ("punch_card_partners", "punch_card_partner_removals")
        for verb in ("UPDATE", "DELETE")
    },
    "punch_card_partners_not_the_buyer": (
        "CREATE TRIGGER punch_card_partners_not_the_buyer"
        " BEFORE INSERT ON punch_card_partners"
        " WHEN (SELECT customer_id FROM punch_cards"
        " WHERE id = NEW.punch_card_id) IS NEW.customer_id"
        " BEGIN SELECT RAISE(ABORT,"
        " 'punch_card_partners: the buyer is not their own partner'); END"
    ),
    "punch_card_partners_one_at_a_time": (
        "CREATE TRIGGER punch_card_partners_one_at_a_time"
        " BEFORE INSERT ON punch_card_partners"
        " WHEN EXISTS (SELECT 1 FROM punch_card_partners p"
        " WHERE p.punch_card_id = NEW.punch_card_id"
        " AND NOT EXISTS (SELECT 1 FROM punch_card_partner_removals r"
        " WHERE r.partner_id = p.id))"
        " BEGIN SELECT RAISE(ABORT,"
        " 'punch_card_partners: a card has one partner at a time'); END"
    ),
    "punch_card_partner_removals_before_use": (
        "CREATE TRIGGER punch_card_partner_removals_before_use"
        " BEFORE INSERT ON punch_card_partner_removals"
        " WHEN EXISTS (SELECT 1 FROM punch_card_partners p"
        " JOIN checkins c ON c.punch_card_id = p.punch_card_id"
        " AND c.customer_id = p.customer_id"
        " WHERE p.id = NEW.partner_id)"
        " BEGIN SELECT RAISE(ABORT,"
        " 'punch_card_partner_removals: the partner has used the card'); END"
    ),
}


def upgrade() -> None:
    op.create_table(
        "punch_card_partners",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("punch_card_id", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("staff_user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("fk_punch_card_partners_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["punch_card_id"],
            ["punch_cards.id"],
            name=op.f("fk_punch_card_partners_punch_card_id_punch_cards"),
        ),
        sa.ForeignKeyConstraint(
            ["staff_user_id"],
            ["staff_users.id"],
            name=op.f("fk_punch_card_partners_staff_user_id_staff_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_punch_card_partners")),
    )
    with op.batch_alter_table("punch_card_partners", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_punch_card_partners_customer_id"),
            ["customer_id"],
            unique=False,
        )
        batch_op.create_index(
            batch_op.f("ix_punch_card_partners_punch_card_id"),
            ["punch_card_id"],
            unique=False,
        )

    op.create_table(
        "punch_card_partner_removals",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("partner_id", sa.Integer(), nullable=False),
        sa.Column("staff_user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["partner_id"],
            ["punch_card_partners.id"],
            name=op.f("fk_punch_card_partner_removals_partner_id_punch_card_partners"),
        ),
        sa.ForeignKeyConstraint(
            ["staff_user_id"],
            ["staff_users.id"],
            name=op.f("fk_punch_card_partner_removals_staff_user_id_staff_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_punch_card_partner_removals")),
        sa.UniqueConstraint(
            "partner_id", name=op.f("uq_punch_card_partner_removals_partner_id")
        ),
    )

    for statement in NEW_TRIGGERS.values():
        op.execute(statement)
    op.execute("DROP TRIGGER checkins_same_customer_card")
    op.execute(NEW_SAME_CUSTOMER_CARD)


def downgrade() -> None:
    links = (
        op.get_bind()
        .exec_driver_sql("SELECT count(*) FROM punch_card_partners")
        .scalar()
    )
    if links:
        raise RuntimeError(
            f"can't remove punch card partners: {links} link(s) exist,"
            " and the downgrade would lose them (decision 0057)"
        )
    op.execute("DROP TRIGGER checkins_same_customer_card")
    op.execute(OLD_SAME_CUSTOMER_CARD)
    for name in NEW_TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.drop_table("punch_card_partner_removals")
    with op.batch_alter_table("punch_card_partners", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_punch_card_partners_punch_card_id"))
        batch_op.drop_index(batch_op.f("ix_punch_card_partners_customer_id"))

    op.drop_table("punch_card_partners")
