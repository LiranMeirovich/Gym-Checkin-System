"""add opening hours (requested change 6).

Revision ID: a4a5fe7c79f3
Revises: 54d5cb7b8373
Create Date: 2026-12-17 09:56:08.356713+00:00

Three new tables; no existing table changes and nothing is rebuilt.

- ``opening_hours``: the regular week, one row per open weekday and shift.
- ``opening_hours_changes``: the hours for one date and shift; empty times
  close the shift that day.
- ``opening_hours_picture``: the week's hours as a JPEG, one row at most.

With no rows, check-ins aren't limited, as before. ``downgrade()`` drops
the three tables, losing any hours and picture entered.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "a4a5fe7c79f3"
down_revision: str | Sequence[str] | None = "54d5cb7b8373"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "opening_hours",
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column(
            "shift",
            sa.Enum(
                "morning",
                "evening",
                name="shift",
                native_enum=False,
                create_constraint=True,
                length=10,
            ),
            nullable=False,
        ),
        sa.Column("opens_minute", sa.Integer(), nullable=False),
        sa.Column("closes_minute", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "opens_minute >= 0 AND opens_minute < closes_minute AND closes_minute <= 1440",
            name=op.f("ck_opening_hours_times_in_order"),
        ),
        sa.CheckConstraint(
            "weekday BETWEEN 0 AND 6", name=op.f("ck_opening_hours_weekday_in_range")
        ),
        sa.PrimaryKeyConstraint("weekday", "shift", name=op.f("pk_opening_hours")),
    )
    op.create_table(
        "opening_hours_changes",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column(
            "shift",
            sa.Enum(
                "morning",
                "evening",
                name="shift",
                native_enum=False,
                create_constraint=True,
                length=10,
            ),
            nullable=False,
        ),
        sa.Column("opens_minute", sa.Integer(), nullable=True),
        sa.Column("closes_minute", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "(opens_minute IS NULL AND closes_minute IS NULL)"
            " OR (opens_minute IS NOT NULL AND closes_minute IS NOT NULL"
            " AND opens_minute >= 0 AND opens_minute < closes_minute"
            " AND closes_minute <= 1440)",
            name=op.f("ck_opening_hours_changes_closed_or_times_in_order"),
        ),
        sa.PrimaryKeyConstraint("day", "shift", name=op.f("pk_opening_hours_changes")),
    )
    op.create_table(
        "opening_hours_picture",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("image", sa.LargeBinary(), nullable=False),
        sa.Column("staff_user_id", sa.Integer(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "typeof(image) = 'blob' AND length(image) <= 5242880 AND substr(image, 1, 3) IS X'FFD8FF'",
            name=op.f("ck_opening_hours_picture_image_is_a_jpeg"),
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_opening_hours_picture_single_row")),
        sa.ForeignKeyConstraint(
            ["staff_user_id"],
            ["staff_users.id"],
            name=op.f("fk_opening_hours_picture_staff_user_id_staff_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_opening_hours_picture")),
    )


def downgrade() -> None:
    op.drop_table("opening_hours_picture")
    op.drop_table("opening_hours_changes")
    op.drop_table("opening_hours")
