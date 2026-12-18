from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime
from typing import Any

from riax_bot.admin import employee_values
from riax_bot.dates import birthday_in_period, period_key
from riax_bot.telegram import TelegramError


class FakeTelegram:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []
        self.edits: list[dict[str, Any]] = []
        self.documents: list[tuple[int, str, bytes]] = []
        self.commands: list[dict[str, Any]] = []
        self.blocked: set[int] = set()

    def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML"):
        assert 0 < len(text) <= 4096
        if chat_id in self.blocked:
            raise TelegramError("Telegram sendMessage: bot was blocked by the user", error_code=403)
        for row in (reply_markup or {}).get("inline_keyboard", []):
            for button in row:
                assert len(button["callback_data"].encode()) <= 64
        self.messages.append({"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        return {"ok": True}

    def edit_message(self, chat_id, message_id, text, reply_markup=None):
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text, "reply_markup": reply_markup})

    def answer_callback(self, callback_id, text=""):
        pass

    def send_document(self, chat_id, content, filename, caption=""):
        self.documents.append((chat_id, filename, content))

    def send_file_by_id(self, chat_id, file_id, caption=""):
        self.messages.append({"chat_id": chat_id, "text": file_id, "reply_markup": None})

    def set_commands(self, commands, scope=None, language_code=None):
        self.commands.append({"commands": commands, "scope": scope})

    def webhook_info(self):
        return {"url": "https://example.test/api/webhook", "pending_update_count": 0}


class FakeRepository:
    """In-memory copy of SupabaseRepository's behaviour, including its constraints."""

    def __init__(self) -> None:
        self.members: list[dict[str, Any]] = []
        self.employees: list[dict[str, Any]] = []
        self.events: list[dict[str, Any]] = []
        self.event_payments: list[dict[str, Any]] = []
        self.audit: list[dict[str, Any]] = []
        self.collections: list[dict[str, Any]] = []
        self.receipts: list[dict[str, Any]] = []
        self.states: dict[int, dict[str, Any]] = {}
        self.settings: dict[str, Any] = {"automation_enabled": True, "default_amount": 101_000}
        self.updates: set[int] = set()
        self.deliveries: dict[str, str] = {}
        self.cron_runs: dict[str, str] = {}

    # members
    def get_member_by_telegram(self, telegram_id):
        return deepcopy(next((row for row in self.members if row["telegram_id"] == telegram_id), None))

    def get_member(self, member_id):
        return deepcopy(next((row for row in self.members if str(row["id"]) == str(member_id)), None))

    def list_members(self):
        return deepcopy(self.members)

    def list_active_members(self):
        return deepcopy([row for row in self.members if row["is_active"]])

    def create_pending_member(self, telegram_id, full_name, birthday, is_admin=False):
        row = {"id": len(self.members) + 1, "telegram_id": telegram_id, "full_name": full_name, "birthday": birthday, "is_active": False, "approval_status": "pending"}
        self.members.append(row)
        return deepcopy(row)

    def update_member(self, member_id, values):
        row = next(row for row in self.members if str(row["id"]) == str(member_id))
        row.update(values)
        return deepcopy(row)

    # employees
    def list_employees(self):
        return deepcopy(self.employees)

    def get_employee(self, employee_id):
        return deepcopy(next((row for row in self.employees if str(row["id"]) == str(employee_id)), None))

    def create_employee(self, values):
        number = len(self.employees) + 1
        row = {"id": 100 + number, "source_id": number, "linked_member_id": None, "is_active": True, **values}
        self.employees.append(row)
        return deepcopy(row)

    def update_employee(self, employee_id, values):
        row = next(row for row in self.employees if str(row["id"]) == str(employee_id))
        row.update(values)
        return deepcopy(row)

    def link_employee(self, employee_id, member_id):
        row = next(row for row in self.employees if str(row["id"]) == str(employee_id))
        if row["linked_member_id"] or any(item["linked_member_id"] == str(member_id) for item in self.employees):
            return False
        row["linked_member_id"] = str(member_id)
        return True

    # events and payments
    def list_events(self, accounting_period):
        return deepcopy([row for row in self.events if row["accounting_period"] == accounting_period])

    def get_event(self, event_id):
        return deepcopy(next((row for row in self.events if str(row["id"]) == str(event_id)), None))

    def create_events(self, rows):
        for values in rows:
            if not any((row["employee_id"], row["accounting_period"]) == (values["employee_id"], values["accounting_period"]) for row in self.events):
                self.events.append({"id": 500 + len(self.events), **values})

    def update_event_date(self, employee_id, accounting_period, event_date):
        for row in self.events:
            if (row["employee_id"], row["accounting_period"]) == (employee_id, accounting_period):
                row["event_date"] = event_date

    def set_required_amount(self, amount, from_date):
        for row in self.events:
            if row["event_date"] >= from_date:
                row["required_amount"] = amount

    def list_event_payments(self, event_ids):
        return deepcopy([row for row in self.event_payments if row["birthday_event_id"] in event_ids])

    def set_payment(self, admin_id, payer_id, event_id, status, amount=0):
        event = self.get_event(event_id)
        assert event and event["employee_id"] != payer_id and (status == "paid") == (amount > 0)
        row = next((row for row in self.event_payments if (row["payer_id"], row["birthday_event_id"]) == (payer_id, event_id)), None)
        if not row:
            row = {"id": len(self.event_payments) + 1, "payer_id": payer_id, "birthday_event_id": event_id}
            self.event_payments.append(row)
        self.audit.append({"admin_id": admin_id, "old": deepcopy(row), "status": status, "amount": amount})
        row.update({"status": status, "amount": amount, "confirmed_by": admin_id})
        return deepcopy(row)

    def add_audit(self, admin_id, action, old_value, new_value):
        self.audit.append({"admin_id": admin_id, "action": action, "old": old_value, "new": new_value})

    # old receipts
    def list_payments(self, member_id=None, status=None, collection_id=None):
        return deepcopy([row for row in self.receipts if status in (None, row["status"])])

    def get_payment_by_id(self, payment_id):
        return deepcopy(next((row for row in self.receipts if str(row["id"]) == str(payment_id)), None))

    def update_payment(self, payment_id, status, rejection_reason=None):
        next(row for row in self.receipts if row["id"] == payment_id)["status"] = status

    def get_collection(self, collection_id):
        return deepcopy(next((row for row in self.collections if row["id"] == collection_id), None))

    def receipt_employee_ids(self, payment, collection):
        return payment["birthday_ids"]

    # infrastructure
    def get_state(self, telegram_id):
        return deepcopy(self.states.get(telegram_id))

    def set_state(self, telegram_id, state, data=None):
        self.states[telegram_id] = {"state": state, "data": data or {}}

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

    def claim_delivery(self, dedupe_key, kind, collection_id, member_id, chat_id):
        if self.deliveries.get(dedupe_key) in ("processing", "sent"):
            return False
        self.deliveries[dedupe_key] = "processing"
        return True

    def finish_delivery(self, dedupe_key, success, error=None):
        self.deliveries[dedupe_key] = "sent" if success else "failed"

    def claim_cron_run(self, run_key, local_date):
        if self.cron_runs.get(run_key) in ("processing", "completed"):
            return False
        self.cron_runs[run_key] = "processing"
        return True

    def finish_cron_run(self, run_key, success, result, error=None):
        self.cron_runs[run_key] = "completed" if success else "failed"

    def schema_report(self):
        return [("members", True)]


