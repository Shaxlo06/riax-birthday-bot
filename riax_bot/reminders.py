from __future__ import annotations

import html
import logging
import time
from datetime import date, datetime
from typing import Any

from .billing import DEFAULT_UNIT_AMOUNT, collection_amount, collection_title, default_deadline, integer_amount, reminder_days, scheduled_entries
from .dates import MONTHS, day_month, money, parse_date
from .ledger import Ledger
from .telegram import TelegramError

logger = logging.getLogger(__name__)

MODE_REGISTRATION = "registration"
MODE_ACTIVE = "active"
DEFAULT_CARD_NUMBER = "5614688706098539"

REMINDER_PLACEHOLDERS = (
    "full_name", "month_name", "birthday_list", "birthday_count", "unit_amount",
    "personal_amount", "card_number", "cardholder_name", "deadline",
)

DEFAULT_GREETING = (
    "🌸💐 <b>TUG‘ILGAN KUNINGIZ MUBORAK!</b> 💐🌸\n\n"
    "Hurmatli <b>{full_name}</b>!\n\n"
    "Sizni tavallud ayyomingiz bilan chin qalbimizdan tabriklaymiz!\n\n"
    "Sizga mustahkam sog‘liq, oilaviy baxt, cheksiz quvonch va kasbiy faoliyatingizda "
    "ulkan muvaffaqiyatlar tilaymiz!\n\n"
    "🎂 Har bir kuningiz go‘zal lahzalarga boy bo‘lsin!\n\n"
    "💝 Hurmat bilan, RIAX jamoasi!"
)


def format_date(value: Any) -> str:
    parsed = parse_date(value)
    return parsed.strftime("%d.%m.%Y") if parsed else "—"


