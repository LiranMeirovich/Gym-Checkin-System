"""The ``checkins`` table: one row per visit (design doc: "Check-in flow",
"Data model").

A phone check-in names the device session it came from; a manual one
(milestone 3, feature 4) names the staff member who entered it. Exactly
one of the two is set, which a CHECK enforces.

Rows are only ever added, never changed or deleted (triggers in the
migration refuse both): single-entry billing counts these rows, so past
reports must regenerate identically. A check-in doesn't record which plan
choice it was billed under: a later correction (single entry to monthly)
changes which choice is active, and the report works that out from
``plan_choices``.

A check-in that used a punch card entry names the card
(``punch_card_id``); the card's balance is counted from these rows
(decision 0042). Triggers refuse a card of another customer's and one
entry more than the card has.

A check-in made by mistake is cancelled by adding a row to
``checkin_cancellations`` (requested change 7), never by changing the
check-in. A cancelled check-in counts nowhere: not for single entry, a
card's entries, the report or the repeat window. The card-entries trigger
and the partner-removal trigger skip cancelled check-ins too.

The rules the database can't check (a valid health form, the 4-hour
repeat window, a plan for the month, a card that hasn't expired, which
check-ins may still be cancelled) live in ``app.core.checkins``.
"""

from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    ColumnElement,
    Enum,
    ForeignKey,
    Index,
    Integer,
    exists,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.clock import utc_now
from app.core.models.base import Base
from app.core.models.customers import Customer
from app.core.models.phone_links import DeviceSession
from app.core.models.punch_cards import PunchCard
from app.core.models.staff import StaffUser


class CheckInMethod(StrEnum):
    """How a check-in was made. The values are what the database stores."""

    # The customer's linked phone, from the wall QR.
    PHONE = "phone"
    # A staff member at the desk (feature 4).
    MANUAL = "manual"


class CheckIn(Base):
    __tablename__ = "checkins"
    __table_args__ = (
        # A phone check-in names its phone and no staff member; a manual
        # one names the staff member and no phone.
        CheckConstraint(
            "(method = 'phone') = (device_session_id IS NOT NULL)"
            " AND (method = 'manual') = (staff_user_id IS NOT NULL)",
            name="method_names_its_source",
        ),
        Index(None, "customer_id", "checked_in_at"),
        # Everyone's check-ins in a stretch of time: today's on the
        # dashboard, a month's for the report.
        Index(None, "checked_in_at"),
        # A card's check-ins, for its balance.
        Index(None, "punch_card_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No cascade: customers are deactivated, never deleted.
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    checked_in_at: Mapped[datetime] = mapped_column(default=utc_now)
    method: Mapped[CheckInMethod] = mapped_column(
        Enum(
            CheckInMethod,
            name="checkin_method",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda methods: [m.value for m in methods],
        )
    )
    # Set for a phone check-in (a trigger checks it's the same customer's).
    device_session_id: Mapped[int | None] = mapped_column(
        ForeignKey("device_sessions.id")
    )
    # Set for a manual check-in: who entered it.
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"))
    # Set when the visit used one of the customer's punch card entries.
    punch_card_id: Mapped[int | None] = mapped_column(ForeignKey("punch_cards.id"))

    customer: Mapped[Customer] = relationship()
    device: Mapped[DeviceSession | None] = relationship()
    staff: Mapped[StaffUser | None] = relationship()
    punch_card: Mapped[PunchCard | None] = relationship()
    # Set once the check-in was cancelled; it then counts nowhere.
    cancellation: Mapped["CheckInCancellation | None"] = relationship(
        back_populates="checkin"
    )


class CheckInCancellation(Base):
    """A staff member cancelling a check-in made by mistake. A check-in is
    cancelled at most once (unique). Rows are only ever added (triggers in
    the migration refuse UPDATE and DELETE): who cancelled it, and when,
    stays on record."""

    __tablename__ = "checkin_cancellations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No cascade: check-ins are never deleted.
    checkin_id: Mapped[int] = mapped_column(ForeignKey("checkins.id"), unique=True)
    # Who cancelled it.
    staff_user_id: Mapped[int] = mapped_column(ForeignKey("staff_users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    checkin: Mapped[CheckIn] = relationship(back_populates="cancellation")
    staff: Mapped[StaffUser] = relationship()


def not_cancelled() -> ColumnElement[bool]:
    """True for a check-in that wasn't cancelled: the only ones that count
    for single entry, a card's entries, the report, the repeat window and a
    customer's last visit (requested change 7)."""
    return ~exists().where(CheckInCancellation.checkin_id == CheckIn.id)
