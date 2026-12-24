"""add parent forms: an under-18's health form waiting for a parent's
signature, and the emails asking for it.

Revision ID: 35006843663e
Revises: 0f4d07f7ad5e
Create Date: 2026-12-20 09:34:03.426294+00:00

Two new, empty tables; no existing rows are touched and nothing is rebuilt.

Autogenerate can't see triggers, so these are written by hand:

- ``parent_forms``: rows can't be updated or deleted.
- ``parent_form_emails``: rows can't be deleted, and the only updates
  allowed fill in ``outcome`` and ``health_form_id``, each once, from NULL.

SQLite drops a table's triggers with it, so a later migration that rebuilds
either table (batch mode) must create them again;
tests/test_models_parent_forms.py checks they exist at head.

``downgrade()`` drops both tables: the waiting forms, and the record of
which address each form was signed from, are lost. The signed forms
themselves (``health_forms``) stay.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "35006843663e"
down_revision: str | Sequence[str] | None = "0f4d07f7ad5e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FIXED = (
    "id",
    "parent_form_id",
    "address",
    "token_hash",
    "staff_user_id",
    "created_at",
)
_SET_ONCE = ("outcome", "health_form_id")
_NOT_ALLOWED = " OR ".join(
    [f"NEW.{column} IS NOT OLD.{column}" for column in _FIXED]
    + [
        f"(OLD.{column} IS NOT NULL AND NEW.{column} IS NOT OLD.{column})"
        for column in _SET_ONCE
    ]
)

TRIGGERS = (
    "CREATE TRIGGER parent_forms_no_update BEFORE UPDATE ON parent_forms"
    " BEGIN SELECT RAISE(ABORT, 'parent_forms is append-only'); END",
    "CREATE TRIGGER parent_forms_no_delete BEFORE DELETE ON parent_forms"
    " BEGIN SELECT RAISE(ABORT, 'parent_forms is append-only'); END",
    "CREATE TRIGGER parent_form_emails_set_once"
    f" BEFORE UPDATE ON parent_form_emails WHEN {_NOT_ALLOWED}"
    " BEGIN SELECT RAISE(ABORT,"
    " 'parent_form_emails: only the outcome and the signed form are filled in,"
    " once'); END",
    "CREATE TRIGGER parent_form_emails_no_delete"
    " BEFORE DELETE ON parent_form_emails"
    " BEGIN SELECT RAISE(ABORT, 'parent_form_emails is append-only'); END",
)


def upgrade() -> None:
    op.create_table(
        "parent_forms",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("form_version", sa.Text(), nullable=False),
        sa.Column("answers_json", sa.Text(), nullable=False),
        sa.Column(
            "needs_doctor_note",
            sa.Boolean(create_constraint=True, name="needs_doctor_note"),
            nullable=False,
        ),
        sa.Column("filled_on", sa.Date(), nullable=False),
        sa.Column("expires_on", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "date(expires_on) IS expires_on",
            name=op.f("ck_parent_forms_expires_on_is_a_date"),
        ),
        sa.CheckConstraint(
            "date(filled_on) IS filled_on",
            name=op.f("ck_parent_forms_filled_on_is_a_date"),
        ),
        sa.CheckConstraint(
            "expires_on >= filled_on",
            name=op.f("ck_parent_forms_expires_on_or_after_filled"),
        ),
        sa.CheckConstraint(
            "json_valid(answers_json)",
            name=op.f("ck_parent_forms_answers_json_is_json"),
        ),
        sa.CheckConstraint(
            "length(form_version) BETWEEN 1 AND 20",
            name=op.f("ck_parent_forms_version_length"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customers.id"],
            name=op.f("fk_parent_forms_customer_id_customers"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_parent_forms")),
    )
    with op.batch_alter_table("parent_forms", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_parent_forms_customer_id"),
            ["customer_id", "id"],
            unique=False,
        )

    op.create_table(
        "parent_form_emails",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("parent_form_id", sa.Integer(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("staff_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column(
            "outcome",
            sa.Enum(
                "sent",
                "failed",
                name="outcome",
                native_enum=False,
                create_constraint=True,
                length=20,
            ),
            nullable=True,
        ),
        sa.Column("health_form_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "length(token_hash) = 64 AND token_hash NOT GLOB '*[^0-9a-f]*'",
            name=op.f("ck_parent_form_emails_token_hash_is_sha256_hex"),
        ),
        sa.CheckConstraint(
            "length(address) BETWEEN 3 AND 254",
            name=op.f("ck_parent_form_emails_address_length"),
        ),
        sa.ForeignKeyConstraint(
            ["health_form_id"],
            ["health_forms.id"],
            name=op.f("fk_parent_form_emails_health_form_id_health_forms"),
        ),
        sa.ForeignKeyConstraint(
            ["parent_form_id"],
            ["parent_forms.id"],
            name=op.f("fk_parent_form_emails_parent_form_id_parent_forms"),
        ),
        sa.ForeignKeyConstraint(
            ["staff_user_id"],
            ["staff_users.id"],
            name=op.f("fk_parent_form_emails_staff_user_id_staff_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_parent_form_emails")),
        sa.UniqueConstraint(
            "health_form_id", name=op.f("uq_parent_form_emails_health_form_id")
        ),
        sa.UniqueConstraint(
            "token_hash", name=op.f("uq_parent_form_emails_token_hash")
        ),
    )
    with op.batch_alter_table("parent_form_emails", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_parent_form_emails_parent_form_id"),
            ["parent_form_id", "id"],
            unique=False,
        )
        batch_op.create_index(
            "uq_parent_form_emails_one_signature",
            ["parent_form_id"],
            unique=True,
            sqlite_where=sa.text("health_form_id IS NOT NULL"),
        )

    for trigger in TRIGGERS:
        op.execute(trigger)


def downgrade() -> None:
    # Dropping a table drops its indexes and triggers too.
    op.drop_table("parent_form_emails")
    op.drop_table("parent_forms")