class ReminderEngine:
    def __init__(self, repository: Any, telegram: Any, timezone: Any) -> None:
        self.repo, self.telegram, self.timezone = repository, telegram, timezone
        self.pause_seconds = 0.05

    # ----- helpers ------------------------------------------------------
    def today(self) -> date:
        return datetime.now(self.timezone).date()

    def mode(self) -> str:
        value = self.repo.get_setting("bot_mode", MODE_REGISTRATION)
        return MODE_ACTIVE if value == MODE_ACTIVE else MODE_REGISTRATION

    def card(self) -> dict[str, Any]:
        value = self.repo.get_setting("payment_card", {}) or {}
        if not isinstance(value, dict):
            value = {}
        return {"number": value.get("number") or DEFAULT_CARD_NUMBER, "holder": value.get("holder") or ""}

    @staticmethod
    def formatted_card(number: Any) -> str:
        digits = "".join(char for char in str(number or "") if char.isdigit())
        return " ".join(digits[index:index + 4] for index in range(0, len(digits), 4))

    def unit_amount_for(self, on_date: date) -> int:
        current = integer_amount(self.repo.get_setting("default_amount", DEFAULT_UNIT_AMOUNT), DEFAULT_UNIT_AMOUNT)
        effective = parse_date(self.repo.get_setting("tariff_effective_date", None))
        if effective and on_date < effective:
            return integer_amount(self.repo.get_setting("historical_unit_amount", 100_000), 100_000)
        return current

    def personal_amount(self, collection: dict[str, Any], member: dict[str, Any], ledger: Ledger | None = None) -> int:
        return (ledger or Ledger(self.repo, self.today())).breakdown(member, collection)["expected"]

    def message(self, collection: dict[str, Any], member: dict[str, Any], ledger: Ledger | None = None) -> str:
        ledger = ledger or Ledger(self.repo, self.today())
        view = ledger.breakdown(member, collection)
        entries = [row for row, _, _ in view["items"]]
        deadline = parse_date(collection.get("deadline"))
        month = int(collection.get("collection_month") or (deadline.month if deadline else self.today().month))
        birthday_list = "\n".join(
            f"🌷 {day_month(row.get('birth_day') or 1, row.get('birth_month') or month)} — {html.escape(str(row.get('full_name', '—')))}"
            for row in entries
        ) or "—"
        card = self.card()
        values = {
            "full_name": html.escape(str(member.get("full_name", "hamkasb"))),
            "month_name": MONTHS[month - 1],
            "birthday_list": birthday_list,
            "birthday_count": len(entries),
            "unit_amount": money(view["unit"]),
            "personal_amount": money(view["expected"]),
            "card_number": html.escape(str(card.get("number", "—"))),
            "cardholder_name": html.escape(str(card.get("holder", "—"))),
            "deadline": format_date(collection.get("deadline")),
        }
        custom = collection.get("reminder_message") or self.repo.get_setting("reminder_message", "")
        if custom:
            try:
                return str(custom).format(**values)
            except (KeyError, ValueError, IndexError):
                logger.warning("Invalid custom reminder template; using default")
        return (
            "🔔🎊 <b>TUG‘ILGAN KUN UCHUN ESLATMA</b> 🎊🔔\n\n"
            f"💐 <b>Tug‘ilgan kun egalari:</b>\n{birthday_list}\n\n"
            f"💸 To‘lov miqdori: <b>{values['personal_amount']} so‘m</b>\n\n"
            f"💳 Karta raqami:\n<code>{self.formatted_card(card.get('number'))}</code>\n\n"
            "❗️ To‘lovlar faqat karta orqali qabul qilinadi!\n\n"
            "🎁💐 Aziz hamkasblar, bayram uchun belgilangan pullarni o‘tkazishni unutmang! ✨🎈"
        )

    # Backwards-compatible names used by older call sites.
    def _message(self, collection: dict[str, Any], member: dict[str, Any]) -> str:
        return self.message(collection, member)

    def keyboard(self, collection: dict[str, Any] | None) -> dict[str, Any]:
        card = self.card()
        rows: list[list[dict[str, Any]]] = []
        if collection and str(collection.get("id")) != "test":
            rows.append([{"text": "📎 Chek yuborish", "callback_data": f"pay:receipt:{collection['id']}"}])
        rows.append([{"text": "💳 Mening to‘lovlarim", "callback_data": "menu:status:0"}])
        if card.get("number"):
            digits = "".join(char for char in str(card["number"]) if char.isdigit())
            rows.append([{"text": "📋 Karta raqamini nusxalash", "copy_text": {"text": digits[:256]}}])
        return {"inline_keyboard": rows}

    def _keyboard(self, collection: dict[str, Any]) -> dict[str, Any]:
        return self.keyboard(collection)

    def send_once(
        self,
        key: str,
        kind: str,
        chat_id: int | str,
        text: str,
        collection_id: Any = None,
        member_id: Any = None,
        keyboard: dict[str, Any] | None = None,
    ) -> str:
        """Send at most once per dedupe key; never blindly resend an uncertain delivery."""
        if not self.repo.claim_delivery(key, kind, collection_id, member_id, chat_id):
            return "skipped"
        try:
            self.telegram.send_message(chat_id, text, keyboard)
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

    _send_once = send_once

    # ----- collections --------------------------------------------------
    def collection_recipients(self, collection: dict[str, Any], ledger: Ledger) -> list[dict[str, Any]]:
        """Active members that still owe something in this collection."""
        result = []
        for member in self.repo.list_active_members():
            if not member.get("telegram_id"):
                continue
            view = ledger.breakdown(member, collection)
            if view["expected"] - view["approved"] - view["pending"] > 0:
                result.append(member)
        return result

    def send_collection(self, collection: dict[str, Any], run_date: date, manual: bool = False) -> dict[str, int]:
        stats = {"sent": 0, "skipped": 0, "failed": 0, "uncertain": 0}
        if bool(collection.get("test_mode")):
            return stats
        ledger = Ledger(self.repo, run_date)
        suffix = datetime.now(self.timezone).strftime("%Y%m%d%H%M") if manual else run_date.isoformat()
        prefix = "manual" if manual else "scheduled"
        recipients = {str(member["id"]) for member in self.collection_recipients(collection, ledger)}
        for member in self.repo.list_active_members():
            if str(member["id"]) not in recipients:
                stats["skipped"] += 1
                continue
            key = f"{prefix}:collection:{collection['id']}:member:{member['id']}:{suffix}"
            outcome = self.send_once(
                key,
                "collection_private",
                member["telegram_id"],
                self.message(collection, member, ledger),
                collection["id"],
                member["id"],
                self.keyboard(collection),
            )
            stats[outcome] += 1
        return stats

    def period_for_today(self, today: date) -> int | None:
        first, second = reminder_days(self.repo.get_setting("monthly_collection_days", [15, 28]))
        if today.day == first:
            return 1
        if today.day == second:
            return 2
        return None

    def build_collection_values(self, year: int, month: int, period: int, start: date, test_mode: bool = False) -> dict[str, Any] | None:
        entries = scheduled_entries(self.repo.list_birthday_entries(), year, month, period)
        if not entries:
            return None
        ledger = Ledger(self.repo, start)
        unit = self.unit_amount_for(start)
        try:
            deadline_days = int(self.repo.get_setting("deadline_days", 0) or 0)
        except (TypeError, ValueError):
            deadline_days = 0
        return {
            "title": collection_title(year, month, period),
            "amount": collection_amount(len(entries), unit),
            "unit_amount": unit,
            "birthday_count": len(entries),
            "birthday_entry_ids": [row["id"] for row in entries],
            "birthday_member_ids": [row["linked_member_id"] for row in entries if row.get("linked_member_id")],
            "collection_year": year,
            "collection_month": month,
            "collection_period": period,
            "deadline": default_deadline(year, month, period, start, deadline_days).isoformat(),
            "reminder_date": start.isoformat(),
            "status": "active",
            "exclude_celebrants": ledger.exclude_default(),
            "notification_scope": "private",
            "automated": True,
            "test_mode": test_mode,
            "started_at": datetime.now(self.timezone).isoformat(),
        }

    def ensure_period_collection(self, today: date, period: int | None = None) -> dict[str, Any] | None:
        """Create (once) the collection of the period that starts today.

        Automatic runs only happen on the configured reminder days (15 and 28 by
        default) while ACTIVE_MODE and automation are on. An explicit `period`
        is an administrator-confirmed start for the current month.
        """
        if self.mode() != MODE_ACTIVE:
            return None
        if period is None:
            if not self.repo.get_setting("automation_enabled", False):
                return None
            period = self.period_for_today(today)
            if period is None:
                return None
        values = self.build_collection_values(today.year, today.month, period, today)
        if not values:
            return None
        return self.repo.ensure_automatic_collection(values)

    def _collection_due(self, collection: dict[str, Any], today: date) -> bool:
        return parse_date(collection.get("reminder_date")) == today or today.isoformat() in [
            str(value)[:10] for value in (collection.get("follow_up_dates") or [])
        ]

    # ----- monthly information and fixed payment reminders ------------
    def monthly_information_text(self, member: dict[str, Any], today: date) -> str | None:
        entries = sorted(
            [row for row in self.repo.list_birthday_entries() if int(row.get("birth_month") or 0) == today.month],
            key=lambda row: (int(row.get("birth_day") or 0), str(row.get("full_name") or "")),
        )
        exclude = bool(self.repo.get_setting("exclude_celebrants", True))
        payable = [
            row for row in entries
            if not (exclude and str(row.get("linked_member_id")) == str(member.get("id")))
        ]
        unit = self.unit_amount_for(today)
        card = self.card()
        listing = "\n".join(
            f"🎂 {index}. {html.escape(str(row.get('full_name', '—')))} "
            f"({day_month(row.get('birth_day') or 1, today.month)})"
            for index, row in enumerate(entries, 1)
        ) or "🌸 Ushbu oyda tug‘ilgan kunlar mavjud emas!"
        return (
            f"🎊🎉 <b>{MONTHS[today.month - 1].upper()} OYIDAGI TUG‘ILGAN KUNLAR</b> 🎉🎊\n\n"
            f"📅 {MONTHS[today.month - 1]} oyida {len(entries)} nafar hamkasbimizning tug‘ilgan kuni bor! 🥳\n\n"
            f"{listing}\n\n"
            f"💸 Har bir tug‘ilgan kun uchun: <b>{money(unit)} so‘m</b>\n\n"
            f"💰 Sizning ushbu oy uchun jami to‘lovingiz: <b>{money(unit * len(payable))} so‘m</b>\n\n"
            f"💳 Karta raqami:\n<code>{self.formatted_card(card['number'])}</code>\n\n"
            "❗️ To‘lovlar faqat karta orqali qabul qilinadi!\n\n"
            "🎁💐 Birgalikda quvonch ulashamiz! ✨"
        )

    def information_keyboard(self) -> dict[str, Any]:
        card = self.card()
        digits = "".join(char for char in str(card.get("number") or "") if char.isdigit())
        return {
            "inline_keyboard": [
                [{"text": "💳 Mening to‘lovlarim", "callback_data": "menu:status:0"}],
                [{"text": "📋 Karta raqamini nusxalash", "copy_text": {"text": digits}}],
                [{"text": "📅 Barcha tug‘ilgan kunlar", "callback_data": "menu:calendar"}],
            ]
        }

    def send_monthly_information(self, today: date) -> dict[str, int]:
        stats = {"sent": 0, "skipped": 0, "failed": 0, "uncertain": 0}
        for member in self.repo.list_active_members():
            if not member.get("telegram_id"):
                stats["skipped"] += 1
                continue
            text = self.monthly_information_text(member, today)
            if not text:
                stats["skipped"] += 1
                continue
            outcome = self.send_once(
                f"monthly-info:{today.year}-{today.month:02d}:member:{member['id']}",
                "monthly_information",
                member["telegram_id"],
                text,
                member_id=member["id"],
                keyboard=self.information_keyboard(),
            )
            stats[outcome] += 1
        return stats

    def _past_due(self, member: dict[str, Any], ledger: Ledger, today: date, current_id: Any = None) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        rows: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for collection in self.repo.list_collections():
            if collection.get("test_mode") or str(collection.get("id")) == str(current_id):
                continue
            reminder_date = parse_date(collection.get("reminder_date"))
            if not reminder_date or reminder_date >= today:
                continue
            view = ledger.breakdown(member, collection)
            if view["expected"] - view["approved"] - view["pending"] > 0:
                rows.append((collection, view))
        return rows

    def period_reminder_text(self, member: dict[str, Any], collection: dict[str, Any] | None, today: date, ledger: Ledger) -> str | None:
        current = ledger.breakdown(member, collection) if collection else None
        current_due = 0 if current is None else max(0, current["expected"] - current["approved"] - current["pending"])
        arrears = self._past_due(member, ledger, today, (collection or {}).get("id"))
        if current_due <= 0 and not arrears:
            return None
        lines = ["🔔🎊 <b>TUG‘ILGAN KUN UCHUN ESLATMA</b> 🎊🔔\n"]
        if current and current_due > 0:
            unpaid = [row for row, status, _ in current["items"] if status in ("unpaid", "rejected", "not_started")]
            if unpaid:
                lines.append(f"🎉 {MONTHS[today.month - 1]} oyidagi tug‘ilgan kunlar:\n")
                lines.extend(
                    f"🎂 {html.escape(str(row.get('full_name', '—')))} ({day_month(row.get('birth_day') or 1, today.month)})"
                    for row in unpaid
                )
            lines.append(f"\n💸 Joriy davr uchun to‘lanmagan summa: <b>{money(current_due)} so‘m</b>")
        if arrears:
            lines.append("\n📌 <b>Oldingi davrdan qolgan to‘lovlar:</b>")
            for old_collection, old_view in arrears:
                due = max(0, old_view["expected"] - old_view["approved"] - old_view["pending"])
                lines.append(f"• {html.escape(str(old_collection.get('title', 'Oldingi davr')))} — {money(due)} so‘m")
        total_due = current_due + sum(
            max(0, view["expected"] - view["approved"] - view["pending"])
            for _, view in arrears
        )
        card = self.card()
        lines.extend(
            [
                f"\n💰 Jami to‘lanmagan: <b>{money(total_due)} so‘m</b>",
                f"\n💳 Karta raqami:\n<code>{self.formatted_card(card['number'])}</code>",
                "\n❗️ To‘lovlar faqat karta orqali qabul qilinadi!",
                "\n🎁💐 Aziz hamkasblar, bayram uchun belgilangan pullarni o‘tkazishni unutmang! ✨🎈",
            ]
        )
        return "\n".join(lines)

    def send_period_reminders(self, collection: dict[str, Any] | None, today: date, period: int) -> dict[str, int]:
        stats = {"sent": 0, "skipped": 0, "failed": 0, "uncertain": 0}
        ledger = Ledger(self.repo, today)
        for member in self.repo.list_active_members():
            if not member.get("telegram_id"):
                stats["skipped"] += 1
                continue
            text = self.period_reminder_text(member, collection, today, ledger)
            if not text:
                stats["skipped"] += 1
                continue
            outcome = self.send_once(
                f"payment-reminder:{today.year}-{today.month:02d}:period:{period}:member:{member['id']}",
                "payment_reminder",
                member["telegram_id"],
                text,
                collection_id=(collection or {}).get("id"),
                member_id=member["id"],
                keyboard=self.keyboard(None),
            )
            stats[outcome] += 1
        return stats

    # ----- greetings ----------------------------------------------------
    def greeting_text(self, full_name: str) -> str:
        template = self.repo.get_setting("birthday_greeting_message", "") or DEFAULT_GREETING
        try:
            return str(template).format(full_name=html.escape(full_name))
        except (KeyError, ValueError, IndexError):
            return DEFAULT_GREETING.format(full_name=html.escape(full_name))

    def send_birthday_greetings(self, today: date) -> int:
        if self.mode() != MODE_ACTIVE or not self.repo.get_setting("birthday_greetings_enabled", False):
            return 0
        sent = 0
        for entry in self.repo.list_birthday_entries():
            day, month = int(entry.get("birth_day") or 0), int(entry.get("birth_month") or 0)
            is_today = (month, day) == (today.month, today.day)
            leap_fallback = (month, day) == (2, 29) and (today.month, today.day) == (2, 28) and not _is_leap(today.year)
            if not (is_today or leap_fallback):
                continue
            member = self.repo.get_member(entry.get("linked_member_id")) if entry.get("linked_member_id") else None
            if not member or not member.get("is_active") or not member.get("telegram_id"):
                continue
            text = self.greeting_text(str(member.get("full_name") or entry.get("full_name") or "hamkasb"))
            key = f"birthday:{today.year}:{entry['id']}:private"
            sent += int(self.send_once(key, "birthday_private", member["telegram_id"], text, member_id=member["id"]) == "sent")
        return sent

    # ----- fixed-date cron ---------------------------------------------
    def run(self, now: datetime | None = None) -> dict[str, Any]:
        local_now = now.astimezone(self.timezone) if now else datetime.now(self.timezone)
        today = local_now.date()
        result: dict[str, Any] = {
            "mode": self.mode(), "collections": 0, "sent": 0, "skipped": 0,
            "failed": 0, "uncertain": 0, "greetings": 0,
        }
        if result["mode"] != MODE_ACTIVE:
            # REGISTRATION_MODE: no money reminders, no greetings.
            return result
        period = self.period_for_today(today)
        is_information_day = today.day == 1
        if not is_information_day and period is None:
            return result
        if not self.repo.get_setting("automation_enabled", False):
            return result
        kind = "monthly-info" if is_information_day else f"payment-{period}"
        run_key = f"{kind}:{today.year}-{today.month:02d}"
        if not self.repo.claim_cron_run(run_key, today.isoformat()):
            result["duplicate"] = True
            return result
        try:
            if is_information_day:
                stats = self.send_monthly_information(today)
            else:
                collection = self.ensure_period_collection(today, period)
                stats = self.send_period_reminders(collection, today, int(period))
                result["collections"] = int(collection is not None)
            for key in ("sent", "skipped", "failed", "uncertain"):
                result[key] += stats[key]
            self.repo.finish_cron_run(
                run_key, result["failed"] == 0, result,
                "Telegram yuborish xatosi" if result["failed"] else None,
            )
            return result
        except Exception as exc:
            self.repo.finish_cron_run(run_key, False, result, type(exc).__name__)
            raise


def _is_leap(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
