"""A month's report as an Excel file and a PDF (design doc: "Monthly
report", "Format and storage").

Both are made from a ``MonthReport`` and work nothing out themselves: the
amounts, end dates and plans come from ``app.core.reports``. Both are in
Hebrew, right to left, with the columns first name, last name, plan,
payment, subscription end and note; no total row (the developer's call).
Each special group's customers come after everyone else, under a row with
the group's name. Money stays whole agorot until it's written: Excel gets
an exact ``Decimal`` in shekels, the PDF the same text as the screens
(₪250, ₪19.90).

The note is whose guest the customer was (decision 0074) and why a manager
changed the amount, and the recipients see both.
The calculated amount and who changed it are never in the files.

The PDF uses fpdf2 with uharfbuzz shaping and the bundled Heebo font, as
the health form's snapshot does. Letters Heebo lacks (Cyrillic, Arabic)
print blank.
"""

import io
import re
from datetime import date
from decimal import Decimal

from fpdf import FPDF
from fpdf.enums import Align, TableBordersLayout
from fpdf.fonts import FontFace
from openpyxl import Workbook
from openpyxl.cell import Cell, MergedCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font

from app.core.health_form_pdf import FONT
from app.core.models import Plan
from app.core.months import Month
from app.core.reports import MonthReport, ReportRow

# The same names as the screens' ``PLAN_NAMES`` (frontend/src/shared/plans.ts):
# change both together.
PLAN_NAMES = {
    Plan.MONTHLY: "חופשי חודשי",
    Plan.SINGLE_ENTRY: "כניסה חד פעמית",
    Plan.PUNCH_CARD: "כרטיסייה",
}

_MONTH_NAMES = (
    "ינואר",
    "פברואר",
    "מרץ",
    "אפריל",
    "מאי",
    "יוני",
    "יולי",
    "אוגוסט",
    "ספטמבר",
    "אוקטובר",
    "נובמבר",
    "דצמבר",
)

HEADINGS = ("שם פרטי", "שם משפחה", "מנוי", "תשלום (₪)", "סיום מנוי", "הערה")

_FAMILY = "Heebo"

# What an Excel file can't hold: openpyxl refuses the first set, and lets the
# second through into a file that doesn't open.
_NOT_IN_EXCEL = re.compile(f"{ILLEGAL_CHARACTERS_RE.pattern}|[\ufffe\uffff]")


def file_name(month: Month, extension: str) -> str:
    """``report-2026-11.xlsx`` for ``extension`` ``xlsx``."""
    return f"report-{month}.{extension}"


def title(month: Month) -> str:
    """ "דוח חודשי: נובמבר 2026"."""
    return f"דוח חודשי: {_MONTH_NAMES[month.month - 1]} {month.year}"


def plan_names(row: ReportRow) -> str:
    """The row's plans in Hebrew, in order: "כרטיסייה + חופשי חודשי". A shared
    card names its buyer: "כרטיסייה (משותפת עם מאיה כץ)" (decision 0057).
    The report preview (``Reports.tsx``) words it the same: change both
    together."""
    buyers = row.shared_card_of or (None,) * len(row.plans)
    return " + ".join(
        PLAN_NAMES[plan] if buyer is None else f"{PLAN_NAMES[plan]} (משותפת עם {buyer})"
        for plan, buyer in zip(row.plans, buyers, strict=True)
    )


def note(row: ReportRow) -> str:
    """What the "הערה" column says: a guest's host, then why a manager
    changed the amount ("אורח של ישראל ישראלי; שולם מראש"); empty with
    neither. Always one paragraph: a reason with many line breaks would be
    taller than a page, and the PDF couldn't be made. Characters Excel can't
    hold (Word's line break, pasted) become spaces too. The screen words the
    host the same (``Reports.tsx``)."""
    parts = []
    if row.host is not None:
        parts.append(f"אורח של {row.host}")
    if row.edit is not None:
        parts.append(row.edit.reason)
    return " ".join(_NOT_IN_EXCEL.sub(" ", "; ".join(parts)).split())


# --- Excel ---------------------------------------------------------------


