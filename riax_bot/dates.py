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
    "Sentabr",
    "Oktabr",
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


def next_birthday(birthday: date, today: date) -> date:
    day = birthday.day
    month = birthday.month
    try:
        candidate = date(today.year, month, day)
    except ValueError:  # 29 February in a non-leap year
        candidate = date(today.year, 2, 28)
    if candidate < today:
        try:
            candidate = date(today.year + 1, month, day)
        except ValueError:
            candidate = date(today.year + 1, 2, 28)
    return candidate


def upcoming_members(
    members: list[dict[str, Any]], today: date
) -> list[tuple[dict[str, Any], date, int]]:
    result: list[tuple[dict[str, Any], date, int]] = []
    for member in members:
        birthday = parse_date(member.get("birthday"))
        if not birthday:
            continue
        occurrence = next_birthday(birthday, today)
        result.append((member, occurrence, (occurrence - today).days))
    return sorted(result, key=lambda item: (item[2], item[0].get("full_name", "")))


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


def next_occurrence(day: int, month: int, today: date) -> date:
    """Next calendar occurrence of day/month (29 Feb falls back to 28 Feb)."""
    for year in (today.year, today.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            candidate = date(year, 2, 28)
        if candidate >= today:
            return candidate
    return date(today.year + 1, month, min(day, 28))


def day_month(day: int, month: int) -> str:
    return f"{int(day)}-{MONTHS[int(month) - 1].lower()}"


def month_days(month: int, year: int) -> int:
    return calendar.monthrange(year, month)[1]


MONTH_ICONS = ["❄️", "❄️", "🌷", "🌷", "🌷", "☀️", "☀️", "☀️", "🍂", "🍂", "🍂", "🎄"]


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
