"""Alembic migrations: they apply cleanly, undo cleanly, and match the
models."""

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from app.core.db import get_engine
from app.core.models import Base
from tests.conftest import AddMigration


def current_revision() -> str | None:
    with get_engine().connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def test_there_is_exactly_one_head(alembic_config: Config) -> None:
    # Two heads means two migrations claim the same parent (usually from
    # two branches); `upgrade head` would refuse to run.
    assert len(ScriptDirectory.from_config(alembic_config).get_heads()) == 1


def test_upgrade_reaches_head(alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")

    head = ScriptDirectory.from_config(alembic_config).get_current_head()
    assert current_revision() == head


def test_every_migration_can_be_undone_and_reapplied(alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, "base")
    assert current_revision() is None

    command.upgrade(alembic_config, "head")
    head = ScriptDirectory.from_config(alembic_config).get_current_head()
    assert current_revision() == head


# SQLite can't reflect expression indexes, so this comparison can't see
# them (uq_staff_users_active_display_name); test_models_staff.py checks
# that one directly.
@pytest.mark.filterwarnings("ignore:.*expression-based index")
def test_migrations_match_the_models(alembic_config: Config) -> None:
    # Fails when a model changed without a migration (or the other way
    # round). Fix: `uv run alembic revision --autogenerate -m "..."`.
    command.upgrade(alembic_config, "head")

    with get_engine().connect() as connection:
        differences = compare_metadata(
            MigrationContext.configure(connection), Base.metadata
        )

    assert differences == []


# ── Foreign keys during migrations ──────────────────────────────────────
# These add a throwaway migration after the real head, from a temporary
# folder, to check how env.py runs migrations. Nothing is written to
# migrations/versions.

REBUILD_REFERENCED_TABLE = """
def upgrade() -> None:
    op.create_table(
        "parent", sa.Column("id", sa.Integer, primary_key=True)
    )
    op.create_table(
        "child",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "parent_id",
            sa.Integer,
            sa.ForeignKey("parent.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    op.execute("INSERT INTO parent (id) VALUES (1)")
    op.execute("INSERT INTO child (id, parent_id) VALUES (1, 1)")
    # Batch mode rebuilds "parent": copy, DROP the original, rename.
    with op.batch_alter_table("parent", recreate="always") as batch:
        batch.add_column(sa.Column("name", sa.Text))
"""

LEAVE_AN_ORPHAN = """
def upgrade() -> None:
    op.create_table(
        "parent", sa.Column("id", sa.Integer, primary_key=True)
    )
    op.create_table(
        "child",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("parent_id", sa.Integer, sa.ForeignKey("parent.id")),
    )
    op.execute("INSERT INTO child (id, parent_id) VALUES (1, 99)")
"""


def table_names() -> set[str]:
    with get_engine().connect() as connection:
        return set(
            connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).scalars()
        )


def test_rebuilding_a_referenced_table_keeps_the_rows_pointing_at_it(
    alembic_config: Config, add_test_migration: AddMigration
) -> None:
    # With foreign keys on, dropping "parent" during the rebuild would
    # cascade and delete the child row.
    revision = add_test_migration(REBUILD_REFERENCED_TABLE)

    command.upgrade(alembic_config, "head")

    assert current_revision() == revision
    with get_engine().connect() as connection:
        children = connection.exec_driver_sql("SELECT id, parent_id FROM child")
        assert children.fetchall() == [(1, 1)]


def test_a_migration_that_breaks_foreign_keys_is_rolled_back(
    alembic_config: Config, add_test_migration: AddMigration
) -> None:
    command.upgrade(alembic_config, "head")
    before = current_revision()
    add_test_migration(LEAVE_AN_ORPHAN)

    with pytest.raises(RuntimeError, match="child row 1 -> parent"):
        command.upgrade(alembic_config, "head")

    # Nothing from the failed upgrade remains, not even its tables.
    assert current_revision() == before
    assert {"parent", "child"}.isdisjoint(table_names())


def test_app_connections_still_enforce_foreign_keys_after_migrating(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, "head")

    with get_engine().connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_offline_sql_scripts_are_refused(alembic_config: Config) -> None:
    # A printed SQL script would run without the foreign-key handling.
    with pytest.raises(RuntimeError, match="offline migrations"):
        command.upgrade(alembic_config, "head", sql=True)


# ── 818f444bb393: "no plan" rows in plan_choices ────────────────────────
# The table is rebuilt, so rows made before it must come through unchanged,
# and the downgrade must not drop history it can't hold.

BEFORE_NO_PLAN_ROWS = "391fa9399bd0"
NO_PLAN_ROWS = "818f444bb393"

