"""A manager changing what a customer pays in a month's report, before it's
approved, and undoing that (design doc: "Monthly report").

An edit is a ``report_edits`` row for a month and a customer, never a change
to a generation (a ``reports`` row): ``app.core.reports.apply_edits()`` puts
it in place at every generation. Saving or undoing one therefore starts a
new generation, so the preview, the files and what gets approved are always
the same thing. If that generation fails, the edit stays and approving is
refused until the month is generated again (``ReportOutdatedError``).

A month is locked once Approve and send was pressed for any of its
generations, as its check-ins are (decision 0065): a report that went out
never changes, and regenerating it doesn't open it again.
"""

from collections.abc import Callable

from sqlalchemy.orm import Session

from app.core import report_delivery, report_generation
from app.core.activity_log import Action, Target, record
from app.core.models import ReportEdit, StaffUser
from app.core.months import Month
from app.core.reports import ReportRow, current_edits

# ₪10,000, as for a price. Refuses an amount typed with a few extra digits.
MAX_AMOUNT_AGOROT = 10_000_00
MAX_REASON_LENGTH = 200


class ReportApprovedError(ValueError):
    """The month's report was approved: its amounts are settled."""


class NotInReportError(ValueError):
    """The customer has no row in the month's report."""


class InvalidAmountError(ValueError):
    """Not a whole number of agorot from 0 to ``MAX_AMOUNT_AGOROT``."""


class InvalidReasonError(ValueError):
    """No reason, or a longer one than ``MAX_REASON_LENGTH``."""


class SameAmountError(ValueError):
    """The new amount is the calculated one: there's nothing to change."""


class NothingToUndoError(ValueError):
    """The customer's amount is the calculated one already."""


def edit_payment(
    db: Session,
    month: Month,
    report_id: int,
    customer_id: int,
    amount_agorot: int,
    reason: str,
    *,
    by: StaffUser,
) -> Callable[[], None]:
    """Make ``customer_id`` pay ``amount_agorot`` in ``month``'s report, and
    return the job that generates it again, to run once ``db``'s
    transaction commits. ``report_id`` is the generation the manager was
    looking at.

    Raises ``InvalidAmountError``, ``InvalidReasonError``,
    ``SameAmountError``, or what ``_editable_row()`` raises.
    """
    # bool is an int too, but it isn't an amount.
    if (
        not isinstance(amount_agorot, int)
        or isinstance(amount_agorot, bool)
        or not 0 <= amount_agorot <= MAX_AMOUNT_AGOROT
    ):
        raise InvalidAmountError(f"not an amount: {amount_agorot!r}")
    reason = reason.strip()
    if not 1 <= len(reason) <= MAX_REASON_LENGTH:
        raise InvalidReasonError("a reason has 1 to 200 characters")
    row = _editable_row(db, month, report_id, customer_id)
    if amount_agorot == _calculated(row):
        raise SameAmountError(f"{amount_agorot} is the calculated amount")
    return _save(db, month, row, amount_agorot, reason, by=by)


def undo_edit(
    db: Session, month: Month, report_id: int, customer_id: int, *, by: StaffUser
) -> Callable[[], None]:
    """Put ``customer_id`` back on the calculated amount in ``month``'s
    report. The edit stays on record. Returns the same job as
    ``edit_payment()``.

    Raises ``NothingToUndoError``, or what ``_editable_row()`` raises.
    """
    row = _editable_row(db, month, report_id, customer_id)
    if customer_id not in current_edits(db, month):
        raise NothingToUndoError(f"customer {customer_id} has no edit in {month}")
    return _save(db, month, row, None, None, by=by)


def _editable_row(
    db: Session, month: Month, report_id: int, customer_id: int
) -> ReportRow:
    """The customer's row in the generation the manager was looking at.

    Raises ``ReportApprovedError`` or ``NotInReportError``, or, from
    ``report_delivery``, ``GenerationRunningError``, ``SendingError`` or
    ``ReportChangedError``.
    """
    # First: approving also sends, and "locked" is the answer that lasts.
    if report_delivery.was_approved(db, month):
        raise ReportApprovedError(f"{month}'s report was approved")
    report_delivery.check_newest(db, month, report_id)
    saved = report_generation.latest(db, month)
    rows = () if saved is None else saved.report.rows
    for row in rows:
        if row.customer_id == customer_id:
            return row
    raise NotInReportError(f"customer {customer_id} isn't in {month}'s report")


def _calculated(row: ReportRow) -> int:
    return row.payment_agorot if row.edit is None else row.edit.calculated_agorot


def _save(
    db: Session,
    month: Month,
    row: ReportRow,
    amount_agorot: int | None,
    reason: str | None,
    *,
    by: StaffUser,
) -> Callable[[], None]:
    calculated = _calculated(row)
    previous = current_edits(db, month).get(row.customer_id)
    try:
        job = report_generation.start(month, by=by, within=db)
    except report_generation.GenerationRunningError as error:
        # The scheduled job claimed it since the check: the same answer.
        raise report_delivery.GenerationRunningError(str(error)) from error
    db.add(
        ReportEdit(
            month=month,
            customer_id=row.customer_id,
            amount_agorot=amount_agorot,
            calculated_agorot=calculated,
            reason=reason,
            staff_user_id=by.id,
        )
    )
    record(
        db,
        by,
        Action.REPORT_UNDO_PAYMENT_EDIT
        if amount_agorot is None
        else Action.REPORT_EDIT_PAYMENT,
        Target.CUSTOMER,
        row.customer_id,
        before=_logged(
            calculated if previous is None else previous.amount_agorot,
            None if previous is None else previous.reason,
        ),
        # The month doesn't change, so it's named once.
        after={
            "month": str(month),
            **_logged(calculated if amount_agorot is None else amount_agorot, reason),
        },
    )
    db.flush()
    return job


def _logged(payment_agorot: int | None, reason: str | None) -> dict[str, object]:
    return {"payment_agorot": payment_agorot, "reason": reason}
