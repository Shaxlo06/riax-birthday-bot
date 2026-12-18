from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any

from riax_bot.billing import normalize_name


class FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.callbacks: list[str] = []
        self.copies: list[tuple[int, int, int]] = []
        self.documents: list[tuple[int, str]] = []
        self.files: dict[str, bytes] = {}
        self.commands: list[dict[str, Any]] = []

    def send_message(self, chat_id: Any, text: str, reply_markup=None, parse_mode="HTML"):
        self.messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return {"ok": True}

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        self.callbacks.append(callback_id)

    def copy_message(self, to_chat_id: int, from_chat_id: int, message_id: int, caption=None, reply_markup=None) -> None:
        self.copies.append((to_chat_id, from_chat_id, message_id))

    def send_document(self, chat_id: int, content: bytes, filename: str, caption: str = "") -> None:
        assert content.startswith(b"PK")
        self.documents.append((chat_id, filename))

    def download_file(self, file_id: str, max_bytes: int = 5 * 1024 * 1024) -> bytes:
        return self.files[file_id]

    def set_commands(self, commands, scope=None, language_code=None):
        self.commands.append({"commands": deepcopy(commands), "scope": deepcopy(scope), "language_code": language_code})


class FakeRepository:
    def __init__(self) -> None:
        self.members: list[dict[str, Any]] = []
        self.states: dict[int, dict[str, Any]] = {}
        self.settings: dict[str, Any] = {
            "bot_mode": "active",
            "automation_enabled": True,
            "default_amount": 101_000,
            "monthly_collection_days": [15, 28],
            "exclude_celebrants": True,
            "payment_card": {"number": "5614688706098539", "holder": ""},
        }
        self.collections: list[dict[str, Any]] = []
        self.payments: list[dict[str, Any]] = []
        self.payment_birthdays: list[dict[str, Any]] = []
        self.birthdays: list[dict[str, Any]] = []
        self.updates: set[int] = set()
        self.deliveries: dict[str, str] = {}
        self.cron_runs: dict[str, str] = {}
        self._ids = {"member": 0, "collection": 0, "payment": 0, "birthday": 0}

    def _id(self, kind: str) -> int:
        self._ids[kind] += 1
        return self._ids[kind]

    def get_member_by_telegram(self, telegram_id):
        return next((m for m in self.members if m.get("telegram_id") == telegram_id), None)

    def get_member(self, member_id):
        return next((m for m in self.members if str(m["id"]) == str(member_id)), None)

    def list_active_members(self):
        return sorted([m for m in self.members if m.get("is_active")], key=lambda m: m["full_name"])

    def list_members(self):
        return deepcopy(self.members)

    def list_pending_members(self):
        return [m for m in self.members if not m.get("is_active") and m.get("approval_status") == "pending"]

    def create_pending_member(self, telegram_id, full_name, birthday):
        row = {"id": self._id("member"), "telegram_id": telegram_id, "full_name": full_name, "birthday": birthday, "is_active": False, "approval_status": "pending"}
        self.members.append(row)
        parsed = datetime.fromisoformat(birthday)
        self.birthdays.append({"id": self._id("birthday"), "full_name": full_name, "normalized_name": normalize_name(full_name), "birth_day": parsed.day, "birth_month": parsed.month, "birth_year": parsed.year, "linked_member_id": row["id"], "is_active": True})
        return row

    def request_registration(self, telegram_id, full_name, birthday):
        return self.create_pending_member(telegram_id, full_name, birthday), "linked"

    def update_member(self, member_id, values):
        row = self.get_member(member_id)
        if row:
            row.update(values)
        return row

    def sync_member_birthday(self, member, active=True):
        row = next((item for item in self.birthdays if str(item.get("linked_member_id")) == str(member["id"])), None)
        parsed = datetime.fromisoformat(str(member["birthday"])[:10])
        values = {
            "full_name": member["full_name"], "normalized_name": normalize_name(member["full_name"]),
            "birth_day": parsed.day, "birth_month": parsed.month, "birth_year": parsed.year,
            "linked_member_id": member["id"], "is_active": active,
        }
        if row:
            row.update(values)
            return row
        row = {"id": self._id("birthday"), **values}
        self.birthdays.append(row)
        return row

    def release_member_birthday(self, member_id, deactivate=False):
        for row in self.birthdays:
            if str(row.get("linked_member_id")) == str(member_id):
                row["is_active"] = not deactivate
                if not deactivate:
                    row["linked_member_id"] = None

    def link_member_entry(self, member_id, birthday_id):
        row = next(item for item in self.birthdays if str(item["id"]) == str(birthday_id))
        row["linked_member_id"] = member_id
        for payment in self.payments:
            if payment.get("payer_birthday_id") == birthday_id and payment.get("member_id") is None:
                payment["member_id"] = member_id
        return row

    def get_state(self, telegram_id):
        return deepcopy(self.states.get(telegram_id))

    def set_state(self, telegram_id, state, data=None):
        self.states[telegram_id] = {"telegram_id": telegram_id, "state": state, "data": data or {}}

    def clear_state(self, telegram_id):
        self.states.pop(telegram_id, None)

    def claim_update(self, update_id):
        if update_id in self.updates:
            return False
        self.updates.add(update_id)
        return True

    def release_update(self, update_id):
        self.updates.discard(update_id)

    def get_setting(self, key, default=None):
        return deepcopy(self.settings.get(key, default))

    def set_setting(self, key, value):
        self.settings[key] = deepcopy(value)

    def list_birthday_entries(self, active_only=True):
        rows = self.birthdays
        if active_only:
            rows = [row for row in rows if row.get("is_active", True)]
        return deepcopy(rows)

    def get_birthday_entry(self, birthday_id):
        row = next((row for row in self.birthdays if str(row["id"]) == str(birthday_id)), None)
        return deepcopy(row) if row else None

    def link_birthday_entry(self, birthday_id, member_id):
        row = next(row for row in self.birthdays if str(row["id"]) == str(birthday_id))
        row["linked_member_id"] = member_id

    def import_birthday_entries(self, rows, file_name, imported_by):
        created = 0
        for values in rows:
            existing = next((row for row in self.birthdays if row["normalized_name"] == values["normalized_name"] and row["birth_day"] == values["birth_day"] and row["birth_month"] == values["birth_month"]), None)
            if existing:
                existing.update(values)
            else:
                self.birthdays.append({"id": self._id("birthday"), "is_active": True, **deepcopy(values)})
                created += 1
        return {"created": created, "updated": len(rows) - created}

    def list_collections(self, status=None):
        rows = self.collections
        if status:
            rows = [row for row in rows if row.get("status") == status]
        return deepcopy(rows)

    def list_month_collections(self, year, month, test_mode=False):
        return deepcopy([row for row in self.collections if row.get("collection_year") == year and row.get("collection_month") == month and bool(row.get("test_mode", False)) == test_mode])

    def list_year_collections(self, year, test_mode=False):
        return deepcopy([row for row in self.collections if row.get("collection_year") == year and bool(row.get("test_mode", False)) == test_mode])

    def ensure_automatic_collection(self, values):
        existing = next((row for row in self.collections if row.get("collection_year") == values["collection_year"] and row.get("collection_month") == values["collection_month"] and row.get("collection_period") == values["collection_period"] and bool(row.get("test_mode", False)) == bool(values.get("test_mode", False))), None)
        return existing or self.create_collection(values)

    def get_collection(self, collection_id):
        row = next((c for c in self.collections if str(c["id"]) == str(collection_id)), None)
        return row

    def create_collection(self, values):
        row = {"id": self._id("collection"), **values}
        self.collections.append(row)
        return row

    def update_collection(self, collection_id, values):
        row = self.get_collection(collection_id)
        if row:
            row.update(values)
        return row

    def get_payment(self, member_id, collection_id):
        return next((p for p in self.payments if str(p["member_id"]) == str(member_id) and str(p["collection_id"]) == str(collection_id)), None)

    def get_payment_by_id(self, payment_id):
        return next((p for p in self.payments if str(p["id"]) == str(payment_id)), None)

    def list_payment_birthdays(self, payment_id=None, birthday_id=None):
        rows = self.payment_birthdays
        if payment_id is not None:
            rows = [row for row in rows if str(row["payment_id"]) == str(payment_id)]
        if birthday_id is not None:
            rows = [row for row in rows if str(row["birthday_id"]) == str(birthday_id)]
        return deepcopy(rows)

    def payment_items(self, member_id, collection_id):
        rows = self.list_payments(member_id=member_id, collection_id=collection_id)
        for row in rows:
            items = self.list_payment_birthdays(payment_id=row["id"])
            row["birthday_ids"] = [item["birthday_id"] for item in items]
            row["birthday_amounts"] = {str(item["birthday_id"]): int(item.get("amount") or 0) for item in items}
        return rows

    def payments_with_items(self, collection_ids):
        wanted = {str(value) for value in collection_ids}
        rows = [deepcopy(row) for row in self.payments if str(row.get("collection_id")) in wanted]
        for row in rows:
            items = self.list_payment_birthdays(payment_id=row["id"])
            row["birthday_ids"] = [item["birthday_id"] for item in items]
            row["birthday_amounts"] = {str(item["birthday_id"]): int(item.get("amount") or 0) for item in items}
        return rows

    def save_receipt(self, member_id, collection_id, amount, receipt_file_id, birthday_ids=None, payment_scope="collection"):
        selected = sorted({str(value) for value in (birthday_ids or [])})
        row = next((item for item in self.payment_items(member_id, collection_id) if sorted(str(value) for value in item.get("birthday_ids", [])) == selected and item.get("status") != "approved"), None)
        values = {"member_id": member_id, "collection_id": collection_id, "amount": amount, "receipt_file_id": receipt_file_id, "status": "pending", "payment_scope": payment_scope, "rejection_reason": None, "submitted_at": datetime.now().isoformat(), "paid_at": datetime.now().isoformat()}
        if row:
            stored = next(item for item in self.payments if str(item["id"]) == str(row["id"]))
            stored.update(values)
            row = stored
        else:
            row = {"id": self._id("payment"), **values}
            self.payments.append(row)
        self.payment_birthdays = [item for item in self.payment_birthdays if str(item["payment_id"]) != str(row["id"])]
        per_item = int(amount) // len(selected) if selected else int(amount)
        self.payment_birthdays.extend({"payment_id": row["id"], "birthday_id": value, "amount": per_item} for value in selected)
        row["birthday_ids"] = selected
        return row

    def list_payments(self, member_id=None, status=None, collection_id=None):
        rows = self.payments
        if member_id is not None:
            rows = [p for p in rows if str(p["member_id"]) == str(member_id)]
        if status:
            rows = [p for p in rows if p.get("status") == status]
        if collection_id is not None:
            rows = [p for p in rows if str(p["collection_id"]) == str(collection_id)]
        return deepcopy(rows)

    def update_payment(self, payment_id, status, rejection_reason=None):
        row = next((p for p in self.payments if str(p["id"]) == str(payment_id)), None)
        if row:
            row["status"] = status
            row["rejection_reason"] = rejection_reason if status == "rejected" else None
        return row

    def claim_delivery(self, dedupe_key, kind, collection_id, member_id, chat_id):
        if self.deliveries.get(dedupe_key) in ("processing", "sent"):
            return False
        self.deliveries[dedupe_key] = "processing"
        return True

    def finish_delivery(self, dedupe_key, success, error=None):
        self.deliveries[dedupe_key] = "sent" if success else "failed"

    def list_notification_deliveries(self, limit=None):
        rows = [
            {"dedupe_key": key, "kind": "test", "chat_id": "—", "status": status, "sent_at": None, "last_error": None}
            for key, status in self.deliveries.items()
        ]
        return rows[:limit] if limit else rows

    def claim_cron_run(self, run_key, local_date):
        if self.cron_runs.get(run_key) in ("processing", "completed"):
            return False
        self.cron_runs[run_key] = "processing"
        return True

    def finish_cron_run(self, run_key, success, result, error=None):
        self.cron_runs[run_key] = "completed" if success else "failed"