SEED_PLAN_CHOICES = (
    "INSERT INTO customers (id, first_name, last_name, phone, date_of_birth,"
    " notes, created_at, active) VALUES (1, 'Dana', 'Levi', '+972501234567',"
    " '1990-05-01', '', '2026-10-30 09:00:00.000000', 1)",
    "INSERT INTO staff_users (id, display_name, role, pin_hash,"
    " failed_attempts, active, created_at) VALUES (1, 'Noa', 'manager',"
    " '$argon2id$v=19$m=65536,t=3,p=4$fake', 0, 1,"
    " '2026-10-30 09:00:00.000000')",
    "INSERT INTO plan_choices (id, customer_id, plan, start_month, end_month,"
    " age_group, unit_price_agorot, chosen_at, chosen_by, staff_user_id,"
    " replaces_id) VALUES"
    " (1, 1, 'single_entry', '2026-11', '2026-11', 'adult', 4000,"
    " '2026-11-03 09:00:00.000000', 'staff', 1, NULL),"
    " (2, 1, 'tri_monthly', '2026-11', '2027-01', 'adult', 60000,"
    " '2026-11-03 10:00:00.000000', 'customer', NULL, 1)",
)


def plan_choice_rows() -> list[tuple[object, ...]]:
    with get_engine().connect() as connection:
        return connection.exec_driver_sql(
            "SELECT * FROM plan_choices ORDER BY id"
        ).fetchall()


def test_plan_choices_come_through_the_no_plan_rebuild(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, BEFORE_NO_PLAN_ROWS)
    with get_engine().begin() as connection:
        for statement in SEED_PLAN_CHOICES:
            connection.exec_driver_sql(statement)
    before = plan_choice_rows()

    command.upgrade(alembic_config, NO_PLAN_ROWS)

    assert plan_choice_rows() == before
    # The rebuilt table is still append-only.
    with get_engine().begin() as connection, pytest.raises(IntegrityError):
        connection.exec_driver_sql("DELETE FROM plan_choices")


def test_the_downgrade_keeps_no_plan_rows(alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_NO_PLAN_ROWS)
    with get_engine().begin() as connection:
        for statement in SEED_PLAN_CHOICES:
            connection.exec_driver_sql(statement)
    command.upgrade(alembic_config, NO_PLAN_ROWS)
    with get_engine().begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO plan_choices (customer_id, start_month, end_month,"
            " chosen_at, chosen_by, staff_user_id, replaces_id) VALUES"
            " (1, '2026-11', '2027-01', '2026-11-03 11:00:00.000000', 'staff',"
            " 1, 2)"
        )
    with pytest.raises(RuntimeError, match="no plan"):
        command.downgrade(alembic_config, BEFORE_NO_PLAN_ROWS)

    assert current_revision() == NO_PLAN_ROWS
    assert len(plan_choice_rows()) == 3


BEFORE_ONE_PRICE = "006819ebd2e9"

SEED_PRICES = (
    "INSERT INTO prices (id, plan, age_group, amount_agorot, valid_from_month,"
    " created_at) VALUES"
    " (1, 'monthly', 'adult', 25000, '2026-11', '2026-11-01 09:00:00.000000'),"
    " (2, 'monthly', 'under_18', 20000, '2026-11', '2026-11-01 09:00:00.000000'),"
    " (3, 'single_entry', 'adult', 4000, '2026-11', '2026-11-01 09:00:00.000000'),"
    " (4, 'single_entry', 'under_18', 3000, '2026-12',"
    " '2026-11-01 09:00:00.000000')",
)

# Made-up rows at BEFORE_ONE_PRICE: two real choices, one under 18, and a
# "no plan" row that clears the second.
SEED_CHOICES_WITH_AGE_GROUPS = (
    *SEED_PLAN_CHOICES[:2],
    "INSERT INTO plan_choices (id, customer_id, plan, start_month, end_month,"
    " age_group, unit_price_agorot, chosen_at, chosen_by, staff_user_id,"
    " replaces_id) VALUES"
    " (1, 1, 'single_entry', '2026-11', '2026-11', 'adult', 4000,"
    " '2026-11-03 09:00:00.000000', 'staff', 1, NULL),"
    " (2, 1, 'monthly', '2026-11', '2026-11', 'under_18', 20000,"
    " '2026-11-03 10:00:00.000000', 'customer', NULL, 1),"
    " (3, 1, NULL, '2026-11', '2026-11', NULL, NULL,"
    " '2026-11-03 11:00:00.000000', 'staff', 1, 2)",
    *SEED_PRICES,
)


def price_rows() -> list[tuple[object, ...]]:
    with get_engine().connect() as connection:
        return connection.exec_driver_sql("SELECT * FROM prices ORDER BY id").fetchall()


def trigger_names() -> set[str]:
    with get_engine().connect() as connection:
        return set(
            connection.exec_driver_sql(
                "SELECT name FROM sqlite_master"
                " WHERE type = 'trigger' AND tbl_name = 'plan_choices'"
            ).scalars()
        )


