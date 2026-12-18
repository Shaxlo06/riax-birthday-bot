from __future__ import annotations

import calendar
from datetime import date, datetime
from typing import Any


MONTHS = [
    "Yanvar",
    "Fevral",
    "Mart",
    "Aprel",
    "May",
    "Iyun",
    "Iyul",
    "Avgust",
    "Sentyabr",
    "Oktyabr",
    "Noyabr",
    "Dekabr",
]


def parse_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def valid_birthday_input(text: str, today: date | None = None) -> date | None:
    """Parse DD.MM.YYYY; reject future dates and implausible years."""
    cleaned = text.strip()
    limit = today or date.today()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
        if parsed > limit or parsed.year < 1900:
            return None
        return parsed
    return None


def day_month(day: int, month: int) -> str:
    return f"{int(day)}-{MONTHS[int(month) - 1].lower()}"


def month_days(month: int, year: int) -> int:
    return calendar.monthrange(year, month)[1]


MONTH_ICONS = ["❄️", "☃️", "🌷", "🌸", "🌺", "☀️", "🏖", "🌻", "🍂", "🍁", "🍂", "🎄"]


def money(value: Any) -> str:
    try:
        return f"{int(value):,d}".replace(",", " ")
    except (TypeError, ValueError):
        try:
            return f"{float(value):,.0f}".replace(",", " ")
        except (TypeError, ValueError):
            return "—"


def shift_month(year: int, month: int, offset: int) -> tuple[int, int]:
    absolute = year * 12 + month - 1 + offset
    new_year, index = divmod(absolute, 12)
    return new_year, index + 1


# The accounting period runs from September to August.
PERIOD_MONTHS = (9, 10, 11, 12, 1, 2, 3, 4, 5, 6, 7, 8)


def period_start_year(day: date) -> int:
    return day.year if day.month >= 9 else day.year - 1


def period_key(start_year: int) -> str:
    return f"{start_year}-{start_year + 1}"


def birthday_in_period(day: int, month: int, start_year: int) -> date:
    year = start_year if month >= 9 else start_year + 1
    return date(year, month, min(day, month_days(month, year)))
