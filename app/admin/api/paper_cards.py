"""Existing paper punch cards as JSON (requested change 8, temporary).

Both routes answer with the customer's plan status, as the customer page
shows it:

- ``POST /api/customers/{customer_id}/paper-cards``: enter the customer's
  paper card with the ``entries`` it had left. Every role
  (``punch_cards.add_paper``), while the ``paper_cards`` setting is on.
- ``POST /api/customers/{customer_id}/paper-cards/{card_id}/cancel``: cancel
  one entered by mistake. The manager and the owner
  (``punch_cards.cancel_paper``), also after the setting is off.

A customer that doesn't exist, or a card that isn't theirs, is a 404; a
refusal is a 409 with its code (``PaperCardConflict``), and saves nothing.
The rules live in ``app.core.paper_cards``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from fastapi.responses import JSONResponse

from app.admin.api.customers import CustomerId, customer_or_404
from app.admin.api.plans import status_of
from app.admin.api.schemas import (
    MAX_ID,
    NotLoggedIn,
    PaperCardConflict,
    PaperCardRequest,
    PlanStatus,
)
from app.admin.security import StaffLogin, require_permission
from app.core import paper_cards as core
from app.core.db import DbSession
from app.core.models import PunchCard
from app.core.permissions import Permission

router = APIRouter(
    prefix="/customers/{customer_id}/paper-cards",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": NotLoggedIn},
        status.HTTP_403_FORBIDDEN: {},
        status.HTTP_404_NOT_FOUND: {},
        status.HTTP_409_CONFLICT: {"model": PaperCardConflict},
    },
)

CanAdd = Annotated[
    StaffLogin, Depends(require_permission(Permission.PUNCH_CARDS_ADD_PAPER))
]
CanCancel = Annotated[
    StaffLogin, Depends(require_permission(Permission.PUNCH_CARDS_CANCEL_PAPER))
]
CardId = Annotated[int, Path(ge=1, le=MAX_ID)]


@router.post("", status_code=status.HTTP_201_CREATED, response_model=PlanStatus)
def add(
    customer_id: CustomerId, body: PaperCardRequest, db: DbSession, login: CanAdd
) -> PlanStatus | JSONResponse:
    customer = customer_or_404(db, customer_id)
    try:
        core.add_paper_card(db, customer, body.entries, by=login.staff)
    except core.PaperCardRefusedError as refused:
        return _conflict(refused)
    return status_of(db, customer)


@router.post("/{card_id}/cancel", response_model=PlanStatus)
def cancel(
    customer_id: CustomerId, card_id: CardId, db: DbSession, login: CanCancel
) -> PlanStatus | JSONResponse:
    customer = customer_or_404(db, customer_id)
    card = db.get(PunchCard, card_id)
    if card is None or card.customer_id != customer.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        core.cancel_paper_card(db, card, by=login.staff)
    except core.PaperCardRefusedError as refused:
        return _conflict(refused)
    return status_of(db, customer)


def _conflict(refused: core.PaperCardRefusedError) -> JSONResponse:
    # Answered, not raised: nothing was written.
    answer = PaperCardConflict(error=refused.refusal.value)
    return JSONResponse(answer.model_dump(), status.HTTP_409_CONFLICT)
