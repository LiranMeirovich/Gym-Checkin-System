"""Sharing a punch card with a partner as JSON (decision 0057).

Both routes need ``punch_cards.share`` (the manager and the owner), checked
on the server whatever React shows, and answer with the buyer's plan
status, as the customer page shows it:

- ``POST /api/punch-cards/{card_id}/partner``: link ``customer_id`` as the
  card's partner.
- ``POST /api/punch-cards/{card_id}/partner/removal``: remove the partner,
  who hasn't checked in on the card yet.

A card or partner that doesn't exist is a 404; a refusal is a 409 with its
code (``CardPartnerConflict``), and saves nothing. The rules live in
``app.core.card_partners``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from fastapi.responses import JSONResponse

from app.admin.api.customers import customer_or_404
from app.admin.api.plans import status_of
from app.admin.api.schemas import (
    MAX_ID,
    CardPartnerConflict,
    CardPartnerRequest,
    NotLoggedIn,
    PlanStatus,
)
from app.admin.security import StaffLogin, require_permission
from app.core import card_partners as core
from app.core.db import DbSession
from app.core.models import PunchCard
from app.core.permissions import Permission

router = APIRouter(
    prefix="/punch-cards/{card_id}/partner",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": NotLoggedIn},
        status.HTTP_403_FORBIDDEN: {},
        status.HTTP_404_NOT_FOUND: {},
        status.HTTP_409_CONFLICT: {"model": CardPartnerConflict},
    },
)

CanShare = Annotated[
    StaffLogin, Depends(require_permission(Permission.PUNCH_CARDS_SHARE))
]
CardId = Annotated[int, Path(ge=1, le=MAX_ID)]


@router.post("", response_model=PlanStatus)
def link(
    card_id: CardId, body: CardPartnerRequest, db: DbSession, login: CanShare
) -> PlanStatus | JSONResponse:
    card = _card_or_404(db, card_id)
    partner = customer_or_404(db, body.customer_id)
    try:
        core.link_partner(db, card, partner, by=login.staff)
    except core.PartnerRefusedError as refused:
        return _conflict(refused)
    return status_of(db, card.customer)


@router.post("/removal", response_model=PlanStatus)
def remove(
    card_id: CardId, db: DbSession, login: CanShare
) -> PlanStatus | JSONResponse:
    card = _card_or_404(db, card_id)
    try:
        core.remove_partner(db, card, by=login.staff)
    except core.PartnerRefusedError as refused:
        return _conflict(refused)
    return status_of(db, card.customer)


def _card_or_404(db: DbSession, card_id: int) -> PunchCard:
    card = db.get(PunchCard, card_id)
    if card is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return card


def _conflict(refused: core.PartnerRefusedError) -> JSONResponse:
    # Answered, not raised: nothing was written.
    answer = CardPartnerConflict(error=refused.refusal.value)
    return JSONResponse(answer.model_dump(), status.HTTP_409_CONFLICT)
