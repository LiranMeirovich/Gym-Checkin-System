"""A month's report as Excel and PDF: the file names, the Hebrew title and
plan names, the workbook's cells (right to left, exact amounts, real dates,
no total row) and that the PDF renders, across pages too. Names and
amounts are made up."""

import io
import re
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

from openpyxl import load_workbook

from app.core.models import Plan
from app.core.months import Month
from app.core.report_files import (
    HEADINGS,
    excel,
    file_name,
    pdf,
    plan_names,
    title,
)
from app.core.reports import MonthReport, ReportRow

NOV = Month(2026, 11)
ROWS = (
    ReportRow(1, "דנה", "לוי", (Plan.MONTHLY,), 25000, date(2026, 11, 30)),
    ReportRow(2, "יוסי", "כהן", (Plan.SINGLE_ENTRY,), 12000, None),
    ReportRow(
        3, "מאיה", "כץ", (Plan.PUNCH_CARD, Plan.MONTHLY), 75050, date(2026, 11, 30)
    ),
)
REPORT = MonthReport(NOV, ROWS)


def test_file_names_follow_the_month() -> None:
    assert file_name(NOV, "xlsx") == "report-2026-11.xlsx"
    assert file_name(Month(2027, 1), "pdf") == "report-2027-01.pdf"


def test_the_title_names_the_month_in_hebrew() -> None:
    assert title(NOV) == "דוח חודשי: נובמבר 2026"
    assert title(Month(2027, 1)) == "דוח חודשי: ינואר 2027"


def test_two_plans_are_joined_in_order() -> None:
    assert plan_names(ROWS[2]) == "כרטיסייה + חופשי חודשי"
    assert plan_names(ROWS[0]) == "חופשי חודשי"


def test_a_shared_card_names_its_buyer() -> None:  # decision 0057
    row = ReportRow(
        4,
        "Tal",
        "Levi",
        (Plan.SINGLE_ENTRY, Plan.PUNCH_CARD),
        8000,
        date(2027, 1, 31),
        shared_card_of=(None, "Maya Katz"),
    )

    assert plan_names(row) == "כניסה חד פעמית + כרטיסייה (משותפת עם Maya Katz)"


# --- Excel ---------------------------------------------------------------


def sheet_of(data: bytes):  # openpyxl's worksheet type is loose
    return load_workbook(io.BytesIO(data)).active


def test_the_workbook_is_right_to_left_with_title_and_headings() -> None:
    sheet = sheet_of(excel(REPORT))

    assert sheet.sheet_view.rightToLeft is True
    assert sheet.title == "2026-11"
    assert sheet["A1"].value == title(NOV)
    assert tuple(cell.value for cell in sheet[3]) == HEADINGS


def test_each_row_has_exact_amounts_and_real_dates() -> None:
    sheet = sheet_of(excel(REPORT))

    rows = [tuple(cell.value for cell in sheet[n]) for n in (4, 5, 6)]
    assert rows == [
        ("דנה", "לוי", "חופשי חודשי", 250, datetime(2026, 11, 30)),
        ("יוסי", "כהן", "כניסה חד פעמית", 120, None),
        ("מאיה", "כץ", "כרטיסייה + חופשי חודשי", 750.5, datetime(2026, 11, 30)),
    ]
    assert sheet["D4"].number_format == "#,##0.00"
    assert sheet["E4"].number_format == "dd/mm/yyyy"


def test_the_last_row_is_the_last_customer_with_no_total() -> None:
    sheet = sheet_of(excel(REPORT))

    assert sheet.max_row == 6
    assert sheet["A6"].value == "מאיה"
    assert Decimal(str(sheet["D6"].value)) == Decimal("750.50")


def test_an_empty_month_has_only_the_title_and_headings() -> None:
    sheet = sheet_of(excel(MonthReport(NOV, ())))

    assert sheet.max_row == 3


def in_group(row: ReportRow, group: str) -> ReportRow:
    return replace(row, group=group)


GROUPED = MonthReport(NOV, (ROWS[0], in_group(ROWS[1], "א"), in_group(ROWS[2], "ב")))


def test_each_group_follows_under_its_name_on_the_same_sheet() -> None:
    sheet = sheet_of(excel(GROUPED))

    assert [sheet.cell(n, 1).value for n in range(4, sheet.max_row + 1)] == [
        "דנה",
        None,
        "א",
        "יוסי",
        None,
        "ב",
        "מאיה",
    ]
    assert sheet["A6"].font.bold and not sheet["A7"].font.bold
    assert sheet["D10"].value == 750.5
    assert sheet["D10"].number_format == "#,##0.00"
    assert sheet["E10"].number_format == "dd/mm/yyyy"


# --- PDF -----------------------------------------------------------------


def pages(data: bytes) -> int:
    return len(re.findall(rb"/Type /Page\b", data))


def test_the_pdf_renders_on_one_page() -> None:
    data = pdf(REPORT)

    assert data.startswith(b"%PDF")
    assert pages(data) == 1


def test_a_long_report_runs_onto_more_pages() -> None:
    rows = tuple(
        ReportRow(n, "דנה", f"לוי {n}", (Plan.MONTHLY,), 25000, date(2026, 11, 30))
        for n in range(80)
    )

    assert pages(pdf(MonthReport(NOV, rows))) > 1


def test_a_group_name_is_never_a_formula() -> None:
    report = MonthReport(NOV, (in_group(ROWS[0], "=1+1"),))

    cell = sheet_of(excel(report))["A5"]

    assert (cell.value, cell.data_type) == ("=1+1", "s")


def test_a_customers_name_is_never_a_formula() -> None:
    row = replace(
        ROWS[0],
        first_name="=1+1",
        last_name='=HYPERLINK("http://x.test")',
        plans=(Plan.PUNCH_CARD,),
        shared_card_of=("=2+2",),
    )

    sheet = sheet_of(excel(MonthReport(NOV, (row,))))

    assert [(cell.value, cell.data_type) for cell in sheet[4][:3]] == [
        ("=1+1", "s"),
        ('=HYPERLINK("http://x.test")', "s"),
        ("כרטיסייה (משותפת עם =2+2)", "s"),
    ]
    # The payment is still a number.
    assert sheet["D4"].data_type == "n"


def test_a_report_with_groups_renders() -> None:
    data = pdf(GROUPED)

    assert data.startswith(b"%PDF")
    assert len(data) > len(pdf(REPORT))


def test_an_empty_month_still_makes_a_pdf() -> None:
    assert pdf(MonthReport(NOV, ())).startswith(b"%PDF")
