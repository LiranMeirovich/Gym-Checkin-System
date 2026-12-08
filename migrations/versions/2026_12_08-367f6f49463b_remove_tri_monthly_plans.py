"""remove tri-monthly plans (decision 0058).

Revision ID: 367f6f49463b
Revises: 763184ea3315
Create Date: 2026-12-08 10:23:50.433214+00:00

The gym no longer sells a tri-monthly plan, so the database stops allowing
one:

- ``prices``: the plan CHECK allows ``monthly``, ``single_entry`` and
  ``punch_card``.
- ``plan_choices``: the plan CHECK allows ``monthly`` and ``single_entry``,
  and ``months_match_plan`` says every plan covers one month (end month =
  start month).

Both tables are rebuilt (batch mode). SQLite drops a table's triggers with
it, so ``plan_choices``' five triggers are dropped first and created again
afterwards, unchanged (``prices`` has none).

No row is changed or deleted. The system isn't live yet, so rather than
rewrite history, the upgrade refuses to run while any tri-monthly price,
plan choice or saved report exists; such a database (dev, demo, the test
server) is recreated instead. ``downgrade()`` is a full undo: it only
widens the CHECKs again.
"""

from collections.abc import Sequence

from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "367f6f49463b"
down_revision: str | Sequence[str] | None = "763184ea3315"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Reflect only the rebuilt table, not the tables its foreign keys name:
# SQLite can't reflect staff_users' expression index and warns on every run.
REFLECT = {"resolve_fks": False}

# plan_choices' triggers as they stand at c3e4bdafa3d3, unchanged.
TRIGGERS = {
    "no_update": (
        "CREATE TRIGGER plan_choices_no_update BEFORE UPDATE ON plan_choices"
        " BEGIN SELECT RAISE(ABORT, 'plan_choices is append-only'); END"
    ),
    "no_delete": (
        "CREATE TRIGGER plan_choices_no_delete BEFORE DELETE ON plan_choices"
        " BEGIN SELECT RAISE(ABORT, 'plan_choices is append-only'); END"
    ),
    "no_overlap": (
        "CREATE TRIGGER plan_choices_no_overlap BEFORE INSERT ON plan_choices"
        " WHEN NEW.plan IS NOT NULL AND EXISTS ("
        "SELECT 1 FROM plan_choices AS c"
        " WHERE c.customer_id = NEW.customer_id"
        " AND c.plan IS NOT NULL"
        " AND c.id IS NOT NEW.replaces_id"
        " AND c.start_month <= NEW.end_month"
        " AND c.end_month >= NEW.start_month"
        " AND NOT EXISTS ("
        "SELECT 1 FROM plan_choices AS r WHERE r.replaces_id = c.id))"
        " BEGIN SELECT RAISE(ABORT,"
        " 'plan_choices: a customer-month has one active choice'); END"
    ),
    "same_customer": (
        "CREATE TRIGGER plan_choices_same_customer BEFORE INSERT ON plan_choices"
        " WHEN NEW.replaces_id IS NOT NULL"
        " AND (SELECT customer_id FROM plan_choices WHERE id = NEW.replaces_id)"
        " IS NOT NEW.customer_id"
        " BEGIN SELECT RAISE(ABORT,"
        " 'plan_choices: a choice replaces one of the same customer'); END"
    ),
    "same_months": (
        "CREATE TRIGGER plan_choices_same_months BEFORE INSERT ON plan_choices"
        " WHEN NEW.replaces_id IS NOT NULL AND ("
        "(SELECT start_month FROM plan_choices WHERE id = NEW.replaces_id)"
        " != NEW.start_month"
        " OR (NEW.plan IS NULL"
        " AND (SELECT end_month FROM plan_choices WHERE id = NEW.replaces_id)"
        " != NEW.end_month))"
        " BEGIN SELECT RAISE(ABORT,"
        " 'plan_choices: a correction keeps the months of the choice it"
        " replaces'); END"
    ),
}

OLD_PRICE_PLANS = "\"plan\" IN ('monthly', 'tri_monthly', 'single_entry', 'punch_card')"
NEW_PRICE_PLANS = "\"plan\" IN ('monthly', 'single_entry', 'punch_card')"
OLD_CHOICE_PLANS = "\"plan\" IN ('monthly', 'tri_monthly', 'single_entry')"
NEW_CHOICE_PLANS = "\"plan\" IN ('monthly', 'single_entry')"
OLD_MONTHS_MATCH_PLAN = (
    "plan IS NULL OR end_month IS CASE plan"
    " WHEN 'tri_monthly'"
    " THEN substr(date(start_month || '-01', '+2 months'), 1, 7)"
    " ELSE start_month END"
)
NEW_MONTHS_MATCH_PLAN = "plan IS NULL OR end_month IS start_month"


def _refuse_tri_monthly_rows() -> None:
    connection = op.get_bind()
    found = {
        "price(s)": "SELECT count(*) FROM prices WHERE plan = 'tri_monthly'",
        "plan choice(s)": (
            "SELECT count(*) FROM plan_choices WHERE plan = 'tri_monthly'"
        ),
        "saved report(s)": (
            "SELECT count(*) FROM reports WHERE rows_json LIKE '%tri_monthly%'"
        ),
    }
    counts = {
        what: connection.exec_driver_sql(query).scalar()
        for what, query in found.items()
    }
    if any(counts.values()):
        listed = ", ".join(f"{count} {what}" for what, count in counts.items() if count)
        raise RuntimeError(
            f"can't remove tri-monthly plans: {listed} name one. Recreate this"
            " database instead (decision 0058)"
        )


def _set_checks(price_plans: str, choice_plans: str, months_match_plan: str) -> None:
    with op.batch_alter_table(
        "prices", schema=None, reflect_kwargs=REFLECT
    ) as batch_op:
        batch_op.drop_constraint(batch_op.f("ck_prices_plan"), type_="check")
        batch_op.create_check_constraint(batch_op.f("ck_prices_plan"), price_plans)

    for name in TRIGGERS:
        op.execute(f"DROP TRIGGER plan_choices_{name}")
    with op.batch_alter_table(
        "plan_choices", schema=None, reflect_kwargs=REFLECT
    ) as batch_op:
        batch_op.drop_constraint(batch_op.f("ck_plan_choices_plan"), type_="check")
        batch_op.drop_constraint(
            batch_op.f("ck_plan_choices_months_match_plan"), type_="check"
        )
        batch_op.create_check_constraint(
            batch_op.f("ck_plan_choices_plan"), choice_plans
        )
        batch_op.create_check_constraint(
            batch_op.f("ck_plan_choices_months_match_plan"), months_match_plan
        )
    for statement in TRIGGERS.values():
        op.execute(statement)


def upgrade() -> None:
    _refuse_tri_monthly_rows()
    _set_checks(NEW_PRICE_PLANS, NEW_CHOICE_PLANS, NEW_MONTHS_MATCH_PLAN)


def downgrade() -> None:
    _set_checks(OLD_PRICE_PLANS, OLD_CHOICE_PLANS, OLD_MONTHS_MATCH_PLAN)