def test_one_price_keeps_the_adult_prices_and_every_choice(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, BEFORE_ONE_PRICE)
    with get_engine().begin() as connection:
        for statement in SEED_CHOICES_WITH_AGE_GROUPS:
            connection.exec_driver_sql(statement)
    triggers = trigger_names()

    command.upgrade(alembic_config, "head")

    # The under-18 rows are gone; the adult rows keep their ids and amounts
    # (and are regular prices, not the special groups': the last 0).
    assert price_rows() == [
        (1, "monthly", 25000, "2026-11", "2026-11-01 09:00:00.000000", 0),
        (3, "single_entry", 4000, "2026-11", "2026-11-01 09:00:00.000000", 0),
    ]
    # Every choice keeps the price copied onto it, under-18 ones included.
    assert [(row[0], row[2], row[5]) for row in plan_choice_rows()] == [
        (1, "single_entry", 4000),
        (2, "monthly", 20000),
        (3, None, None),
    ]
    # The rebuild re-created every trigger: still append-only.
    assert trigger_names() == triggers
    with get_engine().begin() as connection, pytest.raises(IntegrityError):
        connection.exec_driver_sql("DELETE FROM plan_choices")


def test_the_one_price_downgrade_marks_everything_adult(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, BEFORE_ONE_PRICE)
    with get_engine().begin() as connection:
        for statement in SEED_CHOICES_WITH_AGE_GROUPS:
            connection.exec_driver_sql(statement)
    triggers = trigger_names()
    command.upgrade(alembic_config, "head")

    command.downgrade(alembic_config, BEFORE_ONE_PRICE)

    # The schema is back; the deleted under-18 prices aren't.
    assert price_rows() == [
        (1, "monthly", "adult", 25000, "2026-11", "2026-11-01 09:00:00.000000"),
        (3, "single_entry", "adult", 4000, "2026-11", "2026-11-01 09:00:00.000000"),
    ]
    assert [(row[0], row[5]) for row in plan_choice_rows()] == [
        (1, "adult"),
        (2, "adult"),
        (3, None),
    ]
    assert trigger_names() == triggers
    with get_engine().begin() as connection, pytest.raises(IntegrityError):
        connection.exec_driver_sql("DELETE FROM plan_choices")


# ── The owner role (23b9f8717ccd) ───────────────────────────────────────

BEFORE_OWNER = "c3e4bdafa3d3"

# Made-up staff at BEFORE_OWNER: a deactivated manager first (lowest id),
# then two active managers and an instructor.
SEED_STAFF = (
    "INSERT INTO staff_users (id, display_name, role, pin_hash,"
    " failed_attempts, active, created_at) VALUES"
    " (1, 'Gil', 'manager', '$argon2id$x', 0, 0, '2026-10-25 09:00:00.000000'),"
    " (2, 'Noa', 'manager', '$argon2id$x', 0, 1, '2026-10-25 09:00:00.000000'),"
    " (3, 'Dana', 'instructor', '$argon2id$x', 0, 1, '2026-10-25 09:00:00.000000'),"
    " (4, 'Yael', 'manager', '$argon2id$x', 0, 1, '2026-10-25 09:00:00.000000')",
)


def staff_roles() -> list[tuple[object, ...]]:
    with get_engine().connect() as connection:
        return connection.exec_driver_sql(
            "SELECT id, role FROM staff_users ORDER BY id"
        ).fetchall()


def test_the_oldest_active_manager_becomes_the_owner(alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_OWNER)
    with get_engine().begin() as connection:
        for statement in SEED_STAFF:
            connection.exec_driver_sql(statement)

    command.upgrade(alembic_config, "head")

    assert staff_roles() == [
        (1, "manager"),
        (2, "owner"),
        (3, "instructor"),
        (4, "manager"),
    ]
    # The rebuild kept the name index: active names are still unique.
    with get_engine().begin() as connection, pytest.raises(IntegrityError):
        connection.exec_driver_sql(
            "INSERT INTO staff_users (display_name, role, pin_hash,"
            " failed_attempts, active, created_at) VALUES ('noa', 'instructor',"
            " '$argon2id$x', 0, 1, '2026-10-25 09:00:00.000000')"
        )
    # And a second owner is refused.
    with get_engine().begin() as connection, pytest.raises(IntegrityError):
        connection.exec_driver_sql("UPDATE staff_users SET role = 'owner' WHERE id = 4")


def test_the_owner_downgrade_makes_them_a_manager_again(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, BEFORE_OWNER)
    with get_engine().begin() as connection:
        for statement in SEED_STAFF:
            connection.exec_driver_sql(statement)
    command.upgrade(alembic_config, "head")

    command.downgrade(alembic_config, BEFORE_OWNER)

    assert [role for _id, role in staff_roles()] == [
        "manager",
        "manager",
        "instructor",
        "manager",
    ]


