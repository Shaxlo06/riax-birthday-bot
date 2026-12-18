"""Excel report in the layout of the original table. openpyxl is imported lazily
by the caller so a broken Excel dependency can never stop the webhook."""

from __future__ import annotations

import io
from itertools import groupby
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .dates import MONTHS, period_key
from .formatting import STATUS_ICONS, short_name
from .ledger import Ledger

HEADER = PatternFill("solid", fgColor="DDEBF7")
TOTAL = PatternFill("solid", fgColor="FFF2CC")
THIN = Side(style="thin", color="BFBFBF")
FIRST_EVENT_COLUMN = 5
FIRST_ROW = 3


def build_payment_report(ledger: Ledger, start_year: int) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = period_key(start_year)
    events = ledger.events(start_year)
    for column, title in enumerate(("№", "F.I.Sh.", "Tug‘ilgan kun", "Yili"), 1):
        sheet.cell(1, column, title)
        sheet.merge_cells(start_row=1, end_row=2, start_column=column, end_column=column)

    column = FIRST_EVENT_COLUMN
    for month, group in groupby(events, key=lambda row: row["date"].month):
        first = column
        for event in group:
            sheet.cell(2, column, f"{short_name(event['owner'])} {event['date']:%d.%m}")
            column += 1
        sheet.cell(1, first, MONTHS[month - 1])
        if column - 1 > first:
            sheet.merge_cells(start_row=1, end_row=1, start_column=first, end_column=column - 1)

    states = [{str(row["id"]): (status, amount) for row, status, amount in ledger.event_statuses(event)} for event in events]
    shown = {key for state in states for key in state} | {str(row["id"]) for row in ledger.employees()}
    people = sorted((row for key, row in ledger.all_employees().items() if key in shown), key=lambda row: int(row["source_id"]))
    for row_number, person in enumerate(people, FIRST_ROW):
        sheet.cell(row_number, 1, person["source_id"])
        sheet.cell(row_number, 2, person["full_name"])
        sheet.cell(row_number, 3, f"{int(person['birth_day']):02d}.{int(person['birth_month']):02d}")
        sheet.cell(row_number, 4, person.get("birth_year"))
        for offset, state in enumerate(states):
            status, amount = state.get(str(person["id"]), (None, 0))
            if status == "paid":
                sheet.cell(row_number, FIRST_EVENT_COLUMN + offset, amount).number_format = "#,##0"
            elif status == "exempt":
                sheet.cell(row_number, FIRST_EVENT_COLUMN + offset, STATUS_ICONS["exempt"])

    last = FIRST_ROW + len(people) - 1
    total = last + 1
    sheet.cell(total, 2, "JAMI")
    for offset in range(len(events)):
        letter = get_column_letter(FIRST_EVENT_COLUMN + offset)
        sheet[f"{letter}{total}"] = f"=SUM({letter}{FIRST_ROW}:{letter}{last})"
        sheet[f"{letter}{total}"].number_format = "#,##0"
    for row in sheet.iter_rows(min_row=1, max_row=total, max_col=max(4, 4 + len(events))):
        for cell in row:
            cell.border = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
            cell.alignment = Alignment(horizontal="left" if cell.column == 2 and cell.row > 2 else "center", vertical="center", wrap_text=cell.row <= 2)
            if cell.row <= 2 or cell.row == total:
                cell.font = Font(bold=True)
                cell.fill = HEADER if cell.row <= 2 else TOTAL
    for index, width in enumerate((5, 40, 13, 8), 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for offset in range(len(events)):
        sheet.column_dimensions[get_column_letter(FIRST_EVENT_COLUMN + offset)].width = 16
    sheet.row_dimensions[2].height = 48
    sheet.freeze_panes = "C3"
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
