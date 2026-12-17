from __future__ import annotations

import html
import logging
from datetime import date, datetime
from typing import Any

from .billing import DEFAULT_UNIT_AMOUNT, collection_amount, collection_title, default_deadline, integer_amount, personal_amount, scheduled_entries
from .dates import MONTHS, money, parse_date
from .telegram import TelegramError

logger = logging.getLogger(__name__)


class ReminderEngine:
    def __init__(self, repository: Any, telegram: Any, timezone: Any) -> None:
        self.repo, self.telegram, self.timezone = repository, telegram, timezone

    @staticmethod
    def _celebrant_ids(collection: dict[str, Any]) -> set[str]:
        result: set[str] = set()
        if collection.get("birthday_member_id") is not None:
            result.add(str(collection["birthday_member_id"]))
        result.update(str(value) for value in (collection.get("birthday_member_ids") or []))
        return result

    def _birthday_entries(self, collection: dict[str, Any]) -> list[dict[str, Any]]:
        rows = [self.repo.get_birthday_entry(value) for value in (collection.get("birthday_entry_ids") or [])]
        rows = [row for row in rows if row]
        if not rows:  # Legacy collection compatibility.
            for member_id in self._celebrant_ids(collection):
                member = self.repo.get_member(member_id)
                birthday = parse_date((member or {}).get("birthday"))
                if member and birthday:
                    rows.append({"id": member_id, "linked_member_id": member_id, "full_name": member.get("full_name"), "birth_day": birthday.day, "birth_month": birthday.month})
        return sorted(rows, key=lambda row: (int(row.get("birth_day") or 0), str(row.get("full_name", ""))))

    def personal_amount(self, collection: dict[str, Any], member: dict[str, Any]) -> int:
        entries = self._birthday_entries(collection)
        if not entries and not collection.get("birthday_count"):
            return integer_amount(collection.get("amount"), 0)
        own = sum(str(row.get("linked_member_id")) == str(member.get("id")) for row in entries)
        unit = integer_amount(collection.get("unit_amount"), DEFAULT_UNIT_AMOUNT)
        count = int(collection.get("birthday_count") or len(entries))
        return personal_amount(count, unit, own, bool(collection.get("exclude_celebrants", False)))

    def _message(self, collection: dict[str, Any], member: dict[str, Any]) -> str:
        entries = self._birthday_entries(collection)
        deadline_date = parse_date(collection.get("deadline"))
        month = int(collection.get("collection_month") or (deadline_date.month if deadline_date else date.today().month))
        birthday_list = "\n".join(f"{int(row.get('birth_day') or 0)}-{MONTHS[month - 1].lower()} — {html.escape(str(row.get('full_name', '—')))}" for row in entries) or "—"
        card = self.repo.get_setting("payment_card", {}) or {}
        amount = self.personal_amount(collection, member)
        unit = integer_amount(collection.get("unit_amount"), DEFAULT_UNIT_AMOUNT)
        values = {
            "full_name": html.escape(str(member.get("full_name", "hamkasb"))), "month_name": MONTHS[month - 1],
            "birthday_list": birthday_list, "birthday_count": len(entries), "unit_amount": money(unit),
            "personal_amount": money(amount), "amount": money(amount),
            "deadline": html.escape(str(collection.get("deadline") or "—")),
            "card_number": html.escape(str(card.get("number", "—"))),
            "cardholder_name": html.escape(str(card.get("holder", "—"))),
            "cardholder": html.escape(str(card.get("holder", "—"))),
            "birthday_person": ", ".join(html.escape(str(row.get("full_name", "—"))) for row in entries),
            "birthday_date": ", ".join(f"{row.get('birth_day')}.{row.get('birth_month')}" for row in entries),
        }
        custom = collection.get("reminder_message") or self.repo.get_setting("reminder_message", "")
        if custom:
            try:
                return str(custom).format(**values)
            except (KeyError, ValueError):
                logger.warning("Invalid custom reminder template; using default")
        return (
            "🌸🌷 <b>AZIZ HAMKASBLAR!</b> 🌷🌸\n\n"
            f"🎂 {values['month_name']} oyining navbatdagi tug‘ilgan kunlari uchun pul yig‘ish boshlanganini eslatib o‘tamiz!\n\n"
            f"💐 <b>Tug‘ilgan kun egalari:</b>\n{birthday_list}\n\n"
            f"🎁 Tug‘ilgan kunlar soni: <b>{len(entries)} ta</b>\n"
            f"💵 Bitta tug‘ilgan kun uchun: <b>{money(unit)} so‘m</b>\n"
            f"💰 Sizning jami to‘lovingiz: <b>{money(amount)} so‘m</b>\n\n"
            f"💳 Karta raqami: <code>{values['card_number']}</code>\n"
            f"👤 Karta egasi: {values['cardholder_name']}\n"
            f"📅 To‘lov muddati: {values['deadline']}\n\n"
            "💝 E’tiboringiz va hamjihatligingiz uchun tashakkur!"
        )

    def _keyboard(self, collection: dict[str, Any]) -> dict[str, Any]:
        card = self.repo.get_setting("payment_card", {}) or {}
        rows: list[list[dict[str, Any]]] = [
            [{"text": "📎 Chek yuborish", "callback_data": f"pay:receipt:{collection['id']}"}],
            [{"text": "📊 To‘lov holatim", "callback_data": "menu:status:0"}],
        ]
        if card.get("number"):
            rows.append([{"text": "💳 Karta raqamini nusxalash", "copy_text": {"text": str(card["number"])}}])
        return {"inline_keyboard": rows}

    def _send_once(self, key: str, kind: str, chat_id: int | str, text: str, collection_id: Any = None, member_id: Any = None, keyboard: dict[str, Any] | None = None) -> str:
        if not self.repo.claim_delivery(key, kind, collection_id, member_id, chat_id):
            return "skipped"
        try:
            self.telegram.send_message(chat_id, text, keyboard)
            self.repo.finish_delivery(key, True)
            return "sent"
        except TelegramError as exc:
            self.repo.finish_delivery(key, False, str(exc))
            logger.warning("Telegram delivery failed: kind=%s", kind)
            return "failed"

    def send_collection(self, collection: dict[str, Any], run_date: date, manual: bool = False) -> dict[str, int]:
        stats = {"sent": 0, "skipped": 0, "failed": 0}
        if bool(collection.get("test_mode")) and not manual:
            return stats
        suffix = datetime.now(self.timezone).strftime("%Y%m%d%H%M") if manual else run_date.isoformat()
        prefix = "manual" if manual else "scheduled"
        for member in self.repo.list_active_members():
            chat_id = member.get("telegram_id")
            if not chat_id:
                stats["skipped"] += 1
                continue
            payments = self.repo.payment_items(member["id"], collection["id"])
            entries = self._birthday_entries(collection)
            payable_ids = {
                str(row["id"])
                for row in entries
                if not (
                    bool(collection.get("exclude_celebrants", False))
                    and str(row.get("linked_member_id")) == str(member.get("id"))
                )
            }
            approved_ids: set[str] = set()
            legacy_full = False
            for payment in payments:
                if payment.get("status") != "approved":
                    continue
                linked = {str(value) for value in (payment.get("birthday_ids") or [])}
                if not linked and payment.get("payment_scope") in (None, "collection"):
                    legacy_full = True
                approved_ids.update(linked)
            if legacy_full or (payable_ids and payable_ids <= approved_ids):
                stats["skipped"] += 1
                continue
            key = f"{prefix}:collection:{collection['id']}:member:{member['id']}:{suffix}"
            outcome = self._send_once(key, "collection_private", chat_id, self._message(collection, member), collection["id"], member["id"], self._keyboard(collection))
            stats[outcome] += 1
        return stats

    def ensure_period_collection(self, today: date) -> dict[str, Any] | None:
        if today.day not in (5, 15) or not self.repo.get_setting("automation_enabled", False):
            return None
        period = 1 if today.day == 5 else 2
        entries = scheduled_entries(self.repo.list_birthday_entries(), today.year, today.month, period)
        if not entries:
            return None
        unit = integer_amount(self.repo.get_setting("default_amount", DEFAULT_UNIT_AMOUNT), DEFAULT_UNIT_AMOUNT)
        return self.repo.ensure_automatic_collection({
            "title": collection_title(today.year, today.month, period), "amount": collection_amount(len(entries), unit),
            "unit_amount": unit, "birthday_count": len(entries), "birthday_entry_ids": [row["id"] for row in entries],
            "birthday_member_ids": [row["linked_member_id"] for row in entries if row.get("linked_member_id")],
            "collection_year": today.year, "collection_month": today.month, "collection_period": period,
            "deadline": default_deadline(today.year, today.month, period).isoformat(), "reminder_date": today.isoformat(),
            "status": "active", "exclude_celebrants": bool(self.repo.get_setting("exclude_celebrants", False)),
            "notification_scope": "private", "automated": True, "test_mode": False,
            "started_at": datetime.now(self.timezone).isoformat(),
        })

    def _collection_due(self, collection: dict[str, Any], today: date) -> bool:
        return parse_date(collection.get("reminder_date")) == today or today.isoformat() in [str(value)[:10] for value in (collection.get("follow_up_dates") or [])]

    def send_birthday_greetings(self, today: date) -> int:
        if not self.repo.get_setting("birthday_greetings_enabled", False):
            return 0
        template = self.repo.get_setting("birthday_greeting_message", "")
        sent = 0
        for entry in self.repo.list_birthday_entries():
            if (int(entry.get("birth_month") or 0), int(entry.get("birth_day") or 0)) != (today.month, today.day):
                continue
            member = self.repo.get_member(entry.get("linked_member_id")) if entry.get("linked_member_id") else None
            if not member or not member.get("is_active") or not member.get("telegram_id"):
                continue
            name = html.escape(str(member.get("full_name", entry.get("full_name", "hamkasb"))))
            text = template.format(full_name=name) if template else (
                "🌸💐 <b>TUG‘ILGAN KUNINGIZ MUBORAK!</b> 💐🌸\n\n"
                f"Hurmatli <b>{name}</b>!\n\nSizni tavallud ayyomingiz bilan chin qalbimizdan tabriklaymiz!\n\n"
                "Sizga mustahkam sog‘liq, oilaviy baxt, cheksiz quvonch va kasbiy faoliyatingizda ulkan muvaffaqiyatlar tilaymiz!\n\n"
                "🎂 Har bir kuningiz baxt va go‘zal lahzalarga boy bo‘lsin!\n\n💝 Hurmat bilan, RIAX jamoasi!"
            )
            key = f"birthday:{today.year}:{entry['id']}:private"
            sent += int(self._send_once(key, "birthday_private", member["telegram_id"], text, member_id=member["id"]) == "sent")
        return sent

    def run(self, now: datetime | None = None) -> dict[str, int]:
        local_now = now.astimezone(self.timezone) if now else datetime.now(self.timezone)
        today = local_now.date()
        run_key = f"daily:{today.isoformat()}"
        empty = {"collections": 0, "sent": 0, "skipped": 0, "failed": 0, "greetings": 0}
        if hasattr(self.repo, "claim_cron_run") and not self.repo.claim_cron_run(run_key, today.isoformat()):
            return empty
        result = dict(empty)
        try:
            self.ensure_period_collection(today)
            for collection in self.repo.list_collections("active"):
                if self._collection_due(collection, today):
                    stats = self.send_collection(collection, today)
                    result["collections"] += 1
                    for key in ("sent", "skipped", "failed"):
                        result[key] += stats[key]
            result["greetings"] = self.send_birthday_greetings(today)
            if hasattr(self.repo, "finish_cron_run"):
                self.repo.finish_cron_run(run_key, result["failed"] == 0, result, "Telegram yuborish xatosi" if result["failed"] else None)
            return result
        except Exception as exc:
            if hasattr(self.repo, "finish_cron_run"):
                self.repo.finish_cron_run(run_key, False, result, str(exc))
            raise