def test_no_active_manager_stops_the_owner_upgrade(alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_OWNER)
    with get_engine().begin() as connection:
        connection.exec_driver_sql(SEED_STAFF[0])
        connection.exec_driver_sql(
            "UPDATE staff_users SET active = 0 WHERE role = 'manager'"
        )

    with pytest.raises(RuntimeError, match="no active manager"):
        command.upgrade(alembic_config, "head")

    assert current_revision() == BEFORE_OWNER
    assert [role for _id, role in staff_roles()] == [
        "manager",
        "manager",
        "instructor",
        "manager",
    ]


BEFORE_PUNCH_CARDS = "b0ca1ec058f5"

SEED_CUSTOMER = (
    "INSERT INTO customers (id, first_name, last_name, phone, date_of_birth,"
    " notes, created_at, active) VALUES (1, 'Dana', 'Levi', '+972501234567',"
    " '1990-05-01', '', '2026-10-30 09:00:00.000000', 1)"
)

SEED_CHECKINS = (
    SEED_CUSTOMER,
    "INSERT INTO staff_users (id, display_name, role, pin_hash,"
    " failed_attempts, active, created_at) VALUES (1, 'Noa', 'owner',"
    " '$argon2id$v=19$m=65536,t=3,p=4$fake', 0, 1,"
    " '2026-10-30 09:00:00.000000')",
    "INSERT INTO checkins (id, customer_id, checked_in_at, method,"
    " staff_user_id) VALUES (1, 1, '2026-11-05 09:00:00.000000', 'manual', 1),"
    " (2, 1, '2026-11-06 09:00:00.000000', 'manual', 1)",
    "INSERT INTO prices (id, plan, amount_agorot, valid_from_month,"
    " created_at) VALUES (1, 'monthly', 25000, '2026-11',"
    " '2026-11-01 09:00:00.000000')",
)

CHECKINS_TRIGGERS_BEFORE = {
    "checkins_no_delete",
    "checkins_no_update",
    "checkins_same_customer_device",
}


def checkin_rows() -> list[tuple[object, ...]]:
    with get_engine().connect() as connection:
        return connection.exec_driver_sql(
            "SELECT id, customer_id, checked_in_at, method, device_session_id,"
            " staff_user_id FROM checkins ORDER BY id"
        ).fetchall()


def checkins_triggers() -> set[str]:
    with get_engine().connect() as connection:
        return set(
            connection.exec_driver_sql(
                "SELECT name FROM sqlite_master"
                " WHERE type = 'trigger' AND tbl_name = 'checkins'"
            ).scalars()
        )


def test_check_ins_and_prices_come_through_the_punch_card_rebuild(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, BEFORE_PUNCH_CARDS)
    with get_engine().begin() as connection:
        for statement in SEED_CHECKINS:
            connection.exec_driver_sql(statement)
    checkins, prices = checkin_rows(), price_rows()

    command.upgrade(alembic_config, "head")

    assert checkin_rows() == checkins
    # Regular prices, not the special groups'.
    assert price_rows() == [(*row, 0) for row in prices]
    with get_engine().connect() as connection:
        assert connection.exec_driver_sql(
            "SELECT punch_card_id FROM checkins"
        ).scalars().all() == [None, None]
    # The old triggers came back with the rebuild, and three joined them.
    assert checkins_triggers() == CHECKINS_TRIGGERS_BEFORE | {
        "checkins_same_customer_card",
        "checkins_card_entries",
        "checkins_card_not_cancelled",
    }
    with get_engine().begin() as connection, pytest.raises(IntegrityError):
        connection.exec_driver_sql("DELETE FROM checkins")
    # A punch card can now be priced.
    with get_engine().begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO prices (plan, for_groups, amount_agorot, valid_from_month,"
            " created_at) VALUES ('punch_card', 0, 50000, '2026-11',"
            " '2026-11-02 09:00:00.000000')"
        )


def test_the_punch_card_downgrade_restores_check_ins(alembic_config: Config) -> None:
    command.upgrade(alembic_config, BEFORE_PUNCH_CARDS)
    with get_engine().begin() as connection:
        for statement in SEED_CHECKINS:
            connection.exec_driver_sql(statement)
    checkins = checkin_rows()
    command.upgrade(alembic_config, "head")

    command.downgrade(alembic_config, BEFORE_PUNCH_CARDS)

    assert checkin_rows() == checkins
    assert checkins_triggers() == CHECKINS_TRIGGERS_BEFORE


# A card on today's terms (decision 0059): bought in November, it expires
# on 1 February.
SEED_CARD = (
    "INSERT INTO punch_cards (customer_id, price_agorot, bought_month,"
    " expires_on, bought_at, bought_by) VALUES (1, 50000, '2026-11',"
    " '2027-02-01', '2026-11-05 09:00:00.000000', 'customer')"
)
# The same card since 7c1d5e2a94b3, which has it say its entries.
SEED_CARD_AT_HEAD = SEED_CARD.replace(
    "bought_by)", "bought_by, entries, from_paper)"
).replace("'customer')", "'customer', 15, 0)")