def excel(report: MonthReport) -> bytes:
    """The report as an .xlsx workbook: one right-to-left sheet with the
    title, the headings and a row per customer, each special group's under
    its name."""
    book = Workbook()
    sheet = book.active
    if sheet is None:  # a new workbook always has one sheet
        raise RuntimeError("openpyxl made a workbook without a sheet")
    sheet.title = str(report.month)
    sheet.sheet_view.rightToLeft = True
    bold = Font(bold=True)

    sheet.append([title(report.month)])
    sheet["A1"].font = Font(bold=True, size=14)
    sheet.append([])
    sheet.append(list(HEADINGS))
    for cell in sheet[3]:
        cell.font = bold
    for group, rows in report.sections:
        if group is not None:
            sheet.append([])
            sheet.append([group])
            # ``max_row`` is the row just added.
            name = sheet.cell(sheet.max_row, 1)
            name.font = bold
            _as_text(name)
        for row in rows:
            sheet.append(
                [
                    row.first_name,
                    row.last_name,
                    plan_names(row),
                    _shekels(row.payment_agorot),
                    row.ends_on,
                    note(row) or None,
                ]
            )
            # The names, the plans, which may name a card's buyer, and the
            # note, if there is one.
            for column in (1, 2, 3, 6) if note(row) else (1, 2, 3):
                _as_text(sheet.cell(sheet.max_row, column))

    for (payment,) in sheet.iter_rows(min_row=4, min_col=4, max_col=4):
        payment.number_format = "#,##0.00"
    # A long note makes its row taller: the other cells stay in the middle,
    # as in the PDF.
    for *others, ends, text in sheet.iter_rows(min_row=4, max_col=len(HEADINGS)):
        for cell in others:
            cell.alignment = Alignment(vertical="center")
        ends.number_format = "dd/mm/yyyy"
        ends.alignment = Alignment(horizontal="right", vertical="center")
        text.alignment = Alignment(wrap_text=True, vertical="center")
    for column, width in zip("ABCDEF", (16, 18, 26, 14, 14, 40), strict=True):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A4"

    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _as_text(cell: Cell | MergedCell) -> None:
    """Keep a cell's text as text. Customers type their own names at the
    phone sign-up, and openpyxl makes any text starting with "=" a formula,
    which would run on the manager's computer."""
    cell.data_type = "s"


def _shekels(agorot: int) -> Decimal:
    # Exact: 1990 agorot is Decimal("19.90"), never a float.
    return Decimal(agorot).scaleb(-2)


# --- PDF -----------------------------------------------------------------


def pdf(report: MonthReport) -> bytes:
    """The report as an A4 PDF: the title, then a table with the headings
    repeated on every page and each special group's name above its
    customers."""
    doc = FPDF(format="A4")
    doc.set_margins(15, 12, 15)
    doc.set_auto_page_break(auto=True, margin=15)
    doc.add_font(
        _FAMILY, fname=FONT, variations={"": {"wght": 400}, "B": {"wght": 700}}
    )
    doc.set_text_shaping(use_shaping_engine=True, direction="rtl")
    doc.set_title(title(report.month))
    doc.add_page()

    doc.set_font(_FAMILY, "B", 16)
    doc.cell(0, 10, title(report.month), align=Align.R, new_x="LMARGIN", new_y="NEXT")
    doc.ln(3)

    doc.set_font(_FAMILY, "", 10)
    # fpdf2 lays a table out left to right: the columns go in reverse, so
    # the first name ends up on the right.
    widths = (25, 25, 40, 23, 24, 43)
    with doc.table(
        col_widths=tuple(reversed(widths)),
        text_align=Align.R,
        line_height=7,
        borders_layout=TableBordersLayout.HORIZONTAL_LINES,
        headings_style=FontFace(emphasis="BOLD"),
        repeat_headings=1,
    ) as table:
        table.row(tuple(reversed(HEADINGS)))
        for group, rows in report.sections:
            if group is not None:
                table.row().cell(
                    group, colspan=len(HEADINGS), style=FontFace(emphasis="BOLD")
                )
            for row in rows:
                cells = (
                    row.first_name,
                    row.last_name,
                    plan_names(row),
                    _ltr(_money(row.payment_agorot)),
                    "" if row.ends_on is None else _day(row.ends_on),
                    note(row),
                )
                table.row(tuple(reversed(cells)))
    return bytes(doc.output())


def _money(agorot: int) -> str:
    # The screens' format (``formatShekels`` in ``shared/plans.ts``).
    shekels, rest = divmod(agorot, 100)
    return f"₪{shekels}" if rest == 0 else f"₪{shekels}.{rest:02d}"


def _day(day: date) -> str:
    return _ltr(f"{day:%d/%m/%Y}")


def _ltr(text: str) -> str:
    # Left-to-right isolate (LRI ... PDI), so the bidi algorithm keeps
    # 31/12/2026 and ₪1,250 in order inside a right-to-left cell.
    return f"⁦{text}⁩"
