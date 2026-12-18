from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import requests

from .billing import normalize_name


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

    def request_registration(
        self, telegram_id: int, full_name: str, birthday: str
    ) -> tuple[dict[str, Any], str]:
        """Link an exact annual-calendar match, otherwise keep it for admin review."""
        parsed = datetime.fromisoformat(birthday).date()
        normalized = normalize_name(full_name)
        matches = [
            row
            for row in self.list_birthday_entries(active_only=False)
            if row.get("normalized_name") == normalized
            and int(row.get("birth_day") or 0) == parsed.day
            and int(row.get("birth_month") or 0) == parsed.month
        ]
        if len(matches) == 1 and matches[0].get("linked_member_id"):
            existing = self.get_member(matches[0]["linked_member_id"])
            if existing and not existing.get("telegram_id"):
                updated = self.update_member(
                    existing["id"],
                    {
                        "telegram_id": telegram_id,
                        "full_name": full_name,
                        "birthday": birthday,
                        "is_active": False,
                        "approval_status": "pending",
                        "requested_at": utc_now(),
                    },
                )
                return updated or existing, "linked"
        member = self.create_pending_member(telegram_id, full_name, birthday)
        if len(matches) == 1 and not matches[0].get("linked_member_id"):
            self.link_birthday_entry(matches[0]["id"], member["id"])
            return member, "linked"
        return member, "ambiguous" if matches else "unmatched"

    def update_member(self, member_id: Any, values: dict[str, Any]) -> dict[str, Any] | None:
        return self._update("members", {"id": member_id}, {**values, "updated_at": utc_now()})

    def sync_member_birthday(self, member: dict[str, Any], active: bool = True) -> dict[str, Any] | None:
        """Keep exactly one annual-calendar row linked to an approved member.

        Order: the row already linked to the member, then an unlinked row with the
        same normalized name and day/month (for example from Excel), else a new row.
        """
        birthday = member.get("birthday")
        try:
            parsed = datetime.fromisoformat(str(birthday)[:10]).date()
        except ValueError:
            return None
        values = {
            "full_name": str(member.get("full_name") or "").strip()[:150],
            "normalized_name": normalize_name(str(member.get("full_name") or "")),
            "birth_day": parsed.day,
            "birth_month": parsed.month,
            "birth_year": parsed.year,
            "is_active": bool(active),
            "updated_at": utc_now(),
        }
        member_key = str(member["id"])
        linked = self._select("annual_birthdays", {"linked_member_id": member_key}, limit=1)
        if linked:
            try:
                return self._update("annual_birthdays", {"id": linked[0]["id"]}, values)
            except DatabaseError as exc:
                if exc.status_code != 409:
                    raise
                # Same name/date row exists elsewhere: keep the name, update activity only.
                return self._update(
                    "annual_birthdays", {"id": linked[0]["id"]}, {"is_active": bool(active), "updated_at": utc_now()}
                )
        if not active:
            return None
        match = self._first(
            self._select(
                "annual_birthdays",
                {
                    "normalized_name": values["normalized_name"],
                    "birth_day": parsed.day,
                    "birth_month": parsed.month,
                },
                limit=1,
            )
        )
        if match and not match.get("linked_member_id"):
            return self._update(
                "annual_birthdays", {"id": match["id"]}, {**values, "linked_member_id": member_key}
            )
        if match:
            return None
        return self._insert(
            "annual_birthdays", {**values, "linked_member_id": member_key, "source": "registration"}
        )

    def release_member_birthday(self, member_id: Any, deactivate: bool) -> None:
        """Rejected: unlink Excel rows, hide registration rows. Deactivated: hide all."""
        for row in self._select("annual_birthdays", {"linked_member_id": str(member_id)}):
            if deactivate or row.get("source") != "excel":
                self._update("annual_birthdays", {"id": row["id"]}, {"is_active": False, "updated_at": utc_now()})
            else:
                self._update("annual_birthdays", {"id": row["id"]}, {"linked_member_id": None, "updated_at": utc_now()})

    def link_member_entry(self, member_id: Any, birthday_id: Any) -> dict[str, Any] | None:
        linked = self._update(
            "annual_birthdays",
            {"id": birthday_id},
            {"linked_member_id": str(member_id), "is_active": True, "updated_at": utc_now()},
        )
        # Excel history is imported before every employee necessarily has a
        # Telegram account. Claim that private history only after admin linking.
        self._update(
            "payments",
            {"payer_birthday_id": birthday_id, "member_id": None},
            {"member_id": member_id},
        )
        return linked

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

    def list_birthday_entries(self, active_only: bool = True) -> list[dict[str, Any]]:
        filters = {"is_active": True} if active_only else None
        return self._select("annual_birthdays", filters, order="birth_month")

    def get_birthday_entry(self, birthday_id: Any) -> dict[str, Any] | None:
        return self._first(self._select("annual_birthdays", {"id": birthday_id}, limit=1))

    def link_birthday_entry(self, birthday_id: Any, member_id: Any) -> None:
        self._update(
            "annual_birthdays",
            {"id": birthday_id},
            {"linked_member_id": str(member_id), "updated_at": utc_now()},
        )

    def import_birthday_entries(
        self, rows: list[dict[str, Any]], file_name: str, imported_by: int
    ) -> dict[str, int]:
        created = updated = 0
        for row in rows:
            filters = {
                "normalized_name": row["normalized_name"],
                "birth_day": row["birth_day"],
                "birth_month": row["birth_month"],
            }
            existing = self._first(self._select("annual_birthdays", filters, limit=1))
            values = {
                "full_name": row["full_name"],
                "normalized_name": row["normalized_name"],
                "birth_day": row["birth_day"],
                "birth_month": row["birth_month"],
                "birth_year": row.get("birth_year"),
                "is_active": True,
                "source": "excel",
                "updated_at": utc_now(),
            }
            if existing:
                self._update("annual_birthdays", {"id": existing["id"]}, values)
                updated += 1
            else:
                self._insert("annual_birthdays", values)
                created += 1
        self._insert(
            "schedule_imports",
            {
                "file_name": file_name[:255],
                "imported_by": imported_by,
                "row_count": len(rows),
                "status": "confirmed",
                "confirmed_at": utc_now(),
            },
        )
        return {"created": created, "updated": updated}

    def list_collections(self, status: str | None = None) -> list[dict[str, Any]]:
        filters = {"status": status} if status else None
        return self._select("collections", filters, order="deadline", desc=True)

    def list_year_collections(self, year: int, *, test_mode: bool = False) -> list[dict[str, Any]]:
        return self._select(
            "collections",
            {"collection_year": year, "test_mode": test_mode},
            order="collection_month",
        )

    def list_month_collections(
        self, year: int, month: int, *, test_mode: bool = False
    ) -> list[dict[str, Any]]:
        return self._select(
            "collections",
            {
                "collection_year": year,
                "collection_month": month,
                "test_mode": test_mode,
            },
            order="collection_period",
        )

    def ensure_automatic_collection(self, values: dict[str, Any]) -> dict[str, Any]:
        filters = {
            "collection_year": values["collection_year"],
            "collection_month": values["collection_month"],
            "collection_period": values["collection_period"],
            "test_mode": bool(values.get("test_mode", False)),
        }
        existing = self._first(self._select("collections", filters, limit=1))
        if existing:
            return existing
        try:
            return self._insert("collections", values)
        except DatabaseError as exc:
            if exc.status_code != 409:
                raise
            existing = self._first(self._select("collections", filters, limit=1))
            if not existing:
                raise
            return existing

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

    def get_payment_by_id(self, payment_id: Any) -> dict[str, Any] | None:
        return self._first(self._select("payments", {"id": payment_id}, limit=1))

    def list_payment_birthdays(
        self, payment_id: Any | None = None, birthday_id: Any | None = None
    ) -> list[dict[str, Any]]:
        filters: dict[str, Any] = {}
        if payment_id is not None:
            filters["payment_id"] = payment_id
        if birthday_id is not None:
            filters["birthday_id"] = birthday_id
        return self._select("payment_birthdays", filters or None)

    def payments_with_items(self, collection_ids: list[Any]) -> list[dict[str, Any]]:
        """All payments of the given collections with linked birthday ids (2 requests)."""
        ids = [value for value in collection_ids if value is not None]
        if not ids:
            return []
        rows = self._select("payments", {"collection_id": ids}, order="paid_at")
        payment_ids = [row["id"] for row in rows]
        links: dict[str, list[Any]] = {}
        amounts: dict[str, dict[str, int]] = {}
        if payment_ids:
            for item in self._select("payment_birthdays", {"payment_id": [str(v) for v in payment_ids]}):
                links.setdefault(str(item["payment_id"]), []).append(item["birthday_id"])
                amounts.setdefault(str(item["payment_id"]), {})[str(item["birthday_id"])] = int(item.get("amount") or 0)
        for row in rows:
            row["birthday_ids"] = links.get(str(row["id"]), [])
            row["birthday_amounts"] = amounts.get(str(row["id"]), {})
        return rows

    def payment_items(self, member_id: Any, collection_id: Any) -> list[dict[str, Any]]:
        """Return payments with their linked birthday rows for one employee/period."""
        rows = self.list_payments(member_id=member_id, collection_id=collection_id)
        for row in rows:
            items = self.list_payment_birthdays(payment_id=row["id"])
            row["birthday_ids"] = [item["birthday_id"] for item in items]
            row["birthday_amounts"] = {str(item["birthday_id"]): int(item.get("amount") or 0) for item in items}
        return rows

    def save_receipt(
        self,
        member_id: Any,
        collection_id: Any,
        amount: Any,
        receipt_file_id: str,
        birthday_ids: list[Any] | None = None,
        payment_scope: str = "collection",
    ) -> dict[str, Any]:
        selected = sorted({str(value) for value in (birthday_ids or [])})
        existing = None
        for candidate in self.payment_items(member_id, collection_id):
            linked = sorted(str(value) for value in candidate.get("birthday_ids") or [])
            if linked == selected and candidate.get("status") != "approved":
                existing = candidate
                break
        row = {
            "member_id": member_id,
            "collection_id": collection_id,
            "amount": amount,
            "receipt_file_id": receipt_file_id,
            "status": "pending",
            "payment_scope": payment_scope,
            "rejection_reason": None,
            "submitted_at": utc_now(),
            "paid_at": utc_now(),
        }
        if existing:
            payment = self._update("payments", {"id": existing["id"]}, row) or existing
        else:
            payment = self._insert("payments", row)
        self._delete("payment_birthdays", {"payment_id": payment["id"]})
        per_item = int(amount) // len(selected) if selected else int(amount)
        for birthday_id in selected:
            self._insert(
                "payment_birthdays",
                {
                    "payment_id": str(payment["id"]),
                    "birthday_id": int(birthday_id),
                    "amount": per_item,
                },
            )
        payment["birthday_ids"] = selected
        return payment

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
        "members": "id,telegram_id,full_name,birthday,is_active,is_admin,approval_status,requested_at,updated_at",
        "collections": "id,title,amount,deadline,reminder_date,status,collection_year,collection_month,collection_period,unit_amount,birthday_count,birthday_entry_ids,birthday_member_ids,exclude_celebrants,automated,test_mode,follow_up_dates,source,tariff_effective_date",
        "payments": "id,member_id,collection_id,amount,status,receipt_file_id,payment_scope,rejection_reason,submitted_at,paid_at,reviewed_at,import_key,source,payer_birthday_id,billing_year,billing_month,expected_amount,admin_confirmed",
        "payment_birthdays": "payment_id,birthday_id,amount",
        "annual_birthdays": "id,full_name,normalized_name,birth_day,birth_month,birth_year,linked_member_id,is_active,source",
        "bot_settings": "key,value",
        "conversation_states": "telegram_id,state,data",
        "processed_updates": "update_id",
        "notification_deliveries": "dedupe_key,kind,status,chat_id,sent_at,last_error",
        "cron_runs": "run_key,status",
        "schedule_imports": "id,file_name",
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
