"""Existing paper punch cards (requested change 8, temporary): entering one
as a punch card, and cancelling one entered by mistake.

Customers hold paper cards from before the launch. Any staff member enters
one as the customer arrives: a free card (``PunchCard.from_paper``) with the
entries the paper card had left. From then on it's a card like any other
(``app.core.punch_cards``): the same expiry as one bought that month, one
active card at a time, the report shows it at 0.

Entering works only while the ``paper_cards`` setting is on
(``app.core.gym_settings``). It's refused in a month with a monthly plan,
which a manager clears first: a card never sits alongside one. Single entry
is allowed, as when linking a partner: the card pays from then on, and the
visits before it stay single entry.

A card is never changed, so a mistyped number is fixed by cancelling the
card and entering it again. A cancelled card stops counting, for a partner
too; its past check-ins stay charged to it. Only a paper card can be
cancelled, never a bought one, and also after the setting is off.

Every function works inside the caller's transaction and never commits.
Both changes are written to the activity log in the same transaction, with
``by`` as the actor. Whether ``by`` may make them is the route's check, not
this module's.
"""

from enum import StrEnum

from sqlalchemy.orm import Session

from app.core.activity_log import Action, Target, record
from app.core.clock import to_local, utc_now
from app.core.gym_settings import load_gym_settings
from app.core.models import (
    CARD_ENTRIES,
    ChosenBy,
    Customer,
    Plan,
    PunchCard,
    PunchCardCancellation,
    StaffUser,
)
from app.core.months import Month
from app.core.plans import covering_choice
from app.core.punch_cards import active_card, card_month, expiry_for


class Refusal(StrEnum):
    # Entering: the ``paper_cards`` setting is off.
    TURNED_OFF = "turned_off"
    CUSTOMER_INACTIVE = "customer_inactive"
    # Entering: a card counts for the customer already, their own or shared.
    PUNCH_CARD_ACTIVE = "punch_card_active"
    # Entering: a monthly plan covers this month.
    HAS_MONTHLY = "has_monthly"
    # Cancelling: the card was bought, not entered from paper.
    NOT_FROM_PAPER = "not_from_paper"
    ALREADY_CANCELLED = "already_cancelled"


class PaperCardRefusedError(ValueError):
    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


def add_paper_card(
    db: Session, customer: Customer, entries: int, *, by: StaffUser
) -> PunchCard:
    """Staff member ``by`` enters ``customer``'s paper card with ``entries``
    left, from 1 to ``CARD_ENTRIES`` (logged).

    Raises ``PaperCardRefusedError``: the setting is off, the customer is
    inactive, has an active card, or has a monthly plan this month, checked
    in that order. ``ValueError`` for a number out of range, which the
    route's schema refuses first.
    """
    if not 1 <= entries <= CARD_ENTRIES:
        raise ValueError(f"a paper card has 1 to {CARD_ENTRIES} entries left")
    if not load_gym_settings(db).paper_cards:
        raise PaperCardRefusedError(Refusal.TURNED_OFF)
    if not customer.active:
        raise PaperCardRefusedError(Refusal.CUSTOMER_INACTIVE)
    # One reading of the clock, so midnight can't split the day and month.
    now = utc_now()
    today = to_local(now).date()
    if active_card(db, customer, today) is not None:
        raise PaperCardRefusedError(Refusal.PUNCH_CARD_ACTIVE)
    covering = covering_choice(db, customer, Month.of(today))
    if covering is not None and covering.plan is Plan.MONTHLY:
        raise PaperCardRefusedError(Refusal.HAS_MONTHLY)

    stored = card_month(Month.of(today))
    card = PunchCard(
        customer_id=customer.id,
        price_agorot=0,
        bought_month=stored,
        expires_on=expiry_for(stored),
        bought_at=now,
        bought_by=ChosenBy.STAFF,
        staff_user_id=by.id,
        entries=entries,
        from_paper=True,
    )
    db.add(card)
    db.flush()
    record(
        db,
        by,
        Action.PUNCH_CARD_ADD_PAPER,
        Target.PUNCH_CARD,
        card.id,
        after={
            "customer_id": customer.id,
            "entries": card.entries,
            "expires_on": card.expires_on.isoformat(),
        },
    )
    return card


def cancel_paper_card(db: Session, card: PunchCard, *, by: StaffUser) -> None:
    """Staff member ``by`` cancels ``card``, entered from paper by mistake
    (logged). Its check-ins stay.

    Raises ``PaperCardRefusedError``: the card was bought, or was cancelled
    already.
    """
    if not card.from_paper:
        raise PaperCardRefusedError(Refusal.NOT_FROM_PAPER)
    if card.cancellation is not None:
        raise PaperCardRefusedError(Refusal.ALREADY_CANCELLED)
    db.add(PunchCardCancellation(card=card, staff_user_id=by.id, created_at=utc_now()))
    db.flush()
    record(
        db,
        by,
        Action.PUNCH_CARD_CANCEL_PAPER,
        Target.PUNCH_CARD,
        card.id,
        before={"customer_id": card.customer_id, "entries": card.entries},
    )
