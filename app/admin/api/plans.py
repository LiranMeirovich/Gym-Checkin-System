"""Plans as JSON: what covers a customer this month, and the manager's
choice (design doc: "Plans, prices and billing"; decision 0017).

Every route needs its own named permission, checked on the server whatever
React shows:

- ``GET /api/customers/{id}/plan``: this month's plan, the plans on offer
  with this customer's prices, and their history, plus the active punch
  card and every card bought (``customers.view``, so instructors see the
  plan status too). The card says who bought it and who it's shared with.
- ``POST /api/customers/{id}/plan``: choose a plan for the current month,
  answering with the updated status. Manager only (``plans.choose``). A
  wrong month, the punch card (bought only at a check-in), single entry
  for a special group's member or an unset price is a 400; a covered month, an active punch card or an inactive
  customer is a 409. Nothing is saved on either.
- ``POST /api/customers/{id}/plan/corrections``: replace one of the
  customer's choices with another plan, or clear it (``plan: null``),
  answering with the updated status. Manager only (``plans.correct``). A
  choice that isn't this customer's is a 404; the refusals are a 400 or a
  409, and save nothing.
- ``POST /api/customers/{id}/plan/host``: name, change or remove (``null``)
  the host of a guest on single entry (decision 0074), answering with the
  updated status and the month whose report must be generated again, if any.
  Manager only (``plans.correct``). A choice that isn't this customer's is a
  404; the refusals are a 409.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse

from app.admin.api.customers import NOT_FOUND, CustomerId, customer_or_404
from app.admin.api.schemas import (
    Answer,
    CorrectionConflict,
    CorrectionRefused,
    CustomerName,
    GuestHostRefused,
    GuestHostRequest,
    GuestHostSaved,
    NotLoggedIn,
    PlanChoiceRequest,
    PlanChoiceRow,
    PlanConflict,
    PlanCorrectionRequest,
    PlanOption,
    PlanRefused,
    PlanStatus,
    PunchCardRow,
)
from app.admin.security import StaffLogin, require_permission
from app.core import plans as core
from app.core.card_partners import current_partner, has_used_card
from app.core.clock import to_local
from app.core.customers import CustomerInactiveError
from app.core.db import DbSession
from app.core.guest_host_edits import host_editable, set_host
from app.core.guest_hosts import HostNotAllowedError, hosts_of
from app.core.models import Customer, Plan, PlanChoice
from app.core.months import Month
from app.core.permissions import Permission
from app.core.punch_cards import (
    CARD_ENTRIES,
    CardBalance,
    active_card,
    card_history,
    valid_until_for,
)
from app.core.report_edits import ReportApprovedError

router = APIRouter(
    prefix="/customers/{customer_id}/plan",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": NotLoggedIn},
        status.HTTP_403_FORBIDDEN: {},
        **NOT_FOUND,
    },
)

CanView = Annotated[StaffLogin, Depends(require_permission(Permission.CUSTOMERS_VIEW))]
CanChoose = Annotated[StaffLogin, Depends(require_permission(Permission.PLANS_CHOOSE))]
CanCorrect = Annotated[
    StaffLogin, Depends(require_permission(Permission.PLANS_CORRECT))
]


@router.get("")
def plan_status(customer_id: CustomerId, db: DbSession, _login: CanView) -> PlanStatus:
    return status_of(db, customer_or_404(db, customer_id))


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=PlanStatus,
    responses={
        status.HTTP_400_BAD_REQUEST: {"model": PlanRefused},
        status.HTTP_409_CONFLICT: {"model": PlanConflict},
    },
)
def choose(
    customer_id: CustomerId, body: PlanChoiceRequest, db: DbSession, login: CanChoose
) -> PlanStatus | JSONResponse:
    customer = customer_or_404(db, customer_id)
    try:
        core.choose_plan(
            db, customer, body.plan, Month.parse(body.month), by=login.staff
        )
    except REFUSABLE as refused:
        return _refusal(refused, PlanRefused, PlanConflict)
    return status_of(db, customer)


@router.post(
    "/corrections",
    status_code=status.HTTP_201_CREATED,
    response_model=PlanStatus,
    responses={
        status.HTTP_400_BAD_REQUEST: {"model": CorrectionRefused},
        status.HTTP_409_CONFLICT: {"model": CorrectionConflict},
    },
)
def correct(
    customer_id: CustomerId,
    body: PlanCorrectionRequest,
    db: DbSession,
    login: CanCorrect,
) -> PlanStatus | JSONResponse:
    customer = customer_or_404(db, customer_id)
    choice = core.choice_of(db, customer, body.replaces_id)
    if choice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        core.correct_plan(db, customer, choice, body.plan, by=login.staff)
    except REFUSABLE as refused:
        return _refusal(refused, CorrectionRefused, CorrectionConflict)
    return status_of(db, customer)


@router.post(
    "/host",
    response_model=GuestHostSaved,
    responses={status.HTTP_409_CONFLICT: {"model": GuestHostRefused}},
)
def change_host(
    customer_id: CustomerId,
    body: GuestHostRequest,
    db: DbSession,
    login: CanCorrect,
) -> GuestHostSaved | JSONResponse:
    customer = customer_or_404(db, customer_id)
    choice = core.choice_of(db, customer, body.choice_id)
    if choice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        month = set_host(db, choice, body.host_name, by=login.staff)
    except HostNotAllowedError:
        return _host_refused("not_single_entry")
    except core.ChoiceReplacedError:
        return _host_refused("choice_replaced")
    except ReportApprovedError:
        return _host_refused("report_approved")
    return GuestHostSaved(
        plan=status_of(db, customer),
        report_to_regenerate=None if month is None else str(month),
    )


def _host_refused(error: str) -> JSONResponse:
    answer = GuestHostRefused.model_validate({"error": error})
    return JSONResponse(answer.model_dump(), status.HTTP_409_CONFLICT)


def status_of(db: DbSession, customer: Customer) -> PlanStatus:
    """The customer's plan status, as every plan and card route answers."""
    overview = core.plan_overview(db, customer)
    active = active_card(db, customer)
    hosts = hosts_of(db, [choice.id for choice in overview.history])
    editable = host_editable(db, overview.history)
    # The covering choice is one of the history's.
    rows = {
        choice.id: _row(
            choice,
            overview.replaced_by,
            host_name=hosts.get(choice.id),
            host_editable=choice.id in editable,
        )
        for choice in overview.history
    }
    return PlanStatus(
        current_month=str(overview.current_month),
        covering=None if overview.covering is None else rows[overview.covering.id],
        # Nothing is corrected while a card counts (a partner's single
        # entry included, decision 0057).
        correctable=overview.correctable and active is None,
        options=plan_offers(overview.options, overview.current_month),
        check_in_options=plan_offers(
            core.check_in_options(db, customer, overview.current_month),
            overview.current_month,
        ),
        history=list(rows.values()),
        punch_card=None if active is None else _card_row(db, active),
        punch_cards=[_card_row(db, card) for card in card_history(db, customer)],
    )


