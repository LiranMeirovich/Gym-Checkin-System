"""The ``customer_groups`` and ``customer_group_changes`` tables: the gym's
special groups and who is in one (design doc: "Special groups", "Data
model").

Groups are data, not code: the manager names them in the app. A customer is
in at most one group, and which one is the newest ``customer_group_changes``
row: a change adds a row, so a past month's report can tell who was in a
group then and regenerates the same. Those rows are only ever added
(triggers in the migration refuse UPDATE and DELETE). A group's name can be
changed; who changed it is in the activity log.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.clock import utc_now
from app.core.models.base import Base
from app.core.models.customers import Customer
from app.core.models.staff import StaffUser


class CustomerGroup(Base):
    __tablename__ = "customer_groups"
    __table_args__ = (
        CheckConstraint("length(name) BETWEEN 1 AND 50", name="name_length"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now)


class CustomerGroupChange(Base):
    __tablename__ = "customer_group_changes"
    __table_args__ = (Index(None, "customer_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No cascade: customers and groups are never deleted.
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    # The group from now on; NULL when the customer left their group.
    group_id: Mapped[int | None] = mapped_column(ForeignKey("customer_groups.id"))
    staff_user_id: Mapped[int] = mapped_column(ForeignKey("staff_users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    customer: Mapped[Customer] = relationship()
    group: Mapped[CustomerGroup | None] = relationship()
    staff: Mapped[StaffUser] = relationship()
