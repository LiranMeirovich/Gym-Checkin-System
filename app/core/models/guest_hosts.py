"""The ``guest_hosts`` table: whose guest a single-entry customer is (design
doc: "Guests"; decision 0074).

A host belongs to one plan choice, always a single entry (a trigger in the
migration checks), so it counts for that choice's month and disappears when
the choice is corrected to another plan. It's free text: nothing links it to
a customer. The newest row for a choice is the one that counts; one with no
name says the customer isn't a guest after all. Rows are only ever added,
never changed or deleted (triggers refuse both).
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.clock import utc_now
from app.core.models.base import Base
from app.core.models.plan_choices import PlanChoice
from app.core.models.staff import StaffUser


class GuestHost(Base):
    __tablename__ = "guest_hosts"
    __table_args__ = (
        CheckConstraint(
            "host_name IS NULL OR length(host_name) BETWEEN 1 AND 60",
            name="host_name_length",
        ),
        # A choice's newest host.
        Index(None, "plan_choice_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_choice_id: Mapped[int] = mapped_column(ForeignKey("plan_choices.id"))
    # NULL when a manager removed the host.
    host_name: Mapped[str | None] = mapped_column(Text)
    # NULL when the customer typed it on their phone.
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    choice: Mapped[PlanChoice] = relationship()
    staff: Mapped[StaffUser | None] = relationship()
