"""The ``punch_cards`` table: one row per punch card bought (design doc:
"Punch cards", "Data model"; decisions 0042, 0059).

A card has ``CARD_ENTRIES`` entries, bought for one price. The price is
copied in when it's bought, so later price changes never reach it and past
reports regenerate identically. Expiry is fixed by the month it was bought:
bought in month X, it's valid to the end of month X+2, and ``expires_on``
is the 1st of month X+3, the first Israel-local day it no longer counts (a
CHECK ties it to ``bought_month``). Unlike ``health_forms.expires_on``,
which is the last valid day.

The balance is never stored: it's ``CARD_ENTRIES`` minus the check-ins
charged to the card (``checkins.punch_card_id``). A trigger on ``checkins``
refuses one entry too many and a check-in charged to another customer's
card.

Rows are only ever added, never changed or deleted (triggers in the
migration refuse both). The rules the database can't check (one active card
at a time, never alongside a monthly plan, not expired on the day) live in ``app.core.punch_cards``.
"""

from datetime import date, datetime

from sqlalchemy import CheckConstraint, Enum, ForeignKey, Index, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.clock import utc_now
from app.core.models.base import Base
from app.core.models.customers import Customer
from app.core.models.plan_choices import ChosenBy
from app.core.models.staff import StaffUser
from app.core.months import Month

# Entries on every card (decision 0059). The ``checkins`` trigger that
# refuses one too many holds the same number: changing it needs a migration.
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

    customer: Mapped[Customer] = relationship()
    staff: Mapped[StaffUser | None] = relationship()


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
