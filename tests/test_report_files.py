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
    note,
    pdf,
    plan_names,
    title,
)
from app.core.reports import MonthReport, ReportRow, RowEdit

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


def edited(row: ReportRow, reason: str) -> ReportRow:
    return replace(
        row, payment_agorot=10000, edit=RowEdit(33300, reason, "Rina", False)
    )


def test_a_note_is_the_reason_the_amount_was_changed() -> None:
    assert note(edited(ROWS[0], "Half a month")) == "Half a month"
    assert note(ROWS[0]) == ""


def test_a_guests_note_names_the_host_before_the_reason() -> None:
    guest = replace(ROWS[1], host="ישראל ישראלי")

    assert note(guest) == "אורח של ישראל ישראלי"
    assert note(edited(guest, "שולם מראש")) == "אורח של ישראל ישראלי; שולם מראש"
    # The plan and the amount say nothing about it.
    assert plan_names(guest) == "כניסה חד פעמית"
    report = MonthReport(NOV, (guest,))
    sheet = sheet_of(excel(report))
    assert [cell.value for cell in sheet[4]][2:] == [
        "כניסה חד פעמית",
        120,
        None,
        "אורח של ישראל ישראלי",
    ]
    assert pdf(report).startswith(b"%PDF")


# --- Excel ---------------------------------------------------------------


def test_the_note_column_has_only_the_reason() -> None:
    rows = (edited(ROWS[0], "Half a month"), ROWS[1], in_group(ROWS[2], "א"))
    grouped = replace(rows[2], edit=RowEdit(33300, "Paid ahead", "Rina", False))

    sheet = sheet_of(excel(MonthReport(NOV, (*rows[:2], grouped))))

    assert sheet["F3"].value == "הערה"
    notes = [sheet.cell(n, 6).value for n in range(4, sheet.max_row + 1)]
    assert notes == ["Half a month", None, None, None, "Paid ahead"]
    assert sheet["F4"].alignment.wrap_text
    assert sheet["D4"].value == 100
    # Neither the calculated amount nor who changed it.
    cells = [cell for line in sheet.iter_rows(values_only=True) for cell in line]
    assert 333 not in cells
    assert not any("Rina" in str(cell) for cell in cells)


def test_a_note_is_never_a_formula() -> None:
    sheet = sheet_of(excel(MonthReport(NOV, (edited(ROWS[0], "=1+1"),))))

    assert (sheet["F4"].value, sheet["F4"].data_type) == ("=1+1", "s")


def test_a_note_pasted_with_characters_excel_cant_hold_still_makes_the_files() -> None:
    reason = "Half\x0ba\ufffemonth\uffff\nPaid"
    report = MonthReport(NOV, (edited(ROWS[0], reason),))

    assert sheet_of(excel(report))["F4"].value == "Half a month Paid"
    assert pdf(report).startswith(b"%PDF")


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
        ("דנה", "לוי", "חופשי חודשי", 250, datetime(2026, 11, 30), None),
        ("יוסי", "כהן", "כניסה חד פעמית", 120, None, None),
        (
            "מאיה",
            "כץ",
            "כרטיסייה + חופשי חודשי",
            750.5,
            datetime(2026, 11, 30),
            None,
        ),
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


def test_a_note_with_many_line_breaks_is_one_paragraph() -> None:
    # As lines, it would be taller than a page, which fpdf2 refuses.
    row = edited(ROWS[0], "a\n" * 99 + "b")

    assert note(row) == "a " * 99 + "b"
    assert pages(pdf(MonthReport(NOV, (row,)))) == 1


def test_the_longest_notes_render() -> None:
    rows = tuple(edited(ROWS[0], "חצי חודש " * 22) for _ in range(12))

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
