"""Sharing a punch card with one partner (design doc: "Punch cards";
decision 0057).

The manager or owner links a partner to a customer's active card at the
desk. From then on the card counts for the partner too
(``app.core.punch_cards.active_card``): their check-ins use its entries,
and they choose no plan and buy no card while it's active. The link ends
with the card (it runs out or expires); nothing is written then.

Linking is refused unless the card counts today and has no partner, and
the partner is another active customer with no card counting for them (their
own or shared) and no monthly plan this month. Single entry is allowed:
the card pays for their check-ins from the link on, and the visits before
it stay single entry.

A link is removed only before the partner's first check-in on the card (a
mistake); after that it's fixed for the card's life. Database triggers back
up the rules that don't depend on the day: never the buyer, one partner at
a time, no removal once used.

Every function works inside the caller's transaction and never commits.
Linking and removing are written to the activity log in the same
transaction, with ``by`` as the actor. Whether ``by`` may do it is the
route's check (``Permission.PUNCH_CARDS_SHARE``), not this module's.
"""

from enum import StrEnum

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.core.activity_log import Action, Target, record
from app.core.clock import to_local, utc_now
from app.core.models import (
    CheckIn,
    Customer,
    Plan,
    PunchCard,
    PunchCardPartner,
    PunchCardPartnerRemoval,
    StaffUser,
    not_cancelled,
)
from app.core.months import Month
from app.core.plans import covering_choice
from app.core.punch_cards import active_card, card_balance, is_current_link


class Refusal(StrEnum):
    """Why a link or a removal was refused. The values are the API's error
    codes."""

    # The card has run out or expired.
    CARD_NOT_ACTIVE = "card_not_active"
    CARD_HAS_PARTNER = "card_has_partner"
    PARTNER_IS_BUYER = "partner_is_buyer"
    PARTNER_INACTIVE = "partner_inactive"
    # A card counts for the partner already: their own, or another shared.
    PARTNER_HAS_CARD = "partner_has_card"
    PARTNER_HAS_MONTHLY = "partner_has_monthly"
    # Removing: the card has no partner.
    NO_PARTNER = "no_partner"
    # Removing: the partner has checked in on the card; the link is fixed.
    PARTNER_USED_CARD = "partner_used_card"


class PartnerRefusedError(ValueError):
    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


def current_partner(db: Session, card: PunchCard) -> PunchCardPartner | None:
    """The card's partner link that wasn't removed, or ``None``. It stays
    after the card ends: the partner used it."""
    return db.scalar(
        select(PunchCardPartner).where(
            PunchCardPartner.punch_card_id == card.id, is_current_link()
        )
    )


def has_used_card(db: Session, link: PunchCardPartner) -> bool:
    """Whether the partner has checked in on the card (a check-in that
    wasn't cancelled): the link is then fixed."""
    return bool(
        db.scalar(
            select(
                exists().where(
                    CheckIn.punch_card_id == link.punch_card_id,
                    CheckIn.customer_id == link.customer_id,
                    not_cancelled(),
                )
            )
        )
    )


def link_partner(
    db: Session, card: PunchCard, partner: Customer, *, by: StaffUser
) -> PunchCardPartner:
    """Staff member ``by`` links ``partner`` to ``card`` (logged).

    Raises ``PartnerRefusedError``, checking the card first (it counts
    today, it has no partner), then the partner (not the buyer, active, no
    card counting for them, no monthly plan this month).
    """
    today = to_local(utc_now()).date()
    if not card_balance(db, card).is_active_on(today):
        raise PartnerRefusedError(Refusal.CARD_NOT_ACTIVE)
    if current_partner(db, card) is not None:
        raise PartnerRefusedError(Refusal.CARD_HAS_PARTNER)
    if partner.id == card.customer_id:
        raise PartnerRefusedError(Refusal.PARTNER_IS_BUYER)
    if not partner.active:
        raise PartnerRefusedError(Refusal.PARTNER_INACTIVE)
    if active_card(db, partner, today) is not None:
        raise PartnerRefusedError(Refusal.PARTNER_HAS_CARD)
    covering = covering_choice(db, partner, Month.of(today))
    if covering is not None and covering.plan is Plan.MONTHLY:
        raise PartnerRefusedError(Refusal.PARTNER_HAS_MONTHLY)

    link = PunchCardPartner(
        punch_card_id=card.id, customer_id=partner.id, staff_user_id=by.id
    )
    db.add(link)
    db.flush()
    record(
        db,
        by,
        Action.PUNCH_CARD_LINK_PARTNER,
        Target.PUNCH_CARD,
        card.id,
        after={"partner_customer_id": partner.id},
    )
    return link


def remove_partner(db: Session, card: PunchCard, *, by: StaffUser) -> None:
    """Staff member ``by`` removes the card's partner, who hasn't checked in
    on it (logged). The link stays on record with its removal.

    Raises ``PartnerRefusedError``: no partner, or the partner used the
    card.
    """
    link = current_partner(db, card)
    if link is None:
        raise PartnerRefusedError(Refusal.NO_PARTNER)
    if has_used_card(db, link):
        raise PartnerRefusedError(Refusal.PARTNER_USED_CARD)
    db.add(PunchCardPartnerRemoval(partner_id=link.id, staff_user_id=by.id))
    db.flush()
    record(
        db,
        by,
        Action.PUNCH_CARD_REMOVE_PARTNER,
        Target.PUNCH_CARD,
        card.id,
        before={"partner_customer_id": link.customer_id},
    )