def plan_offers(options: list[core.PlanOption], month: Month) -> list[PlanOption]:
    """Plans with their prices in ``month``, as the API sends them. The
    punch card also says its size and the last day a card bought in
    ``month`` counts."""
    return [
        PlanOption(
            plan=option.plan,
            amount_agorot=None if option.price is None else option.price.amount_agorot,
            entries=CARD_ENTRIES if option.plan is Plan.PUNCH_CARD else None,
            valid_until=(
                valid_until_for(month) if option.plan is Plan.PUNCH_CARD else None
            ),
        )
        for option in options
    ]


def _card_row(db: DbSession, balance: CardBalance) -> PunchCardRow:
    card = balance.card
    link = current_partner(db, card)
    return PunchCardRow(
        id=card.id,
        buyer=CustomerName.of(card.customer),
        partner=None if link is None else CustomerName.of(link.customer),
        partner_removable=link is not None and not has_used_card(db, link),
        price_agorot=card.price_agorot,
        bought_month=str(card.bought_month),
        expires_on=card.expires_on,
        valid_until=balance.valid_until,
        entries=CARD_ENTRIES,
        bought_at=to_local(card.bought_at),
        bought_by=card.bought_by,
        staff_name=None if card.staff is None else card.staff.display_name,
        entries_used=balance.entries_used,
        entries_left=balance.entries_left,
    )


def _row(
    choice: PlanChoice,
    replaced_by: dict[int, int],
    *,
    host_name: str | None,
    host_editable: bool,
) -> PlanChoiceRow:
    return PlanChoiceRow(
        id=choice.id,
        plan=choice.plan,
        start_month=str(choice.start_month),
        end_month=str(choice.end_month),
        unit_price_agorot=choice.unit_price_agorot,
        chosen_at=to_local(choice.chosen_at),
        chosen_by=choice.chosen_by,
        staff_name=None if choice.staff is None else choice.staff.display_name,
        replaces_id=choice.replaces_id,
        replaced_by_id=replaced_by.get(choice.id),
        host_name=host_name,
        host_editable=host_editable,
    )


# Every refusal the plan core raises: its status and error code. A route
# builds its own answer shape from these, so a code it doesn't document
# fails loudly (the shapes' Literal) rather than reaching React unnoticed.
# The refusals are answered, not raised: nothing was written, and the
# request's transaction commits an empty change.
REFUSALS: dict[type[ValueError], tuple[int, str]] = {
    CustomerInactiveError: (status.HTTP_409_CONFLICT, "customer_inactive"),
    core.ChoiceReplacedError: (status.HTTP_409_CONFLICT, "choice_replaced"),
    core.MonthCoveredError: (status.HTTP_409_CONFLICT, "month_covered"),
    core.PunchCardActiveError: (status.HTTP_409_CONFLICT, "punch_card_active"),
    core.MonthNotChoosableError: (status.HTTP_400_BAD_REQUEST, "month_not_choosable"),
    core.NotAChoiceError: (status.HTTP_400_BAD_REQUEST, "not_a_choice"),
    core.NotCorrectableError: (status.HTTP_400_BAD_REQUEST, "not_correctable"),
    core.PriceNotSetError: (status.HTTP_400_BAD_REQUEST, "price_not_set"),
    core.NoChangeError: (status.HTTP_400_BAD_REQUEST, "no_change"),
}
REFUSABLE = tuple(REFUSALS)


def _refusal(
    refused: ValueError,
    refused_shape: type[PlanRefused | CorrectionRefused],
    conflict_shape: type[PlanConflict | CorrectionConflict],
) -> JSONResponse:
    code, error = REFUSALS[type(refused)]
    if code == status.HTTP_409_CONFLICT:
        # The choice in the way: the one covering the month, or the one that
        # already replaced the choice being corrected.
        if isinstance(refused, core.MonthCoveredError):
            choice_id: int | None = refused.choice.id
        elif isinstance(refused, core.ChoiceReplacedError):
            choice_id = refused.replacement.id
        else:
            choice_id = None
        answer: Answer = conflict_shape(error=error, choice_id=choice_id)
    else:
        answer = refused_shape(error=error)
    return JSONResponse(answer.model_dump(), code)
