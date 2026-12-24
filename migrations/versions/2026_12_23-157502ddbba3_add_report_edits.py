"""add report edits: the manager's changes to what a customer pays in a
month's report.

Revision ID: 157502ddbba3
Revises: 2e86be830c76
Create Date: 2026-12-23 10:52:06.647688+00:00

A new, empty table; no existing rows are touched and nothing is rebuilt.

Autogenerate can't see triggers, so two are written by hand: they refuse
UPDATE and DELETE (what was changed, why and by whom stays on record).

``downgrade()`` refuses while any edit exists: without it, a month's report
would regenerate with other amounts than the ones that were sent. Without
any, it's a full undo.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "157502ddbba3"
down_revision: str | Sequence[str] | None = "2e86be830c76"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPEND_ONLY = {
    f"report_edits_no_{verb.lower()}": (
        f"CREATE TRIGGER report_edits_no_{verb.lower()}"
        f" BEFORE {verb} ON report_edits"
        " BEGIN SELECT RAISE(ABORT, 'report_edits is append-only'); END"
    )
    for verb in ("UPDATE", "DELETE")
}


def upgrade() -> None:
    op.create_table(
        "report_edits",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("month", sa.Text(), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("amount_agorot", sa.Integer(), nullable=True),
        sa.Column("calculated_agorot", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("staff_user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "amount_agorot IS NULL OR (typeof(amount_agorot) = 'integer' AND amount_agorot >= 0)",
            name=op.f("ck_report_edits_amount_is_whole_agorot"),
        ),
        sa.CheckConstraint(
            "length(month) = 7 AND month >= '1000-01' AND date(month || '-01') IS month || '-01'",
            name=op.f("ck_report_edits_month_is_a_month"),
        ),
        sa.CheckConstraint(
            "typeof(calculated_agorot) = 'integer' AND calculated_agorot >= 0",
            name=op.f("ck_report_edits_calculated_is_whole_agorot"),
        ),
        sa.CheckConstraint(
            "(amount_agorot IS NULL) IS (reason IS NULL)",
            name=op.f("ck_report_edits_edit_has_a_reason"),
        ),
        sa.CheckConstraint(
            "reason IS NULL OR length(reason) BETWEEN 1 AND 200",
            name=op.f("ck_report_edits_reason_length"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("fk_report_edits_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["staff_user_id"],
            ["staff_users.id"],
            name=op.f("fk_report_edits_staff_user_id_staff_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_edits")),
    )
    with op.batch_alter_table("report_edits", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_report_edits_month"),
            ["month", "customer_id", "id"],
            unique=False,
        )
    for statement in APPEND_ONLY.values():
        op.execute(statement)


def downgrade() -> None:
    edits = op.get_bind().exec_driver_sql("SELECT count(*) FROM report_edits").scalar()
    if edits:
        raise RuntimeError(
            f"can't remove report edits: {edits} exist, and their months would"
            " regenerate with other amounts"
        )
    for name in APPEND_ONLY:
        op.execute(f"DROP TRIGGER {name}")
    with op.batch_alter_table("report_edits", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_report_edits_month"))

    op.drop_table("report_edits")
