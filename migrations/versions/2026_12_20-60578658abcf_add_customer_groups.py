"""add customer groups: the special groups, and who is in one.

Revision ID: 60578658abcf
Revises: 35006843663e
Create Date: 2026-12-20 14:25:06.933547+00:00

Two new, empty tables; no existing rows are touched and nothing is rebuilt.

Autogenerate can't see triggers, so two are written by hand: they refuse
UPDATE and DELETE on ``customer_group_changes``, since past reports read who
was in a group then.

``downgrade()`` refuses while any group exists: dropping them would lose who
was in one. Without any, it's a full undo.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "60578658abcf"
down_revision: str | Sequence[str] | None = "35006843663e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPEND_ONLY = {
    f"customer_group_changes_no_{verb.lower()}": (
        f"CREATE TRIGGER customer_group_changes_no_{verb.lower()}"
        f" BEFORE {verb} ON customer_group_changes"
        " BEGIN SELECT RAISE(ABORT, 'customer_group_changes is append-only'); END"
    )
    for verb in ("UPDATE", "DELETE")
}


def upgrade() -> None:
    op.create_table(
        "customer_groups",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "length(name) BETWEEN 1 AND 50", name=op.f("ck_customer_groups_name_length")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_groups")),
        sa.UniqueConstraint("name", name=op.f("uq_customer_groups_name")),
    )
    op.create_table(
        "customer_group_changes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("group_id", sa.Integer(), nullable=True),
        sa.Column("staff_user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("fk_customer_group_changes_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["customer_groups.id"],
            name=op.f("fk_customer_group_changes_group_id_customer_groups"),
        ),
        sa.ForeignKeyConstraint(
            ["staff_user_id"],
            ["staff_users.id"],
            name=op.f("fk_customer_group_changes_staff_user_id_staff_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_group_changes")),
    )
    with op.batch_alter_table("customer_group_changes", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_customer_group_changes_customer_id"),
            ["customer_id", "id"],
            unique=False,
        )
    for statement in APPEND_ONLY.values():
        op.execute(statement)


def downgrade() -> None:
    groups = (
        op.get_bind().exec_driver_sql("SELECT count(*) FROM customer_groups").scalar()
    )
    if groups:
        raise RuntimeError(
            f"can't remove customer groups: {groups} exist, and the downgrade"
            " would lose which customers are in one"
        )
    for name in APPEND_ONLY:
        op.execute(f"DROP TRIGGER {name}")
    with op.batch_alter_table("customer_group_changes", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_customer_group_changes_customer_id"))

    op.drop_table("customer_group_changes")
    op.drop_table("customer_groups")
