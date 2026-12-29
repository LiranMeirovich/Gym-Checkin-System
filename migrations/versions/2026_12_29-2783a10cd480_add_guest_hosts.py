"""add guest hosts: whose guest a single-entry customer is.

Revision ID: 2783a10cd480
Revises: 157502ddbba3
Create Date: 2026-12-29 10:33:57.918665+00:00

A new, empty table; no existing rows are touched and nothing is rebuilt.

Autogenerate can't see triggers, so three are written by hand: two refuse
UPDATE and DELETE (the newest row counts, the earlier ones stay on record),
and one refuses a host on anything but a single entry.

``downgrade()`` refuses while any host exists: without it, a month's report
would regenerate without the notes that were sent. Without any, it's a full
undo.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "2783a10cd480"
down_revision: str | Sequence[str] | None = "157502ddbba3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TRIGGERS = {
    **{
        f"guest_hosts_no_{verb.lower()}": (
            f"CREATE TRIGGER guest_hosts_no_{verb.lower()}"
            f" BEFORE {verb} ON guest_hosts"
            " BEGIN SELECT RAISE(ABORT, 'guest_hosts is append-only'); END"
        )
        for verb in ("UPDATE", "DELETE")
    },
    "guest_hosts_single_entry_only": (
        "CREATE TRIGGER guest_hosts_single_entry_only"
        " BEFORE INSERT ON guest_hosts"
        ' WHEN (SELECT "plan" FROM plan_choices'
        " WHERE id = NEW.plan_choice_id) IS NOT 'single_entry'"
        " BEGIN SELECT RAISE(ABORT,"
        " 'guest_hosts: only a single entry has a host'); END"
    ),
}


def upgrade() -> None:
    op.create_table(
        "guest_hosts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("plan_choice_id", sa.Integer(), nullable=False),
        sa.Column("host_name", sa.Text(), nullable=True),
        sa.Column("staff_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "host_name IS NULL OR length(host_name) BETWEEN 1 AND 60",
            name=op.f("ck_guest_hosts_host_name_length"),
        ),
        sa.ForeignKeyConstraint(
            ["plan_choice_id"],
            ["plan_choices.id"],
            name=op.f("fk_guest_hosts_plan_choice_id_plan_choices"),
        ),
        sa.ForeignKeyConstraint(
            ["staff_user_id"],
            ["staff_users.id"],
            name=op.f("fk_guest_hosts_staff_user_id_staff_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_guest_hosts")),
    )
    with op.batch_alter_table("guest_hosts", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_guest_hosts_plan_choice_id"),
            ["plan_choice_id", "id"],
            unique=False,
        )
    for statement in TRIGGERS.values():
        op.execute(statement)


def downgrade() -> None:
    hosts = op.get_bind().exec_driver_sql("SELECT count(*) FROM guest_hosts").scalar()
    if hosts:
        raise RuntimeError(
            f"can't remove guest hosts: {hosts} exist, and their months' reports"
            " would regenerate without them"
        )
    for name in TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    with op.batch_alter_table("guest_hosts", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_guest_hosts_plan_choice_id"))

    op.drop_table("guest_hosts")
