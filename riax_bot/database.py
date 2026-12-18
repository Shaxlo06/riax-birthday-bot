from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import requests


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DatabaseError(RuntimeError):
    """A sanitized Supabase error that never includes credentials or response bodies."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class SupabaseRepository:
    """Small server-only Supabase PostgREST client without storage/auth SDK weight."""

    def __init__(self, url: str, key: str, session: requests.Session | None = None) -> None:
        self.base_url = f"{url.rstrip('/')}/rest/v1"
        self.session = session or requests.Session()
        self.headers = {
            "apikey": key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        # Legacy Supabase anon/service-role keys are JWTs and may be used as
        # bearer tokens. New sb_publishable_/sb_secret_ keys are API keys, not
        # JWTs; sending them as Bearer causes the gateway to reject them with
        # HTTP 401 before PostgREST sees the request.
        if key.count(".") == 2:
            self.headers["Authorization"] = f"Bearer {key}"

    @staticmethod
    def _first(data: list[dict[str, Any]] | None) -> dict[str, Any] | None:
        return data[0] if data else None

    @staticmethod
    def _filter(value: Any) -> str:
        if value is None:
            return "is.null"
        if isinstance(value, bool):
            return f"eq.{str(value).lower()}"
        if isinstance(value, (list, tuple, set)):
            return "in.(" + ",".join(str(item) for item in value) + ")"
        return f"eq.{value}"

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: Any = None,
        prefer: str | None = None,
    ) -> Any:
        headers = dict(self.headers)
        if prefer:
            headers["Prefer"] = prefer
        try:
            response = self.session.request(
                method,
                f"{self.base_url}/{path.lstrip('/')}",
                headers=headers,
                params=params,
                json=payload,
                timeout=20,
            )
        except requests.RequestException:
            raise DatabaseError(f"Supabase {method} {path} request failed") from None
        if not response.ok:
            raise DatabaseError(
                f"Supabase {method} {path} failed ({response.status_code})",
                response.status_code,
            )
        if response.status_code == 204 or not response.content:
            return []
        try:
            return response.json()
        except ValueError as exc:
            raise DatabaseError(f"Supabase {method} {path} returned invalid JSON") from exc

    def _select(
        self,
        table: str,
        filters: dict[str, Any] | None = None,
        *,
        order: str | None = None,
        desc: bool = False,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"select": "*"}
        for key, value in (filters or {}).items():
            params[key] = self._filter(value)
        if order:
            params["order"] = f"{order}.{'desc' if desc else 'asc'}"
        if limit is not None:
            params["limit"] = str(limit)
        return self._request("GET", table, params=params) or []

    def _insert(self, table: str, row: dict[str, Any]) -> dict[str, Any]:
        data = self._request("POST", table, payload=row, prefer="return=representation") or []
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            raise DatabaseError(f"Supabase POST {table} returned no row")
        return data[0]

    def _update(
        self, table: str, filters: dict[str, Any], values: dict[str, Any]
    ) -> dict[str, Any] | None:
        params = {key: self._filter(value) for key, value in filters.items()}
        data = self._request(
            "PATCH", table, params=params, payload=values, prefer="return=representation"
        ) or []
        return self._first(data)

    def _delete(self, table: str, filters: dict[str, Any]) -> None:
        params = {key: self._filter(value) for key, value in filters.items()}
        self._request("DELETE", table, params=params)

    def _upsert(self, table: str, row: dict[str, Any], conflict: str) -> None:
        self._request(
            "POST",
            table,
            params={"on_conflict": conflict},
            payload=row,
            prefer="resolution=merge-duplicates,return=minimal",
        )

    def get_member_by_telegram(self, telegram_id: int) -> dict[str, Any] | None:
        if isinstance(telegram_id, bool) or not isinstance(telegram_id, int):
            return None
        return self._first(self._select("members", {"telegram_id": telegram_id}, limit=1))

    def get_member(self, member_id: Any) -> dict[str, Any] | None:
        return self._first(self._select("members", {"id": member_id}, limit=1))

    def list_active_members(self) -> list[dict[str, Any]]:
        return self._select("members", {"is_active": True}, order="full_name")

    def list_members(self) -> list[dict[str, Any]]:
        return self._select("members", order="full_name")

    def list_pending_members(self) -> list[dict[str, Any]]:
        return self._select(
            "members",
            {"is_active": False, "approval_status": "pending"},
            order="created_at",
        )

    def create_pending_member(
        self, telegram_id: int | None, full_name: str, birthday: str, is_admin: bool = False
    ) -> dict[str, Any]:
        return self._insert(
            "members",
            {
                "telegram_id": telegram_id,
                "full_name": full_name,
                "birthday": birthday,
                "is_admin": bool(is_admin),
                "is_active": False,
                "approval_status": "pending",
                "requested_at": utc_now(),
            },
        )

    def update_member(self, member_id: Any, values: dict[str, Any]) -> dict[str, Any] | None:
        return self._update("members", {"id": member_id}, {**values, "updated_at": utc_now()})

    # ----- employees (annual_birthdays rows that carry a source_id) ------
    def list_employees(self) -> list[dict[str, Any]]:
        """Active and former employees; merged duplicates have no source_id."""
        return [row for row in self._select("annual_birthdays", order="id") if row.get("source_id") is not None]

    def get_employee(self, employee_id: Any) -> dict[str, Any] | None:
        row = self._first(self._select("annual_birthdays", {"id": employee_id}, limit=1))
        return row if row and row.get("source_id") is not None else None

    def create_employee(self, values: dict[str, Any]) -> dict[str, Any]:
        numbers = [int(row["source_id"]) for row in self.list_employees()]
        return self._insert("annual_birthdays", {**values, "source_id": max(numbers, default=0) + 1, "source": "manual"})

    def update_employee(self, employee_id: Any, values: dict[str, Any]) -> dict[str, Any] | None:
        return self._update("annual_birthdays", {"id": employee_id}, {**values, "updated_at": utc_now()})

    def link_employee(self, employee_id: Any, member_id: Any) -> bool:
        """Claim an employee for one Telegram member; False when already taken."""
        try:
            row = self._update(
                "annual_birthdays",
                {"id": employee_id, "linked_member_id": None},
                {"linked_member_id": str(member_id), "updated_at": utc_now()},
            )
        except DatabaseError as exc:
            if exc.status_code == 409:
                return False
            raise
        return row is not None

    def get_state(self, telegram_id: int) -> dict[str, Any] | None:
        return self._first(
            self._select("conversation_states", {"telegram_id": telegram_id}, limit=1)
        )

    def set_state(self, telegram_id: int, state: str, data: dict[str, Any] | None = None) -> None:
        self._upsert(
            "conversation_states",
            {
                "telegram_id": telegram_id,
                "state": state,
                "data": data or {},
                "updated_at": utc_now(),
            },
            "telegram_id",
        )

    def clear_state(self, telegram_id: int) -> None:
        if isinstance(telegram_id, bool) or not isinstance(telegram_id, int):
            return
        self._delete("conversation_states", {"telegram_id": telegram_id})

    def claim_update(self, update_id: int) -> bool:
        if isinstance(update_id, bool) or not isinstance(update_id, int):
            return False
        try:
            self._insert("processed_updates", {"update_id": update_id, "processed_at": utc_now()})
            return True
        except DatabaseError as exc:
            if exc.status_code == 409:
                return False
            raise

    def release_update(self, update_id: int) -> None:
        self._delete("processed_updates", {"update_id": update_id})

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self._first(self._select("bot_settings", {"key": key}, limit=1))
        return row.get("value", default) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        self._upsert(
            "bot_settings", {"key": key, "value": value, "updated_at": utc_now()}, "key"
        )

    # ----- birthday events and payments ---------------------------------
    def list_events(self, accounting_period: str) -> list[dict[str, Any]]:
        return self._select("birthday_events", {"accounting_period": accounting_period}, order="event_date")

    def get_event(self, event_id: Any) -> dict[str, Any] | None:
        return self._first(self._select("birthday_events", {"id": event_id}, limit=1))

    def create_events(self, rows: list[dict[str, Any]]) -> None:
        self._request(
            "POST",
            "birthday_events",
            params={"on_conflict": "employee_id,accounting_period"},
            payload=rows,
            prefer="resolution=ignore-duplicates,return=minimal",
        )

    def update_event_date(self, employee_id: Any, accounting_period: str, event_date: str) -> None:
        self._update(
            "birthday_events",
            {"employee_id": employee_id, "accounting_period": accounting_period},
            {"event_date": event_date},
        )

    def set_required_amount(self, amount: int, from_date: str) -> None:
        self._request(
            "PATCH",
            "birthday_events",
            params={"event_date": f"gte.{from_date}"},
            payload={"required_amount": amount},
            prefer="return=minimal",
        )

    def list_event_payments(self, event_ids: list[Any]) -> list[dict[str, Any]]:
        """All payment rows of the events, read in pages (PostgREST caps a response)."""
        rows: list[dict[str, Any]] = []
        while event_ids:
            page = self._request(
                "GET",
                "birthday_payments",
                params={
                    "select": "*",
                    "birthday_event_id": self._filter(event_ids),
                    "order": "id.asc",
                    "limit": "500",
                    "offset": str(len(rows)),
                },
            ) or []
            rows.extend(page)
            if len(page) < 500:
                break
        return rows

    def set_payment(self, admin_id: int, payer_id: Any, event_id: Any, status: str, amount: int = 0) -> dict[str, Any]:
        """Write the payment and its audit row in one database transaction."""
        return self._request(
            "POST",
            "rpc/set_birthday_payment",
            payload={
                "p_admin_id": admin_id,
                "p_payer_id": payer_id,
                "p_event_id": event_id,
                "p_status": status,
                "p_amount": amount,
            },
        )

    def add_audit(self, admin_id: int, action: str, old_value: Any, new_value: Any) -> None:
        self._insert("audit_logs", {"admin_id": admin_id, "action": action, "old_value": old_value, "new_value": new_value})

    # ----- receipts sent through the previous version of the bot ---------
    def get_collection(self, collection_id: Any) -> dict[str, Any] | None:
        return self._first(self._select("collections", {"id": collection_id}, limit=1))

    def receipt_employee_ids(self, payment: dict[str, Any], collection: dict[str, Any]) -> list[Any]:
        """Employees whose birthdays the receipt covers, duplicates resolved."""
        ids = [row["birthday_id"] for row in self._select("payment_birthdays", {"payment_id": payment["id"]})]
        if not ids:
            ids = list(collection.get("birthday_entry_ids") or [])
        if not ids:
            return []
        rows = self._select("annual_birthdays", {"id": ids})
        return [row.get("merged_into") or row["id"] for row in rows]

    def get_payment_by_id(self, payment_id: Any) -> dict[str, Any] | None:
        return self._first(self._select("payments", {"id": payment_id}, limit=1))

    def list_payments(
        self,
        member_id: Any | None = None,
        status: str | None = None,
        collection_id: Any | None = None,
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {}
        if member_id is not None:
            filters["member_id"] = member_id
        if status:
            filters["status"] = status
        if collection_id is not None:
            filters["collection_id"] = collection_id
        return self._select("payments", filters, order="paid_at", desc=True)

    def update_payment(
        self, payment_id: Any, status: str, rejection_reason: str | None = None
    ) -> dict[str, Any] | None:
        return self._update(
            "payments",
            {"id": payment_id},
            {
                "status": status,
                "rejection_reason": rejection_reason if status == "rejected" else None,
                "reviewed_at": utc_now(),
            },
        )

    def claim_delivery(
        self,
        dedupe_key: str,
        kind: str,
        collection_id: Any | None,
        member_id: Any | None,
        chat_id: int | str,
    ) -> bool:
        data = self._request(
            "POST",
            "rpc/claim_notification_delivery",
            payload={
                "p_dedupe_key": dedupe_key,
                "p_kind": kind,
                "p_collection_id": str(collection_id) if collection_id is not None else None,
                "p_member_id": str(member_id) if member_id is not None else None,
                "p_chat_id": str(chat_id),
            },
        )
        return bool(data)

    def finish_delivery(self, dedupe_key: str, success: bool, error: str | None = None) -> None:
        self._update(
            "notification_deliveries",
            {"dedupe_key": dedupe_key},
            {
                "status": "sent" if success else "failed",
                "sent_at": utc_now() if success else None,
                "last_error": (error or "")[:500] or None,
                "updated_at": utc_now(),
            },
        )

    def list_notification_deliveries(self, limit: int | None = None) -> list[dict[str, Any]]:
        return self._select("notification_deliveries", order="created_at", desc=True, limit=limit)

    SCHEMA_CHECKS = {
        "members": "id,telegram_id,full_name,birthday,is_active,approval_status",
        "annual_birthdays": "id,source_id,last_name,first_name,linked_member_id,merged_into,is_active",
        "birthday_events": "id,employee_id,event_date,accounting_period,required_amount",
        "birthday_payments": "id,payer_id,birthday_event_id,status,amount,paid_at,confirmed_by",
        "audit_logs": "id,admin_id,action,payment_id,old_value,new_value",
        "bot_settings": "key,value",
        "conversation_states": "telegram_id,state,data",
        "processed_updates": "update_id",
        "notification_deliveries": "dedupe_key,kind,status,chat_id,sent_at,last_error",
        "cron_runs": "run_key,status",
    }

    def schema_report(self) -> list[tuple[str, bool]]:
        """Read-only check that every table/column the bot uses is reachable."""
        report: list[tuple[str, bool]] = []
        for table, columns in self.SCHEMA_CHECKS.items():
            try:
                self._request("GET", table, params={"select": columns, "limit": "1"})
                report.append((table, True))
            except DatabaseError:
                report.append((table, False))
        return report

    def claim_cron_run(self, run_key: str, local_date: str) -> bool:
        data = self._request(
            "POST",
            "rpc/claim_cron_run",
            payload={"p_run_key": run_key, "p_local_date": local_date},
        )
        return data is True

    def finish_cron_run(
        self, run_key: str, success: bool, result: dict[str, Any], error: str | None = None
    ) -> None:
        self._update(
            "cron_runs",
            {"run_key": run_key},
            {
                "status": "completed" if success else "failed",
                "finished_at": utc_now(),
                "result": result,
                "last_error": (error or "")[:500] or None,
            },
        )
