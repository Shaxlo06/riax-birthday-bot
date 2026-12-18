from __future__ import annotations

import html
import logging
import time
from datetime import datetime
from typing import Any

from .billing import integer_amount
from .dates import money, shift_month
from .formatting import month_birthdays
from .ledger import Ledger
from .telegram import TelegramError

logger = logging.getLogger(__name__)

DEFAULT_CARD_NUMBER = "5614688706098539"
# Day of month -> month offset. The days match the cron schedule in vercel.json.
REMINDER_DAYS = {15: 0, 28: 1}


class ReminderEngine:
    def __init__(self, repository: Any, telegram: Any, timezone: Any) -> None:
        self.repo, self.telegram, self.timezone = repository, telegram, timezone
        self.pause_seconds = 0.05

    def card_number(self) -> str:
        value = self.repo.get_setting("payment_card", {}) or {}
        number = value.get("number") if isinstance(value, dict) else ""
        return "".join(char for char in str(number or "") if char.isdigit()) or DEFAULT_CARD_NUMBER

    def message(self, ledger: Ledger, employee: dict[str, Any], year: int, month: int) -> str | None:
        """Personal reminder, or None when this person owes nothing that month."""
        pairs = ledger.personal_month(employee, year, month)
        unpaid = [event for event, status in pairs if status == "unpaid"]
        if not unpaid:
            return None
        label = "" if len(unpaid) == len(pairs) else "to‘lov qilinadigan "
        amount = max(integer_amount(event["required_amount"]) for event in unpaid)
        return "\n\n".join(
            [
                "🌸 <b>RIAX BIRTHDAY</b>",
                month_birthdays(month, [event["owner"] for event in unpaid], label),
                f"💰 Har bir tug‘ilgan kun uchun: {money(amount)} so‘m.",
                "💳 To‘lovlar faqat karta orqali qabul qilinadi.",
                f"<b>Karta raqami:</b>\n\n<code>{html.escape(self.card_number())}</code>",
            ]
        )

    def recipients(self, ledger: Ledger, year: int, month: int) -> list[tuple[dict[str, Any], str]]:
        """(member, text) for every linked member with an unpaid birthday."""
        result = []
        for member in self.repo.list_active_members():
            employee = ledger.employee_of(member) if member.get("telegram_id") else None
            text = self.message(ledger, employee, year, month) if employee else None
            if text:
                result.append((member, text))
        return result

    def send_once(self, key: str, kind: str, chat_id: int | str, text: str, member_id: Any = None) -> str:
        """Send at most once per dedupe key; never blindly resend an uncertain delivery."""
        if not self.repo.claim_delivery(key, kind, None, member_id, chat_id):
            return "skipped"
        try:
            self.telegram.send_message(chat_id, text)
        except TelegramError as exc:
            if getattr(exc, "uncertain", False):
                # Possibly delivered: record as sent so it is not repeated automatically.
                self.repo.finish_delivery(key, True, f"noaniq: {exc}")
                logger.warning("Telegram delivery uncertain: kind=%s", kind)
                return "uncertain"
            self.repo.finish_delivery(key, False, str(exc))
            logger.warning("Telegram delivery failed: kind=%s", kind)
            return "failed"
        self.repo.finish_delivery(key, True)
        if self.pause_seconds:
            time.sleep(self.pause_seconds)
        return "sent"

    def send_month(self, ledger: Ledger, year: int, month: int, key_prefix: str, kind: str) -> dict[str, int]:
        stats = {"sent": 0, "skipped": 0, "failed": 0, "uncertain": 0}
        for member, text in self.recipients(ledger, year, month):
            key = f"{key_prefix}:{year}-{month:02d}:member:{member['id']}"
            stats[self.send_once(key, kind, member["telegram_id"], text, member["id"])] += 1
        return stats

    def run(self, now: datetime | None = None) -> dict[str, Any]:
        """Cron entry point: the 15th covers this month, the 28th the next one."""
        today = (now.astimezone(self.timezone) if now else datetime.now(self.timezone)).date()
        result: dict[str, Any] = {"sent": 0, "skipped": 0, "failed": 0, "uncertain": 0}
        if today.day not in REMINDER_DAYS or not self.repo.get_setting("automation_enabled", False):
            return result
        year, month = shift_month(today.year, today.month, REMINDER_DAYS[today.day])
        run_key = f"birthday-reminder:{today.isoformat()}"
        if not self.repo.claim_cron_run(run_key, today.isoformat()):
            return {**result, "duplicate": True}
        try:
            ledger = Ledger(self.repo, today)
            for _ in range(2):
                # The second pass repeats definite failures only: sent and uncertain
                # deliveries keep their dedupe key and are skipped.
                stats = self.send_month(ledger, year, month, f"reminder:{today.isoformat()}", "payment_reminder")
                result["sent"] += stats["sent"]
                result["uncertain"] += stats["uncertain"]
                result["failed"] = stats["failed"]
                if not stats["failed"]:
                    break
        except Exception as exc:
            self.repo.finish_cron_run(run_key, False, result, type(exc).__name__)
            raise
        self.repo.finish_cron_run(
            run_key, result["failed"] == 0, result, "Telegram yuborish xatosi" if result["failed"] else None
        )
        return result
