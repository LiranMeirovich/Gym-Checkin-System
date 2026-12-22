"""add group prices: what the special groups pay, beside the regular prices.

Revision ID: 2e86be830c76
Revises: 60578658abcf
Create Date: 2026-12-20 14:45:30.431655+00:00

``prices`` is rebuilt with ``for_groups``; every existing row keeps its id
and amount and becomes a regular price. A CHECK refuses a groups' price for
single entry, which they don't have. Nothing refers to ``prices`` (no
foreign key or trigger), so nothing else is touched.

``downgrade()`` refuses while a group price exists: without the column it
would read as a regular price and be charged to everyone. Without any, it's
a full undo.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "2e86be830c76"
down_revision: str | Sequence[str] | None = "60578658abcf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("prices", schema=None) as batch_op:
        # The default only fills the existing rows; the app always says.
        batch_op.add_column(
            sa.Column(
                "for_groups",
                sa.Boolean(create_constraint=True, name="for_groups"),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.create_check_constraint(
            batch_op.f("ck_prices_groups_have_no_single_entry"),
            "NOT (for_groups AND plan = 'single_entry')",
        )
    with op.batch_alter_table("prices", schema=None) as batch_op:
        batch_op.alter_column("for_groups", server_default=None)


def downgrade() -> None:
    prices = (
        op.get_bind()
        .exec_driver_sql("SELECT count(*) FROM prices WHERE for_groups")
        .scalar()
    )
    if prices:
        raise RuntimeError(
            f"can't remove group prices: {prices} exist, and the downgrade"
            " would turn them into everyone's prices"
        )
    with op.batch_alter_table("prices", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("ck_prices_groups_have_no_single_entry"), type_="check"
        )
        batch_op.drop_constraint(batch_op.f("ck_prices_for_groups"), type_="check")
        batch_op.drop_column("for_groups")
