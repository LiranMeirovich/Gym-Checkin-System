"""The ``parent_forms`` and ``parent_form_emails`` tables: an under-18's
health form waiting for a parent's signature, and the emails asking for it.

The child fills in the form and gives a parent's email. Nothing is signed
yet, so it isn't a ``health_forms`` row: that one, with its PDF, is made
when the parent signs from the link in the email.

- ``parent_forms``: one row per form a child filled in, only ever added
  (triggers in the migration refuse UPDATE and DELETE). The customer's
  newest row is the one that counts; filling the form in again adds a row.
- ``parent_form_emails``: one row per email, with the address it went to
  and its link's token, stored only as a SHA-256 hash. The newest email's
  link is the one that works. Two columns are filled in later, each once,
  from empty: ``outcome`` when sending finishes, and ``health_form_id``
  when the parent signs from this link, so the signed form leads back to
  the address it was signed from. A trigger refuses any other change, and
  every DELETE.

The rules the database can't check (who needs a parent, which link works,
when an email may be sent again) live in ``app.core.parent_approvals``.
"""

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.clock import utc_now
from app.core.models.base import Base
from app.core.models.customers import Customer
from app.core.models.health_forms import HealthForm
from app.core.models.report_deliveries import EmailOutcome
from app.core.models.staff import StaffUser

# The longest address the gym settings accept too.
ADDRESS_MAX_LENGTH = 254


class ParentForm(Base):
    __tablename__ = "parent_forms"
    __table_args__ = (
        CheckConstraint("date(filled_on) IS filled_on", name="filled_on_is_a_date"),
        CheckConstraint("date(expires_on) IS expires_on", name="expires_on_is_a_date"),
        CheckConstraint("expires_on >= filled_on", name="expires_on_or_after_filled"),
        CheckConstraint("json_valid(answers_json)", name="answers_json_is_json"),
        CheckConstraint("length(form_version) BETWEEN 1 AND 20", name="version_length"),
        # The customer's newest form.
        Index(None, "customer_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No cascade: customers are deactivated, never deleted.
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    # These three are copied to the signed form (``health_forms``).
    form_version: Mapped[str] = mapped_column(Text)
    answers_json: Mapped[str] = mapped_column(Text)
    needs_doctor_note: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="needs_doctor_note")
    )
    # Israel-local calendar dates. Unsigned, the form lets the child in
    # through ``expires_on``.
    filled_on: Mapped[date]
    expires_on: Mapped[date]
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    customer: Mapped[Customer] = relationship()


class ParentFormEmail(Base):
    __tablename__ = "parent_form_emails"
    __table_args__ = (
        CheckConstraint(
            f"length(address) BETWEEN 3 AND {ADDRESS_MAX_LENGTH}",
            name="address_length",
        ),
        # A SHA-256 hex digest and nothing else, so a plain token can't be
        # stored by mistake (as on ``device_sessions.token_hash``).
        CheckConstraint(
            "length(token_hash) = 64 AND token_hash NOT GLOB '*[^0-9a-f]*'",
            name="token_hash_is_sha256_hex",
        ),
        # A form's newest email.
        Index(None, "parent_form_id", "id"),
        # A form is signed at most once, from whichever link. Named by hand:
        # the naming convention would give it the index above's name.
        Index(
            "uq_parent_form_emails_one_signature",
            "parent_form_id",
            unique=True,
            sqlite_where=text("health_form_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No cascade: the forms are never deleted.
    parent_form_id: Mapped[int] = mapped_column(ForeignKey("parent_forms.id"))
    address: Mapped[str] = mapped_column(Text)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    # Who sent it; empty when the child's own phone did.
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)
    # Empty while the email is going out.
    outcome: Mapped[EmailOutcome | None] = mapped_column(
        Enum(
            EmailOutcome,
            name="outcome",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda members: [m.value for m in members],
        )
    )
    # The form the parent signed from this email's link.
    health_form_id: Mapped[int | None] = mapped_column(
        ForeignKey("health_forms.id"), unique=True
    )

    parent_form: Mapped[ParentForm] = relationship()
    staff: Mapped[StaffUser | None] = relationship()
    health_form: Mapped[HealthForm | None] = relationship()