def seed(repo: FakeRepository, people: list[tuple[str, date]], paid: dict[int, set[int]], start_year: int = 2026) -> None:
    """people in source_id order; paid maps event owner number -> payer numbers."""
    for name, birthday in people:
        repo.create_employee(employee_values(name, birthday))
    repo.create_events([
        {
            "employee_id": row["id"], "accounting_period": period_key(start_year), "required_amount": 101_000,
            "event_date": birthday_in_period(row["birth_day"], row["birth_month"], start_year).isoformat(),
        }
        for row in repo.employees
    ])
    for owner, payers in paid.items():
        event = next(row for row in repo.events if row["employee_id"] == 100 + owner)
        for number in range(1, len(people) + 1):
            status = "exempt" if number == owner else "paid" if number in payers else "unpaid"
            repo.event_payments.append({
                "id": len(repo.event_payments) + 1, "payer_id": 100 + number, "birthday_event_id": event["id"],
                "status": status, "amount": 100_000 if status == "paid" else 0, "paid_at": None,
            })


def link(repo: FakeRepository, number: int, telegram_id: int) -> dict[str, Any]:
    """An approved Telegram user linked to employee `number`."""
    employee = repo.employees[number - 1]
    birthday = datetime(employee["birth_year"], employee["birth_month"], employee["birth_day"]).date()
    member = repo.create_pending_member(telegram_id, employee["full_name"], birthday.isoformat())
    repo.update_member(member["id"], {"is_active": True, "approval_status": "approved"})
    assert repo.link_employee(employee["id"], member["id"])
    return member