@pytest.mark.parametrize(
    ("paid_for", "refusal"),
    [
        # The card terms' own downgrade refuses first.
        (SEED_CARD_AT_HEAD, "can't undo the punch card terms"),
        (
            "INSERT INTO prices (plan, for_groups, amount_agorot, valid_from_month,"
            " created_at) VALUES ('punch_card', 0, 50000, '2026-11',"
            " '2026-11-02 09:00:00.000000')",
            "can't undo punch cards",
        ),
    ],
)
def test_a_card_or_its_price_stops_the_punch_card_downgrade(
    alembic_config: Config, paid_for: str, refusal: str
) -> None:
    command.upgrade(alembic_config, "head")
    with get_engine().begin() as connection:
        connection.exec_driver_sql(SEED_CUSTOMER)
        connection.exec_driver_sql(paid_for)

    with pytest.raises(RuntimeError, match=refusal):
        command.downgrade(alembic_config, BEFORE_PUNCH_CARDS)

    head = ScriptDirectory.from_config(alembic_config).get_current_head()
    assert current_revision() == head


# --- Report deliveries (763184ea3315) ---

BEFORE_REPORT_DELIVERIES = "5870901556ac"


def test_a_delivery_step_stops_the_report_deliveries_downgrade(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, "head")
    with get_engine().begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO reports (month, generated_at, rows_json)"
            " VALUES ('2026-10', '2026-11-01 00:05:00.000000', '[]')"
        )
        connection.exec_driver_sql(
            "INSERT INTO report_deliveries (report_id, kind, outcome,"
            " recipients_json, at) VALUES (1, 'manager_email', 'sent',"
            " '[\"manager@example.com\"]', '2026-11-01 00:05:01.000000')"
        )

    with pytest.raises(RuntimeError, match="can't undo report deliveries"):
        command.downgrade(alembic_config, BEFORE_REPORT_DELIVERIES)

    head = ScriptDirectory.from_config(alembic_config).get_current_head()
    assert current_revision() == head


# --- Tri-monthly plans removed (367f6f49463b, decision 0058) ---

BEFORE_NO_TRI_MONTHLY = "763184ea3315"
NO_TRI_MONTHLY = "367f6f49463b"

SEED_STAFF_MEMBER = (
    "INSERT INTO staff_users (id, display_name, role, pin_hash,"
    " failed_attempts, active, created_at) VALUES (1, 'Noa', 'owner',"
    " '$argon2id$v=19$m=65536,t=3,p=4$fake', 0, 1,"
    " '2026-10-30 09:00:00.000000')"
)


@pytest.mark.parametrize(
    ("row", "found"),
    [
        (
            "INSERT INTO prices (plan, amount_agorot, valid_from_month,"
            " created_at) VALUES ('tri_monthly', 65000, '2026-11',"
            " '2026-11-01 09:00:00.000000')",
            "1 price",
        ),
        (
            "INSERT INTO plan_choices (customer_id, plan, start_month, end_month,"
            " unit_price_agorot, chosen_at, chosen_by, staff_user_id) VALUES"
            " (1, 'tri_monthly', '2026-11', '2027-01', 65000,"
            " '2026-11-03 09:00:00.000000', 'staff', 1)",
            "1 plan choice",
        ),
        (
            "INSERT INTO reports (month, generated_at, rows_json) VALUES"
            " ('2026-10', '2026-11-01 00:05:00.000000',"
            ' \'[{"plans": ["tri_monthly"]}]\')',
            "1 saved report",
        ),
    ],
)
def test_a_tri_monthly_row_stops_the_upgrade(
    alembic_config: Config, row: str, found: str
) -> None:
    command.upgrade(alembic_config, BEFORE_NO_TRI_MONTHLY)
    with get_engine().begin() as connection:
        connection.exec_driver_sql(SEED_CUSTOMER)
        connection.exec_driver_sql(SEED_STAFF_MEMBER)
        connection.exec_driver_sql(row)

    with pytest.raises(RuntimeError, match=f"can't remove tri-monthly plans: {found}"):
        command.upgrade(alembic_config, "head")

    assert current_revision() == BEFORE_NO_TRI_MONTHLY


def test_other_plans_come_through_the_tri_monthly_removal(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, BEFORE_NO_TRI_MONTHLY)
    with get_engine().begin() as connection:
        connection.exec_driver_sql(SEED_CUSTOMER)
        connection.exec_driver_sql(SEED_STAFF_MEMBER)
        connection.exec_driver_sql(
            "INSERT INTO prices (plan, amount_agorot, valid_from_month,"
            " created_at) VALUES ('monthly', 25000, '2026-11',"
            " '2026-11-01 09:00:00.000000')"
        )
        connection.exec_driver_sql(
            "INSERT INTO plan_choices (customer_id, plan, start_month, end_month,"
            " unit_price_agorot, chosen_at, chosen_by, staff_user_id) VALUES"
            " (1, 'monthly', '2026-11', '2026-11', 25000,"
            " '2026-11-03 09:00:00.000000', 'staff', 1)"
        )
    prices, choices = price_rows(), plan_choice_rows()
    triggers = trigger_names()

    command.upgrade(alembic_config, NO_TRI_MONTHLY)

    assert price_rows() == prices
    assert plan_choice_rows() == choices
    assert trigger_names() == triggers
    with get_engine().begin() as connection, pytest.raises(IntegrityError):
        connection.exec_driver_sql("DELETE FROM plan_choices")


