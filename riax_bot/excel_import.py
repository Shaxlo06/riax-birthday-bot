"""Idempotent import of the private RIAX 2026–2027 workbook.

The workbook itself is never copied into the repository.  Only B3:D27 and
E3:AC27 are read; row 28 totals are deliberately outside the import range.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .billing import normalize_name, period_for_day


HISTORICAL_AMOUNT = 100_000
NEW_AMOUNT = 101_000
TARIFF_EFFECTIVE_DATE = date(2026, 12, 18)

# Source names, birth years and payment history stay inside the private workbook.
# E:AC captions are used only to identify the event owner; the authoritative
# birthday date always comes from that employee's C-column value.


class ExcelHistoryImportError(ValueError):
    pass


@dataclass(frozen=True)
class EmployeeRow:
    full_name: str
    normalized_name: str
    birth_day: int
    birth_month: int
    birth_year: int
    payments: tuple[str | None, ...]


def _short_key(value: str) -> str:
    return " ".join(normalize_name(value).split()[:2])


def _parse_day_month(value: Any) -> tuple[int, int]:
    if isinstance(value, datetime):
        return value.day, value.month
    text = str(value or "").strip().rstrip(".")
    for separator, fmt in ((".", "%d.%m.%Y"), ("/", "%d/%m/%Y")):
        try:
            parsed = datetime.strptime(f"{text}{separator}2000", fmt)
            return parsed.day, parsed.month
        except ValueError:
            continue
    raise ExcelHistoryImportError(f"Tug‘ilgan sana noto‘g‘ri: {value!r}")


def _caption_day_month(value: Any) -> tuple[int, int] | None:
    import re

    match = re.search(r"(?<!\d)(\d{1,2})\s*[./-]\s*(\d{1,2})(?!\d)", str(value or ""))
    if not match:
        return None
    day, month = int(match.group(1)), int(match.group(2))
    return (day, month) if 1 <= day <= 31 and 1 <= month <= 12 else None


def _event_rows_from_captions(sheet: Any, rows: list[EmployeeRow]) -> list[EmployeeRow]:
    """Resolve E2:AC2 to employees without serializing private names in code.

    Captions normally contain a name fragment and a date. A unique name match
    wins even if the caption date is wrong. The date is only a tie-breaker for
    repeated given names, and never changes the C-column birthday.
    """
    available = list(rows)
    resolved: list[EmployeeRow] = []
    for column in range(5, 30):
        raw_caption = sheet.cell(2, column).value
        caption = normalize_name(str(raw_caption or ""))
        caption_tokens = set(caption.split())
        scored = []
        for row in available:
            parts = row.normalized_name.split()
            name_tokens = [token for token in parts if len(token) > 1]
            if not name_tokens or not caption_tokens:
                continue
            score = max(
                SequenceMatcher(None, name_token, caption_token).ratio()
                for name_token in name_tokens for caption_token in caption_tokens
            )
            scored.append((score, row))
        best_score = max((score for score, _ in scored), default=0.0)
        candidates = [row for score, row in scored if best_score >= 0.65 and score == best_score]
        if len(candidates) > 1:
            caption_date = _caption_day_month(raw_caption)
            dated = [row for row in candidates if (row.birth_day, row.birth_month) == caption_date]
            if len(dated) == 1:
                candidates = dated
        if len(candidates) != 1:
            raise ExcelHistoryImportError(
                f"{sheet.cell(2, column).coordinate} to‘lov ustunini xodimga bog‘lab bo‘lmadi"
            )
        resolved.append(candidates[0])
        available.remove(candidates[0])
    if available:
        raise ExcelHistoryImportError("E2:AC2 ustunlari barcha 25 xodimni bir martadan qamramadi")
    return resolved


def _read_private_workbook(path: str | Path) -> tuple[list[EmployeeRow], list[EmployeeRow]]:
    workbook = load_workbook(Path(path), read_only=True, data_only=True)
    sheet = workbook["2026-2027"] if "2026-2027" in workbook.sheetnames else workbook.active
    rows: list[EmployeeRow] = []
    seen_names: set[str] = set()
    for row_number in range(3, 28):
        full_name = str(sheet.cell(row_number, 2).value or "").strip()
        if not full_name:
            raise ExcelHistoryImportError(f"B{row_number} bo‘sh")
        day, month = _parse_day_month(sheet.cell(row_number, 3).value)
        try:
            year = int(sheet.cell(row_number, 4).value)
        except (TypeError, ValueError) as exc:
            raise ExcelHistoryImportError(f"D{row_number} dagi yil noto‘g‘ri") from exc
        normalized = normalize_name(full_name)
        if normalized in seen_names:
            raise ExcelHistoryImportError(f"B{row_number} dagi xodim takrorlangan")
        seen_names.add(normalized)
        payments: list[str | None] = []
        for column in range(5, 30):
            raw = sheet.cell(row_number, column).value
            if raw is None or str(raw).strip() == "":
                payments.append(None)
            elif str(raw).strip() == "*":
                payments.append("exempt")
            else:
                try:
                    value = float(raw)
                except (TypeError, ValueError) as exc:
                    raise ExcelHistoryImportError(f"{sheet.cell(row_number, column).coordinate} qiymati noto‘g‘ri") from exc
                if value != 100:
                    raise ExcelHistoryImportError(f"{sheet.cell(row_number, column).coordinate} faqat 100, * yoki bo‘sh bo‘lishi mumkin")
                payments.append("paid")
        rows.append(EmployeeRow(full_name, normalized, day, month, year, tuple(payments)))
    if len(rows) != 25:
        raise ExcelHistoryImportError("B3:D27 oralig‘ida aynan 25 ta noyob xodim bo‘lishi kerak")
    return rows, _event_rows_from_captions(sheet, rows)


def read_private_workbook(path: str | Path) -> list[EmployeeRow]:
    rows, _ = _read_private_workbook(path)
    return rows


def validate_private_workbook(path: str | Path) -> dict[str, int]:
    rows = read_private_workbook(path)
    paid = sum(value == "paid" for row in rows for value in row.payments)
    exempt = sum(value == "exempt" for row in rows for value in row.payments)
    return {"employees": len(rows), "paid_cells": paid, "exempt_cells": exempt}


def _sql_text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def build_private_import_sql(path: str | Path) -> str:
    """Build a compact, idempotent SQL transport for Supabase SQL Editor.

    This is a fallback for environments where Vercel correctly refuses to
    export secret values. The generated file is private and must stay outside
    the repository.
    """
    rows, events = _read_private_workbook(path)
    people_values = []
    for row in rows:
        paid_map = "".join("1" if state == "paid" else "0" for state in row.payments)
        people_values.append(
            "(" + ",".join(
                (
                    _sql_text(row.full_name), _sql_text(row.normalized_name),
                    str(row.birth_day), str(row.birth_month), str(row.birth_year),
                    _sql_text(paid_map),
                )
            ) + ")"
        )
    event_values = []
    for index, row in enumerate(events, start=1):
        year = _event_year(row.birth_month)
        period = period_for_day(row.birth_day)
        reminder = date(year, row.birth_month, 15 if period == 1 else 28)
        unit = NEW_AMOUNT if reminder >= TARIFF_EFFECTIVE_DATE else HISTORICAL_AMOUNT
        event_values.append(
            f"({index},{_sql_text(row.normalized_name)},{row.birth_day},{row.birth_month},"
            f"{year},{period},{unit})"
        )
    people_sql = ",\n".join(people_values)
    events_sql = ",\n".join(event_values)
    return f"""-- Private RIAX Excel import. Generated locally; do not commit this file.
