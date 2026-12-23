"""A manager's changes to a month's report before it's approved: what a
customer pays instead of the calculated amount, and why (design doc:
"Monthly report").

An edit is a ``report_edits`` row for a month and a customer, never a change
to a generation (a ``reports`` row). ``app.core.reports.calculate()`` knows
nothing of edits: each generation calculates, then ``apply_edits()`` puts
the edited amounts in place, keeping the calculated ones beside them. So an
edit survives a regeneration, and a sent month regenerates the same.
"""

from dataclasses import replace

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.models import ReportEdit
from app.core.months import Month
from app.core.reports import MonthReport, ReportRow, RowEdit


def apply_edits(db: Session, report: MonthReport) -> MonthReport:
    """``report``, as calculated, with the month's edits in place. The
    manager's amount wins even if the calculated one has changed since; the
    row then says so. An edit whose customer has no row any more applies to
    nothing. Only reads."""
    edits = _current(db, report.month)
    return replace(report, rows=tuple(_edited(row, edits) for row in report.rows))


def _current(db: Session, month: Month) -> dict[int, ReportEdit]:
    """Each edited customer's newest edit for ``month``. Customers put back
    on the calculated amount have none."""
    newest = (
        select(func.max(ReportEdit.id))
        .where(ReportEdit.month == month)
        .group_by(ReportEdit.customer_id)
    )
    edits = db.scalars(
        select(ReportEdit)
        .where(ReportEdit.id.in_(newest), ReportEdit.amount_agorot.is_not(None))
        .options(selectinload(ReportEdit.staff))
    )
    return {edit.customer_id: edit for edit in edits}


def _edited(row: ReportRow, edits: dict[int, ReportEdit]) -> ReportRow:
    edit = edits.get(row.customer_id)
    if edit is None or edit.amount_agorot is None or edit.reason is None:
        return row
    return replace(
        row,
        payment_agorot=edit.amount_agorot,
        edit=RowEdit(
            calculated_agorot=row.payment_agorot,
            reason=edit.reason,
            staff_name=edit.staff.display_name,
            calculated_changed=edit.calculated_agorot != row.payment_agorot,
        ),
    )