# --- Punch card terms (4877dd9d28d1, decision 0059) ---

CARD_TERMS = "4877dd9d28d1"


def test_a_card_stops_the_card_terms_upgrade(alembic_config: Config) -> None:
    command.upgrade(alembic_config, NO_TRI_MONTHLY)
    with get_engine().begin() as connection:
        connection.exec_driver_sql(SEED_CUSTOMER)
        # A card on the old terms: bought in November, expiring 1 January.
        connection.exec_driver_sql(SEED_CARD.replace("2027-02-01", "2027-01-01"))

    with pytest.raises(RuntimeError, match="can't change the punch card terms"):
        command.upgrade(alembic_config, CARD_TERMS)

    assert current_revision() == NO_TRI_MONTHLY


def test_the_card_terms_downgrade_restores_the_old_terms(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, CARD_TERMS)
    triggers = checkins_triggers()

    command.downgrade(alembic_config, NO_TRI_MONTHLY)

    assert checkins_triggers() == triggers
    with get_engine().begin() as connection:
        connection.exec_driver_sql(SEED_CUSTOMER)
        # The old expiry is accepted again, and the new one refused.
        connection.exec_driver_sql(SEED_CARD.replace("2027-02-01", "2027-01-01"))
        with pytest.raises(IntegrityError):
            connection.exec_driver_sql(SEED_CARD)


# --- Punch card partners (856e9a06e70d, decision 0057) ---

SEED_SECOND_CUSTOMER = SEED_CUSTOMER.replace("(1, 'Dana'", "(2, 'Dana'").replace(
    "+972501234567", "+972507654321"
)
SEED_PARTNER = (
    "INSERT INTO punch_card_partners (punch_card_id, customer_id,"
    " staff_user_id, created_at) VALUES (1, 2, 1, '2026-11-06 09:00:00.000000')"
)


def test_the_partners_downgrade_restores_the_check_in_trigger(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, CARD_TERMS)
    before = checkins_triggers()
    command.upgrade(alembic_config, "head")

    command.downgrade(alembic_config, CARD_TERMS)

    assert checkins_triggers() == before
    assert "punch_card_partners" not in table_names()
    assert "punch_card_partner_removals" not in table_names()
    with get_engine().begin() as connection:
        for statement in (SEED_CUSTOMER, SEED_SECOND_CUSTOMER, SEED_STAFF_MEMBER):
            connection.exec_driver_sql(statement)
        connection.exec_driver_sql(SEED_CARD)
        # Only the buyer may use the card again.
        with pytest.raises(IntegrityError, match="same customer's punch card"):
            connection.exec_driver_sql(
                "INSERT INTO checkins (customer_id, checked_in_at, method,"
                " staff_user_id, punch_card_id) VALUES"
                " (2, '2026-11-07 09:00:00.000000', 'manual', 1, 1)"
            )


def test_a_partner_link_stops_the_partners_downgrade(alembic_config: Config) -> None:
    command.upgrade(alembic_config, PARTNERS)
    with get_engine().begin() as connection:
        for statement in (SEED_CUSTOMER, SEED_SECOND_CUSTOMER, SEED_STAFF_MEMBER):
            connection.exec_driver_sql(statement)
        connection.exec_driver_sql(SEED_CARD)
        connection.exec_driver_sql(SEED_PARTNER)

    with pytest.raises(RuntimeError, match="can't remove punch card partners"):
        command.downgrade(alembic_config, CARD_TERMS)

    assert current_revision() == PARTNERS


# --- Health forms may end on the day they're signed (54d5cb7b8373, 0062) ---

FORMS_END_ON_SIGNING_DAY = "54d5cb7b8373"
PARTNERS = "856e9a06e70d"


SEED_FORM = (
    "INSERT INTO health_forms (customer_id, form_version, answers_json,"
    " needs_doctor_note, signer_name, signed_by_guardian, signed_on,"
    " expires_on, document, created_at) VALUES (1, '2026-11', '{}', 0,"
    " 'Dana Levi', 0, ?, ?, CAST('%PDF-1' AS BLOB),"
    " '2026-11-04 10:00:00.000000')"
)


def add_form(connection: Connection, signed_on: str, expires_on: str) -> None:
    connection.exec_driver_sql(SEED_FORM, (signed_on, expires_on))


def health_form_rows() -> list[tuple[object, ...]]:
    with get_engine().connect() as connection:
        return connection.exec_driver_sql(
            "SELECT * FROM health_forms ORDER BY id"
        ).fetchall()


