"""Excel reports. openpyxl is imported lazily by callers so a broken Excel
dependency can never stop the webhook from answering."""

from __future__ import annotations

import io
from datetime import date
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from .dates import MONTHS
from .ledger import STATUS_NAMES, Ledger


HEADER = PatternFill("solid", fgColor="C6EFCE")   # och yashil
PAID = PatternFill("solid", fgColor="C6EFCE")     # och yashil
UNPAID = PatternFill("solid", fgColor="FFC7CE")   # och qizil
PENDING = PatternFill("solid", fgColor="FFEB9C")  # och sariq
TOTAL = PatternFill("solid", fgColor="DDEBF7")

SECTIONS = ("calendar", "monthly", "yearly", "paid", "unpaid", "deliveries")
SECTION_TITLES = {
    "calendar": "Yillik tug‘ilgan kunlar jadvali",
    "monthly": "Oylik to‘lovlar hisoboti",
    "yearly": "Yillik to‘lovlar hisoboti",
    "paid": "To‘laganlar ro‘yxati",
    "unpaid": "To‘lamaganlar ro‘yxati",
    "deliveries": "Eslatma yuborilishi hisoboti",
    "all": "To‘liq hisobot",
}


def _fill_for(status: str) -> PatternFill | None:
    if status == "paid":
        return PAID
    if status == "pending":
        return PENDING
    if status in ("unpaid", "rejected"):
        return UNPAID
    return None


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


def _total_row(sheet: Any, values: list[Any]) -> None:
    sheet.append(values)
    for cell in sheet[sheet.max_row]:
        cell.font = Font(bold=True)
        cell.fill = TOTAL


def _calendar(workbook: Any, repo: Any) -> None:
    sheet = workbook.create_sheet("Yillik jadval")
    sheet.append(["T/r", "Ism-familiya", "Tug‘ilgan kun", "Tug‘ilgan oy", "Tug‘ilgan yil", "Davr", "Bog‘langan ishtirokchi", "Holati"])
    entries = sorted(
        repo.list_birthday_entries(active_only=False),
        key=lambda row: (int(row.get("birth_month") or 0), int(row.get("birth_day") or 0), str(row.get("full_name", ""))),
    )
    for index, row in enumerate(entries, 1):
        sheet.append([
            index, row.get("full_name"), row.get("birth_day"), MONTHS[int(row.get("birth_month") or 1) - 1],
            row.get("birth_year") or "", "1-yig‘im (1–15)" if int(row.get("birth_day") or 0) <= 15 else "2-yig‘im (16–oxiri)",
            "Ha" if row.get("linked_member_id") else "Yo‘q", "Faol" if row.get("is_active", True) else "Nofaol",
        ])
    _finish_sheet(sheet)


def _monthly_rows(repo: Any, ledger: Ledger, today: date) -> list[dict[str, Any]]:
    rows = []
    for member in repo.list_active_members():
        view = ledger.month_view(member, today.year, today.month)
        rows.append({"member": member, "view": view})
    return rows


def _monthly(workbook: Any, rows: list[dict[str, Any]], today: date) -> None:
    sheet = workbook.create_sheet(f"{MONTHS[today.month - 1]} {today.year}")
    sheet.append([
        "T/r", "Ism-familiya", "Birinchi yig‘im summasi", "Birinchi yig‘im holati",
        "Ikkinchi yig‘im summasi", "Ikkinchi yig‘im holati", "Oylik jami to‘lov",
        "Tasdiqlangan to‘lov", "Qolgan to‘lov", "To‘lov bajarilishi foizi",
    ])
    for index, item in enumerate(rows, 1):
        view = item["view"]
        first, second = view["periods"]
        remaining = max(0, view["total"] - view["approved"])
        sheet.append([
            index, item["member"].get("full_name"), first["expected"], STATUS_NAMES[first["status"]],
            second["expected"], STATUS_NAMES[second["status"]], view["total"], view["approved"],
            remaining, view["completion"],
        ])
        for col, period in ((4, first), (6, second)):
            fill = _fill_for(period["status"])
            if fill:
                sheet.cell(sheet.max_row, col).fill = fill
    last = sheet.max_row
    _total_row(sheet, ["", "JAMI", f"=SUM(C2:C{last})", "", f"=SUM(E2:E{last})", "", f"=SUM(G2:G{last})", f"=SUM(H2:H{last})", f"=SUM(I2:I{last})", ""])
    _finish_sheet(sheet)