begin;
create temp table _riax_people (
  full_name text, normalized_name text, birth_day smallint,
  birth_month smallint, birth_year smallint, paid_map text
) on commit drop;
insert into _riax_people values
{people_sql};

create temp table _riax_events (
  event_index integer, normalized_name text, birth_day smallint,
  birth_month smallint, event_year integer, event_period smallint, unit_amount bigint
) on commit drop;
insert into _riax_events values
{events_sql};

insert into public.annual_birthdays (
  full_name, normalized_name, birth_day, birth_month, birth_year, is_active, source, updated_at
)
select full_name, normalized_name, birth_day, birth_month, birth_year, true, 'excel', now()
from _riax_people
on conflict (normalized_name, birth_day, birth_month) do update set
  full_name = excluded.full_name,
  birth_year = excluded.birth_year,
  is_active = true,
  source = 'excel',
  updated_at = now();

with grouped as (
  select e.event_year, e.birth_month, e.event_period, e.unit_amount,
         count(*)::integer as birthday_count,
         jsonb_agg(a.id order by e.birth_day, a.full_name) as birthday_entry_ids,
         coalesce(jsonb_agg(a.linked_member_id order by e.birth_day, a.full_name)
           filter (where a.linked_member_id is not null), '[]'::jsonb) as birthday_member_ids
  from _riax_events e
  join public.annual_birthdays a
    on a.normalized_name = e.normalized_name
   and a.birth_day = e.birth_day and a.birth_month = e.birth_month
  group by e.event_year, e.birth_month, e.event_period, e.unit_amount
)
insert into public.collections (
  title, amount, deadline, reminder_date, status, collection_year, collection_month,
  collection_period, unit_amount, birthday_count, birthday_entry_ids, birthday_member_ids,
  exclude_celebrants, notification_scope, automated, test_mode, source, tariff_effective_date
)
select
  g.event_year || '-' || lpad(g.birth_month::text, 2, '0') ||
    case when g.event_period = 1 then ' · 1–15' else ' · 16–oy oxiri' end,
  g.unit_amount * g.birthday_count,
  case when g.event_period = 1 then make_date(g.event_year, g.birth_month, 15)
       else (make_date(g.event_year, g.birth_month, 1) + interval '1 month - 1 day')::date end,
  make_date(g.event_year, g.birth_month, case when g.event_period = 1 then 15 else 28 end),
  case when make_date(g.event_year, g.birth_month, case when g.event_period = 1 then 15 else 28 end) < current_date
       then 'closed' else 'active' end,
  g.event_year, g.birth_month, g.event_period, g.unit_amount, g.birthday_count,
  g.birthday_entry_ids, g.birthday_member_ids, true, 'private', true, false, 'excel',
  date '{TARIFF_EFFECTIVE_DATE.isoformat()}'