def health_forms_triggers() -> set[str]:
    with get_engine().connect() as connection:
        return set(
            connection.exec_driver_sql(
                "SELECT sql FROM sqlite_master"
                " WHERE type = 'trigger' AND tbl_name = 'health_forms'"
            ).scalars()
        )


def test_health_forms_come_through_the_check_change(alembic_config: Config) -> None:
    command.upgrade(alembic_config, PARTNERS)
    with get_engine().begin() as connection:
        connection.exec_driver_sql(SEED_CUSTOMER)
        add_form(connection, "2026-11-04", "2027-11-03")
    forms, triggers = health_form_rows(), health_forms_triggers()

    command.upgrade(alembic_config, FORMS_END_ON_SIGNING_DAY)

    assert health_form_rows() == forms
    assert health_forms_triggers() == triggers
    assert len(triggers) == 2
    with get_engine().begin() as connection:
        # A form signed on 31 December ends that day; one ending earlier
        # is still refused.
        add_form(connection, "2026-12-31", "2026-12-31")
        with pytest.raises(IntegrityError):
            add_form(connection, "2026-12-31", "2026-12-30")
        with pytest.raises(IntegrityError, match="append-only"):
            connection.exec_driver_sql("DELETE FROM health_forms")


def test_a_one_day_form_stops_the_check_downgrade(alembic_config: Config) -> None:
    command.upgrade(alembic_config, FORMS_END_ON_SIGNING_DAY)
    with get_engine().begin() as connection:
        connection.exec_driver_sql(SEED_CUSTOMER)
        add_form(connection, "2026-12-31", "2026-12-31")

    with pytest.raises(RuntimeError, match="can't undo"):
        command.downgrade(alembic_config, PARTNERS)

    assert current_revision() == FORMS_END_ON_SIGNING_DAY


def test_the_check_downgrade_refuses_one_day_forms_again(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, FORMS_END_ON_SIGNING_DAY)
    command.downgrade(alembic_config, PARTNERS)

    with get_engine().begin() as connection:
        connection.exec_driver_sql(SEED_CUSTOMER)
        add_form(connection, "2026-11-04", "2027-11-03")
        with pytest.raises(IntegrityError):
            add_form(connection, "2026-12-31", "2026-12-31")


# --- Check-in cancellations (0f4d07f7ad5e, requested change 7) ---

OPENING_HOURS = "a4a5fe7c79f3"
CHECKIN_CANCELLATIONS = "0f4d07f7ad5e"

SEED_CHECKIN = (
    "INSERT INTO checkins (customer_id, checked_in_at, method, staff_user_id)"
    " VALUES (1, '2026-11-05 09:00:00.000000', 'manual', 1)"
)


def trigger_sql(*names: str) -> dict[str, str]:
    with get_engine().connect() as connection:
        return {
            name: connection.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?",
                (name,),
            ).scalar_one()
            for name in names
        }


# The two rewritten, and the one created again to keep its place first.
REWRITTEN_TRIGGERS = (
    "checkins_card_entries",
    "checkins_same_customer_card",
    "punch_card_partner_removals_before_use",
)


def test_the_cancellations_downgrade_restores_the_triggers(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, OPENING_HOURS)
    before = trigger_sql(*REWRITTEN_TRIGGERS)
    command.upgrade(alembic_config, CHECKIN_CANCELLATIONS)
    assert trigger_sql(*REWRITTEN_TRIGGERS) != before

    command.downgrade(alembic_config, OPENING_HOURS)

    assert trigger_sql(*REWRITTEN_TRIGGERS) == before
    assert "checkin_cancellations" not in table_names()


def test_a_cancellation_stops_the_cancellations_downgrade(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, CHECKIN_CANCELLATIONS)
    with get_engine().begin() as connection:
        for statement in (SEED_CUSTOMER, SEED_STAFF_MEMBER, SEED_CHECKIN):
            connection.exec_driver_sql(statement)
        connection.exec_driver_sql(
            "INSERT INTO checkin_cancellations (checkin_id, staff_user_id,"
            " created_at) VALUES (1, 1, '2026-11-05 10:00:00.000000')"
        )

    with pytest.raises(RuntimeError, match="can't remove check-in cancellations"):
        command.downgrade(alembic_config, OPENING_HOURS)

    assert current_revision() == CHECKIN_CANCELLATIONS


# --- Customer groups (60578658abcf) ---

PARENT_FORMS = "35006843663e"
CUSTOMER_GROUPS = "60578658abcf"


def test_a_group_stops_the_groups_downgrade(alembic_config: Config) -> None:
    command.upgrade(alembic_config, CUSTOMER_GROUPS)
    with get_engine().begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO customer_groups (name, created_at)"
            " VALUES ('Drivers', '2026-12-20 10:00:00.000000')"
        )

    with pytest.raises(RuntimeError, match="can't remove customer groups"):
        command.downgrade(alembic_config, PARENT_FORMS)

    assert current_revision() == CUSTOMER_GROUPS


