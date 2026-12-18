"""The single place where birthdays and payment states become text."""

from __future__ import annotations

import html
from typing import Any

from .dates import MONTH_ICONS, MONTHS, day_month

STATUS_ICONS = {"paid": "✅", "unpaid": "❌", "exempt": "🎁"}
NO_BIRTHDAYS = "🌸 Ushbu oyda tug‘ilgan kunlar mavjud emas."


def short_name(employee: dict[str, Any]) -> str:
    """Surname and given name only; the patronymic is never shown to users."""
    if employee.get("last_name") and employee.get("first_name"):
        return f"{employee['last_name']} {employee['first_name']}"
    return " ".join(str(employee.get("full_name") or "—").split()[:2])


def name_status(employee: dict[str, Any], status: str) -> str:
    return f"{html.escape(short_name(employee), quote=False)} {STATUS_ICONS[status]}"


def birthday_line(employee: dict[str, Any], status: str | None = None) -> str:
    """`Familiya Ism — sana emoji`."""
    line = f"{html.escape(short_name(employee), quote=False)} — {day_month(employee['birth_day'], employee['birth_month'])}"
    return f"{line} {STATUS_ICONS[status]}" if status else line


def month_icon(month: int) -> str:
    return MONTH_ICONS[month - 1]


def month_birthdays(month: int, employees: list[dict[str, Any]], label: str = "") -> str:
    """Monthly list shared by the «Shu oydagi» screen and the reminders."""
    title = f"{month_icon(month)} <b>{MONTHS[month - 1]} oyida {label}{len(employees)} ta tug‘ilgan kun:</b>"
    return "\n\n".join([title, *(f"🎂 {i}. {birthday_line(row)}" for i, row in enumerate(employees, 1))])


def numbered(rows: list[tuple[dict[str, Any], str | None]]) -> str:
    return "\n".join(f"{i}. {birthday_line(row, status)}" for i, (row, status) in enumerate(rows, 1))
