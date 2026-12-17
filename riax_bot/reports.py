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


def _period_result(
    repo: Any,
    member: dict[str, Any],
    collection: dict[str, Any] | None,
    entries: list[dict[str, Any]],
    unit: int,
) -> tuple[int, str, int]:
    exclude = bool(
        collection.get("exclude_celebrants", False)
        if collection
        else repo.get_setting("exclude_celebrants", False)
    )
    payable = [
        row
        for row in entries
        if not (exclude and str(row.get("linked_member_id")) == str(member.get("id")))
    ]
    expected = collection_amount(len(payable), unit)
    if not entries:
        return 0, "Tug‘ilgan kun yo‘q", 0
    if not collection:
        return expected, "Boshlanmagan", 0
    statuses = {str(row["id"]): "unpaid" for row in payable}
    legacy_approved = legacy_pending = 0
    rejected = False
    for payment in sorted(
        repo.payment_items(member["id"], collection["id"]),
        key=lambda row: str(row.get("submitted_at") or row.get("paid_at") or ""),
    ):
        status = str(payment.get("status") or "unpaid")
        rejected = rejected or status == "rejected"
        linked = [str(value) for value in (payment.get("birthday_ids") or [])]
        if not linked:
            if status == "approved":
                legacy_approved += integer_amount(payment.get("amount"))
            elif status == "pending":
                legacy_pending += integer_amount(payment.get("amount"))
            continue
        for birthday_id in linked:
            if birthday_id not in statuses or statuses[birthday_id] == "approved":
                continue
            if status == "approved":
                statuses[birthday_id] = "approved"
            elif status == "pending":
                statuses[birthday_id] = "pending"
            elif status == "rejected" and statuses[birthday_id] == "unpaid":
                statuses[birthday_id] = "rejected"
    approved = min(
        expected,
        legacy_approved + sum(unit for value in statuses.values() if value == "approved"),
    )
    pending = min(
        max(0, expected - approved),
        legacy_pending + sum(unit for value in statuses.values() if value == "pending"),
    )
    if expected and approved >= expected:
        status_text = "To‘langan"
    elif pending:
        status_text = "Tasdiqlash kutilmoqda"
    elif rejected or "rejected" in statuses.values():
        status_text = "Chek rad etilgan"
    else:
        status_text = "To‘lanmagan"
    return expected, status_text, approved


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
    period_entries = {period: scheduled_entries(calendar, today.year, today.month, period) for period in (1, 2)}
    collections = {int(row.get("collection_period") or 0): row for row in repo.list_month_collections(today.year, today.month)}
    monthly_rows: list[list[Any]] = []
    for index, member in enumerate(repo.list_active_members(), 1):
        statuses, approved = [], 0
        period_amounts: dict[int, int] = {}
        for period in (1, 2):
            collection = collections.get(period)
            amount, status, period_approved = _period_result(
                repo, member, collection, period_entries[period], unit
            )
            period_amounts[period] = amount
            statuses.append(status)
            approved += period_approved
        total = sum(period_amounts.values())
        remaining = max(0, total - approved)
        row_values = [index, member.get("full_name"), period_amounts[1], statuses[0], period_amounts[2], statuses[1], total, approved, remaining, round(approved / total * 100, 1) if total else 100]
        monthly_rows.append(row_values)
        monthly.append(row_values)
        row_number = monthly.max_row
        for col, status in ((4, statuses[0]), (6, statuses[1])):
            monthly.cell(row_number, col).fill = PAID if status == "To‘langan" else PENDING if "kutilmoqda" in status else UNPAID
    monthly.append(["", "JAMI", "", "", "", "", f"=SUM(G2:G{monthly.max_row})", f"=SUM(H2:H{monthly.max_row})", f"=SUM(I2:I{monthly.max_row})", ""])
    for cell in monthly[monthly.max_row]:
        cell.font = Font(bold=True)
        cell.fill = TOTAL
    _finish_sheet(monthly)

    yearly = workbook.create_sheet(f"Yillik to‘lovlar {today.year}")
    yearly.append(["T/r", "Ism-familiya", "Tasdiqlangan to‘lov", "Oxirgi to‘lov sanasi"])
    for index, member in enumerate(repo.list_active_members(), 1):
        approved_payments = [
            row
            for row in repo.list_payments(member_id=member["id"], status="approved")
            if str(row.get("paid_at") or "").startswith(str(today.year))
        ]
        amount = sum(integer_amount(row.get("amount")) for row in approved_payments)
        latest = max((str(row.get("paid_at") or "")[:10] for row in approved_payments), default="—")
        yearly.append([index, member.get("full_name"), amount, latest])
    _finish_sheet(yearly)

    paid_sheet = workbook.create_sheet("To‘laganlar")
    unpaid_sheet = workbook.create_sheet("To‘lamaganlar")
    paid_sheet.append(["T/r", "Ism-familiya", "Tasdiqlangan to‘lov", "Oylik jami"])
    unpaid_sheet.append(["T/r", "Ism-familiya", "Qolgan to‘lov", "Holati"])
    for row in monthly_rows:
        if row[6] > 0 and row[7] >= row[6]:
            paid_sheet.append([paid_sheet.max_row, row[1], row[7], row[6]])
        elif row[8] > 0:
            status = " / ".join(str(value) for value in (row[3], row[5]) if value not in ("Tug‘ilgan kun yo‘q", "Boshlanmagan")) or "Boshlanmagan"
            unpaid_sheet.append([unpaid_sheet.max_row, row[1], row[8], status])
    _finish_sheet(paid_sheet)
    _finish_sheet(unpaid_sheet)

    delivery_sheet = workbook.create_sheet("Xabarlar hisoboti")
    delivery_sheet.append(["T/r", "Xabar kaliti", "Turi", "Telegram ID", "Holati", "Yuborilgan vaqt", "Xatolik"])
    for index, row in enumerate(repo.list_notification_deliveries(), 1):
        delivery_sheet.append([
            index,
            row.get("dedupe_key"),
            row.get("kind"),
            row.get("chat_id"),
            row.get("status"),
            row.get("sent_at"),
            row.get("last_error"),
        ])
    _finish_sheet(delivery_sheet)

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