from grouped g
on conflict (collection_year, collection_month, collection_period, test_mode)
  where automated = true
do update set
  title = excluded.title, amount = excluded.amount, deadline = excluded.deadline,
  reminder_date = excluded.reminder_date, unit_amount = excluded.unit_amount,
  birthday_count = excluded.birthday_count,
  birthday_entry_ids = excluded.birthday_entry_ids,
  birthday_member_ids = excluded.birthday_member_ids,
  exclude_celebrants = true, notification_scope = 'private',
  source = 'excel', tariff_effective_date = excluded.tariff_effective_date;

insert into public.collection_birthdays (collection_id, birthday_id, unit_amount)
select c.id, a.id, e.unit_amount
from _riax_events e
join public.annual_birthdays a
  on a.normalized_name = e.normalized_name
 and a.birth_day = e.birth_day and a.birth_month = e.birth_month
join public.collections c
  on c.collection_year = e.event_year and c.collection_month = e.birth_month
 and c.collection_period = e.event_period and c.automated = true and c.test_mode = false
on conflict (collection_id, birthday_id) do update set unit_amount = excluded.unit_amount;

with expanded as (
  select payer.id as payer_id, payer.linked_member_id, event.id as event_id,
         e.event_year, e.birth_month, c.id as collection_id,
         'riax-excel:' || payer.id || ':' || event.id || ':' ||
           e.event_year || '-' || lpad(e.birth_month::text, 2, '0') as import_key
  from _riax_people src
  join public.annual_birthdays payer
    on payer.normalized_name = src.normalized_name
   and payer.birth_day = src.birth_day and payer.birth_month = src.birth_month
  join _riax_events e on substring(src.paid_map from e.event_index for 1) = '1'
  join public.annual_birthdays event
    on event.normalized_name = e.normalized_name
   and event.birth_day = e.birth_day and event.birth_month = e.birth_month
  join public.collections c
    on c.collection_year = e.event_year and c.collection_month = e.birth_month
   and c.collection_period = e.event_period and c.automated = true and c.test_mode = false
)
insert into public.payments (
  member_id, collection_id, amount, expected_amount, status, payment_scope, source,
  payer_birthday_id, billing_year, billing_month, admin_confirmed, import_key, reviewed_at
)
select x.linked_member_id::bigint, x.collection_id,
       {HISTORICAL_AMOUNT}, {HISTORICAL_AMOUNT}, 'approved', 'birthday', 'excel',
       x.payer_id, x.event_year, x.birth_month, true, x.import_key, now()
from expanded x
on conflict (import_key) where import_key is not null do update set
  member_id = excluded.member_id, collection_id = excluded.collection_id,
  amount = excluded.amount, expected_amount = excluded.expected_amount,
  status = 'approved', payment_scope = 'birthday', source = 'excel',
  payer_birthday_id = excluded.payer_birthday_id,
  billing_year = excluded.billing_year, billing_month = excluded.billing_month,
  admin_confirmed = true, reviewed_at = now()
where public.payments.status is distinct from 'approved';

