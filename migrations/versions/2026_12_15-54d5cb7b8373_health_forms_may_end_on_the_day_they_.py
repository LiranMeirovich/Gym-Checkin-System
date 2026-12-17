"""health forms may end on the day they are signed (decision 0062).

Revision ID: 54d5cb7b8373
Revises: 856e9a06e70d
Create Date: 2026-12-15 12:33:33.030166+00:00

A health form now lasts until 31 December of the year it's signed, so one
signed on 31 December ends that same day.

- ``health_forms``: the CHECK ``expires_after_signed`` (``expires_on >
  signed_on``) becomes ``expires_on_or_after_signed`` (``>=``). The table
  is rebuilt (batch mode), keeping every row and its PDF; its two
  append-only triggers are dropped first and created again unchanged.
  Every existing row already passes the new CHECK. No other trigger names
  ``health_forms``; ``doctor_notes`` and ``health_form_acceptances`` point
  at it by foreign key, which the rebuild keeps.

``downgrade()`` puts ``>`` back, which is a full undo while no form ends on
the day it was signed. A signed form isn't rewritten, so the downgrade
refuses while one does.
"""

from collections.abc import Sequence

from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "54d5cb7b8373"
down_revision: str | Sequence[str] | None = "856e9a06e70d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Reflect only the rebuilt table, not the tables its foreign keys name:
# SQLite can't reflect staff_users' expression index and warns on every run.
REFLECT = {"resolve_fks": False}

# health_forms' triggers as they stand at 85868e91c939, unchanged.
HEALTH_FORMS_TRIGGERS = {
    "health_forms_no_update": (
        "CREATE TRIGGER health_forms_no_update BEFORE UPDATE ON health_forms"
        " BEGIN SELECT RAISE(ABORT, 'health_forms is append-only'); END"
    ),
    "health_forms_no_delete": (
        "CREATE TRIGGER health_forms_no_delete BEFORE DELETE ON health_forms"
        " BEGIN SELECT RAISE(ABORT, 'health_forms is append-only'); END"
    ),
}

# The expiry CHECK's name and rule, before and after.
OLD_CHECK = ("expires_after_signed", "expires_on > signed_on")
NEW_CHECK = ("expires_on_or_after_signed", "expires_on >= signed_on")


def _set_check(old: tuple[str, str], new: tuple[str, str]) -> None:
    for name in HEALTH_FORMS_TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")

    with op.batch_alter_table(
        "health_forms", schema=None, reflect_kwargs=REFLECT
    ) as batch_op:
        batch_op.drop_constraint(batch_op.f(f"ck_health_forms_{old[0]}"), type_="check")
        batch_op.create_check_constraint(
            batch_op.f(f"ck_health_forms_{new[0]}"), new[1]
        )

    for statement in HEALTH_FORMS_TRIGGERS.values():
        op.execute(statement)


def upgrade() -> None:
    _set_check(OLD_CHECK, NEW_CHECK)


def downgrade() -> None:
    one_day = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT count(*) FROM health_forms WHERE expires_on = signed_on"
        )
        .scalar()
    )
    if one_day:
        raise RuntimeError(
            f"can't undo: {one_day} health form(s) end on the day they were"
            " signed, which the old CHECK refuses; signed forms aren't"
            " rewritten (decision 0062)"
        )
    _set_check(NEW_CHECK, OLD_CHECK)
