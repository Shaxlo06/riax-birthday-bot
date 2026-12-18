from __future__ import annotations

import io
from datetime import date, datetime
from typing import Any

from openpyxl import load_workbook

from .billing import normalize_name


class ScheduleImportError(ValueError):
    pass


def _date_parts(value: Any) -> tuple[int, int, int | None] | None:
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.day, value.month, value.year
    text = str(value or "").strip()
    for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, fmt).date()
            return parsed.day, parsed.month, parsed.year
        except ValueError:
            pass
    for separator, fmt in ((".", "%d.%m.%Y"), ("/", "%d/%m/%Y")):
        try:
            parsed = datetime.strptime(f"{text.rstrip('./')}{separator}2000", fmt)
            return parsed.day, parsed.month, None
        except ValueError:
            pass
    return None


def parse_schedule_xlsx(content: bytes) -> list[dict[str, Any]]:
    if len(content) > 5 * 1024 * 1024:
        raise ScheduleImportError("Excel fayli 5 MB dan katta bo‘lmasligi kerak.")
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:
        raise ScheduleImportError("Excel faylini o‘qib bo‘lmadi.") from exc
    sheet = workbook.active
    raw_rows = list(sheet.iter_rows(values_only=True))
    if not raw_rows:
        raise ScheduleImportError("Excel jadvali bo‘sh.")

    header_index = None
    name_col = date_col = day_col = month_col = year_col = None
    for index, row in enumerate(raw_rows[:20]):
        values = [str(value or "").casefold().strip() for value in row]
        for col, value in enumerate(values):
            if any(word in value for word in ("fio", "f.i.sh", "ism", "xodim")):
                name_col = col
            if any(word in value for word in ("tug'ilgan sana", "tug‘ilgan sana", "sana")):
                date_col = col
            if value in ("kun", "tug'ilgan kun", "tug‘ilgan kun"):
                day_col = col
            if value in ("oy", "tug'ilgan oy", "tug‘ilgan oy"):
                month_col = col
            if value in ("yil", "tug'ilgan yil", "tug‘ilgan yil"):
                year_col = col
        if name_col is not None and (date_col is not None or (day_col is not None and month_col is not None)):
            header_index = index
            break
    if header_index is None or name_col is None:
        raise ScheduleImportError(
            "Sarlavhalarda ism va tug‘ilgan sana (yoki kun/oy) ustunlari topilmadi."
        )

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row_number, row in enumerate(raw_rows[header_index + 1 :], start=header_index + 2):
        name = str(row[name_col] or "").strip() if name_col < len(row) else ""
        if not name:
            continue
        parts = None
        if date_col is not None and date_col < len(row):
            parts = _date_parts(row[date_col])
        if parts is None and day_col is not None and month_col is not None:
            try:
                day = int(row[day_col])
                month = int(row[month_col])
                year = int(row[year_col]) if year_col is not None and row[year_col] else None
                date(year or 2000, month, day)
                parts = (day, month, year)
            except (TypeError, ValueError, IndexError):
                parts = None
        if parts is None:
            raise ScheduleImportError(f"{row_number}-qatordagi tug‘ilgan sana noto‘g‘ri.")
        normalized = normalize_name(name)
        if not normalized or normalized in seen:
            raise ScheduleImportError(f"{row_number}-qatorda takroriy yoki noto‘g‘ri ism mavjud.")
        seen.add(normalized)
        day, month, year = parts
        result.append(
            {
                "full_name": name,
                "normalized_name": normalized,
                "birth_day": day,
                "birth_month": month,
                "birth_year": year,
            }
        )
    if not result:
        raise ScheduleImportError("Import qilinadigan xodimlar topilmadi.")
    return result