# --- Group prices (2e86be830c76) ---

GROUP_PRICES = "2e86be830c76"


def seed_regular_prices() -> None:
    with get_engine().begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO prices (id, plan, amount_agorot, valid_from_month,"
            " created_at) VALUES"
            " (3, 'monthly', 25000, '2026-11', '2026-10-30 09:00:00.000000'),"
            " (7, 'single_entry', 4000, '2026-12', '2026-10-31 09:00:00.000000')"
        )


def test_existing_prices_become_regular_and_come_back_unchanged(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, CUSTOMER_GROUPS)
    seed_regular_prices()
    before = price_rows()

    command.upgrade(alembic_config, GROUP_PRICES)
    with get_engine().connect() as connection:
        rows = connection.exec_driver_sql(
            "SELECT id, plan, amount_agorot, valid_from_month, created_at,"
            " for_groups FROM prices ORDER BY id"
        ).all()
    assert [tuple(row) for row in rows] == [
        (3, "monthly", 25000, "2026-11", "2026-10-30 09:00:00.000000", 0),
        (7, "single_entry", 4000, "2026-12", "2026-10-31 09:00:00.000000", 0),
    ]

    command.downgrade(alembic_config, CUSTOMER_GROUPS)
    assert price_rows() == before


def test_a_group_price_stops_the_group_prices_downgrade(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, GROUP_PRICES)
    with get_engine().begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO prices (plan, for_groups, amount_agorot,"
            " valid_from_month, created_at) VALUES"
            " ('monthly', 1, 15000, '2026-12', '2026-12-20 09:00:00.000000')"
        )

    with pytest.raises(RuntimeError, match="can't remove group prices"):
        command.downgrade(alembic_config, CUSTOMER_GROUPS)

    assert current_revision() == GROUP_PRICES


# --- Paper punch cards (7c1d5e2a94b3, requested change 8) ---

PAPER_CARDS = "7c1d5e2a94b3"
CARD_TRIGGERS = (
    "checkins_card_entries",
    "checkins_same_customer_card",
    "punch_card_partners_not_the_buyer",
    "punch_cards_no_update",
    "punch_cards_no_delete",
)


def all_rows(table: str) -> list[tuple[object, ...]]:
    with get_engine().connect() as connection:
        rows = connection.exec_driver_sql(f"SELECT * FROM {table} ORDER BY id")  # noqa: S608
        return [tuple(row) for row in rows]


def test_cards_come_through_the_paper_cards_rebuild_and_back(
    alembic_config: Config,
) -> None:
    command.upgrade(alembic_config, GROUP_PRICES)
    with get_engine().begin() as connection:
        for statement in (
            SEED_CUSTOMER,
            SEED_SECOND_CUSTOMER,
            SEED_STAFF_MEMBER,
            SEED_CARD,
            SEED_PARTNER,
            "INSERT INTO checkins (customer_id, checked_in_at, method,"
            " staff_user_id, punch_card_id) VALUES"
            " (2, '2026-11-07 09:00:00.000000', 'manual', 1, 1)",
        ):
            connection.exec_driver_sql(statement)
    tables = ("punch_cards", "punch_card_partners", "checkins")
    before = {table: all_rows(table) for table in tables}
    triggers, sql = checkins_triggers(), trigger_sql(*CARD_TRIGGERS)

    command.upgrade(alembic_config, PAPER_CARDS)

    # The same card, now saying it has 15 entries and wasn't from paper.
    assert all_rows("punch_cards") == [(*before["punch_cards"][0], 15, 0)]
    assert all_rows("punch_card_partners") == before["punch_card_partners"]
    assert all_rows("checkins") == before["checkins"]
    assert checkins_triggers() == triggers | {"checkins_card_not_cancelled"}

    command.downgrade(alembic_config, GROUP_PRICES)

    assert {table: all_rows(table) for table in tables} == before
    assert checkins_triggers() == triggers
    assert trigger_sql(*CARD_TRIGGERS) == sql
    assert "punch_card_cancellations" not in table_names()


def test_a_paper_card_stops_the_paper_cards_downgrade(alembic_config: Config) -> None:
    command.upgrade(alembic_config, PAPER_CARDS)
    with get_engine().begin() as connection:
        for statement in (SEED_CUSTOMER, SEED_STAFF_MEMBER):
            connection.exec_driver_sql(statement)
        connection.exec_driver_sql(
            "INSERT INTO punch_cards (customer_id, price_agorot, bought_month,"
            " expires_on, bought_at, bought_by, staff_user_id, entries,"
            " from_paper) VALUES (1, 0, '2027-01', '2027-04-01',"
            " '2027-01-05 09:00:00.000000', 'staff', 1, 6, 1)"
        )

    with pytest.raises(RuntimeError, match="can't remove paper punch cards"):
        command.downgrade(alembic_config, GROUP_PRICES)

    assert current_revision() == PAPER_CARDS
