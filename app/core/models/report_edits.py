"""The ``report_edits`` table: a manager's change to what one customer pays
in a month's report, before it's approved (design doc: "Monthly report").

An edit belongs to a month and a customer, not to one generation of the
report (a ``reports`` row), so it's applied again each time the month is
generated. A customer's newest row for a month is the one that counts; one
with no amount puts them back on the calculated amount. Rows are only ever
added, never changed or deleted (triggers in the migration refuse both).

``calculated_agorot`` is what the report had calculated when the edit was
made, so the screen can tell when that has changed since.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.clock import utc_now
from app.core.models.base import Base
from app.core.models.customers import Customer
from app.core.models.staff import StaffUser
from app.core.months import Month


class ReportEdit(Base):
    __tablename__ = "report_edits"
    __table_args__ = (
        # A real month in YYYY-MM, as on ``reports.month``.
        CheckConstraint(
            "length(month) = 7"
            " AND month >= '1000-01'"
            " AND date(month || '-01') IS month || '-01'",
            name="month_is_a_month",
        ),
        CheckConstraint(
            "amount_agorot IS NULL"
            " OR (typeof(amount_agorot) = 'integer' AND amount_agorot >= 0)",
            name="amount_is_whole_agorot",
        ),
        CheckConstraint(
            "typeof(calculated_agorot) = 'integer' AND calculated_agorot >= 0",
            name="calculated_is_whole_agorot",
        ),
        # An edit says why; going back to the calculated amount doesn't.
        CheckConstraint(
            "(amount_agorot IS NULL) IS (reason IS NULL)",
            name="edit_has_a_reason",
        ),
        CheckConstraint(
            "reason IS NULL OR length(reason) BETWEEN 1 AND 200",
            name="reason_length",
        ),
        # A customer's newest edit for a month.
        Index(None, "month", "customer_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    month: Mapped[Month]
    # No cascade: customers are never deleted.
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    # What the customer pays instead; NULL to go back to the calculated
    # amount.
    amount_agorot: Mapped[int | None] = mapped_column(Integer)
    calculated_agorot: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str | None] = mapped_column(Text)
    staff_user_id: Mapped[int] = mapped_column(ForeignKey("staff_users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    customer: Mapped[Customer] = relationship()
    staff: Mapped[StaffUser] = relationship()
