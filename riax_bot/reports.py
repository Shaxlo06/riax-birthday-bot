from __future__ import annotations

import io
from datetime import date
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .billing import DEFAULT_UNIT_AMOUNT, collection_amount, integer_amount, scheduled_entries
from .dates import MONTHS


HEADER = PatternFill("solid", fgColor="C6EFCE")
PAID = PatternFill("solid", fgColor="E2F0D9")
UNPAID = PatternFill("solid", fgColor="FCE4D6")
PENDING = PatternFill("solid", fgColor="FFF2CC")
TOTAL = PatternFill("solid", fgColor="DDEBF7")


def _finish_sheet(sheet: Any) -> None:
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.fill = HEADER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for column in sheet.columns:
        letter = column[0].column_letter
        sheet.column_dimensions[letter].width = min(max(len(str(cell.value or "")) for cell in column) + 3, 42)


def build_admin_report(repo: Any, today: date) -> bytes:
    workbook = Workbook()
    calendar_sheet = workbook.active
    calendar_sheet.title = "Yillik jadval"
    calendar_sheet.append(["T/r", "Ism-familiya", "Tug‘ilgan kun", "Tug‘ilgan oy", "Holati"])
    entries = sorted(repo.list_birthday_entries(active_only=False), key=lambda row: (row.get("birth_month", 0), row.get("birth_day", 0), row.get("full_name", "")))
    for index, row in enumerate(entries, 1):
        calendar_sheet.append([index, row.get("full_name"), row.get("birth_day"), MONTHS[int(row.get("birth_month") or 1) - 1], "Faol" if row.get("is_active", True) else "Nofaol"])
    _finish_sheet(calendar_sheet)

    monthly = workbook.create_sheet(f"{MONTHS[today.month - 1]} {today.year}")
    monthly.append([
        "T/r", "Ism-familiya", "Birinchi yig‘im summasi", "Birinchi yig‘im to‘lov holati",
        "Ikkinchi yig‘im summasi", "Ikkinchi yig‘im to‘lov holati", "Oylik jami to‘lov",
        "Tasdiqlangan to‘lov", "Qolgan to‘lov", "To‘lov bajarilishi foizi",
    ])
    unit = integer_amount(repo.get_setting("default_amount", DEFAULT_UNIT_AMOUNT), DEFAULT_UNIT_AMOUNT)
    calendar = repo.list_birthday_entries()
    period_amounts = {period: collection_amount(len(scheduled_entries(calendar, today.year, today.month, period)), unit) for period in (1, 2)}
    collections = {int(row.get("collection_period") or 0): row for row in repo.list_month_collections(today.year, today.month)}
    for index, member in enumerate(repo.list_active_members(), 1):
        statuses, approved = [], 0
        for period in (1, 2):
            collection = collections.get(period)
            payment = repo.get_payment(member["id"], collection["id"]) if collection else None
            status = (payment or {}).get("status")
            statuses.append({None: "Boshlanmagan" if not collection else "To‘lanmagan", "pending": "Tasdiqlash kutilmoqda", "approved": "To‘langan", "rejected": "Chek rad etilgan"}.get(status, "To‘lanmagan"))
            if status == "approved":
                approved += integer_amount(payment.get("amount"))
        total = sum(period_amounts.values())
        remaining = max(0, total - approved)
        monthly.append([index, member.get("full_name"), period_amounts[1], statuses[0], period_amounts[2], statuses[1], total, approved, remaining, round(approved / total * 100, 1) if total else 100])
        row_number = monthly.max_row
        for col, status in ((4, statuses[0]), (6, statuses[1])):
            monthly.cell(row_number, col).fill = PAID if status == "To‘langan" else PENDING if "kutilmoqda" in status else UNPAID
    monthly.append(["", "JAMI", "", "", "", "", f"=SUM(G2:G{monthly.max_row})", f"=SUM(H2:H{monthly.max_row})", f"=SUM(I2:I{monthly.max_row})", ""])
    for cell in monthly[monthly.max_row]:
        cell.font = Font(bold=True)
        cell.fill = TOTAL
    _finish_sheet(monthly)

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
