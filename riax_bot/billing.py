from __future__ import annotations

import re
import unicodedata
from calendar import monthrange
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .dates import MONTHS


DEFAULT_UNIT_AMOUNT = 101_000
PERIODS = {1: (1, 15), 2: (16, None)}


def integer_amount(value: Any, default: int = 0) -> int:
    """Return a non-negative whole-soum amount without binary-float arithmetic."""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return default
    if amount < 0 or amount != amount.to_integral_value():
        return default
    return int(amount)


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = value.replace("ʻ", "'").replace("‘", "'").replace("’", "'")
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def period_for_day(day: int) -> int:
    if not 1 <= day <= 31:
        raise ValueError("Kun 1–31 oralig‘ida bo‘lishi kerak")
    return 1 if day <= 15 else 2


def period_bounds(year: int, month: int, period: int) -> tuple[int, int]:
    if period not in PERIODS:
        raise ValueError("Davr 1 yoki 2 bo‘lishi kerak")
    last_day = monthrange(year, month)[1]
    return (1, 15) if period == 1 else (16, last_day)


def scheduled_entries(
    entries: list[dict[str, Any]], year: int, month: int, period: int
) -> list[dict[str, Any]]:
    start, end = period_bounds(year, month, period)
    result = [
        item
        for item in entries
        if bool(item.get("is_active", True))
        and int(item.get("birth_month") or 0) == month
        and start <= int(item.get("birth_day") or 0) <= end
    ]
    return sorted(result, key=lambda item: (int(item["birth_day"]), str(item.get("full_name", ""))))


def collection_title(year: int, month: int, period: int) -> str:
    start, end = period_bounds(year, month, period)
    return f"{MONTHS[month - 1]} {year} · {start}–{end}"


def collection_amount(birthday_count: int, unit_amount: Any = DEFAULT_UNIT_AMOUNT) -> int:
    return max(0, int(birthday_count)) * integer_amount(unit_amount, DEFAULT_UNIT_AMOUNT)


def personal_amount(
    birthday_count: int,
    unit_amount: Any,
    own_birthdays: int = 0,
    exclude_celebrant: bool = False,
) -> int:
    count = max(0, int(birthday_count))
    if exclude_celebrant:
        count = max(0, count - max(0, int(own_birthdays)))
    return collection_amount(count, unit_amount)


DEFAULT_REMINDER_DAYS = (15, 28)


def reminder_days(value: Any) -> tuple[int, int]:
    """Validated (first, second) reminder days; defaults to 15 and 28."""
    try:
        days = [int(item) for item in (value or [])]
    except (TypeError, ValueError):
        return DEFAULT_REMINDER_DAYS
    if len(days) != 2 or days[0] == days[1] or any(not 1 <= day <= 28 for day in days):
        return DEFAULT_REMINDER_DAYS
    first, second = sorted(days)
    return first, second


def reminder_day(period: int, days: Any = None) -> int:
    first, second = reminder_days(days)
    return first if period == 1 else second


def default_deadline(year: int, month: int, period: int, start: date | None = None, days: int = 0) -> date:
    """Period end by default; or `days` after the reminder when configured."""
    if start is not None and days > 0:
        return date.fromordinal(start.toordinal() + days)
    _, end = period_bounds(year, month, period)
    return date(year, month, end)
