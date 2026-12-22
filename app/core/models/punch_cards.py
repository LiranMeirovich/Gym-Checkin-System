"""The ``punch_cards`` table: one row per punch card bought (design doc:
"Punch cards", "Data model"; decisions 0042, 0059).

A card has ``entries`` entries, bought for one price: ``CARD_ENTRIES``,
unless it was entered from a paper card (``from_paper``, requested change
8), which is free and has whatever the paper card had left. The price is
copied in when it's bought, so later price changes never reach it and past
reports regenerate identically. Expiry is fixed by the month it was bought:
bought in month X, it's valid to the end of month X+2, and ``expires_on``
is the 1st of month X+3, the first Israel-local day it no longer counts (a
CHECK ties it to ``bought_month``). Unlike ``health_forms.expires_on``,
which is the last valid day.

The balance is never stored: it's ``entries`` minus the check-ins charged
to the card (``checkins.punch_card_id``). Triggers on ``checkins`` refuse
one entry too many, a cancelled card and another customer's card.

Rows are only ever added, never changed or deleted (triggers in the
migration refuse both). The rules the database can't check (one active card
at a time, never alongside a monthly plan, not expired on the day) live in ``app.core.punch_cards``.
"""

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    Integer,
    exists,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import ColumnElement

from app.core.clock import utc_now
from app.core.models.base import Base
from app.core.models.customers import Customer
from app.core.models.plan_choices import ChosenBy
from app.core.models.staff import StaffUser
from app.core.months import Month

# Entries on every card sold (decision 0059), and the most a paper card can
# have left. Two CHECKs below hold the same number: changing it needs a
# migration.
CARD_ENTRIES = 15


class PunchCard(Base):
    __tablename__ = "punch_cards"
    __table_args__ = (
        # A real month in YYYY-MM, as on ``prices.valid_from_month``.
        CheckConstraint(
            "length(bought_month) = 7"
            " AND bought_month >= '1000-01'"
            " AND date(bought_month || '-01') IS bought_month || '-01'",
            name="bought_month_is_a_month",
        ),
        # The 1st of the third month after the one it was bought in
        # (decision 0059). "IS", not "=": a NULL CHECK would pass.
        CheckConstraint(
            "expires_on IS date(bought_month || '-01', '+3 months')",
            name="expires_after_two_more_months",
        ),
        CheckConstraint(
            "typeof(price_agorot) = 'integer' AND price_agorot >= 0",
            name="price_is_whole_agorot",
        ),
        # A staff member's purchase says who; a customer's names no one.
        CheckConstraint(
            "(bought_by = 'staff') = (staff_user_id IS NOT NULL)",
            name="staff_purchase_names_staff",
        ),
        CheckConstraint(
            "typeof(entries) = 'integer' AND entries BETWEEN 1 AND 15",
            name="entries_from_1_to_15",
        ),
        CheckConstraint("from_paper OR entries = 15", name="bought_card_is_full"),
        CheckConstraint(
            "NOT from_paper OR (price_agorot = 0 AND bought_by = 'staff')",
            name="paper_card_is_free_and_by_staff",
        ),
        Index(None, "customer_id", "bought_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No cascade: customers are deactivated, never deleted.
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    # The whole card's price, copied from the price table when bought.
    price_agorot: Mapped[int] = mapped_column(Integer)
    # The Israel month it was bought in; the report charges it there.
    bought_month: Mapped[Month]
    # The first Israel-local day it no longer counts.
    expires_on: Mapped[date]
    bought_at: Mapped[datetime] = mapped_column(default=utc_now)
    bought_by: Mapped[ChosenBy] = mapped_column(
        Enum(
            ChosenBy,
            name="bought_by",
            native_enum=False,
            create_constraint=True,
            length=20,
            values_callable=lambda who: [w.value for w in who],
        )
    )
    # Set when staff bought it at a manual check-in: who.
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id"))
    entries: Mapped[int] = mapped_column(Integer, default=CARD_ENTRIES)
    # Entered by staff from the customer's paper card, not bought here.
    from_paper: Mapped[bool] = mapped_column(
        Boolean(create_constraint=True, name="from_paper"), default=False
    )

    customer: Mapped[Customer] = relationship()
    staff: Mapped[StaffUser | None] = relationship()
    # Set once a paper card was cancelled; it then no longer counts.
    cancellation: Mapped["PunchCardCancellation | None"] = relationship(
        back_populates="card"
    )


class PunchCardCancellation(Base):
    """A paper card entered by mistake (a mistyped number, the wrong
    customer), cancelled by the manager or owner: it stops counting, and its
    past check-ins stay. At most once per card (unique), and never a card
    that was bought (a trigger); rows are only ever added."""

    __tablename__ = "punch_card_cancellations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No cascade: cards are never deleted.
    punch_card_id: Mapped[int] = mapped_column(
        ForeignKey("punch_cards.id"), unique=True
    )
    # Who cancelled it.
    staff_user_id: Mapped[int] = mapped_column(ForeignKey("staff_users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    card: Mapped[PunchCard] = relationship(back_populates="cancellation")
    staff: Mapped[StaffUser] = relationship()


def card_not_cancelled(before: datetime | None = None) -> ColumnElement[bool]:
    """True for a card that wasn't cancelled, or wasn't yet at ``before``
    (the report's month end)."""
    cancelled = exists().where(PunchCardCancellation.punch_card_id == PunchCard.id)
    if before is not None:
        cancelled = cancelled.where(PunchCardCancellation.created_at < before)
    return ~cancelled


class PunchCardPartner(Base):
    """A partner linked to a punch card by staff (decision 0057): the card's
    entries pay for the partner's check-ins too.

    A card has at most one partner whose link isn't removed, never its own
    buyer. A link is removed (``PunchCardPartnerRemoval``) only before the
    partner's first check-in on the card; after that it's fixed for the
    card's life. Triggers in the migration enforce all three, and refuse
    UPDATE and DELETE: rows are only ever added. The rules that depend on
    the day (the card counts, the partner has no monthly plan or card of
    their own) live in ``app.core.punch_cards``.
    """

    __tablename__ = "punch_card_partners"
    __table_args__ = (Index(None, "punch_card_id"), Index(None, "customer_id"))

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # No cascade: cards and customers are never deleted.
    punch_card_id: Mapped[int] = mapped_column(ForeignKey("punch_cards.id"))
    # The partner.
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id"))
    # Who linked them: only staff do (the manager or the owner).
    staff_user_id: Mapped[int] = mapped_column(ForeignKey("staff_users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    card: Mapped[PunchCard] = relationship()
    customer: Mapped[Customer] = relationship()
    staff: Mapped[StaffUser] = relationship()


class PunchCardPartnerRemoval(Base):
    """A partner link removed by mistake, before the partner checked in on
    the card (decision 0057). A link is removed at most once (unique);
    rows are only ever added."""

    __tablename__ = "punch_card_partner_removals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    partner_id: Mapped[int] = mapped_column(
        ForeignKey("punch_card_partners.id"), unique=True
    )
    # Who removed it.
    staff_user_id: Mapped[int] = mapped_column(ForeignKey("staff_users.id"))
    created_at: Mapped[datetime] = mapped_column(default=utc_now)

    partner: Mapped[PunchCardPartner] = relationship()
    staff: Mapped[StaffUser] = relationship()
