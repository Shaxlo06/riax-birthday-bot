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
        if isinstance(value, bool):
            return f"eq.{str(value).lower()}"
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

    def list_pending_members(self) -> list[dict[str, Any]]:
        return self._select(
            "members",
            {"is_active": False, "approval_status": "pending"},
            order="created_at",
        )

    def create_pending_member(
        self, telegram_id: int | None, full_name: str, birthday: str
    ) -> dict[str, Any]:
        return self._insert(
            "members",
            {
                "telegram_id": telegram_id,
                "full_name": full_name,
                "birthday": birthday,
                "is_admin": False,
                "is_active": False,
                "approval_status": "pending",
                "requested_at": utc_now(),
            },
        )

    def update_member(self, member_id: Any, values: dict[str, Any]) -> dict[str, Any] | None:
        return self._update("members", {"id": member_id}, {**values, "updated_at": utc_now()})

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

    def list_collections(self, status: str | None = None) -> list[dict[str, Any]]:
        filters = {"status": status} if status else None
        return self._select("collections", filters, order="deadline", desc=True)

    def get_collection(self, collection_id: Any) -> dict[str, Any] | None:
        return self._first(self._select("collections", {"id": collection_id}, limit=1))

    def create_collection(self, values: dict[str, Any]) -> dict[str, Any]:
        return self._insert("collections", values)

    def update_collection(
        self, collection_id: Any, values: dict[str, Any]
    ) -> dict[str, Any] | None:
        return self._update("collections", {"id": collection_id}, values)

    def get_payment(self, member_id: Any, collection_id: Any) -> dict[str, Any] | None:
        return self._first(
            self._select(
                "payments",
                {"member_id": member_id, "collection_id": collection_id},
                limit=1,
            )
        )

    def save_receipt(
        self,
        member_id: Any,
        collection_id: Any,
        amount: Any,
        receipt_file_id: str,
    ) -> dict[str, Any]:
        existing = self.get_payment(member_id, collection_id)
        row = {
            "member_id": member_id,
            "collection_id": collection_id,
            "amount": amount,
            "receipt_file_id": receipt_file_id,
            "status": "pending",
            "paid_at": utc_now(),
        }
        if existing:
            return self._update("payments", {"id": existing["id"]}, row) or existing
        return self._insert("payments", row)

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

    def update_payment(self, payment_id: Any, status: str) -> dict[str, Any] | None:
        return self._update(
            "payments", {"id": payment_id}, {"status": status, "reviewed_at": utc_now()}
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
