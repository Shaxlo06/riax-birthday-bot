from __future__ import annotations

import html
import logging
from datetime import date, datetime
from typing import Any

from .dates import money, parse_date
from .telegram import TelegramError


logger = logging.getLogger(__name__)


class ReminderEngine:
    def __init__(self, repository: Any, telegram: Any, timezone: Any) -> None:
        self.repo = repository
        self.telegram = telegram
        self.timezone = timezone

    @staticmethod
    def _celebrant_ids(collection: dict[str, Any]) -> set[str]:
        result: set[str] = set()
        if collection.get("birthday_member_id") is not None:
            result.add(str(collection["birthday_member_id"]))
        for value in collection.get("birthday_member_ids") or []:
            result.add(str(value))
        return result

    def _celebrants(self, collection: dict[str, Any]) -> list[dict[str, Any]]:
        members: list[dict[str, Any]] = []
        for member_id in self._celebrant_ids(collection):
            member = self.repo.get_member(member_id)
            if member:
                members.append(member)
        return members

    def _message(self, collection: dict[str, Any]) -> str:
        celebrants = self._celebrants(collection)
        people = ", ".join(html.escape(str(m.get("full_name", "—"))) for m in celebrants) or html.escape(
            str(collection.get("title", "—"))
        )
        dates = []
        for member in celebrants:
            birthday = parse_date(member.get("birthday"))
            if birthday:
                dates.append(f"{birthday.day:02d}.{birthday.month:02d}")
        birthday_date = ", ".join(dates) or "—"
        card = self.repo.get_setting("payment_card", {}) or {}
        custom = collection.get("reminder_message") or self.repo.get_setting(
            "reminder_message", ""
        )
        if custom:
            try:
                return str(custom).format(
                    birthday_person=people,
                    birthday_date=birthday_date,
                    amount=money(collection.get("amount")),
                    deadline=collection.get("deadline") or "—",
                    card_number=html.escape(str(card.get("number", "—"))),
                    cardholder=html.escape(str(card.get("holder", "—"))),
                )
            except (KeyError, ValueError):
                logger.warning("Invalid custom reminder template; using default")
        return (
            "🌸 <b>AZIZ HAMKASBLAR!</b> 🌸\n\n"
            "🎁 Navbatdagi tug‘ilgan kunlar uchun badal yig‘imini eslatib o‘tamiz!\n\n"
            f"🎂 Tug‘ilgan kun egasi: <b>{people}</b>\n"
            f"📅 Tug‘ilgan sana: {birthday_date}\n"
            f"💰 Badal miqdori: <b>{money(collection.get('amount'))} so‘m</b>\n"
            f"⏳ To‘lov muddati: {html.escape(str(collection.get('deadline') or '—'))}\n"
            f"💳 Karta raqami: <code>{html.escape(str(card.get('number', '—')))}</code>\n"
            f"👤 Karta egasi: {html.escape(str(card.get('holder', '—')))}\n\n"
            "💐 E’tiboringiz va hamjihatligingiz uchun tashakkur!\n"
            "🎉 Birgalikda quvonamiz!"
        )

    def _send_once(
        self,
        key: str,
        kind: str,
        chat_id: int | str,
        text: str,
        collection_id: Any = None,
        member_id: Any = None,
        keyboard: dict[str, Any] | None = None,
    ) -> bool:
        if not self.repo.claim_delivery(key, kind, collection_id, member_id, chat_id):
            return False
        try:
            self.telegram.send_message(chat_id, text, keyboard)
            self.repo.finish_delivery(key, True)
            return True
        except TelegramError as exc:
            self.repo.finish_delivery(key, False, str(exc))
            logger.warning("Telegram delivery failed (%s)", kind)
            return False

    def send_collection(
        self, collection: dict[str, Any], run_date: date, manual: bool = False
    ) -> dict[str, int]:
        stats = {"sent": 0, "skipped": 0, "failed": 0}
        scope = collection.get("notification_scope") or self.repo.get_setting(
            "notification_scope", "private"
        )
        text = self._message(collection)
        keyboard = {
            "inline_keyboard": [
                [
                    {
                        "text": "💳 To‘lov ma’lumotlari",
                        "callback_data": f"pay:view:{collection['id']}",
                    },
                    {
                        "text": "📎 Chek yuborish",
                        "callback_data": f"pay:receipt:{collection['id']}",
                    },
                ]
            ]
        }
        suffix = datetime.now(self.timezone).strftime("%Y%m%d%H%M") if manual else run_date.isoformat()
        prefix = "manual" if manual else "scheduled"
        if scope in ("group", "both"):
            group_chat_id = self.repo.get_setting("group_chat_id")
            if group_chat_id:
                key = f"{prefix}:collection:{collection['id']}:group:{suffix}"
                if self._send_once(
                    key, "collection_group", group_chat_id, text, collection["id"], keyboard=keyboard
                ):
                    stats["sent"] += 1
                else:
                    stats["skipped"] += 1

        if scope in ("private", "both"):
            excluded = self._celebrant_ids(collection) if collection.get("exclude_celebrants", True) else set()
            for member in self.repo.list_active_members():
                chat_id = member.get("telegram_id")
                if not chat_id or str(member.get("id")) in excluded:
                    stats["skipped"] += 1
                    continue
                payment = self.repo.get_payment(member["id"], collection["id"])
                if payment and payment.get("status") == "approved":
                    stats["skipped"] += 1
                    continue
                key = f"{prefix}:collection:{collection['id']}:member:{member['id']}:{suffix}"
                personalized = f"Assalomu alaykum, <b>{html.escape(str(member.get('full_name', 'hamkasb')))}</b>!\n\n{text}"
                if self._send_once(
                    key,
                    "collection_private",
                    chat_id,
                    personalized,
                    collection["id"],
                    member["id"],
                    keyboard,
                ):
                    stats["sent"] += 1
                else:
                    stats["skipped"] += 1
        return stats

    def _collection_due(self, collection: dict[str, Any], today: date) -> bool:
        reminder_date = parse_date(collection.get("reminder_date"))
        if reminder_date == today:
            return True
        follow_ups = collection.get("follow_up_dates") or []
        if today.isoformat() in [str(value)[:10] for value in follow_ups]:
            return True
        days = self.repo.get_setting("monthly_collection_days", []) or []
        deadline = parse_date(collection.get("deadline"))
        return (
            today.day in [int(day) for day in days if str(day).isdigit()]
            and deadline is not None
            and deadline.year == today.year
            and deadline.month == today.month
        )

    def send_birthday_greetings(self, today: date) -> int:
        if not self.repo.get_setting("birthday_greetings_enabled", False):
            return 0
        sent = 0
        group_chat_id = self.repo.get_setting("group_chat_id")
        for member in self.repo.list_active_members():
            birthday = parse_date(member.get("birthday"))
            if not birthday or (birthday.month, birthday.day) != (today.month, today.day):
                continue
            text = (
                "🌷 <b>RIAX Birthday</b> 🌷\n\n"
                f"🎉 Aziz <b>{html.escape(str(member.get('full_name', 'hamkasb')))}</b>, "
                "tug‘ilgan kuningiz muborak bo‘lsin!\n"
                "💐 Sizga sihat-salomatlik, baxt va ulkan muvaffaqiyatlar tilaymiz!"
            )
            if group_chat_id:
                key = f"birthday:{today.year}:{member['id']}:group"
                sent += int(self._send_once(key, "birthday_group", group_chat_id, text, member_id=member["id"]))
            if self.repo.get_setting("birthday_private_enabled", True) and member.get("telegram_id"):
                key = f"birthday:{today.year}:{member['id']}:private"
                sent += int(
                    self._send_once(
                        key,
                        "birthday_private",
                        member["telegram_id"],
                        text,
                        member_id=member["id"],
                    )
                )
        return sent

    def run(self, now: datetime | None = None) -> dict[str, int]:
        local_now = now.astimezone(self.timezone) if now else datetime.now(self.timezone)
        today = local_now.date()
        result = {"collections": 0, "sent": 0, "skipped": 0, "greetings": 0}
        for collection in self.repo.list_collections("active"):
            if not self._collection_due(collection, today):
                continue
            stats = self.send_collection(collection, today)
            result["collections"] += 1
            result["sent"] += stats["sent"]
            result["skipped"] += stats["skipped"]
        result["greetings"] = self.send_birthday_greetings(today)
        return result
