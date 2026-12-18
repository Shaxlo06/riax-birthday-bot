from __future__ import annotations

import html
import logging
import re
from datetime import date, datetime
from typing import Any

from .billing import normalize_name
from .database import DatabaseError
from .dates import MONTHS, PERIOD_MONTHS, parse_date, period_start_year, valid_birthday_input
from .formatting import NO_BIRTHDAYS, month_birthdays, month_icon, numbered
from .keyboards import home_row, inline, main_menu, registration_choice
from .ledger import Ledger
from .reminders import ReminderEngine
from .telegram import TelegramError


logger = logging.getLogger(__name__)

MESSAGE_LIMIT = 4000  # Telegram allows 4096 characters per message.

USER_COMMANDS = [
    {"command": "start", "description": "🌸 Asosiy menyu"},
    {"command": "birthdays", "description": "🎂 Shu oydagi tug‘ilgan kunlar"},
    {"command": "calendar", "description": "🗓 Barcha tug‘ilgan kunlar"},
    {"command": "status", "description": "💳 Mening to‘lovlarim"},
    {"command": "history", "description": "📊 To‘lovlar tarixi"},
]
ADMIN_COMMAND = {"command": "admin", "description": "⚙️ Admin panel"}
COMMANDS_VERSION = "v4"

ADMIN_PREFIXES = ("admin:", "adm:", "member:", "payment:", "collection:", "settings:")

PENDING_WAITING = (
    "⏳ Ma’lumotlaringiz administrator tasdig‘ini kutmoqda.\n\n"
    "🔔 Tasdiqlangandan so‘ng sizga xabar yuboramiz.\n\n"
    "💐 Tashakkur!"
)
NOT_LINKED = "ℹ️ Siz hali xodimlar ro‘yxatiga bog‘lanmagansiz. Iltimos, administratorga murojaat qiling."


def member_approved(member: dict[str, Any] | None) -> bool:
    return bool(member and member.get("is_active") and member.get("approval_status") in (None, "approved"))


def split_message(text: str) -> list[str]:
    """Split on line breaks; every HTML tag in this bot opens and closes on one line."""
    parts, current = [], ""
    for line in text.split("\n"):
        if current and len(current) + len(line) + 1 > MESSAGE_LIMIT:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    return [part for part in (*parts, current) if part.strip()]