with expanded as (
  select event.id as event_id,
         'riax-excel:' || payer.id || ':' || event.id || ':' ||
           e.event_year || '-' || lpad(e.birth_month::text, 2, '0') as import_key
  from _riax_people src
  join public.annual_birthdays payer
    on payer.normalized_name = src.normalized_name
   and payer.birth_day = src.birth_day and payer.birth_month = src.birth_month
  join _riax_events e on substring(src.paid_map from e.event_index for 1) = '1'
  join public.annual_birthdays event
    on event.normalized_name = e.normalized_name
   and event.birth_day = e.birth_day and event.birth_month = e.birth_month
)
insert into public.payment_birthdays (payment_id, birthday_id, amount)
select p.id, x.event_id, {HISTORICAL_AMOUNT}
from expanded x join public.payments p on p.import_key = x.import_key
on conflict (payment_id, birthday_id) do nothing;
commit;
"""


def _event_year(month: int) -> int:
    return 2026 if month >= 9 else 2027


def import_private_workbook(repo: Any, path: str | Path, imported_by: int, today: date | None = None) -> dict[str, int]:
    rows, source_events = _read_private_workbook(path)
    result = repo.import_birthday_entries(
        [
            {
                "full_name": row.full_name,
                "normalized_name": row.normalized_name,
                "birth_day": row.birth_day,
                "birth_month": row.birth_month,
                "birth_year": row.birth_year,
            }
            for row in rows
        ],
        Path(path).name,
        imported_by,
    )
    entries = repo.list_birthday_entries(active_only=False)
    by_short = {_short_key(row["full_name"]): row for row in entries}
    event_entries = []
    for source_event in source_events:
        entry = by_short.get(_short_key(source_event.full_name))
        if not entry:
            raise ExcelHistoryImportError("Importdan keyin to‘lov ustuniga tegishli xodim topilmadi")
        event_entries.append(entry)

    run_date = today or date.today()
    collections: dict[tuple[int, int, int], dict[str, Any]] = {}
    for entry in event_entries:
        month, day = int(entry["birth_month"]), int(entry["birth_day"])
        year, period = _event_year(month), period_for_day(day)
        key = (year, month, period)
        if key in collections:
            continue
        grouped = [
            item for item in event_entries
            if _event_year(int(item["birth_month"])) == year
            and int(item["birth_month"]) == month
            and period_for_day(int(item["birth_day"])) == period
        ]
        reminder_day = 15 if period == 1 else 28
        reminder = date(year, month, reminder_day)
        unit_amount = NEW_AMOUNT if reminder >= TARIFF_EFFECTIVE_DATE else HISTORICAL_AMOUNT
        deadline_day = 15 if period == 1 else __import__("calendar").monthrange(year, month)[1]
        values = {
            "title": f"{year}-{month:02d} · {'1–15' if period == 1 else f'16–{deadline_day}'}",
            "amount": unit_amount * len(grouped),
            "unit_amount": unit_amount,
            "birthday_count": len(grouped),
            "birthday_entry_ids": [item["id"] for item in grouped],
            "birthday_member_ids": [item["linked_member_id"] for item in grouped if item.get("linked_member_id")],
            "collection_year": year,
            "collection_month": month,
            "collection_period": period,
            "deadline": date(year, month, deadline_day).isoformat(),
            "reminder_date": reminder.isoformat(),
            "status": "closed" if reminder < run_date else "active",
            "exclude_celebrants": True,
            "notification_scope": "private",
            "automated": True,
            "test_mode": False,
            "source": "excel",
            "tariff_effective_date": TARIFF_EFFECTIVE_DATE.isoformat(),
        }
        collections[key] = repo.ensure_automatic_collection(values)

    imported = skipped = 0
    for payer in rows:
        payer_entry = by_short[_short_key(payer.full_name)]
        linked_member_id = payer_entry.get("linked_member_id")
        payer_key = int(linked_member_id) if linked_member_id is not None else None
        for index, state in enumerate(payer.payments):
            if state != "paid":
                continue
            event = event_entries[index]
            year, month = _event_year(int(event["birth_month"])), int(event["birth_month"])
            collection = collections[(year, month, period_for_day(int(event["birth_day"])))]
            import_key = f"riax-excel:{payer_entry['id']}:{event['id']}:{year}-{month:02d}"
            existing = repo._first(repo._select("payments", {"import_key": import_key}, limit=1))
            if existing and existing.get("status") == "approved":
                skipped += 1
                continue
            payment_values = {
                "member_id": payer_key,
                "collection_id": str(collection["id"]),
                "amount": HISTORICAL_AMOUNT,
                "expected_amount": HISTORICAL_AMOUNT,
                "status": "approved",
                "payment_scope": "birthday",
                "source": "excel",
                "payer_birthday_id": payer_entry["id"],
                "billing_year": year,
                "billing_month": month,
                "admin_confirmed": True,
                "import_key": import_key,
                "reviewed_at": datetime.now().astimezone().isoformat(),
            }
            payment = repo._update("payments", {"id": existing["id"]}, payment_values) if existing else repo._insert("payments", payment_values)
            links = repo.list_payment_birthdays(payment_id=payment["id"])
            if not any(str(item["birthday_id"]) == str(event["id"]) for item in links):
                repo._insert(
                    "payment_birthdays",
                    {"payment_id": str(payment["id"]), "birthday_id": int(event["id"]), "amount": HISTORICAL_AMOUNT},
                )
            imported += 1
    return {
        **result,
        "employees": len(rows),
        "payments_imported": imported,
        "payments_skipped": skipped,
    }