def _yearly(workbook: Any, repo: Any, ledger: Ledger, today: date) -> None:
    sheet = workbook.create_sheet(f"Yillik to‘lovlar {today.year}")
    sheet.append(["T/r", "Ism-familiya", *MONTHS, "Jami hisoblangan", "Jami tasdiqlangan", "Qolgan to‘lov"])
    ledger.preload_year(today.year)
    for index, member in enumerate(repo.list_active_members(), 1):
        approved_by_month, expected_total, approved_total = [], 0, 0
        for month in range(1, 13):
            view = ledger.month_view(member, today.year, month)
            started_expected = sum(item["expected"] for item in view["periods"] if item["started"])
            expected_total += started_expected
            approved_total += view["approved"]
            approved_by_month.append(view["approved"])
        sheet.append([index, member.get("full_name"), *approved_by_month, expected_total, approved_total, max(0, expected_total - approved_total)])
    last = sheet.max_row
    letters = [chr(ord("C") + offset) for offset in range(15)]
    _total_row(sheet, ["", "JAMI", *[f"=SUM({letter}2:{letter}{last})" for letter in letters]])
    _finish_sheet(sheet)


def _paid_unpaid(workbook: Any, rows: list[dict[str, Any]], which: str) -> None:
    if which == "paid":
        sheet = workbook.create_sheet("To‘laganlar")
        sheet.append(["T/r", "Ism-familiya", "Tasdiqlangan to‘lov", "Joriy hisoblangan to‘lov", "To‘lov sanasi"])
    else:
        sheet = workbook.create_sheet("To‘lamaganlar")
        sheet.append(["T/r", "Ism-familiya", "Qolgan to‘lov", "Tasdiqlash kutilmoqda", "Holati"])
    number = 0
    for item in rows:
        view = item["view"]
        started_expected = sum(period["expected"] for period in view["periods"] if period["started"])
        if which == "paid" and started_expected > 0 and view["approved"] >= started_expected:
            number += 1
            sheet.append([number, item["member"].get("full_name"), view["approved"], started_expected, view["last_paid"] or "—"])
            sheet.cell(sheet.max_row, 3).fill = PAID
        elif which == "unpaid" and (view["due"] > 0 or view["pending"] > 0):
            number += 1
            sheet.append([number, item["member"].get("full_name"), view["due"], view["pending"], STATUS_NAMES[view["status"]]])
            sheet.cell(sheet.max_row, 3).fill = UNPAID if view["due"] else PENDING
    _finish_sheet(sheet)


def _deliveries(workbook: Any, repo: Any) -> None:
    sheet = workbook.create_sheet("Xabarlar hisoboti")
    sheet.append(["T/r", "Xabar turi", "Telegram ID", "Holati", "Yuborilgan vaqt", "Xatolik"])
    kinds = {
        "collection_private": "Yig‘im eslatmasi",
        "unpaid_extra": "Qo‘shimcha eslatma",
        "activation": "Faollashtirish xabari",
        "birthday_private": "Tug‘ilgan kun tabrigi",
    }
    for index, row in enumerate(repo.list_notification_deliveries(), 1):
        sheet.append([
            index, kinds.get(str(row.get("kind")), row.get("kind")), row.get("chat_id"), row.get("status"),
            str(row.get("sent_at") or "")[:19].replace("T", " "), row.get("last_error"),
        ])
        fill = PAID if row.get("status") == "sent" else UNPAID if row.get("status") == "failed" else PENDING
        sheet.cell(sheet.max_row, 4).fill = fill
    _finish_sheet(sheet)


def build_admin_report(repo: Any, today: date, section: str = "all") -> bytes:
    sections = SECTIONS if section == "all" else (section,)
    workbook = Workbook()
    default_sheet = workbook.active
    ledger = Ledger(repo, today)
    monthly_rows: list[dict[str, Any]] | None = None
    for name in sections:
        if name == "calendar":
            _calendar(workbook, repo)
        elif name == "yearly":
            _yearly(workbook, repo, ledger, today)
        elif name == "deliveries":
            _deliveries(workbook, repo)
        elif name in ("monthly", "paid", "unpaid"):
            if monthly_rows is None:
                monthly_rows = _monthly_rows(repo, ledger, today)
            if name == "monthly":
                _monthly(workbook, monthly_rows, today)
            else:
                _paid_unpaid(workbook, monthly_rows, name)
    workbook.remove(default_sheet)
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
