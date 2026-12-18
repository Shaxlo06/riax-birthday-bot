from __future__ import annotations

import html
import logging
import re
from datetime import date, datetime
from typing import Any

from .billing import integer_amount, normalize_name
from .database import DatabaseError
from .dates import MONTH_ICONS, MONTHS, day_month, money, next_occurrence, parse_date, shift_month, valid_birthday_input
from .keyboards import inline, main_menu, navigation, registration_choice
from .ledger import STATUS_ICONS, STATUS_NAMES, Ledger, status_label
from .reminders import MODE_ACTIVE, MODE_REGISTRATION, ReminderEngine, format_date
from .telegram import TelegramError


logger = logging.getLogger(__name__)

DEFAULT_PLANNED_PARTICIPANTS = 25
SEPARATOR = "━━━━━━━━━━━━━━"
PERIOD_NAMES = {1: "Birinchi", 2: "Ikkinchi"}

REGISTRATION_COMMANDS = [{"command": "start", "description": "🌸 Botni ishga tushirish"}]
ACTIVE_COMMANDS = [
    {"command": "start", "description": "🏠 Asosiy menyu"},
    {"command": "birthdays", "description": "🎂 Tug‘ilgan kunlar"},
    {"command": "payment", "description": "💳 To‘lovlar"},
    {"command": "status", "description": "💳 Mening to‘lovlarim"},
    {"command": "history", "description": "📊 To‘lovlar tarixi"},
    {"command": "calendar", "description": "📅 Barcha tug‘ilgan kunlar"},
    {"command": "profile", "description": "👤 Mening profilim"},
]
ADMIN_COMMAND = {"command": "admin", "description": "⚙️ Administrator paneli"}
COMMANDS_VERSION = "v3"

ADMIN_PREFIXES = ("admin:", "adm:", "member:", "payment:", "collection:", "settings:")

REGISTRATION_IN_PROGRESS = (
    "🌷 Hozirda barcha ishtirokchilarni ro‘yxatdan o‘tkazish jarayoni davom etmoqda.\n\n"
    "🔔 Botning barcha imkoniyatlari faollashtirilganda sizga xabar yuboramiz.\n\n"
    "💐 Tashakkur!"
)
APPROVED_WAITING = (
    "🌸 <b>Ma’lumotlaringiz tasdiqlandi!</b>\n\n"
    "Barcha ishtirokchilar ro‘yxatdan o‘tgach, botning barcha imkoniyatlari faollashtiriladi.\n\n"
    "💐 Tashakkur!"
)
PENDING_WAITING = (
    "⏳ Ma’lumotlaringiz administrator tasdig‘ini kutmoqda.\n\n"
    "🔔 Tasdiqlangandan so‘ng sizga xabar yuboramiz.\n\n"
    "💐 Tashakkur!"
)


