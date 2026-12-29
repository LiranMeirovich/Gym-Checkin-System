"""Manual check-in at the desk (design doc: "Manual check-in", "The monthly
choice"; decisions 0004, 0017, 0032).

- ``POST /api/customers/{id}/check-in`` (``checkins.manual``, every role):
  check the customer in as the logged-in staff member. The same order as
  the phone: health form, the 4-hour repeat, a plan for this month. A
  guest's new single entry may come with their host's name.

  - 200 ``checked_in`` or ``already_checked_in``, with the plan covering
    this month or the punch card that paid (decision 0042). An active
    card pays whoever checks the customer in.
  - 403 ``plan_not_allowed``: a plan was sent by staff who may not choose
    plans. Instructors send none: with no plan this month and no active
    card, their check-in records single entry (decision 0017). For a
    special group's member, who has no single entry, they may send one.
  - 409 ``gym_closed``: outside the opening hours, with the next opening;
    no override.
  - 409 ``health_form_required``: show the form's status; nothing else
    can let the customer in (decision 0004).
  - 409 ``plan_required``: the manager (or, for a special group's member,
    any staff) picks one of ``options`` (the plans and the punch card) and
    sends it.
  - 409 ``price_not_set`` or ``customer_inactive``.

- ``GET /api/customers/{id}/checkins`` (``customers.view``, every role):
  the customer's latest 10 check-ins, newest first, for the customer page.
  Who checked them in at the desk is in the activity log, not here.

- ``GET /api/checkins/today`` (``customers.view``, every role): every
  check-in on the gym's local day, newest first, with who checked in,
  for the dashboard. A self-refreshing screen marks its repeats as
  background refreshes, so they don't hold off the auto-lock.

- ``GET /api/checkins?day=YYYY-MM-DD`` (``checkins.view_past``, owner and
  managers): the same answer for any day up to today. 400 ``invalid_day``
  for a day after today, or too long ago to have check-ins.

A day's list says which customers' forms still wait for a parent's
signature now (``parent_signature_missing``), and splits the day into
morning and evening by the opening hours (``shift``, ``current_shift``;
``day_shifts()``), unless the day has nothing to split.

All three lists include cancelled check-ins, with ``cancelled_at``. The
customer's history also says which ones the logged-in staff member may
cancel now (``cancellable``), by core's rule (``cancellable()``).

- ``POST /api/checkins/{id}/cancel`` (``checkins.cancel``, owner and
  managers; requested change 7): cancel a check-in made by mistake. It
  then counts nowhere (single entry, the card's entries, the report).

  - 200 with the check-in, and the month whose report must be generated
    again, if it already was.
  - 404: no such check-in.
  - 409 ``already_cancelled``, ``too_old`` (from before last month) or
    ``report_sent`` (from last month, once its report was approved).

The dialog reads what it shows beforehand from ``GET .../health-form`` and
``GET .../plan``; this route only acts.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.admin.api.customers import NOT_FOUND, CanView, CustomerId, customer_or_404
from app.admin.api.health_forms import status_answer
from app.admin.api.plans import plan_offers
from app.admin.api.schemas import (
    MAX_ID,
    CheckedIn,
    CheckInCancelled,
    CheckInCancelRefused,
    CheckInEntry,
    CheckInForbidden,
    CheckInGymClosed,
    CheckInHealthFormRequired,
    CheckInHistory,
    CheckInHistoryEntry,
    CheckInPlanRequired,
    CheckInRefused,
    CheckInRefusedOther,
    CoveringPlan,
    CustomerName,
    DayCheckIn,
    DayCheckIns,
    DayCheckInsRefused,
    ManualCheckInRequest,
    NotLoggedIn,
    PunchCardBalance,
)
from app.admin.security import StaffLogin, require_permission
from app.core.checkins import (
    CancelRefusedError,
    DayOutOfRangeError,
    GymClosedError,
    HealthFormRequiredError,
    PlanNotAllowedError,
    PlanRequiredError,
    cancel_checkin,
    cancellable,
    check_in_manually,
    checkins_on,
    recent_checkins,
)
from app.core.clock import local_today, to_local, utc_now
from app.core.customers import CustomerInactiveError
from app.core.db import DbSession
from app.core.health_forms import awaiting_parent
from app.core.models import CheckIn
from app.core.opening_hours import day_shifts
from app.core.permissions import Permission, has_permission
from app.core.plans import PriceNotSetError

router = APIRouter(
    prefix="/customers/{customer_id}",
    responses={
        status.HTTP_401_UNAUTHORIZED: {"model": NotLoggedIn},
        **NOT_FOUND,
    },
)

# Every customer's check-ins, not one customer's.
gym_router = APIRouter(
    prefix="/checkins",
    responses={status.HTTP_401_UNAUTHORIZED: {"model": NotLoggedIn}},
)

CanCheckIn = Annotated[
    StaffLogin, Depends(require_permission(Permission.CHECKINS_MANUAL))
]
CanCancel = Annotated[
    StaffLogin, Depends(require_permission(Permission.CHECKINS_CANCEL))
]
CanViewPast = Annotated[
    StaffLogin, Depends(require_permission(Permission.CHECKINS_VIEW_PAST))
]
CheckInId = Annotated[int, Path(ge=1, le=MAX_ID)]


def entry(checkin: CheckIn) -> CheckInEntry:
    cancellation = checkin.cancellation
    return CheckInEntry(
        id=checkin.id,
        checked_in_at=to_local(checkin.checked_in_at),
        method=checkin.method,
        cancelled_at=None
        if cancellation is None
        else to_local(cancellation.created_at),
    )


@router.get("/checkins")
def history(customer_id: CustomerId, db: DbSession, login: CanView) -> CheckInHistory:
    customer = customer_or_404(db, customer_id)
    checkins = recent_checkins(db, customer)
    may_cancel = (
        cancellable(db, checkins)
        if has_permission(login.staff.role, Permission.CHECKINS_CANCEL)
        else set()
    )
    return CheckInHistory(
        checkins=[
            CheckInHistoryEntry(
                **entry(checkin).model_dump(), cancellable=checkin.id in may_cancel
            )
            for checkin in checkins
        ]
    )


@gym_router.get("/today", responses={status.HTTP_403_FORBIDDEN: {}})
def today(db: DbSession, _login: CanView) -> DayCheckIns:
    return _day_answer(db, local_today())


@gym_router.get(
    "",
    response_model=DayCheckIns,
    responses={
        status.HTTP_400_BAD_REQUEST: {"model": DayCheckInsRefused},
        status.HTTP_403_FORBIDDEN: {},
    },
)
def on_day(day: date, db: DbSession, _login: CanViewPast) -> DayCheckIns | JSONResponse:
    try:
        return _day_answer(db, day)
    except DayOutOfRangeError:
        return JSONResponse(
            DayCheckInsRefused().model_dump(), status.HTTP_400_BAD_REQUEST
        )


def _day_answer(db: Session, day: date) -> DayCheckIns:
    found = checkins_on(db, day)
    unsigned = awaiting_parent(db, (c.customer_id for c in found), local_today())
    shifts = day_shifts(db, day)
    return DayCheckIns(
        day=day,
        current_shift=None if shifts is None else shifts.to_show(utc_now()),
        checkins=[
            DayCheckIn(
                **entry(checkin).model_dump(),
                customer=CustomerName.of(checkin.customer),
                parent_signature_missing=checkin.customer_id in unsigned,
                shift=None if shifts is None else shifts.of(checkin.checked_in_at),
            )
            for checkin in found
        ],
    )


@gym_router.post(
    "/{checkin_id}/cancel",
    response_model=CheckInCancelled,
    responses={
        status.HTTP_403_FORBIDDEN: {},
        status.HTTP_404_NOT_FOUND: {},
        status.HTTP_409_CONFLICT: {"model": CheckInCancelRefused},
    },
)
def cancel(
    checkin_id: CheckInId, db: DbSession, login: CanCancel
) -> CheckInCancelled | JSONResponse:
    checkin = db.get(CheckIn, checkin_id)
    if checkin is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    try:
        result = cancel_checkin(db, checkin, by=login.staff)
    except CancelRefusedError as refused:
        answer = CheckInCancelRefused(error=refused.refusal.value)
        return JSONResponse(answer.model_dump(), status.HTTP_409_CONFLICT)
    month = result.report_to_regenerate
    return CheckInCancelled(
        checkin=CheckInHistoryEntry(**entry(checkin).model_dump(), cancellable=False),
        report_to_regenerate=None if month is None else str(month),
    )


@router.post(
    "/check-in",
    response_model=CheckedIn,
    responses={
        status.HTTP_403_FORBIDDEN: {"model": CheckInForbidden},
        status.HTTP_409_CONFLICT: {"model": CheckInRefused},
    },
)
def check_in(
    customer_id: CustomerId,
    body: ManualCheckInRequest,
    db: DbSession,
    login: CanCheckIn,
) -> CheckedIn | JSONResponse:
    customer = customer_or_404(db, customer_id)
    try:
        result = check_in_manually(
            db, customer, by=login.staff, plan=body.plan, host=body.host_name
        )
    except PlanNotAllowedError:
        return JSONResponse(CheckInForbidden().model_dump(), status.HTTP_403_FORBIDDEN)
    except GymClosedError as refused:
        return _conflict(CheckInGymClosed(next_opening=refused.next_opening))
    except HealthFormRequiredError as refused:
        return _conflict(
            CheckInHealthFormRequired(health_form=status_answer(refused.status))
        )
    except PlanRequiredError as refused:
        return _conflict(
            CheckInPlanRequired(
                month=str(refused.month),
                options=plan_offers(refused.options, refused.month),
            )
        )
    except PriceNotSetError:
        return _conflict(CheckInRefusedOther(error="price_not_set"))
    except CustomerInactiveError:
        return _conflict(CheckInRefusedOther(error="customer_inactive"))

    plan, card = result.plan, result.card
    return CheckedIn(
        outcome=result.outcome,
        checked_in_at=to_local(result.check_in.checked_in_at),
        plan=(
            None
            if plan is None
            # A covering choice always has a plan: "no plan" rows cover
            # nothing (decision 0026).
            else CoveringPlan(
                plan=plan.plan,
                start_month=str(plan.start_month),
                end_month=str(plan.end_month),
            )
        ),
        punch_card=(
            None
            if card is None
            else PunchCardBalance(
                entries_left=card.entries_left,
                expires_on=card.card.expires_on,
                valid_until=card.valid_until,
            )
        ),
    )


def _conflict(
    answer: CheckInGymClosed
    | CheckInHealthFormRequired
    | CheckInPlanRequired
    | CheckInRefusedOther,
) -> JSONResponse:
    return JSONResponse(answer.model_dump(mode="json"), status.HTTP_409_CONFLICT)