class BotService:
    def __init__(self, settings: Any, repository: Any, telegram: Any) -> None:
        from .admin import AdminController

        self.settings = settings
        self.repo = repository
        self.telegram = telegram
        self.reminders = ReminderEngine(repository, telegram, settings.timezone)
        self.admin = AdminController(self)

    # ------------------------------------------------------------------
    # basics
    # ------------------------------------------------------------------
    def today(self) -> date:
        return datetime.now(self.settings.timezone).date()

    def ledger(self) -> Ledger:
        return Ledger(self.repo, self.today())

    def is_admin(self, telegram_id: int) -> bool:
        return telegram_id == self.settings.admin_id

    def send(self, chat_id: int, text: str, keyboard: dict[str, Any] | None = None) -> None:
        parts = split_message(text)
        for part in parts[:-1]:
            self.telegram.send_message(chat_id, part)
        self.telegram.send_message(chat_id, parts[-1], keyboard)

    def has_access(self, telegram_id: int, member: dict[str, Any] | None) -> bool:
        return self.is_admin(telegram_id) or member_approved(member)

    def sync_commands(self) -> None:
        if self.repo.get_setting("telegram_commands_state") == COMMANDS_VERSION:
            return
        for language in (None, "uz"):
            self.telegram.set_commands(USER_COMMANDS, language_code=language)
            try:
                self.telegram.set_commands(
                    [*USER_COMMANDS, ADMIN_COMMAND],
                    scope={"type": "chat", "chat_id": self.settings.admin_id},
                    language_code=language,
                )
            except TelegramError:
                logger.warning("Administrator command scope could not be set yet")
        self.repo.set_setting("telegram_commands_state", COMMANDS_VERSION)

    # ------------------------------------------------------------------
    # /start and registration
    # ------------------------------------------------------------------
    def welcome(self, chat_id: int, telegram_id: int) -> None:
        self.send(chat_id, "🌸 Assalomu alaykum!\n\n👇 Kerakli bo‘limni tanlang:", main_menu(self.is_admin(telegram_id)))

    def start(self, chat_id: int, telegram_id: int) -> None:
        member = self.repo.get_member_by_telegram(telegram_id)
        if member_approved(member):
            self.welcome(chat_id, telegram_id)
            return
        status = (member or {}).get("approval_status")
        if status == "pending" and not self.is_admin(telegram_id):
            self.send(chat_id, PENDING_WAITING)
            return
        if status == "deactivated" and not self.is_admin(telegram_id):
            self.send(chat_id, "🔒 Ishtirokingiz administrator tomonidan to‘xtatilgan. Savollar bo‘lsa, administratorga murojaat qiling.")
            return
        self.send(
            chat_id,
            "🎂 <b>RIAX Birthday</b> 🌹💐\n\n"
            "🌸 Assalomu alaykum!\n\nBotimizga xush kelibsiz!\n\n"
            "🎁 Siz tug‘ilgan kun uchun pul yig‘ishda ishtirok etasizmi?",
            registration_choice(),
        )

    def _registration_callback(self, chat_id: int, telegram_id: int, action: str) -> None:
        member = self.repo.get_member_by_telegram(telegram_id)
        if action in ("yes", "edit", "confirm"):
            closed = member and member.get("approval_status") in ("pending", "deactivated") and not self.is_admin(telegram_id)
            if member_approved(member) or closed:
                self.repo.clear_state(telegram_id)
                self.start(chat_id, telegram_id)
                return
        if action == "no":
            self.repo.clear_state(telegram_id)
            self.send(
                chat_id,
                "🌷 Ushbu bot Raqamli iqtisodiyot va axborot xavfsizligi kafedrasining ayol xodimlari "
                "tug‘ilgan kunlari uchun pul yig‘ishga mo‘ljallangan.\n\n💐 E’tiboringiz uchun tashakkur!",
            )
        elif action in ("yes", "edit"):
            self.repo.set_state(telegram_id, "registration_name")
            self.send(chat_id, "👤 Ismingiz va familiyangizni kiriting.")
        elif action == "confirm":
            state = self.repo.get_state(telegram_id) or {}
            if state.get("state") != "registration_confirm":
                self.send(chat_id, "❌ Tasdiqlanadigan ma’lumot topilmadi. /start ni qayta yuboring.")
            else:
                self.submit_registration(chat_id, telegram_id, state)

    def _registration_name(self, chat_id: int, telegram_id: int, text: str) -> None:
        name = re.sub(r"\s+", " ", text).strip()
        if not 3 <= len(name) <= 100 or any(char.isdigit() for char in name) or len(normalize_name(name)) < 3:
            self.send(chat_id, "❌ Ism va familiyani to‘liq, raqamlarsiz kiriting.\n\nMasalan: Madina Karimova")
            return
        self.repo.set_state(telegram_id, "registration_birthday", {"full_name": name})
        self.send(chat_id, "🎂 Tug‘ilgan kuningiz, oyingiz va yilingizni kiriting.\n\nMasalan: 15.05.1995")

    def _registration_birthday(self, chat_id: int, telegram_id: int, state: dict[str, Any], text: str) -> None:
        birthday = valid_birthday_input(text, self.today())
        if not birthday:
            self.send(
                chat_id,
                "❌ Sana noto‘g‘ri kiritildi. Iltimos, kun, oy va yilni DD.MM.YYYY formatida qayta kiriting.\n\nMasalan: 15.05.1995",
            )
            return
        full_name = str((state.get("data") or {}).get("full_name", "")).strip()
        self.repo.set_state(telegram_id, "registration_confirm", {"full_name": full_name, "birthday": birthday.isoformat()})
        self.send(
            chat_id,
            "🌸 <b>Ma’lumotlaringizni tekshiring!</b>\n\n"
            f"👤 Ism-familiya: {html.escape(full_name)}\n\n"
            f"🎂 Tug‘ilgan sana: {birthday:%d.%m.%Y}",
            inline([[("✅ Tasdiqlash", "register:confirm"), ("✏️ Tahrirlash", "register:edit")]]),
        )

    def submit_registration(self, chat_id: int, telegram_id: int, state: dict[str, Any]) -> None:
        values = state.get("data") or {}
        full_name = str(values.get("full_name", "")).strip()
        birthday = parse_date(values.get("birthday"))
        if not full_name or not birthday:
            self.repo.clear_state(telegram_id)
            self.send(chat_id, "❌ Ma’lumotlar to‘liq emas. /start ni qayta yuboring.")
            return
        existing = self.repo.get_member_by_telegram(telegram_id)
        if existing:
            record = {
                "full_name": full_name, "birthday": birthday.isoformat(), "is_active": False,
                "approval_status": "pending", "requested_at": datetime.now(self.settings.timezone).isoformat(),
            }
            member = self.repo.update_member(existing["id"], record) or {**existing, **record}
        else:
            member = self.repo.create_pending_member(telegram_id, full_name, birthday.isoformat())
        self.repo.clear_state(telegram_id)
        # Nobody is linked to an employee here: only the administrator can do that.
        if not self.is_admin(telegram_id):
            self.send(chat_id, "✅ Ma’lumotlaringiz muvaffaqiyatli qabul qilindi!\n\n⏳ Administrator tasdig‘i kutilmoqda.\n\n💐 Tashakkur!")
        self.admin.show_request(self.settings.admin_id, member)

    def access_denied(self, chat_id: int, member: dict[str, Any] | None) -> None:
        if member and member.get("approval_status") == "pending":
            self.send(chat_id, PENDING_WAITING)
        else:
            self.send(chat_id, "🔒 Bu bo‘lim faqat tasdiqlangan ishtirokchilar uchun ochiq.\nRo‘yxatdan o‘tish uchun /start buyrug‘ini yuboring.")

    # ------------------------------------------------------------------
    # birthdays
    # ------------------------------------------------------------------
    def birthdays(self, chat_id: int) -> None:
        month = self.today().month
        employees = self.ledger().month_employees(month)
        self.send(chat_id, month_birthdays(month, employees) if employees else NO_BIRTHDAYS, inline(home_row()))

    def calendar(self, chat_id: int) -> None:
        ledger = self.ledger()
        blocks = []
        for month in PERIOD_MONTHS:
            employees = ledger.month_employees(month)
            blocks.append(f"{month_icon(month)} <b>{MONTHS[month - 1].upper()} — {len(employees)} ta</b>")
            if employees:
                blocks.append(numbered([(row, None) for row in employees]))
        blocks.append(f"👥 Jami: {len(ledger.employees())} nafar ishtirokchi.")
        self.send(chat_id, "\n\n".join(blocks), inline(home_row()))

    # ------------------------------------------------------------------
    # personal payments
    # ------------------------------------------------------------------
    @staticmethod
    def _personal_list(pairs: list[tuple[dict[str, Any], str]]) -> str:
        return numbered([(event["owner"], status) for event, status in pairs])

    def payments(self, chat_id: int, member: dict[str, Any] | None) -> None:
        ledger = self.ledger()
        employee = ledger.employee_of(member)
        today = self.today()
        pairs = ledger.personal_month(employee, today.year, today.month) if employee else []
        if not employee:
            text = NOT_LINKED
        elif pairs:
            text = f"💳 <b>{MONTHS[today.month - 1].upper()}</b>\n\n{self._personal_list(pairs)}"
        else:
            text = NO_BIRTHDAYS
        self.send(chat_id, text, inline(home_row()))

    def history(self, chat_id: int, member: dict[str, Any] | None) -> None:
        """September up to the current month; later prepayments stay hidden."""
        ledger = self.ledger()
        employee = ledger.employee_of(member)
        if not employee:
            self.send(chat_id, NOT_LINKED, inline(home_row()))
            return
        today = self.today()
        start = period_start_year(today)
        blocks = ["📊 <b>TO‘LOVLAR TARIXI</b>"]
        for month in PERIOD_MONTHS:
            pairs = ledger.personal_month(employee, start if month >= 9 else start + 1, month)
            if pairs:
                blocks.append(f"{month_icon(month)} <b>{MONTHS[month - 1].upper()}</b>")
                blocks.append(self._personal_list(pairs))
            if month == today.month:
                break
        if len(blocks) == 1:
            blocks.append(NO_BIRTHDAYS)
        self.send(chat_id, "\n\n".join(blocks), inline(home_row()))

    # ------------------------------------------------------------------
    # update dispatch
    # ------------------------------------------------------------------
    def _handle_callback(self, callback: dict[str, Any]) -> None:
        try:
            self.telegram.answer_callback(str(callback.get("id", "")))
        except Exception:
            logger.warning("Callback acknowledgement failed")
        data = str(callback.get("data", ""))
        telegram_id = int(callback["from"]["id"])
        source = callback["message"]
        chat_id = int(source["chat"]["id"])
        if len(data) > 64 or not re.fullmatch(r"[A-Za-z0-9:_-]+", data):
            self.send(chat_id, "❌ Noto‘g‘ri tugma ma’lumoti.")
            return
        if data.startswith("register:"):
            self._registration_callback(chat_id, telegram_id, data.split(":", 1)[1])
            return
        if data.startswith(ADMIN_PREFIXES):
            if not self.is_admin(telegram_id):
                self.send(chat_id, "⛔ Administrator ruxsati talab qilinadi.")
                return
            self.repo.clear_state(telegram_id)  # Any button cancels an unfinished text input.
            self.admin.handle_callback(chat_id, telegram_id, data, source.get("message_id"))
            return
        member = self.repo.get_member_by_telegram(telegram_id)
        if not self.has_access(telegram_id, member):
            self.access_denied(chat_id, member)
        elif data == "menu:birthdays":
            self.birthdays(chat_id)
        # The extra names belong to buttons of messages sent by older versions.
        elif data.startswith(("menu:calendar", "calendar:")):
            self.calendar(chat_id)
        elif data.startswith(("menu:payment", "menu:status")):
            self.payments(chat_id, member)
        elif data.startswith(("menu:history", "history:", "hist:")):
            self.history(chat_id, member)
        else:
            self.welcome(chat_id, telegram_id)

    def _handle_message(self, message: dict[str, Any]) -> None:
        telegram_id = int(message["from"]["id"])
        chat_id = int(message["chat"]["id"])
        text = str(message.get("text", "")).strip()
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        if command == "/start":
            try:
                self.repo.clear_state(telegram_id)
            except DatabaseError:
                logger.warning("Could not clear conversation state for /start")
            self.start(chat_id, telegram_id)
            return
        state: dict[str, Any] = {}
        if command:
            self.repo.clear_state(telegram_id)  # Any command cancels an unfinished dialogue.
        else:
            state = self.repo.get_state(telegram_id) or {}
        name = str(state.get("state", ""))
        if name == "registration_name":
            self._registration_name(chat_id, telegram_id, text)
            return
        if name == "registration_birthday":
            self._registration_birthday(chat_id, telegram_id, state, text)
            return
        if name == "registration_confirm":
            self.send(chat_id, "ℹ️ Ma’lumotni tasdiqlash yoki tahrirlash tugmasini bosing.")
            return
        if self.is_admin(telegram_id):
            if name.startswith("admin_"):
                self.admin.handle_state(chat_id, telegram_id, state, text)
                return
            if command == "/admin":
                self.admin.panel(chat_id)
                return
        member = self.repo.get_member_by_telegram(telegram_id)
        if not self.has_access(telegram_id, member):
            self.access_denied(chat_id, member)
        elif command == "/birthdays":
            self.birthdays(chat_id)
        elif command == "/calendar":
            self.calendar(chat_id)
        elif command in ("/status", "/payment"):
            self.payments(chat_id, member)
        elif command == "/history":
            self.history(chat_id, member)
        else:
            self.welcome(chat_id, telegram_id)

    def process_update(self, update: dict[str, Any]) -> None:
        if not isinstance(update, dict):
            return
        update_id = update.get("update_id")
        if isinstance(update_id, bool) or not isinstance(update_id, int):
            return
        message = update.get("message")
        callback = update.get("callback_query")
        if message is not None and not self._valid_message(message):
            return
        if callback is not None and not self._valid_callback(callback):
            return
        chat = (message or (callback or {}).get("message") or {}).get("chat") or {}
        if chat.get("type") not in (None, "private"):
            return  # Private chats only: never act inside groups.
        if not self.repo.claim_update(update_id):
            return
        try:
            if callback:
                self._handle_callback(callback)
            elif message:
                self._handle_message(message)
        except Exception:
            try:
                self.repo.release_update(update_id)
            except Exception:
                logger.exception("Failed to release unsuccessful Telegram update %s", update_id)
            raise

    @staticmethod
    def _valid_message(message: Any) -> bool:
        if not isinstance(message, dict):
            return False
        user = message.get("from")
        chat = message.get("chat")
        return bool(
            isinstance(user, dict)
            and isinstance(chat, dict)
            and isinstance(user.get("id"), int)
            and not isinstance(user.get("id"), bool)
            and isinstance(chat.get("id"), int)
            and not isinstance(chat.get("id"), bool)
        )

    @staticmethod
    def _valid_callback(callback: Any) -> bool:
        if not isinstance(callback, dict):
            return False
        user = callback.get("from")
        message = callback.get("message")
        chat = message.get("chat") if isinstance(message, dict) else None
        return bool(
            isinstance(callback.get("id"), str)
            and isinstance(callback.get("data"), str)
            and isinstance(user, dict)
            and isinstance(user.get("id"), int)
            and not isinstance(user.get("id"), bool)
            and isinstance(chat, dict)
            and isinstance(chat.get("id"), int)
            and not isinstance(chat.get("id"), bool)
        )
