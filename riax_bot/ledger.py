"""Payment state of every (payer, birthday event) pair.

All screens, reminders and the Excel report read through this module. A missing
payment row means "unpaid"; an employee's own birthday is always "exempt".
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .billing import DEFAULT_UNIT_AMOUNT, integer_amount
from .dates import birthday_in_period, parse_date, period_key, period_start_year


def _sort_key(row: dict[str, Any]) -> tuple[int, int, str]:
    return int(row["birth_month"]), int(row["birth_day"]), str(row.get("full_name") or "")


class Ledger:
    def __init__(self, repo: Any, today: date) -> None:
        self.repo = repo
        self.today = today
        self._employees: dict[str, dict[str, Any]] | None = None
        self._events: dict[int, list[dict[str, Any]]] = {}
        self._payments: dict[int, dict[tuple[str, str], dict[str, Any]]] = {}

    # ----- employees ----------------------------------------------------
    def all_employees(self) -> dict[str, dict[str, Any]]:
        if self._employees is None:
            self._employees = {str(row["id"]): row for row in self.repo.list_employees()}
        return self._employees

    def employees(self) -> list[dict[str, Any]]:
        """Active employees in the order of the original table."""
        return sorted((row for row in self.all_employees().values() if row.get("is_active", True)), key=lambda row: int(row["source_id"]))

    def month_employees(self, month: int) -> list[dict[str, Any]]:
        return sorted((row for row in self.employees() if int(row["birth_month"]) == month), key=_sort_key)

    def employee_of(self, member: dict[str, Any] | None) -> dict[str, Any] | None:
        if not member:
            return None
        return next((row for row in self.employees() if str(row.get("linked_member_id")) == str(member["id"])), None)

    # ----- events -------------------------------------------------------
    def unit_amount(self) -> int:
        return integer_amount(self.repo.get_setting("default_amount", DEFAULT_UNIT_AMOUNT), DEFAULT_UNIT_AMOUNT)

    def _joined_after(self, employee: dict[str, Any], event_date: date) -> bool:
        joined = parse_date(employee.get("created_at"))
        return bool(joined and joined > event_date)

    def events(self, start_year: int) -> list[dict[str, Any]]:
        """Events of one September–August period; missing ones are created once."""
        if start_year not in self._events:
            key = period_key(start_year)
            rows = self.repo.list_events(key)
            # Only the running period and the next month may be opened automatically.
            if start_year >= period_start_year(self.today):
                known = {str(row["employee_id"]) for row in rows}
                missing = []
                for employee in self.employees():
                    when = birthday_in_period(int(employee["birth_day"]), int(employee["birth_month"]), start_year)
                    if str(employee["id"]) not in known and not self._joined_after(employee, when):
                        missing.append({"employee_id": employee["id"], "event_date": when.isoformat(), "accounting_period": key})
                if missing:
                    amount = self.unit_amount()
                    self.repo.create_events([{**row, "required_amount": amount} for row in missing])
                    rows = self.repo.list_events(key)
            result = []
            for row in rows:
                owner = self.all_employees().get(str(row["employee_id"]))
                when = parse_date(row["event_date"])
                # Events of employees who left stay visible only once they took place.
                if owner and when and (owner.get("is_active", True) or when < self.today):
                    result.append({**row, "owner": owner, "date": when})
            self._events[start_year] = sorted(result, key=lambda row: (row["date"], str(row["owner"].get("full_name"))))
        return self._events[start_year]

    def month_events(self, year: int, month: int) -> list[dict[str, Any]]:
        start = period_start_year(date(year, month, 1))
        return [row for row in self.events(start) if row["date"].month == month]

    def find_event(self, event_id: Any) -> dict[str, Any] | None:
        row = self.repo.get_event(event_id)
        if not row:
            return None
        start = int(str(row["accounting_period"])[:4])
        return next((item for item in self.events(start) if str(item["id"]) == str(event_id)), None)

    # ----- payments -----------------------------------------------------
    def payment(self, event: dict[str, Any], payer: dict[str, Any]) -> dict[str, Any] | None:
        start = int(str(event["accounting_period"])[:4])
        if start not in self._payments:
            rows = self.repo.list_event_payments([row["id"] for row in self.events(start)])
            self._payments[start] = {(str(row["birthday_event_id"]), str(row["payer_id"])): row for row in rows}
        return self._payments[start].get((str(event["id"]), str(payer["id"])))

    def status(self, event: dict[str, Any], payer: dict[str, Any]) -> str | None:
        """paid / unpaid / exempt, or None when the payer joined after the event."""
        if str(event["employee_id"]) == str(payer["id"]):
            return "exempt"
        row = self.payment(event, payer)
        if row:
            return "paid" if row["status"] == "paid" else "unpaid"
        return None if self._joined_after(payer, event["date"]) else "unpaid"

    def personal_month(self, payer: dict[str, Any], year: int, month: int) -> list[tuple[dict[str, Any], str]]:
        """(event, status) pairs of one employee for one month."""
        pairs = [(event, self.status(event, payer)) for event in self.month_events(year, month)]
        return [(event, status) for event, status in pairs if status]

    def event_statuses(self, event: dict[str, Any]) -> list[tuple[dict[str, Any], str, int]]:
        """(employee, status, paid amount) for everyone concerned by the event."""
        result = []
        for employee in sorted(self.all_employees().values(), key=lambda row: int(row["source_id"])):
            row = self.payment(event, employee)
            # Former employees appear only where they really paid.
            if not employee.get("is_active", True) and not (row and row["status"] == "paid"):
                continue
            status = self.status(event, employee)
            if status:
                result.append((employee, status, int(row["amount"]) if row and status == "paid" else 0))
        return result

    def event_summary(self, event: dict[str, Any]) -> dict[str, Any]:
        rows = self.event_statuses(event)
        unpaid = sum(status == "unpaid" for _, status, _ in rows)
        return {
            "rows": rows,
            "paid": sum(status == "paid" for _, status, _ in rows),
            "unpaid": unpaid,
            "collected": sum(amount for _, _, amount in rows),
            "remaining": unpaid * int(event["required_amount"]),
        }
