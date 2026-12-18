"""Per-member, per-birthday payment ledger.

Every screen (status, history, monitoring, reminders, Excel) reads payment state
through this module so the numbers are always computed the same way:

* expected = unit amount (snapshotted on the collection) × payable birthdays;
* a birthday is paid only when an *approved* receipt covers it; overlapping
  receipts never count twice;
* a period without a started collection is "not started", never debt.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .billing import (
    DEFAULT_UNIT_AMOUNT,
    integer_amount,
    period_bounds,
    reminder_day,
    scheduled_entries,
)
from .dates import parse_date


STATUS_ICONS = {
    "paid": "✅",
    "unpaid": "❌",
    "pending": "⏳",
    "rejected": "⚠️",
    "not_started": "🕒",
    "exempt": "🎂",
    "none": "➖",
}
STATUS_NAMES = {
    "paid": "To‘langan",
    "unpaid": "To‘lanmagan",
    "pending": "Tasdiqlanishi kutilmoqda",
    "rejected": "Chek rad etilgan",
    "not_started": "Yig‘im hali boshlanmagan",
    "exempt": "O‘zining tug‘ilgan kuni — to‘lov talab etilmaydi",
    "none": "Tug‘ilgan kun mavjud emas",
}


def status_label(key: str) -> str:
    return f"{STATUS_ICONS.get(key, '•')} {STATUS_NAMES.get(key, key)}"


def celebrant_ids(collection: dict[str, Any]) -> set[str]:
    result: set[str] = set()
    if collection.get("birthday_member_id") is not None:
        result.add(str(collection["birthday_member_id"]))
    result.update(str(value) for value in (collection.get("birthday_member_ids") or []))
    return result


class Ledger:
    def __init__(self, repo: Any, today: date) -> None:
        self.repo = repo
        self.today = today
        self._settings: dict[str, Any] = {}
        self._entries: dict[str, dict[str, Any]] | None = None
        self._collections: dict[tuple[int, int], dict[int, dict[str, Any]]] = {}
        self._payments: dict[str, list[dict[str, Any]]] = {}
        self._members: dict[str, dict[str, Any] | None] = {}

    # ----- cached reads -------------------------------------------------
    def setting(self, key: str, default: Any = None) -> Any:
        if key not in self._settings:
            self._settings[key] = self.repo.get_setting(key, default)
        value = self._settings[key]
        return default if value is None else value

    def unit_amount(self) -> int:
        return integer_amount(self.setting("default_amount", DEFAULT_UNIT_AMOUNT), DEFAULT_UNIT_AMOUNT)

    def exclude_default(self) -> bool:
        return bool(self.setting("exclude_celebrants", True))

    def reminder_date(self, year: int, month: int, period: int) -> date:
        return date(year, month, reminder_day(period, self.setting("monthly_collection_days", [15, 28])))

    def all_entries(self) -> dict[str, dict[str, Any]]:
        if self._entries is None:
            self._entries = {
                str(row["id"]): row for row in self.repo.list_birthday_entries(active_only=False)
            }
        return self._entries

    def active_entries(self) -> list[dict[str, Any]]:
        return [row for row in self.all_entries().values() if row.get("is_active", True)]

    def member(self, member_id: Any) -> dict[str, Any] | None:
        key = str(member_id)
        if key not in self._members:
            self._members[key] = self.repo.get_member(member_id)
        return self._members[key]

    def preload_year(self, year: int) -> None:
        """Load a year's collections and their payments in a handful of requests."""
        if hasattr(self.repo, "list_year_collections"):
            rows = self.repo.list_year_collections(year)
            for month in range(1, 13):
                self._collections.setdefault((year, month), {})
            for row in rows:
                month = int(row.get("collection_month") or 0)
                period = int(row.get("collection_period") or 0)
                if 1 <= month <= 12 and period in (1, 2):
                    self._collections[(year, month)].setdefault(period, row)
            self.preload_payments([row["id"] for row in rows])

    def preload_payments(self, collection_ids: list[Any]) -> None:
        missing = [cid for cid in collection_ids if str(cid) not in self._payments and str(cid) != "test"]
        if not missing:
            return
        for cid in missing:
            self._payments[str(cid)] = []
        for row in self.repo.payments_with_items(missing):
            self._payments.setdefault(str(row["collection_id"]), []).append(row)

    def month_collections(self, year: int, month: int) -> dict[int, dict[str, Any]]:
        key = (year, month)
        if key not in self._collections:
            result: dict[int, dict[str, Any]] = {}
            for row in self.repo.list_month_collections(year, month):
                period = int(row.get("collection_period") or 0)
                if period in (1, 2):
                    result.setdefault(period, row)
            self._collections[key] = result
        return self._collections[key]

    def payments(self, collection_id: Any) -> list[dict[str, Any]]:
        if str(collection_id) == "test":
            return []  # sample collections are never persisted
        self.preload_payments([collection_id])
        return self._payments.get(str(collection_id), [])

    def member_payments(self, member_id: Any, collection_id: Any) -> list[dict[str, Any]]:
        return [row for row in self.payments(collection_id) if str(row.get("member_id")) == str(member_id)]

    # ----- collection helpers ------------------------------------------
    def collection_entries(self, collection: dict[str, Any]) -> list[dict[str, Any]]:
        entries = self.all_entries()
        rows = [entries[str(value)] for value in (collection.get("birthday_entry_ids") or []) if str(value) in entries]
        if not rows and not collection.get("birthday_entry_ids"):
            # Legacy manual collection: show celebrants from member records.
            for member_id in sorted(celebrant_ids(collection)):
                member = self.member(member_id)
                birthday = str((member or {}).get("birthday") or "")
                if member and len(birthday) >= 10:
                    rows.append(
                        {
                            "id": f"m{member_id}",
                            "linked_member_id": member_id,
                            "full_name": member.get("full_name"),
                            "birth_day": int(birthday[8:10]),
                            "birth_month": int(birthday[5:7]),
                        }
                    )
        return sorted(rows, key=lambda row: (int(row.get("birth_day") or 0), str(row.get("full_name", ""))))

    @staticmethod
    def is_legacy(collection: dict[str, Any]) -> bool:
        return not collection.get("birthday_entry_ids")

    def breakdown(self, member: dict[str, Any], collection: dict[str, Any]) -> dict[str, Any]:
        """Payment state of one member in one started collection."""
        member_id = str(member.get("id"))
        exclude = bool(collection.get("exclude_celebrants", False))
        entries = self.collection_entries(collection)
        payments = sorted(
            self.member_payments(member_id, collection["id"]),
            key=lambda row: str(row.get("submitted_at") or row.get("paid_at") or ""),
        )
        last_paid = max(
            (str(row.get("reviewed_at") or row.get("paid_at") or "")[:10] for row in payments if row.get("status") == "approved"),
            default="",
        )
        if self.is_legacy(collection):
            celebrant = member_id in celebrant_ids(collection)
            expected = 0 if exclude and celebrant else integer_amount(collection.get("amount"), 0)
            approved = sum(integer_amount(row.get("amount")) for row in payments if row.get("status") == "approved")
            pending = sum(integer_amount(row.get("amount")) for row in payments if row.get("status") == "pending")
            approved = min(expected, approved)
            pending = min(max(0, expected - approved), pending)
            rejected = any(row.get("status") == "rejected" for row in payments)
            status = self._status(bool(entries) or expected > 0, expected, approved, pending, rejected)
            items = [(row, status, 0) for row in entries]
            return {
                "collection": collection, "started": True, "legacy": True, "items": items,
                "unit": expected, "expected": expected, "approved": approved, "pending": pending,
                "rejected": rejected, "status": status, "last_paid": last_paid,
            }
        unit = integer_amount(collection.get("unit_amount"), DEFAULT_UNIT_AMOUNT)
        item_status = {
            str(row["id"]): "exempt" if exclude and str(row.get("linked_member_id")) == member_id else "unpaid"
            for row in entries
        }
        item_amount = {str(row["id"]): unit for row in entries}
        for payment in payments:
            status = str(payment.get("status") or "unpaid")
            linked = [str(value) for value in (payment.get("birthday_ids") or [])]
            if not linked and payment.get("payment_scope") in (None, "collection"):
                linked = list(item_status)
            for birthday_id in linked:
                current = item_status.get(birthday_id)
                if current is None or current in ("paid", "exempt"):
                    continue
                if status == "approved":
                    item_status[birthday_id] = "paid"
                    imported_amount = int((payment.get("birthday_amounts") or {}).get(birthday_id) or 0)
                    if imported_amount > 0:
                        item_amount[birthday_id] = imported_amount
                elif status == "pending":
                    item_status[birthday_id] = "pending"
                elif status == "rejected" and current == "unpaid":
                    item_status[birthday_id] = "rejected"
        payable = [key for key, value in item_status.items() if value != "exempt"]
        expected = sum(item_amount[key] for key in payable)
        approved = sum(item_amount[key] for key, value in item_status.items() if value == "paid")
        pending = sum(item_amount[key] for key, value in item_status.items() if value == "pending")
        rejected = any(value == "rejected" for value in item_status.values())
        items = [
            (row, item_status[str(row["id"])], 0 if item_status[str(row["id"])] == "exempt" else item_amount[str(row["id"])])
            for row in entries
        ]
        return {
            "collection": collection, "started": True, "legacy": False, "items": items,
            "unit": unit, "expected": expected, "approved": approved, "pending": pending,
            "rejected": rejected, "status": self._status(bool(entries), expected, approved, pending, rejected),
            "last_paid": last_paid,
        }

    @staticmethod
    def _status(has_entries: bool, expected: int, approved: int, pending: int, rejected: bool) -> str:
        if not has_entries:
            return "none"
        if expected == 0:
            return "exempt"
        if approved >= expected:
            return "paid"
        if pending:
            return "pending"
        if rejected:
            return "rejected"
        return "unpaid"

    def period_view(self, member: dict[str, Any], year: int, month: int, period: int) -> dict[str, Any]:
        collection = self.month_collections(year, month).get(period)
        start, end = period_bounds(year, month, period)
        if collection:
            view = self.breakdown(member, collection)
            configured = parse_date(collection.get("reminder_date"))
            started = configured is None or configured <= self.today
            view["started"] = started
            if not started and view["status"] in ("unpaid", "rejected"):
                view["status"] = "not_started"
                view["items"] = [
                    (row, "not_started" if status in ("unpaid", "rejected") else status, amount)
                    for row, status, amount in view["items"]
                ]
        else:
            rows = scheduled_entries(self.active_entries(), year, month, period)
            unit = self.unit_amount()
            exclude = self.exclude_default()
            items = []
            for row in rows:
                own = exclude and str(row.get("linked_member_id")) == str(member.get("id"))
                items.append((row, "exempt" if own else "not_started", 0 if own else unit))
            expected = sum(amount for _, _, amount in items)
            status = "none" if not rows else "exempt" if expected == 0 else "not_started"
            view = {
                "collection": None, "started": False, "legacy": False, "items": items, "unit": unit,
                "expected": expected, "approved": 0, "pending": 0, "rejected": False,
                "status": status, "last_paid": "",
            }
        view.update(
            {
                "period": period,
                "start": start,
                "end": end,
                "reminder_date": self.reminder_date(year, month, period),
                "due": max(0, view["expected"] - view["approved"] - view["pending"]) if view["started"] else 0,
            }
        )
        return view

    def month_view(self, member: dict[str, Any], year: int, month: int) -> dict[str, Any]:
        periods = [self.period_view(member, year, month, period) for period in (1, 2)]
        total = sum(item["expected"] for item in periods)
        approved = sum(item["approved"] for item in periods)
        pending = sum(item["pending"] for item in periods)
        due = sum(item["due"] for item in periods)
        future = sum(item["expected"] for item in periods if not item["started"])
        last_paid = max((item["last_paid"] for item in periods), default="")
        return {
            "year": year,
            "month": month,
            "periods": periods,
            "birthday_count": sum(len(item["items"]) for item in periods),
            "total": total,
            "approved": approved,
            "pending": pending,
            "due": due,
            "future": future,
            "completion": round(approved / total * 100) if total else 100,
            "last_paid": last_paid,
            "status": self.month_status(periods),
        }

    @staticmethod
    def month_status(periods: list[dict[str, Any]]) -> str:
        relevant = [item for item in periods if item["status"] not in ("none", "exempt")]
        if not relevant:
            return "exempt" if any(item["status"] == "exempt" for item in periods) else "none"
        if all(item["status"] == "not_started" for item in relevant):
            return "not_started"
        started = [item for item in relevant if item["started"]]
        if any(item["status"] == "pending" for item in started):
            return "pending"
        if any(item["status"] == "rejected" for item in started):
            return "rejected"
        if all(item["status"] == "paid" for item in started):
            return "paid"
        return "unpaid"
