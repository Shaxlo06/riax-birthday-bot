from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from typing import Any


class FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.callbacks: list[str] = []
        self.copies: list[tuple[int, int, int]] = []
        self.documents: list[tuple[int, str]] = []

    def send_message(self, chat_id: Any, text: str, reply_markup=None, parse_mode="HTML"):
        self.messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return {"ok": True}

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        self.callbacks.append(callback_id)

    def copy_message(self, to_chat_id: int, from_chat_id: int, message_id: int) -> None:
        self.copies.append((to_chat_id, from_chat_id, message_id))

    def send_document(self, chat_id: int, content: bytes, filename: str, caption: str = "") -> None:
        assert content.startswith(b"PK")
        self.documents.append((chat_id, filename))


class FakeRepository:
    def __init__(self) -> None:
        self.members: list[dict[str, Any]] = []
        self.states: dict[int, dict[str, Any]] = {}
        self.settings: dict[str, Any] = {}
        self.collections: list[dict[str, Any]] = []
        self.payments: list[dict[str, Any]] = []
        self.updates: set[int] = set()
        self.deliveries: dict[str, str] = {}
        self._ids = {"member": 0, "collection": 0, "payment": 0}

    def _id(self, kind: str) -> int:
        self._ids[kind] += 1
        return self._ids[kind]

    def get_member_by_telegram(self, telegram_id):
        return next((m for m in self.members if m.get("telegram_id") == telegram_id), None)

    def get_member(self, member_id):
        return next((m for m in self.members if str(m["id"]) == str(member_id)), None)

    def list_active_members(self):
        return sorted([m for m in self.members if m.get("is_active")], key=lambda m: m["full_name"])

    def list_pending_members(self):
        return [m for m in self.members if not m.get("is_active") and m.get("approval_status") == "pending"]

    def create_pending_member(self, telegram_id, full_name, birthday):
        row = {"id": self._id("member"), "telegram_id": telegram_id, "full_name": full_name, "birthday": birthday, "is_active": False, "approval_status": "pending"}
        self.members.append(row)
        return row

    def update_member(self, member_id, values):
        row = self.get_member(member_id)
        if row:
            row.update(values)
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

    def list_collections(self, status=None):
        rows = self.collections
        if status:
            rows = [row for row in rows if row.get("status") == status]
        return deepcopy(rows)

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

    def save_receipt(self, member_id, collection_id, amount, receipt_file_id):
        row = self.get_payment(member_id, collection_id)
        values = {"member_id": member_id, "collection_id": collection_id, "amount": amount, "receipt_file_id": receipt_file_id, "status": "pending", "paid_at": datetime.now().isoformat()}
        if row:
            row.update(values)
        else:
            row = {"id": self._id("payment"), **values}
            self.payments.append(row)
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

    def update_payment(self, payment_id, status):
        row = next((p for p in self.payments if str(p["id"]) == str(payment_id)), None)
        if row:
            row["status"] = status
        return row

    def claim_delivery(self, dedupe_key, kind, collection_id, member_id, chat_id):
        if self.deliveries.get(dedupe_key) in ("processing", "sent"):
            return False
        self.deliveries[dedupe_key] = "processing"
        return True

    def finish_delivery(self, dedupe_key, success, error=None):
        self.deliveries[dedupe_key] = "sent" if success else "failed"