def member_approved(member: dict[str, Any] | None) -> bool:
    return bool(member and member.get("is_active") and member.get("approval_status") in (None, "approved"))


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

    def _payment_breakdown(self, member: dict[str, Any], collection: dict[str, Any]):
        """Compatibility helper retained for existing integrations/tests."""
        view = self.ledger().breakdown(member, collection)
        statuses = {
            str(row["id"]): ("approved" if status == "paid" else status)
            for row, status, _ in view["items"]
        }
        return statuses, view["approved"], view["pending"], view["rejected"]

    def is_admin(self, telegram_id: int) -> bool:
        return telegram_id == self.settings.admin_id

    _is_admin = is_admin

    def mode(self) -> str:
        return self.reminders.mode()

    def member_by_telegram(self, telegram_id: int) -> dict[str, Any] | None:
        return self.repo.get_member_by_telegram(telegram_id)

    _member = member_by_telegram

    def send(self, chat_id: int, text: str, keyboard: dict[str, Any] | None = None) -> None:
        self.telegram.send_message(chat_id, text, keyboard)

    _send = send

    def planned_participants(self) -> int:
        value = integer_amount(self.repo.get_setting("planned_participants", DEFAULT_PLANNED_PARTICIPANTS), DEFAULT_PLANNED_PARTICIPANTS)
        return value if 1 <= value <= 500 else DEFAULT_PLANNED_PARTICIPANTS

    def has_access(self, telegram_id: int, member: dict[str, Any] | None) -> bool:
        """Full features: the administrator always; others only in ACTIVE_MODE when approved."""
        if self.is_admin(telegram_id):
            return True
        return self.mode() == MODE_ACTIVE and member_approved(member)

    # ------------------------------------------------------------------
    # Telegram command menus (setMyCommands + scopes)
    # ------------------------------------------------------------------
    def sync_commands(self, force: bool = False) -> None:
        if not hasattr(self.telegram, "set_commands"):
            return
        mode = self.mode()
        marker = f"{COMMANDS_VERSION}:{mode}"
        if not force and self.repo.get_setting("telegram_commands_state") == marker:
            return
        user_commands = ACTIVE_COMMANDS if mode == MODE_ACTIVE else REGISTRATION_COMMANDS
        admin_commands = ACTIVE_COMMANDS + [ADMIN_COMMAND]
        for language in (None, "uz"):
            self.telegram.set_commands(user_commands, language_code=language)
        for language in (None, "uz"):
            try:
                self.telegram.set_commands(
                    admin_commands, scope={"type": "chat", "chat_id": self.settings.admin_id}, language_code=language
                )
            except TelegramError:
                logger.warning("Administrator command scope could not be set yet")
        self.repo.set_setting("telegram_commands_state", marker)

    # ------------------------------------------------------------------
    # /start and registration
    # ------------------------------------------------------------------
    def welcome(self, chat_id: int, telegram_id: int, member: dict[str, Any] | None) -> None:
        admin = self.is_admin(telegram_id)
        lines = ["🎂 <b>RIAX Birthday</b> 🌹💐\n", "🌸 Assalomu alaykum, aziz hamkasb!\n"]
        if admin and self.mode() != MODE_ACTIVE:
            lines.append("🛠 Rejim: <b>Ro‘yxatdan o‘tish</b> (REGISTRATION_MODE). Xodimlar uchun faqat /start ochiq; siz barcha bo‘limlarni sinab ko‘rishingiz mumkin.\n")
        if admin and not member:
            lines.append("ℹ️ Siz hali ishtirokchi sifatida ro‘yxatdan o‘tmagansiz. /start → ✅ Ha orqali ro‘yxatdan o‘ting.\n")
        lines.append("Kerakli bo‘limni tanlang 👇")
        self.send(chat_id, "\n".join(lines), main_menu(admin))

    _welcome = welcome

    def start(self, chat_id: int, user: dict[str, Any]) -> None:
        telegram_id = int(user["id"])
        member = self.member_by_telegram(telegram_id)
        admin = self.is_admin(telegram_id)
        if member_approved(member):
            if self.has_access(telegram_id, member):
                self.welcome(chat_id, telegram_id, member)
            else:
                self.send(chat_id, APPROVED_WAITING)
            return
        if member and member.get("approval_status") == "pending" and not admin:
            self.send(chat_id, PENDING_WAITING)
            return
        if member and member.get("approval_status") == "deactivated" and not admin:
            self.send(chat_id, "🔒 Ishtirokingiz administrator tomonidan to‘xtatilgan. Savollar bo‘lsa, administratorga murojaat qiling.")
            return
        text = (
            "🎂 <b>RIAX Birthday</b> 🌹💐\n\n"
            "🌸 Assalomu alaykum!\n\nBotimizga xush kelibsiz!\n\n"
            "🎁 Siz tug‘ilgan kun uchun pul yig‘ishda ishtirok etasizmi?"
        )
        if admin:
            text += "\n\n⚙️ Administrator paneli: /admin"
        self.send(chat_id, text, registration_choice())

    _start = start

    def _registration_callback(self, chat_id: int, telegram_id: int, action: str) -> None:
        member = self.member_by_telegram(telegram_id)
        if action in ("yes", "edit", "confirm") and member_approved(member):
            self.repo.clear_state(telegram_id)
            self.start(chat_id, {"id": telegram_id})
            return
        if action in ("yes", "edit", "confirm") and member and member.get("approval_status") == "pending" and not self.is_admin(telegram_id):
            self.repo.clear_state(telegram_id)
            self.send(chat_id, PENDING_WAITING)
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
        admin = self.is_admin(telegram_id)
        existing = self.member_by_telegram(telegram_id)
        record = {
            "full_name": full_name,
            "birthday": birthday.isoformat(),
            "requested_at": datetime.now(self.settings.timezone).isoformat(),
        }
        if admin:
            # The administrator is a participant too: approved automatically, never duplicated.
            record.update({"is_active": True, "approval_status": "approved", "is_admin": True})
            if existing:
                member = self.repo.update_member(existing["id"], record) or {**existing, **record}
            else:
                member, _ = self.repo.request_registration(telegram_id, full_name, birthday.isoformat())
                member = self.repo.update_member(member["id"], record) or {**member, **record}
            self.repo.sync_member_birthday(member)
            self.repo.clear_state(telegram_id)
            stats = self.admin.registration_stats()
            self.send(
                chat_id,
                "✅ Ma’lumotlaringiz muvaffaqiyatli qabul qilindi!\n\n"
                "👑 Siz administrator sifatida avtomatik tasdiqlandingiz va ishtirokchilar ro‘yxatiga qo‘shildingiz.\n\n"
                f"✅ Tasdiqlanganlar: {stats['approved']}/{stats['planned']}",
                main_menu(True),
            )
            return
        if existing:
            record.update({"is_active": False, "approval_status": "pending"})
            member = self.repo.update_member(existing["id"], record) or {**existing, **record}
            match_status = "updated"
        else:
            member, match_status = self.repo.request_registration(telegram_id, full_name, birthday.isoformat())
        self.repo.clear_state(telegram_id)
        if self.mode() == MODE_ACTIVE:
            self.send(chat_id, "✅ Ma’lumotlaringiz muvaffaqiyatli qabul qilindi!\n\n⏳ Administrator tasdig‘i kutilmoqda.\n\n💐 Tashakkur!")
        else:
            self.send(chat_id, "✅ Ma’lumotlaringiz muvaffaqiyatli qabul qilindi!\n\n" + REGISTRATION_IN_PROGRESS)
        self.admin.notify_new_participant(member, birthday, match_status)

    _submit_registration = submit_registration

    def access_denied(self, chat_id: int, member: dict[str, Any] | None) -> None:
        if member_approved(member):
            self.send(chat_id, APPROVED_WAITING)
        elif member and member.get("approval_status") == "pending":
            self.send(chat_id, PENDING_WAITING)
        elif self.mode() != MODE_ACTIVE:
            self.send(chat_id, "🌷 Hozirda ro‘yxatdan o‘tish jarayoni davom etmoqda.\n\nHozircha faqat /start buyrug‘i ishlaydi.")
        else:
            self.send(chat_id, "🔒 Bu bo‘lim faqat tasdiqlangan ishtirokchilar uchun ochiq.\nRo‘yxatdan o‘tish uchun /start buyrug‘ini yuboring.")

    # ------------------------------------------------------------------
    # birthdays & calendar
    # ------------------------------------------------------------------
    def birthdays(self, chat_id: int) -> None:
        today = self.today()
        ledger = self.ledger()
        entries = ledger.active_entries()
        month_name = MONTHS[today.month - 1]
        lines = [f"🎂 <b>{month_name.upper()} OYIDAGI TUG‘ILGAN KUNLAR</b> 🎂"]
        stub = {"id": "__viewer__"}
        total = 0
        for period in (1, 2):
            view = ledger.period_view(stub, today.year, today.month, period)
            lines.append(f"\n🌷 <b>{PERIOD_NAMES[period]} davr</b> ({view['start']}–{view['end']}-{month_name.lower()})")
            if not view["items"]:
                lines.append("➖ Tug‘ilgan kun mavjud emas")
                continue
            lines.append("💐 Tug‘ilgan kun egalari:")
            lines.extend(f"🎂 {day_month(row['birth_day'], row['birth_month'])} — {html.escape(str(row['full_name']))}" for row, _, _ in view["items"])
            amount = view["unit"] * len(view["items"])
            total += amount
            lines.append(f"🎁 Soni: <b>{len(view['items'])} ta</b>")
            lines.append(f"💰 To‘lov miqdori: <b>{money(amount)} so‘m</b>")
            lines.append(f"🔔 Eslatma sanasi: {view['reminder_date']:%d.%m.%Y}")
        lines.append(f"\n💵 Oylik jami: <b>{money(total)} so‘m</b>")
        upcoming = sorted(
            ((next_occurrence(int(row["birth_day"]), int(row["birth_month"]), today), row) for row in entries),
            key=lambda item: (item[0], str(item[1].get("full_name", ""))),
        )
        if upcoming:
            when, _ = upcoming[0]
            names = [row for occurrence, row in upcoming if occurrence == when]
            days = (when - today).days
            left = "🎉 bugun!" if days == 0 else f"{days} kun qoldi"
            people = ", ".join(html.escape(str(row["full_name"])) for row in names)
            lines.append(f"\n⏳ <b>Eng yaqin tug‘ilgan kun:</b> {day_month(when.day, when.month)} — {people} ({left})")
        else:
            lines.append("\nℹ️ Tug‘ilgan kunlar jadvali hali shakllanmagan.")
        self.send(chat_id, "\n".join(lines), inline(navigation()))

    _birthdays = birthdays

    def calendar_menu(self, chat_id: int) -> None:
        counts = {month: 0 for month in range(1, 13)}
        for row in self.repo.list_birthday_entries():
            month = int(row.get("birth_month") or 0)
            if month in counts:
                counts[month] += 1
        buttons = [(f"{MONTH_ICONS[index]} {MONTHS[index]} · {counts[index + 1]} ta", f"calendar:{index + 1}") for index in range(12)]
        rows = [buttons[index:index + 2] for index in range(0, 12, 2)]
        rows.extend(navigation())
        self.send(chat_id, f"📅 <b>TUG‘ILGAN KUNLAR RO‘YXATI</b>\n\n🎂 Jami: {sum(counts.values())} ta\n\nOyni tanlang:", inline(rows))

    _calendar_menu = calendar_menu

    def calendar_month(self, chat_id: int, month: int) -> None:
        entries = sorted(
            [row for row in self.repo.list_birthday_entries() if int(row.get("birth_month") or 0) == month],
            key=lambda row: (int(row.get("birth_day") or 0), str(row.get("full_name") or "")),
        )
        lines = [f"{MONTH_ICONS[month - 1]} <b>{MONTHS[month - 1].upper()}</b>"]
        if not entries:
            lines.append("\n🌸 Ushbu oyda tug‘ilgan kunlar mavjud emas!")
        else:
            lines.append(f"\n🎁 Tug‘ilgan kunlar: {len(entries)} ta\n")
            lines.extend(
                f"🎂 {index}. {html.escape(str(row['full_name']))} ({day_month(row['birth_day'], month)})"
                for index, row in enumerate(entries, 1)
            )
        self.send(chat_id, "\n".join(lines), inline(navigation("menu:calendar")))

    _calendar_month = calendar_month

    def profile(self, chat_id: int, telegram_id: int, member: dict[str, Any] | None) -> None:
        if not member:
            self.send(chat_id, "ℹ️ Siz hali ishtirokchi sifatida ro‘yxatdan o‘tmagansiz. /start orqali ro‘yxatdan o‘ting.", inline(navigation()))
            return
        birthday = parse_date(member.get("birthday"))
        role = "👑 Administrator va ishtirokchi" if self.is_admin(telegram_id) else "🌸 Ishtirokchi"
        status = "✅ Faol" if member_approved(member) else "⏳ Tasdiqlash kutilmoqda"
        self.send(
            chat_id,
            "👤 <b>MENING MA’LUMOTLARIM</b>\n\n"
            f"👤 Ism-familiya: {html.escape(str(member.get('full_name', '—')))}\n"
            f"🎂 Tug‘ilgan sana: {birthday.strftime('%d.%m.%Y') if birthday else '—'}\n"
            f"🏷 Maqom: {role}\n"
            f"📌 Holati: {status}\n\n"
            "✏️ Ma’lumotni o‘zgartirish uchun administratorga murojaat qiling.",
            inline(navigation()),
        )

    # ------------------------------------------------------------------
    # personal payment status
    # ------------------------------------------------------------------
    def status_text(self, member: dict[str, Any], year: int, month: int, ledger: Ledger, title: str = "MENING TO‘LOVLARIM") -> tuple[str, dict[str, Any]]:
        view = ledger.month_view(member, year, month)
        month_name = MONTHS[month - 1]
        lines = [
            f"💳 <b>{title}</b>\n",
            f"👤 {html.escape(str(member.get('full_name', '—')))}",
            f"📅 {month_name}, {year}-yil\n",
        ]
        for period in view["periods"]:
            number = period["period"]
            if period["status"] == "none":
                continue
            else:
                if period["legacy"]:
                    names = ", ".join(html.escape(str(row.get("full_name"))) for row, _, _ in period["items"]) or "—"
                    lines.append(f"{STATUS_ICONS[period['status']]} {names}")
                    lines.append(f"{money(period['expected'])} so‘m — {STATUS_NAMES[period['status']]}.")
                else:
                    for row, item_status, amount in period["items"]:
                        lines.append(f"{STATUS_ICONS[item_status]} {day_month(row['birth_day'], row['birth_month'])} — {html.escape(str(row['full_name']))}")
                        lines.append(f"{money(amount)} so‘m — {STATUS_NAMES[item_status]}.")
                if not period["started"] and period["status"] != "exempt":
                    lines.append(f"🕒 Yig‘im {period['reminder_date']:%d.%m.%Y} da boshlanadi.")
            lines.append("")
        lines.append(SEPARATOR)
        lines.extend(
            [
                f"💰 Jami: <b>{money(view['total'])} so‘m</b>",
                f"✅ To‘langan: {money(view['approved'])} so‘m",
                f"⏳ Tasdiqlanishi kutilmoqda: {money(view['pending'])} so‘m",
                f"❌ Qolgan: <b>{money(view['due'])} so‘m</b>",
            ]
        )
        if view["future"]:
            lines.append(f"🕒 Rejalashtirilgan (hali boshlanmagan): {money(view['future'])} so‘m")
        return "\n".join(lines), view

    def status(self, chat_id: int, member: dict[str, Any] | None, offset: int = 0) -> None:
        if not member:
            self.send(chat_id, "ℹ️ Shaxsiy to‘lov holati uchun avval ishtirokchi sifatida ro‘yxatdan o‘ting (/start).", inline(navigation()))
            return
        offset = max(-24, min(24, offset))
        today = self.today()
        year, month = shift_month(today.year, today.month, offset)
        text, view = self.status_text(member, year, month, self.ledger())
        rows: list[list[tuple[str, str]]] = []
        for period in view["periods"]:
            collection = period["collection"]
            if collection and collection.get("status") == "active" and period["due"] > 0:
                rows.append([(f"📎 Chek yuborish — {PERIOD_NAMES[period['period']].lower()} yig‘im", f"pay:receipt:{collection['id']}")])
        rows.append([("🔄 Yangilash", f"menu:status:{offset}")])
        rows.append([("◀️ Oldingi oy", f"menu:status:{offset - 1}"), ("▶️ Keyingi oy", f"menu:status:{offset + 1}")])
        rows.append([("🏠 Asosiy menyu", "menu:home")])
        self.send(chat_id, text, inline(rows))

    _status = status

    # ------------------------------------------------------------------
    # payments overview & history
    # ------------------------------------------------------------------
    def payment(self, chat_id: int, member: dict[str, Any] | None, collection_id: Any = None) -> None:
        if not member:
            self.send(chat_id, "ℹ️ To‘lovlar uchun avval ishtirokchi sifatida ro‘yxatdan o‘ting (/start).", inline(navigation()))
            return
        collections = [row for row in self.repo.list_collections("active") if not row.get("test_mode")]
        if collection_id is not None:
            collections = [row for row in collections if str(row.get("id")) == str(collection_id)]
        card = self.reminders.card()
        if not collections:
            self.send(
                chat_id,
                "💳 <b>TO‘LOVLAR</b>\n\n🌷 Hozirda faol yig‘im mavjud emas.\n\n"
                "🔔 To‘lov eslatmalari har oyning 15 va 28-sanalarida yuboriladi.",
                inline([[("📊 Mening to‘lov holatim", "menu:status:0")], *navigation()]),
            )
            return
        ledger = self.ledger()
        for collection in collections:
            view = ledger.breakdown(member, collection)
            names = ", ".join(html.escape(str(row.get("full_name") or "—")) for row, _, _ in view["items"]) or "—"
            text = (
                f"💳 <b>{html.escape(str(collection.get('title', 'Yig‘im')))}</b>\n\n"
                f"💐 Tug‘ilgan kun egalari: {names}\n"
                f"💰 Sizning to‘lovingiz: <b>{money(view['expected'])} so‘m</b>\n"
                f"✅ To‘langan: {money(view['approved'])} so‘m\n"
                f"⏳ Tasdiqlash kutilmoqda: {money(view['pending'])} so‘m\n"
                f"📅 To‘lov muddati: {format_date(collection.get('deadline'))}\n"
                f"💳 Karta: <code>{html.escape(str(card.get('number', '—')))}</code>\n"
                f"👤 Karta egasi: {html.escape(str(card.get('holder', '—')))}\n"
                f"📌 Holat: {status_label(view['status'])}\n\n"
                "❗️ To‘lovlar faqat karta orqali qabul qilinadi!"
            )
            keyboard = self.reminders.keyboard(collection)
            keyboard["inline_keyboard"].append([{"text": "🏠 Asosiy menyu", "callback_data": "menu:home"}])
            self.send(chat_id, text, keyboard)

    _payment = payment

    def history(self, chat_id: int, member: dict[str, Any] | None, year: int | None = None) -> None:
        if not member:
            self.send(chat_id, "ℹ️ To‘lovlar tarixi uchun avval ishtirokchi sifatida ro‘yxatdan o‘ting (/start).", inline(navigation()))
            return
        today = self.today()
        years = {2026, 2027, today.year}
        for collection in self.repo.list_collections():
            try:
                years.add(int(collection.get("collection_year")))
            except (TypeError, ValueError):
                pass
        years.update(range(2026, max(years) + 2))
        if year is None:
            rows = [[(f"{item}-yil", f"history:year:{item}")] for item in sorted(years)]
            rows.extend(navigation())
            self.send(
                chat_id,
                "📊 <b>TO‘LOVLAR TARIXI</b>\n\nYilni tanlang:",
                inline(rows),
            )
            return
        rows = [
            [(f"{MONTH_ICONS[index]} {MONTHS[index]}", f"history:month:{year}:{index + 1}")]
            for index in range(12)
        ]
        rows.extend(navigation("menu:history"))
        self.send(chat_id, f"📊 <b>TO‘LOVLAR TARIXI — {year}-YIL</b>\n\nOyni tanlang:", inline(rows))

    _history = history

    def history_month(self, chat_id: int, member: dict[str, Any], year: int, month: int) -> None:
        if not 2000 <= year <= 2100 or not 1 <= month <= 12:
            self.send(chat_id, "❌ Sana noto‘g‘ri.", inline(navigation("menu:history")))
            return
        ledger = self.ledger()
        ledger.preload_year(year)
        view = ledger.month_view(member, year, month)
        lines = [
            "📊 <b>TO‘LOVLAR TARIXI</b>\n",
            f"👤 {html.escape(str(member.get('full_name', '—')))}",
            f"📅 {MONTHS[month - 1]}, {year}-yil\n",
        ]
        shown = 0
        legacy_approved = 0
        for period in view["periods"]:
            for row, item_status, amount in period["items"]:
                shown += 1
                lines.append(
                    f"🎂 {html.escape(str(row.get('full_name', '—')))} "
                    f"({day_month(row.get('birth_day') or 1, month)})\n"
                    f"{STATUS_ICONS[item_status]} {STATUS_NAMES[item_status]} — {money(amount)} so‘m\n"
                )
        for payment in self.repo.list_payments(member_id=member["id"], status="approved"):
            paid_at = parse_date(payment.get("paid_at"))
            collection = self.repo.get_collection(payment.get("collection_id")) or {}
            if paid_at and (paid_at.year, paid_at.month) == (year, month) and not collection.get("collection_year"):
                shown += 1
                amount = integer_amount(payment.get("amount"))
                legacy_approved += amount
                lines.append(
                    f"🎂 {html.escape(str(collection.get('title', 'Qo‘lda kiritilgan to‘lov')))}\n"
                    f"✅ To‘langan — {money(amount)} so‘m\n"
                )
        if not shown:
            lines.append("Ushbu oy uchun to‘lov ma’lumoti mavjud emas.\n")
        lines.extend(
            [
                SEPARATOR,
                f"💰 Jami: {money(view['total'] + legacy_approved)} so‘m",
                f"✅ To‘langan: {money(view['approved'] + legacy_approved)} so‘m",
                f"❌ To‘lanmagan: {money(view['due'])} so‘m",
            ]
        )
        self.send(chat_id, "\n".join(lines), inline(navigation(f"history:year:{year}")))

    def card_info(self, chat_id: int) -> None:
        card = self.reminders.card()
        number = str(card.get("number") or "5614688706098539")
        digits = re.sub(r"\D", "", number)
        formatted = " ".join(digits[index:index + 4] for index in range(0, len(digits), 4))
        amount = self.ledger().unit_amount()
        keyboard = {
            "inline_keyboard": [
                [{"text": "📋 Karta raqamini nusxalash", "copy_text": {"text": digits}}],
                [{"text": "🔙 Orqaga", "callback_data": "menu:home"}],
            ]
        }
        self.send(
            chat_id,
            "💳 <b>TO‘LOV UCHUN KARTA</b>\n\n"
            f"<code>{formatted}</code>\n\n"
            f"💸 Har bir tug‘ilgan kun uchun: <b>{money(amount)} so‘m</b>\n\n"
            "❗️ To‘lovlar faqat karta orqali qabul qilinadi!",
            keyboard,
        )

    def _legacy_approved(self, member: dict[str, Any], year: int) -> int:
        total = 0
        for payment in self.repo.list_payments(member_id=member["id"], status="approved"):
            if not str(payment.get("paid_at") or "").startswith(str(year)):
                continue
            collection = self.repo.get_collection(payment.get("collection_id")) or {}
            if not collection.get("collection_year"):
                total += integer_amount(payment.get("amount"))
        return total

    # ------------------------------------------------------------------
    # receipts
    # ------------------------------------------------------------------
    def _active_collection(self, chat_id: int, collection_id: str) -> dict[str, Any] | None:
        collection = self.repo.get_collection(collection_id)
        if not collection or collection.get("status") != "active" or collection.get("test_mode"):
            self.send(chat_id, "❌ Yig‘im topilmadi yoki faol emas.", inline(navigation("menu:payment")))
            return None
        return collection

    def receipt_selection(self, chat_id: int, telegram_id: int, member: dict[str, Any], collection: dict[str, Any], selected: list[str] | None = None) -> None:
        view = self.ledger().breakdown(member, collection)
        if view["legacy"]:
            amount = max(0, view["expected"] - view["approved"] - view["pending"])
            if amount <= 0:
                self.send(chat_id, f"{status_label(view['status'])}\n\nUshbu yig‘im bo‘yicha yangi chek talab qilinmaydi.", inline(navigation("menu:payment")))
                return
            self.repo.set_state(telegram_id, "payment_receipt_confirm", {"collection_id": collection["id"], "birthday_ids": [], "amount": amount, "payment_scope": "collection"})
            self.send(
                chat_id,
                f"💰 To‘lov miqdori: <b>{money(amount)} so‘m</b>\n\nSummani tasdiqlaysizmi?",
                inline([[("✅ Tasdiqlash", f"pay:confirm:{collection['id']}:all")], [("⬅️ Orqaga", "menu:payment")]]),
            )
            return
        eligible = [row for row, status, _ in view["items"] if status in ("unpaid", "rejected")]
        if not eligible:
            pending = any(status == "pending" for _, status, _ in view["items"])
            text = "⏳ Chekingiz tasdiqlash jarayonida." if pending else "✅ Ushbu yig‘imdagi barcha to‘lovlaringiz tasdiqlangan."
            self.send(chat_id, text, inline(navigation("menu:status:0")))
            return
        eligible_ids = [str(row["id"]) for row in eligible]
        chosen = [value for value in (selected or []) if value in eligible_ids]
        self.repo.set_state(telegram_id, "payment_select", {"collection_id": collection["id"], "selected": chosen})
        unit = view["unit"]
        rows = [[(f"✅ Barchasi — {money(unit * len(eligible))} so‘m", f"pay:scope:{collection['id']}:all")]]
        for row in eligible:
            mark = "☑️" if str(row["id"]) in chosen else "⬜"
            rows.append([(f"{mark} {day_month(row['birth_day'], row['birth_month'])} — {str(row['full_name'])[:26]}", f"pay:tog:{collection['id']}:{row['id']}")])
        if chosen:
            rows.append([(f"➡️ Davom etish — {money(unit * len(chosen))} so‘m", f"pay:next:{collection['id']}")])
        rows.extend(navigation("menu:status:0"))
        self.send(
            chat_id,
            "📎 <b>CHEK YUBORISH</b>\n\n"
            f"📅 Yig‘im: {html.escape(str(collection.get('title', '—')))}\n\n"
            "Barcha tug‘ilgan kunlar uchun birgalikda to‘lovni yoki bitta/bir nechta tug‘ilgan kunni tanlang:",
            inline(rows),
        )

    _receipt_selection = receipt_selection

    def _confirm_amount(self, chat_id: int, telegram_id: int, member: dict[str, Any], collection: dict[str, Any], selected_ids: list[str], scope: str) -> None:
        view = self.ledger().breakdown(member, collection)
        eligible = {str(row["id"]): row for row, status, _ in view["items"] if status in ("unpaid", "rejected")}
        chosen = [value for value in selected_ids if value in eligible]
        if not chosen:
            self.send(chat_id, "✅ Tanlangan to‘lov avval tasdiqlangan, tasdiqlash jarayonida yoki topilmadi.", inline(navigation("menu:status:0")))
            return
        amount = view["unit"] * len(chosen)
        self.repo.set_state(
            telegram_id,
            "payment_receipt_confirm",
            {"collection_id": collection["id"], "birthday_ids": chosen, "amount": amount, "payment_scope": scope},
        )
        names = "\n".join(
            f"🎂 {day_month(eligible[value]['birth_day'], eligible[value]['birth_month'])} — {html.escape(str(eligible[value]['full_name']))}"
            for value in chosen
        )
        self.send(
            chat_id,
            f"🧾 <b>TO‘LOVNI TASDIQLASH</b>\n\n{names}\n\n💰 To‘lov summasi: <b>{money(amount)} so‘m</b>\n\nSummani tasdiqlaysizmi?",
            inline([[("✅ Tasdiqlash", f"pay:confirm:{collection['id']}:sel")], [("⬅️ Orqaga", f"pay:receipt:{collection['id']}")]]),
        )

    def handle_receipt(self, chat_id: int, message: dict[str, Any], member: dict[str, Any], state: dict[str, Any]) -> None:
        telegram_id = int(message["from"]["id"])
        photos = message.get("photo") or []
        document = message.get("document") or {}
        mime_type = str(document.get("mime_type") or "")
        if document and mime_type not in ("application/pdf", "image/jpeg", "image/png", "image/webp", "image/heic"):
            self.send(chat_id, "❌ Chek faqat rasm yoki PDF formatida qabul qilinadi.")
            return
        file_id = photos[-1].get("file_id") if photos else document.get("file_id")
        if not file_id:
            self.send(chat_id, "📎 Iltimos, to‘lov chekini rasm yoki PDF hujjat ko‘rinishida yuboring.\n\nBekor qilish: /start")
            return
        state_data = state.get("data") or {}
        collection = self.repo.get_collection(state_data.get("collection_id"))
        if not collection or collection.get("status") != "active":
            self.repo.clear_state(telegram_id)
            self.send(chat_id, "❌ Ushbu yig‘im faol emas.")
            return
        ledger = self.ledger()
        view = ledger.breakdown(member, collection)
        birthday_ids = [str(value) for value in (state_data.get("birthday_ids") or [])]
        if view["legacy"]:
            amount = integer_amount(state_data.get("amount"), 0)
        else:
            payable = {str(row["id"]) for row, status, _ in view["items"] if status in ("unpaid", "rejected")}
            birthday_ids = [value for value in birthday_ids if value in payable]
            if not birthday_ids:
                self.repo.clear_state(telegram_id)
                self.send(chat_id, "✅ Tanlangan tug‘ilgan kunlar uchun to‘lov allaqachon yuborilgan yoki tasdiqlangan.")
                return
            amount = view["unit"] * len(birthday_ids)
        payment = self.repo.save_receipt(
            member["id"],
            collection["id"],
            amount,
            file_id,
            birthday_ids=birthday_ids,
            payment_scope=str(state_data.get("payment_scope") or "collection"),
        )
        self.repo.clear_state(telegram_id)
        self.send(chat_id, "✅ To‘lov chekingiz qabul qilindi!\n\n⏳ Administrator tasdig‘i kutilmoqda.", inline([[("📊 Mening to‘lov holatim", "menu:status:0")]]))
        self.admin.notify_new_payment(payment, member, collection, chat_id, int(message["message_id"]), ledger)

    _handle_receipt = handle_receipt

    def _payment_callback_user(self, chat_id: int, telegram_id: int, member: dict[str, Any] | None, data: str) -> None:
        if not member or not member_approved(member):
            self.send(chat_id, "ℹ️ To‘lov uchun avval ishtirokchi sifatida ro‘yxatdan o‘ting va tasdiqlaning.")
            return
        parts = data.split(":")
        action = parts[1] if len(parts) > 1 else ""
        collection_id = parts[2] if len(parts) > 2 else ""
        if action == "view":
            self.payment(chat_id, member, collection_id)
            return
        collection = self._active_collection(chat_id, collection_id)
        if not collection:
            return
        if action == "receipt":
            self.receipt_selection(chat_id, telegram_id, member, collection)
        elif action == "tog" and len(parts) == 4:
            state = self.repo.get_state(telegram_id) or {}
            data_state = state.get("data") or {}
            selected = [str(value) for value in data_state.get("selected", [])] if state.get("state") == "payment_select" and str(data_state.get("collection_id")) == collection_id else []
            target = parts[3]
            selected = [value for value in selected if value != target] if target in selected else selected + [target]
            self.receipt_selection(chat_id, telegram_id, member, collection, selected)
        elif action == "next":
            state = self.repo.get_state(telegram_id) or {}
            data_state = state.get("data") or {}
            if state.get("state") != "payment_select" or str(data_state.get("collection_id")) != collection_id:
                self.send(chat_id, "❌ Tanlov eskirgan. Qayta tanlang.")
                return
            self._confirm_amount(chat_id, telegram_id, member, collection, [str(value) for value in data_state.get("selected", [])], "birthday")
        elif action == "scope" and len(parts) == 4:
            view = self.ledger().breakdown(member, collection)
            if parts[3] == "all":
                ids = [str(row["id"]) for row, status, _ in view["items"] if status in ("unpaid", "rejected")]
                self._confirm_amount(chat_id, telegram_id, member, collection, ids, "collection")
            else:
                self._confirm_amount(chat_id, telegram_id, member, collection, [parts[3]], "birthday")
        elif action == "confirm":
            state = self.repo.get_state(telegram_id) or {}
            state_data = state.get("data") or {}
            if state.get("state") != "payment_receipt_confirm" or str(state_data.get("collection_id")) != collection_id:
                self.send(chat_id, "❌ To‘lov tanlovi eskirgan. Qayta tanlang.")
                return
            self.repo.set_state(telegram_id, "payment_receipt", state_data)
            self.send(chat_id, "📎 To‘lov chekini rasm yoki PDF hujjat ko‘rinishida yuboring.\n\nBekor qilish: /start")

    # ------------------------------------------------------------------
    # update dispatch
    # ------------------------------------------------------------------
    def _handle_callback(self, callback: dict[str, Any]) -> None:
        try:
            self.telegram.answer_callback(str(callback.get("id", "")))
        except Exception:
            logger.warning("Callback acknowledgement failed")
        data = str(callback.get("data", ""))
        telegram_id = int((callback.get("from") or {}).get("id", 0))
        chat_id = int(((callback.get("message") or {}).get("chat") or {}).get("id", telegram_id))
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
            self.admin.handle_callback(chat_id, telegram_id, data)
            return
        member = self.member_by_telegram(telegram_id)
        if not self.has_access(telegram_id, member):
            self.access_denied(chat_id, member)
            return
        try:
            if data == "menu:home":
                self.welcome(chat_id, telegram_id, member)
            elif data == "menu:birthdays":
                self.birthdays(chat_id)
            elif data == "menu:payment":
                self.payment(chat_id, member)
            elif data == "menu:history":
                self.history(chat_id, member)
            elif data.startswith("hist:y:"):
                self.history(chat_id, member, int(data.rsplit(":", 1)[1]))
            elif data.startswith("history:year:"):
                self.history(chat_id, member, int(data.rsplit(":", 1)[1]))
            elif data.startswith("history:month:"):
                _, _, year_text, month_text = data.split(":", 3)
                self.history_month(chat_id, member or {}, int(year_text), int(month_text))
            elif data == "menu:calendar":
                self.calendar_menu(chat_id)
            elif data.startswith("calendar:"):
                month = int(data.rsplit(":", 1)[1])
                if 1 <= month <= 12:
                    self.calendar_month(chat_id, month)
            elif data.startswith("menu:status:"):
                self.status(chat_id, member, int(data.rsplit(":", 1)[1]))
            elif data == "menu:profile":
                self.profile(chat_id, telegram_id, member)
            elif data == "menu:card":
                self.card_info(chat_id)
            elif data.startswith("pay:"):
                self._payment_callback_user(chat_id, telegram_id, member, data)
        except ValueError:
            self.send(chat_id, "❌ Noto‘g‘ri tugma ma’lumoti.")

    def _handle_message(self, message: dict[str, Any]) -> None:
        user = message.get("from") or {}
        telegram_id = int(user.get("id", 0))
        chat_id = int((message.get("chat") or {}).get("id", telegram_id))
        text = str(message.get("text", "")).strip()
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        if command == "/start":
            try:
                self.repo.clear_state(telegram_id)
            except DatabaseError:
                logger.warning("Could not clear conversation state for /start")
            self.start(chat_id, user)
            return
        if command:
            # Any command cancels an unfinished dialogue.
            self.repo.clear_state(telegram_id)
            state = None
        else:
            state = self.repo.get_state(telegram_id)
        state_name = str((state or {}).get("state", ""))
        member = self.member_by_telegram(telegram_id)
        if state_name == "registration_name":
            self._registration_name(chat_id, telegram_id, text)
            return
        if state_name == "registration_birthday":
            self._registration_birthday(chat_id, telegram_id, state or {}, text)
            return
        if state_name == "registration_confirm":
            self.send(chat_id, "ℹ️ Ma’lumotni tasdiqlash yoki tahrirlash tugmasini bosing.")
            return
        if state_name.startswith("admin_"):
            if not self.is_admin(telegram_id):
                self.repo.clear_state(telegram_id)
                self.send(chat_id, "⛔ Administrator ruxsati talab qilinadi.")
                return
            self.admin.handle_state(chat_id, telegram_id, state or {}, message, text)
            return
        if command == "/admin" and self.is_admin(telegram_id):
            self.admin.panel(chat_id)
            return
        if not self.has_access(telegram_id, member):
            self.access_denied(chat_id, member)
            return
        if state_name == "payment_receipt":
            self.handle_receipt(chat_id, message, member or {}, state or {})
            return
        if state_name in ("payment_select", "payment_receipt_confirm"):
            self.send(chat_id, "ℹ️ Iltimos, tugmalardan birini tanlang yoki /start bilan bekor qiling.")
            return
        if command == "/birthdays":
            self.birthdays(chat_id)
        elif command == "/payment":
            self.payment(chat_id, member)
        elif command == "/status":
            self.status(chat_id, member)
        elif command == "/history":
            self.history(chat_id, member)
        elif command == "/calendar":
            self.calendar_menu(chat_id)
        elif command == "/profile":
            self.profile(chat_id, telegram_id, member)
        elif command:
            self.send(chat_id, "❓ Noma’lum buyruq. /start orqali menyuni oching.")
        else:
            self.welcome(chat_id, telegram_id, member)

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
