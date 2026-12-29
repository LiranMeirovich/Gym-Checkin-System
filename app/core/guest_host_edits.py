"""The owner and managers adding, changing or removing a guest's host after
the check-in (design doc: "Guests"; decision 0074).

Allowed on a single entry still in force, until its month's report was
approved: a report that went out never changes. If the month's report was
generated already, it has to be generated again before it can be approved
(``report_delivery`` refuses one whose hosts are out of date).

Its own module because it needs the report's state, while the report itself
reads ``app.core.guest_hosts``. Works inside the caller's transaction and
never commits. Whether ``by`` may do it is the route's check
(``plans.correct``).
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.activity_log import Action, Target, record
from app.core.guest_hosts import (
    HostNotAllowedError,
    add_host,
    clean_host_name,
    host_of,
)
from app.core.models import Plan, PlanChoice, StaffUser
from app.core.months import Month
from app.core.plans import ChoiceReplacedError
from app.core.report_delivery import was_approved, was_generated
from app.core.report_edits import ReportApprovedError


def set_host(
    db: Session, choice: PlanChoice, name: str | None, *, by: StaffUser
) -> Month | None:
    """Make ``name`` the host of ``choice``'s customer, or remove the host
    when it's ``None`` (logged). Returns the month whose report must be
    generated again, if it already was. Setting what's already there saves
    nothing.

    Raises ``HostNotAllowedError`` (not a single entry),
    ``ChoiceReplacedError``, ``ReportApprovedError`` or
    ``InvalidHostNameError``, checked in that order.
    """
    if choice.plan is not Plan.SINGLE_ENTRY:
        raise HostNotAllowedError(f"plan choice {choice.id} isn't a single entry")
    replacement = db.scalar(
        select(PlanChoice).where(PlanChoice.replaces_id == choice.id)
    )
    if replacement is not None:
        raise ChoiceReplacedError(replacement)
    month = choice.start_month
    if was_approved(db, month):
        raise ReportApprovedError(f"{month}'s report was approved")
    new = None if name is None else clean_host_name(name)
    old = host_of(db, choice)
    if new == old:
        return None
    add_host(db, choice, new, by=by)
    record(
        db,
        by,
        Action.PLAN_SET_HOST,
        Target.PLAN_CHOICE,
        choice.id,
        before={"host_name": old},
        # The customer and month don't change, so they're named once.
        after={
            "customer_id": choice.customer_id,
            "month": str(month),
            "host_name": new,
        },
    )
    return month if was_generated(db, month) else None


def host_editable(db: Session, choices: list[PlanChoice]) -> set[int]:
    """The ids of ``choices`` whose host may be set now, by ``set_host``'s
    rule, for the customer page's buttons. ``choices`` is a customer's whole
    history, so it holds every replacement. Only reads."""
    replaced = {choice.replaces_id for choice in choices}
    candidates = [
        choice
        for choice in choices
        if choice.plan is Plan.SINGLE_ENTRY and choice.id not in replaced
    ]
    approved = {
        month
        for month in {choice.start_month for choice in candidates}
        if was_approved(db, month)
    }
    return {choice.id for choice in candidates if choice.start_month not in approved}
