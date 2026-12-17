from __future__ import annotations

import html
import io
import logging
import re
from datetime import date, datetime
from typing import Any

from .billing import DEFAULT_UNIT_AMOUNT, collection_amount, integer_amount, normalize_name, period_bounds, reminder_day, scheduled_entries
from .dates import MONTHS, money, parse_date, upcoming_members, valid_birthday_input
from .database import DatabaseError
from .excel_io import ScheduleImportError, parse_schedule_xlsx
from .keyboards import admin_menu, inline, main_menu, navigation, registration_choice
from .reminders import ReminderEngine
from .reports import build_admin_report
from .telegram import TelegramError


logger = logging.getLogger(__name__)

PAYMENT_STATUSES = {
    None: "⏳ To‘lov kutilmoqda",
    "pending": "🕓 Tasdiqlash jarayonida",
    "approved": "✅ To‘lov tasdiqlandi",
    "rejected": "❌ To‘lov rad etildi",
}

COMMANDS = {"/start", "/birthdays", "/payment", "/status", "/history", "/calendar", "/profile"}


class BotService:
    def __init__(self, settings: Any, repository: Any, telegram: Any) -> None:
        self.settings = settings
        self.repo = repository
        self.telegram = telegram
        self.reminders = ReminderEngine(repository, telegram, settings.timezone)

    def _is_admin(self, telegram_id: int) -> bool:
        return telegram_id == self.settings.admin_id

    def _member(self, telegram_id: int) -> dict[str, Any] | None:
        return self.repo.get_member_by_telegram(telegram_id)

    @staticmethod
    def _approved(member: dict[str, Any] | None) -> bool:
        return bool(member and member.get("is_active"))

    def _send(self, chat_id: int, text: str, keyboard: dict[str, Any] | None = None) -> None:
        self.telegram.send_message(chat_id, text, keyboard)

    def _welcome(self, chat_id: int, telegram_id: int, member: dict[str, Any] | None) -> None:
        text = (
            "🎂 <b>RIAX Birthday</b> 🌹💐\n\n"
            "🌸 Assalomu alaykum, aziz hamkasb!\n\n"
            "Kerakli bo‘limni tanlang.\n\n"
            "🎂 Tug‘ilgan kunlar\n💳 To‘lovlar\n📊 Mening to‘lov holatim\n"
            "📋 To‘lovlar tarixi\n📅 Tug‘ilgan kunlar ro‘yxati\n👤 Mening ma’lumotlarim"
        )
        self._send(chat_id, text, main_menu(self._is_admin(telegram_id)))

    def _start(self, chat_id: int, user: dict[str, Any]) -> None:
        telegram_id = int(user["id"])
        member = self._member(telegram_id)
        if self._is_admin(telegram_id):
            self._welcome(chat_id, telegram_id, member)
            return
        if member and member.get("is_active"):
            self._welcome(chat_id, telegram_id, member)
            return
        if member and member.get("approval_status") == "pending":
            status = member.get("approval_status", "pending")
            message = (
                "🌷 Ro‘yxatdan o‘tish so‘rovingiz administrator tasdig‘ini kutmoqda."
                if status == "pending"
                else "❌ Avvalgi so‘rovingiz rad etilgan."
            )
            self._send(chat_id, message)
            return
        self._send(
            chat_id,
            "🎂 <b>RIAX Birthday</b> 🌹💐\n\n"
            "🌸 Assalomu alaykum!\n\nBotimizga xush kelibsiz!\n\n"
            "🎁 Siz tug‘ilgan kun uchun pul yig‘ishda ishtirok etasizmi?",
            registration_choice(),
        )

    def _deny_member(self, chat_id: int) -> None:
        self._send(
            chat_id,
            "🔒 Bu bo‘lim faqat administrator tasdiqlagan RIAX xodimlari uchun ochiq.\n"
            "Ro‘yxatdan o‘tish uchun /start buyrug‘ini yuboring.",
        )

    def _birthdays(self, chat_id: int) -> None:
        today = datetime.now(self.settings.timezone).date()
        entries = self.repo.list_birthday_entries()
        month_entries = [row for row in entries if int(row.get("birth_month") or 0) == today.month]
        if not month_entries:
            self._send(chat_id, "🎂 Tug‘ilgan kun ma’lumotlari hali kiritilmagan.")
            return
        unit = integer_amount(self.repo.get_setting("default_amount", DEFAULT_UNIT_AMOUNT), DEFAULT_UNIT_AMOUNT)
        lines = [f"🌸 <b>{MONTHS[today.month - 1].upper()} OYIDAGI TUG‘ILGAN KUNLAR</b> 🌸\n", f"🎂 Jami: {len(month_entries)} ta.\n"]
        for period in (1, 2):
            rows = scheduled_entries(entries, today.year, today.month, period)
            lines.append(f"🌷 Oyning {'birinchi' if period == 1 else 'ikkinchi'} yarmi:")
            lines.extend(f"{row['birth_day']}-{MONTHS[today.month - 1].lower()} — {html.escape(str(row['full_name']))}." for row in rows)
            lines.append(f"💰 To‘lov: {money(collection_amount(len(rows), unit))} so‘m.")
            lines.append(f"📅 Eslatma: {reminder_day(period)}-{MONTHS[today.month - 1].lower()}.\n")
        lines.append(f"💵 Oylik jami: {money(collection_amount(len(month_entries), unit))} so‘m.")
        self._send(chat_id, "\n".join(lines), inline(navigation()))

    def _calendar_menu(self, chat_id: int) -> None:
        counts = {month: 0 for month in range(1, 13)}
        for row in self.repo.list_birthday_entries():
            counts[int(row["birth_month"])] += 1
        icons = ["❄️", "❄️", "🌱", "🌷", "🌸", "☀️", "🌻", "☀️", "🍂", "🍁", "🍂", "❄️"]
        rows = [[(f"{icons[index]} {MONTHS[index]} · {counts[index + 1]} ta", f"calendar:{index + 1}")] for index in range(12)]
        rows.extend(navigation())
        self._send(chat_id, "📅 <b>Tug‘ilgan kunlar ro‘yxati</b>\n\nOyni tanlang:", inline(rows))

    def _calendar_month(self, chat_id: int, month: int) -> None:
        rows = sorted([row for row in self.repo.list_birthday_entries() if int(row["birth_month"]) == month], key=lambda row: (row["birth_day"], row["full_name"]))
        unit = integer_amount(self.repo.get_setting("default_amount", DEFAULT_UNIT_AMOUNT), DEFAULT_UNIT_AMOUNT)
        lines = [f"📅 <b>{MONTHS[month - 1]}</b> — {len(rows)} ta\n"]
        lines.extend(f"🎂 {row['birth_day']}-{MONTHS[month - 1].lower()} — {html.escape(str(row['full_name']))}" for row in rows)
        lines.append(f"\n💰 Rejalashtirilgan to‘lov: {money(collection_amount(len(rows), unit))} so‘m")
        self._send(chat_id, "\n".join(lines), inline(navigation("menu:calendar")))

    def _profile(self, chat_id: int, member: dict[str, Any]) -> None:
        birthday = parse_date(member.get("birthday"))
        self._send(chat_id, "👤 <b>MENING MA’LUMOTLARIM</b>\n\n" f"Ism-familiya: {html.escape(str(member.get('full_name', '—')))}\n" f"Tug‘ilgan sana: {birthday.strftime('%d.%m.%Y') if birthday else '—'}\n" "Holati: ✅ Faol", inline(navigation()))

    def _collection_entries(self, collection: dict[str, Any]) -> list[dict[str, Any]]:
        rows = [
            self.repo.get_birthday_entry(value)
            for value in (collection.get("birthday_entry_ids") or [])
        ]
        return [row for row in rows if row]

    def _payment_breakdown(
        self, member: dict[str, Any], collection: dict[str, Any]
    ) -> tuple[dict[str, str], int, int, bool]:
        """Calculate per-birthday status without counting overlapping receipts twice."""
        entries = self._collection_entries(collection)
        exclude_celebrant = bool(collection.get("exclude_celebrants", False))
        item_status = {
            str(row["id"]): (
                "exempt"
                if exclude_celebrant and str(row.get("linked_member_id")) == str(member.get("id"))
                else "unpaid"
            )
            for row in entries
        }
        payments = self.repo.payment_items(member["id"], collection["id"])
        rejected = False
        approved_total = pending_total = 0
        for payment in sorted(payments, key=lambda row: str(row.get("submitted_at") or row.get("paid_at") or "")):
            status = str(payment.get("status") or "unpaid")
            rejected = rejected or status == "rejected"
            linked = [str(value) for value in (payment.get("birthday_ids") or [])]
            if not linked and payment.get("payment_scope") == "collection":
                linked = list(item_status)
            for birthday_id in linked:
                if birthday_id not in item_status or item_status[birthday_id] in ("approved", "exempt"):
                    continue
                if status == "approved":
                    item_status[birthday_id] = "approved"
                elif status == "pending" and item_status[birthday_id] != "approved":
                    item_status[birthday_id] = "pending"
                elif status == "rejected" and item_status[birthday_id] == "unpaid":
                    item_status[birthday_id] = "rejected"
        unit = integer_amount(collection.get("unit_amount"), DEFAULT_UNIT_AMOUNT)
        approved_total = sum(unit for status in item_status.values() if status == "approved")
        pending_total = sum(unit for status in item_status.values() if status == "pending")
        return item_status, approved_total, pending_total, rejected

    def _collection_totals(
        self, member: dict[str, Any], collection: dict[str, Any]
    ) -> tuple[int, int, int]:
        expected = self.reminders.personal_amount(collection, member)
        entries = self._collection_entries(collection)
        if entries:
            _, approved, pending, _ = self._payment_breakdown(member, collection)
        else:
            payments = self.repo.payment_items(member["id"], collection["id"])
            approved = sum(integer_amount(row.get("amount")) for row in payments if row.get("status") == "approved")
            pending = sum(integer_amount(row.get("amount")) for row in payments if row.get("status") == "pending")
        approved = min(expected, approved)
        pending = min(max(0, expected - approved), pending)
        return expected, approved, pending

    def _receipt_selection(
        self, chat_id: int, member: dict[str, Any], collection: dict[str, Any]
    ) -> None:
        entries = self._collection_entries(collection)
        if not entries:
            amount = self.reminders.personal_amount(collection, member)
            self.repo.set_state(
                int(member["telegram_id"]),
                "payment_receipt_confirm",
                {"collection_id": collection["id"], "birthday_ids": [], "amount": amount, "payment_scope": "collection"},
            )
            self._send(
                chat_id,
                f"💰 To‘lov miqdori: <b>{money(amount)} so‘m</b>\n\nTasdiqlaysizmi?",
                inline([[('✅ Tasdiqlash', f"pay:confirm:{collection['id']}:all")], [('⬅️ Orqaga', 'menu:payment')]]),
            )
            return
        statuses, _, _, _ = self._payment_breakdown(member, collection)
        eligible = [row for row in entries if statuses.get(str(row["id"])) not in ("approved", "exempt")]
        if not eligible:
            self._send(chat_id, "✅ Ushbu yig‘imdagi barcha to‘lovlaringiz tasdiqlangan.")
            return
        unit = integer_amount(collection.get("unit_amount"), DEFAULT_UNIT_AMOUNT)
        rows = [[(f"📎 Qolgan barchasi — {money(unit * len(eligible))} so‘m", f"pay:scope:{collection['id']}:all")]]
        rows.extend(
            [(f"🎂 {entry['birth_day']}-{MONTHS[int(entry['birth_month']) - 1].lower()} — {str(entry['full_name'])[:28]}", f"pay:scope:{collection['id']}:{entry['id']}")]
            for entry in eligible
        )
        rows.extend(navigation("menu:payment"))
        self._send(
            chat_id,
            "📎 <b>CHEK YUBORISH</b>\n\nBirgalikdagi qolgan to‘lovni yoki alohida tug‘ilgan kunni tanlang:",
            inline(rows),
        )

    def _status(self, chat_id: int, member: dict[str, Any], offset: int = 0) -> None:
        today = datetime.now(self.settings.timezone).date()
        absolute = today.year * 12 + today.month - 1 + max(-24, min(24, offset))
        year, month_index = divmod(absolute, 12)
        month = month_index + 1
        entries = self.repo.list_birthday_entries()
        collections = {int(row.get("collection_period") or 0): row for row in self.repo.list_month_collections(year, month)}
        unit = integer_amount(self.repo.get_setting("default_amount", DEFAULT_UNIT_AMOUNT), DEFAULT_UNIT_AMOUNT)
        lines = ["🌸 <b>MENING TO‘LOV HOLATIM</b> 🌸\n", f"👤 Xodim: {html.escape(str(member.get('full_name', '—')))}", f"📅 Oy: {MONTHS[month - 1]} {year}\n", "━━━━━━━━━━━━━━"]
        planned = paid_total = pending_total = 0
        receipt_buttons = []
        for period in (1, 2):
            rows = scheduled_entries(entries, year, month, period)
            start, end = period_bounds(year, month, period)
            own = sum(str(row.get("linked_member_id")) == str(member.get("id")) for row in rows)
            exclude = bool(self.repo.get_setting("exclude_celebrants", False))
            amount = collection_amount(max(0, len(rows) - (own if exclude else 0)), unit)
            planned += amount
            collection = collections.get(period)
            status = "➖ Ushbu davrda tug‘ilgan kun mavjud emas" if not rows else "🕒 Yig‘im hali boshlanmagan"
            if collection:
                item_status, approved, pending, rejected = self._payment_breakdown(member, collection)
                paid_total += min(amount, approved)
                pending_total += min(max(0, amount - approved), pending)
                if amount and approved >= amount:
                    status = "✅ To‘langan"
                elif pending:
                    status = "⏳ Tasdiqlash kutilmoqda"
                elif rejected:
                    status = "⚠️ Chek rad etilgan"
                else:
                    status = "❌ To‘lanmagan"
                receipt_buttons.append([(f"📎 {period}-yig‘im uchun chek", f"pay:receipt:{collection['id']}")])
            people = "\n".join(f"{row['birth_day']}-{MONTHS[month - 1].lower()} — {html.escape(str(row['full_name']))}" for row in rows) or "—"
            lines.extend([f"\n🌷 {period}-yig‘im", f"📅 Davr: {start}–{end}-{MONTHS[month - 1].lower()}", f"🎂 Tug‘ilgan kunlar: {len(rows)} ta", f"💐 Tug‘ilgan kun egalari:\n{people}", f"💰 To‘lov miqdori: {money(amount)} so‘m", f"Holati: {status}\n", "━━━━━━━━━━━━━━"])
            if collection and rows:
                detail_icons = {"approved": "✅", "pending": "⏳", "rejected": "⚠️", "unpaid": "❌", "exempt": "🎁"}
                detail_names = {"approved": "To‘langan", "pending": "Tasdiqlash kutilmoqda", "rejected": "Chek rad etilgan", "unpaid": "To‘lanmagan", "exempt": "To‘lovdan ozod qilingan"}
                lines.append("\n".join(
                    f"{detail_icons[item_status.get(str(row['id']), 'unpaid')]} {row['birth_day']}-{MONTHS[month - 1].lower()} — {html.escape(str(row['full_name']))} — {money(unit)} so‘m — {detail_names[item_status.get(str(row['id']), 'unpaid')]}"
                    for row in rows
                ))
        remaining = max(0, planned - paid_total - pending_total)
        completion = round(paid_total / planned * 100) if planned else 100
        lines.extend([f"\n💵 Oylik jami to‘lov: {money(planned)} so‘m", f"✅ To‘langan: {money(paid_total)} so‘m", f"⏳ Tasdiqlash kutilmoqda: {money(pending_total)} so‘m", f"❌ Qolgan to‘lov: {money(remaining)} so‘m", f"📊 To‘lov bajarilishi: {completion}%"])
        receipt_buttons.append([("◀️ Oldingi oy", f"menu:status:{offset - 1}"), ("▶️ Keyingi oy", f"menu:status:{offset + 1}")])
        receipt_buttons.extend(navigation())
        self._send(chat_id, "\n".join(lines), inline(receipt_buttons))

    def _calendar(self, chat_id: int, offset: int = 0) -> None:
        if not -24 <= offset <= 24:
            offset = 0
        today = datetime.now(self.settings.timezone).date()
        absolute = today.year * 12 + today.month - 1 + offset
        year, month_index = divmod(absolute, 12)
        month = month_index + 1
        rows = []
        for member in self.repo.list_active_members():
            birthday = parse_date(member.get("birthday"))
            if birthday and birthday.month == month:
                rows.append((birthday.day, str(member.get("full_name", "—"))))
        rows.sort()
        lines = [f"🗓 <b>{MONTHS[month - 1]} {year}</b>\n"]
        if rows:
            lines.extend(f"🌷 {day:02d} — {html.escape(name)}" for day, name in rows)
        else:
            lines.append("Bu oyda tug‘ilgan kunlar yo‘q.")
        keyboard = inline(
            [[("⬅️ Oldingi oy", f"menu:calendar:{offset - 1}"), ("Keyingi oy ➡️", f"menu:calendar:{offset + 1}")]]
        )
        self._send(chat_id, "\n".join(lines), keyboard)

    def _payment(self, chat_id: int, member: dict[str, Any], collection_id: Any = None) -> None:
        collections = self.repo.list_collections("active")
        if collection_id is not None:
            collections = [item for item in collections if str(item.get("id")) == str(collection_id)]
        if not collections:
            self._send(chat_id, "🌷 Hozirda faol yig‘im mavjud emas.")
            return
        card = self.repo.get_setting("payment_card", {}) or {}
        for collection in collections:
            expected, approved, pending = self._collection_totals(member, collection)
            if expected and approved >= expected:
                status = "✅ To‘lov tasdiqlandi"
            elif pending:
                status = "⏳ Tasdiqlash jarayonida"
            else:
                status = "❌ To‘lanmagan"
            entries = self._collection_entries(collection)
            people = ", ".join(str(row.get("full_name") or "—") for row in entries) or "—"
            text = (
                f"💳 <b>{html.escape(str(collection.get('title', 'Yig‘im')))}</b>\n\n"
                f"💐 Tug‘ilgan kun egalari: {html.escape(people)}\n"
                f"💰 To‘lov miqdori: <b>{money(expected)} so‘m</b>\n"
                f"⏳ Muddat: {html.escape(str(collection.get('deadline') or '—'))}\n"
                f"💳 Karta: <code>{html.escape(str(card.get('number', '—')))}</code>\n"
                f"👤 Karta egasi: {html.escape(str(card.get('holder', '—')))}\n"
                f"📌 Holat: {status}"
            )
            keyboard = self.reminders._keyboard(collection)
            keyboard["inline_keyboard"].append([{"text": "⬅️ Orqaga", "callback_data": "menu:home"}])
            self._send(chat_id, text, keyboard)

    def _history(self, chat_id: int, member: dict[str, Any], period: str = "all") -> None:
        payments = self.repo.list_payments(member_id=member["id"])
        today = datetime.now(self.settings.timezone).date()
        filtered = []
        for payment in payments:
            paid = parse_date(payment.get("paid_at"))
            if period == "month" and (not paid or (paid.year, paid.month) != (today.year, today.month)):
                continue
            if period == "year" and (not paid or paid.year != today.year):
                continue
            filtered.append(payment)
        lines = ["📜 <b>To‘lovlar tarixi</b>\n"]
        total = 0.0
        if not filtered:
            lines.append("Tanlangan davr bo‘yicha to‘lovlar topilmadi.")
        for payment in filtered[:30]:
            collection = self.repo.get_collection(payment.get("collection_id")) or {}
            status = PAYMENT_STATUSES.get(payment.get("status"), str(payment.get("status", "—")))
            paid = parse_date(payment.get("paid_at"))
            lines.append(
                f"• <b>{html.escape(str(collection.get('title', 'Yig‘im')))}</b>\n"
                f"  {money(payment.get('amount'))} so‘m · {paid.strftime('%d.%m.%Y') if paid else '—'}\n"
                f"  {status}"
            )
            if payment.get("status") == "approved":
                try:
                    total += float(payment.get("amount") or 0)
                except (TypeError, ValueError):
                    pass
        lines.append(f"\n✅ Tasdiqlangan jami: <b>{money(total)} so‘m</b>")
        keyboard = inline(
            [[("Joriy oy", "history:month"), ("Joriy yil", "history:year"), ("Barchasi", "history:all")]]
        )
        self._send(chat_id, "\n".join(lines), keyboard)

    def _admin_panel(self, chat_id: int) -> None:
        self._send(chat_id, "⚙️ <b>Administrator paneli</b>\n\nKerakli bo‘limni tanlang.", admin_menu())

    def _admin_requests(self, chat_id: int) -> None:
        pending = self.repo.list_pending_members()
        if not pending:
            self._send(chat_id, "📨 Yangi ro‘yxatdan o‘tish so‘rovlari yo‘q.")
            return
        for member in pending:
            birthday = parse_date(member.get("birthday"))
            text = (
                "📨 <b>Ro‘yxatdan o‘tish so‘rovi</b>\n\n"
                f"👤 {html.escape(str(member.get('full_name', '—')))}\n"
                f"🎂 {birthday.strftime('%d.%m.%Y') if birthday else '—'}\n"
                f"🆔 <code>{member.get('telegram_id', '—')}</code>"
            )
            self._send(
                chat_id,
                text,
                inline(
                    [[("✅ Tasdiqlash", f"member:approve:{member['id']}"), ("❌ Rad etish", f"member:reject:{member['id']}")]]
                ),
            )

    def _admin_members(self, chat_id: int, birthdays: bool = False) -> None:
        members = self.repo.list_active_members()
        title = "🎂 Tug‘ilgan kunlarni boshqarish" if birthdays else "👥 Xodimlarni boshqarish"
        lines = [f"<b>{title}</b>\n"]
        rows = []
        for member in members:
            birthday = parse_date(member.get("birthday"))
            lines.append(
                f"• {html.escape(str(member.get('full_name', '—')))} — "
                f"{birthday.strftime('%d.%m') if birthday else '—'}"
            )
            if birthdays:
                rows.append([(f"✏️ {str(member.get('full_name', '—'))[:25]}", f"member:birthday:{member['id']}")])
            else:
                rows.append(
                    [
                        (f"✏️ {str(member.get('full_name', '—'))[:20]}", f"member:edit:{member['id']}"),
                        ("🚫", f"member:deactivate:{member['id']}"),
                    ]
                )
        if not birthdays:
            rows.append([("➕ Xodim qo‘shish", "admin:add_member")])
        self._send(chat_id, "\n".join(lines), inline(rows) if rows else None)

    def _dashboard(self, chat_id: int) -> None:
        today = datetime.now(self.settings.timezone).date()
        members = self.repo.list_active_members()
        schedule = self.repo.list_birthday_entries()
        monthly_birthdays = sum(1 for item in schedule if int(item.get("birth_month") or 0) == today.month)
        active = self.repo.list_collections("active")
        collection = active[-1] if active else None
        payments = self.repo.list_payments(collection_id=collection["id"]) if collection else []
        paid = [item for item in payments if item.get("status") == "approved"]
        pending = [item for item in payments if item.get("status") == "pending"]
        celebrants = self.reminders._celebrant_ids(collection) if collection else set()
        eligible = [member for member in members if str(member.get("id")) not in celebrants]
        paid_ids = {str(item.get("member_id")) for item in paid}
        unpaid = sum(1 for member in eligible if str(member.get("id")) not in paid_ids)
        collected = sum(float(item.get("amount") or 0) for item in paid)
        completion = round((len(paid_ids) / len(eligible) * 100), 1) if eligible else 0
        next_reminder = self._next_reminder(today, active)
        amount = collection.get("amount") if collection else self.repo.get_setting("default_amount", 0)
        text = (
            "📊 <b>RIAX BIRTHDAY — MONITORING</b> 📊\n\n"
            f"👥 Jadvaldagi xodimlar: <b>{len(schedule)}</b>\n"
            f"👤 Botga ro‘yxatdan o‘tganlar: <b>{len(members)}</b>\n"
            f"🎂 Joriy oy tug‘ilgan kunlari: <b>{monthly_birthdays}</b>\n"
            f"💰 To‘lov miqdori: <b>{money(amount)} so‘m</b>\n"
            f"✅ To‘lov qilganlar: <b>{len(paid_ids)}</b>\n"
            f"❌ To‘lov qilmaganlar: <b>{unpaid}</b>\n"
            f"⏳ Tasdiqlanmagan to‘lovlar: <b>{len(pending)}</b>\n"
            f"💵 Yig‘ilgan mablag‘: <b>{money(collected)} so‘m</b>\n"
            f"📈 To‘lov bajarilishi: <b>{completion}%</b>\n"
            f"🔔 Keyingi eslatma: <b>{next_reminder}</b>"
        )
        self._send(chat_id, text)

    def _next_reminder(self, today: date, collections: list[dict[str, Any]]) -> str:
        dates: list[date] = []
        for collection in collections:
            value = parse_date(collection.get("reminder_date"))
            if value and value >= today:
                dates.append(value)
            for follow_up in collection.get("follow_up_dates") or []:
                value = parse_date(follow_up)
                if value and value >= today:
                    dates.append(value)
        if dates:
            return min(dates).strftime("%d.%m.%Y")
        configured = [int(day) for day in (self.repo.get_setting("monthly_collection_days", []) or []) if str(day).isdigit()]
        for month_delta in range(0, 3):
            absolute = today.year * 12 + today.month - 1 + month_delta
            year, month_index = divmod(absolute, 12)
            month = month_index + 1
            for day in sorted(configured):
                try:
                    candidate = date(year, month, day)
                except ValueError:
                    continue
                if candidate >= today:
                    return candidate.strftime("%d.%m.%Y")
        return "belgilanmagan"

    def _pending_payments(self, chat_id: int) -> None:
        pending = self.repo.list_payments(status="pending")
        if not pending:
            self._send(chat_id, "✅ Tasdiqlash kutilayotgan to‘lovlar yo‘q.")
            return
        for payment in pending:
            member = self.repo.get_member(payment.get("member_id")) or {}
            collection = self.repo.get_collection(payment.get("collection_id")) or {}
            self._send(
                chat_id,
                "🧾 <b>To‘lov tasdiqlanishi kutilmoqda</b>\n\n"
                f"👤 {html.escape(str(member.get('full_name', '—')))}\n"
                f"🎁 {html.escape(str(collection.get('title', '—')))}\n"
                f"💰 {money(payment.get('amount'))} so‘m",
                inline(
                    [[("✅ Tasdiqlash", f"payment:approve:{payment['id']}"), ("❌ Rad etish", f"payment:reject:{payment['id']}")]]
                ),
            )

    def _unpaid_members(self, collection: dict[str, Any]) -> list[tuple[dict[str, Any], int]]:
        recipients: list[tuple[dict[str, Any], int]] = []
        for member in self.repo.list_active_members():
            if not member.get("telegram_id"):
                continue
            expected, approved, pending = self._collection_totals(member, collection)
            remaining = max(0, expected - approved)
            if remaining and pending == 0:
                recipients.append((member, remaining))
        return recipients

    def _send_unpaid_reminders(self, collection: dict[str, Any]) -> dict[str, int]:
        card = self.repo.get_setting("payment_card", {}) or {}
        result = {"sent": 0, "failed": 0}
        for member, remaining in self._unpaid_members(collection):
            text = (
                f"🌸 Hurmatli {html.escape(str(member.get('full_name', 'hamkasb')))}!\n\n"
                "🎂 Navbatdagi tug‘ilgan kunlar uchun to‘lovingiz hali tasdiqlanmaganini eslatib o‘tamiz.\n\n"
                f"💰 Qolgan to‘lov: {money(remaining)} so‘m.\n\n"
                f"💳 Karta raqami: <code>{html.escape(str(card.get('number', '—')))}</code>\n"
                f"📅 To‘lov muddati: {html.escape(str(collection.get('deadline') or '—'))}\n\n"
                "💐 E’tiboringiz uchun tashakkur!"
            )
            try:
                self._send(int(member["telegram_id"]), text, self.reminders._keyboard(collection))
                result["sent"] += 1
            except TelegramError:
                logger.warning("Additional reminder delivery failed for one member")
                result["failed"] += 1
        return result

    def _admin_reminders(self, chat_id: int) -> None:
        collections = self.repo.list_collections()
        if not collections:
            self._send(chat_id, "🔔 Yig‘imlar hali yaratilmagan.")
            return
        rows = []
        for item in collections:
            title = str(item.get("title", "Yig‘im"))[:22]
            if item.get("status") == "active":
                rows.append([(f"🔔 {title}", f"collection:remind:{item['id']}"), ("🔒", f"collection:close:{item['id']}")])
                rows.append([("❌ To‘lamaganlarga eslatma", f"collection:unpaid:{item['id']}")])
            else:
                rows.append([(f"▶️ {title}", f"collection:activate:{item['id']}")])
            rows.append([("✏️ Tahrirlash", f"collection:edit:{item['id']}")])
        self._send(chat_id, "🔔 <b>Yig‘imlarni boshqarish</b>", inline(rows))

    def _bot_settings(self, chat_id: int) -> None:
        greetings = bool(self.repo.get_setting("birthday_greetings_enabled", False))
        private = bool(self.repo.get_setting("birthday_private_enabled", True))
        exclude = bool(self.repo.get_setting("exclude_celebrants", False))
        automation = bool(self.repo.get_setting("automation_enabled", False))
        self._send(
            chat_id,
            "⚙️ <b>Bot sozlamalari</b>\n\n"
            f"Tug‘ilgan kun tabrigi: {'✅' if greetings else '❌'}\n"
            f"Shaxsiy tabrik: {'✅' if private else '❌'}\n"
            "Eslatma kanali: <b>faqat shaxsiy Telegram</b>\n"
            f"Tug‘ilgan kun egasini to‘lovdan ozod qilish: {'✅' if exclude else '❌'}\n"
            f"Ommaviy avtomatik eslatmalar: {'✅' if automation else '❌'}",
            inline(
                [
                    [("🎉 Tabrikni yoqish/o‘chirish", "settings:toggle:greetings")],
                    [("💌 Shaxsiy tabrikni yoqish/o‘chirish", "settings:toggle:private")],
                    [("🎂 Nishonlanuvchi istisnosi", "settings:toggle:exclude")],
                    [("🚦 Avtomatik eslatmalarni yoqish/o‘chirish", "settings:toggle:automation")],
                    [("⏰ Keyingi eslatma kunlari", "settings:followups")],
                    [("✍️ Eslatma matni", "settings:reminder_text")],
                ]
            ),
        )

    def _export_excel(self, chat_id: int) -> None:
        today = datetime.now(self.settings.timezone).date()
        content = build_admin_report(self.repo, today)
        filename = f"riax-birthday-{today:%Y-%m-%d}.xlsx"
        self.telegram.send_document(chat_id, content, filename, "📊 RIAX Birthday hisoboti")
        return
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill

        workbook = Workbook()
        members_sheet = workbook.active
        members_sheet.title = "Xodimlar"
        members_sheet.append(["ID", "F.I.Sh.", "Telegram ID", "Tug‘ilgan sana", "Faol"])
        for member in self.repo.list_active_members():
            members_sheet.append(
                [member.get("id"), member.get("full_name"), member.get("telegram_id"), member.get("birthday"), member.get("is_active")]
            )
        payments_sheet = workbook.create_sheet("To‘lovlar")
        payments_sheet.append(["Yig‘im", "Xodim", "Miqdor", "Holat", "To‘lov sanasi"])
        for payment in self.repo.list_payments():
            member = self.repo.get_member(payment.get("member_id")) or {}
            collection = self.repo.get_collection(payment.get("collection_id")) or {}
            payments_sheet.append(
                [collection.get("title"), member.get("full_name"), payment.get("amount"), payment.get("status"), payment.get("paid_at")]
            )
        for sheet in workbook.worksheets:
            for cell in sheet[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="C45A84")
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            for column in sheet.columns:
                letter = column[0].column_letter
                sheet.column_dimensions[letter].width = min(max(len(str(cell.value or "")) for cell in column) + 2, 40)
        output = io.BytesIO()
        workbook.save(output)
        filename = f"riax-birthday-{datetime.now(self.settings.timezone):%Y-%m-%d}.xlsx"
        self.telegram.send_document(chat_id, output.getvalue(), filename, "📊 RIAX Birthday hisoboti")

    def _set_admin_state(self, telegram_id: int, chat_id: int, state: str, prompt: str, data: dict[str, Any] | None = None) -> None:
        self.repo.set_state(telegram_id, state, data)
        self._send(chat_id, prompt)

    def _admin_callback(self, chat_id: int, telegram_id: int, data: str) -> None:
        if data == "admin:panel":
            self._admin_panel(chat_id)
        elif data == "admin:requests":
            self._admin_requests(chat_id)
        elif data == "admin:members":
            self._admin_members(chat_id)
        elif data == "admin:birthdays":
            self._admin_members(chat_id, birthdays=True)
        elif data == "admin:import":
            self._set_admin_state(telegram_id, chat_id, "admin_import_file", "📥 Yillik tug‘ilgan kunlar jadvalini <b>.xlsx</b> fayl shaklida yuboring.\n\nFayl avval ko‘rib chiqiladi; tasdiqsiz import qilinmaydi.")
        elif data == "admin:import_confirm":
            state = self.repo.get_state(telegram_id) or {}
            if state.get("state") != "admin_import_confirm":
                self._send(chat_id, "❌ Tasdiqlanadigan import topilmadi.")
            else:
                values = state.get("data") or {}
                result = self.repo.import_birthday_entries(values.get("rows") or [], values.get("file_name", "schedule.xlsx"), telegram_id)
                self.repo.clear_state(telegram_id)
                self._send(chat_id, f"✅ Yillik jadval import qilindi.\n\nYangi: {result['created']} ta\nYangilangan: {result['updated']} ta")
        elif data == "admin:dashboard":
            self._dashboard(chat_id)
        elif data == "admin:payments":
            self._pending_payments(chat_id)
        elif data == "admin:reminders":
            self._admin_reminders(chat_id)
        elif data == "admin:excel":
            self._export_excel(chat_id)
        elif data == "admin:settings":
            self._bot_settings(chat_id)
        elif data in ("admin:greetings",):
            self._bot_settings(chat_id)
        elif data == "admin:reminder_text":
            self._set_admin_state(telegram_id, chat_id, "admin_reminder_text", "💌 Eslatma matnini kiriting. Maydonlar: <code>{month_name} {birthday_list} {birthday_count} {unit_amount} {personal_amount} {card_number} {cardholder_name} {deadline}</code>")
        elif data == "admin:preview":
            active = self.repo.list_collections("active")
            if not active:
                self._send(chat_id, "ℹ️ Oldindan ko‘rish uchun faol yig‘im mavjud emas.")
            else:
                admin_member = self._member(telegram_id) or {"id": "admin", "full_name": "Administrator"}
                self._send(chat_id, "👁 <b>XABAR OLDINDAN KO‘RISH</b>\n\n" + self.reminders._message(active[0], admin_member), self.reminders._keyboard(active[0]))
        elif data == "admin:test_mode":
            self._set_admin_state(telegram_id, chat_id, "admin_test_mode", "🧪 <code>YYYY-MM | davr</code> formatida kiriting. Masalan: <code>2027-01 | 1</code>")
        elif data == "admin:schedule":
            self._set_admin_state(telegram_id, chat_id, "admin_schedule", "📅 Eslatma kunlarini kiriting. Standart: <code>5,15</code>")
        elif data == "admin:amount":
            self._set_admin_state(telegram_id, chat_id, "admin_amount", "💰 Bitta tug‘ilgan kun uchun standart to‘lov miqdorini butun so‘mda kiriting:")
        elif data == "admin:card":
            self._set_admin_state(telegram_id, chat_id, "admin_card", "💳 Karta raqami va egasini quyidagicha kiriting:\n<code>8600... | F.I.Sh.</code>")
        elif data == "admin:new_collection":
            self._set_admin_state(
                telegram_id,
                chat_id,
                "admin_new_collection",
                "➕ Ma’lumotlarni bitta xabarda kiriting:\n"
                "<code>Nomi | nishonlanuvchi ID(lar) | summa | to‘lov muddati | eslatma sanasi</code>\n\n"
                "IDlar vergul bilan, sanalar YYYY-MM-DD formatida yoziladi. Xodim IDlarini “Xodimlarni boshqarish” bo‘limidan ko‘ring.",
            )
        elif data == "admin:add_member":
            self._set_admin_state(
                telegram_id,
                chat_id,
                "admin_add_member",
                "➕ <code>F.I.Sh. | DD.MM.YYYY | Telegram ID (ixtiyoriy)</code> formatida kiriting:",
            )

    def _member_callback(self, chat_id: int, telegram_id: int, data: str) -> None:
        match = re.fullmatch(r"member:(approve|reject|deactivate|birthday|edit):([A-Za-z0-9_-]+)", data)
        if not match:
            self._send(chat_id, "❌ Noto‘g‘ri amal.")
            return
        action, member_id = match.groups()
        member = self.repo.get_member(member_id)
        if not member:
            self._send(chat_id, "❌ Xodim topilmadi.")
            return
        if action == "approve":
            self.repo.update_member(member_id, {"is_active": True, "approval_status": "approved"})
            self._send(chat_id, f"✅ {html.escape(str(member.get('full_name')))} tasdiqlandi.")
            if member.get("telegram_id"):
                self._send(
                    int(member["telegram_id"]),
                    "🌸 <b>Tabriklaymiz, aziz hamkasb!</b>\n\n"
                    "✅ Siz RIAX Birthday jamoasiga muvaffaqiyatli qo‘shildingiz!\n\n"
                    "Endilikda tug‘ilgan kunlar va pul yig‘imlari haqidagi eslatmalar shaxsiy Telegramingizga avtomatik yuboriladi.\n\n"
                    "💝 Har bir tug‘ilgan kun — umumiy quvonch!",
                    main_menu(False),
                )
        elif action == "reject":
            self.repo.update_member(member_id, {"is_active": False, "approval_status": "rejected"})
            self._send(chat_id, "❌ So‘rov rad etildi.")
            if member.get("telegram_id"):
                self._send(int(member["telegram_id"]), "❌ Ro‘yxatdan o‘tish so‘rovingiz rad etildi.")
        elif action == "deactivate":
            self.repo.update_member(member_id, {"is_active": False, "approval_status": "deactivated"})
            self._send(chat_id, "🚫 Xodim faolsizlantirildi.")
        elif action == "birthday":
            self._set_admin_state(
                telegram_id,
                chat_id,
                "admin_birthday",
                f"🎂 Yangi sanani DD.MM.YYYY formatida kiriting ({html.escape(str(member.get('full_name')))}):",
                {"member_id": member_id},
            )
        else:
            self._set_admin_state(
                telegram_id,
                chat_id,
                "admin_member_edit",
                "✏️ <code>F.I.Sh. | DD.MM.YYYY | Telegram ID</code> formatida yangi ma’lumotlarni kiriting:",
                {"member_id": member_id},
            )

    def _payment_callback(self, chat_id: int, data: str) -> None:
        match = re.fullmatch(r"payment:(approve|reject):([A-Za-z0-9_-]+)", data)
        if not match:
            self._send(chat_id, "❌ Noto‘g‘ri to‘lov amali.")
            return
        action, payment_id = match.groups()
        if action == "reject":
            payment = self.repo.get_payment_by_id(payment_id)
            if not payment:
                self._send(chat_id, "❌ To‘lov topilmadi.")
                return
            self.repo.set_state(
                self.settings.admin_id,
                "admin_payment_rejection_reason",
                {"payment_id": payment_id},
            )
            self._send(chat_id, "✍️ Chekni rad etish sababini yozing.")
            return
        payment = self.repo.update_payment(payment_id, "approved")
        if not payment:
            self._send(chat_id, "❌ To‘lov topilmadi.")
            return
        self._send(chat_id, "✅ To‘lov tasdiqlandi.")
        member = self.repo.get_member(payment.get("member_id")) or {}
        collection = self.repo.get_collection(payment.get("collection_id")) or {}
        if member.get("telegram_id"):
            self._send(
                int(member["telegram_id"]),
                "🌸 To‘lovingiz muvaffaqiyatli tasdiqlandi!\n\n"
                f"💰 Summa: {money(payment.get('amount'))} so‘m\n"
                f"📅 Yig‘im: {html.escape(str(collection.get('title', '—')))}\n\n"
                "💐 E’tiboringiz uchun tashakkur!",
            )

    def _collection_callback(self, chat_id: int, data: str) -> None:
        match = re.fullmatch(r"collection:(remind|close|activate|edit|unpaid|unpaidconfirm):([A-Za-z0-9_-]+)", data)
        if not match:
            self._send(chat_id, "❌ Noto‘g‘ri yig‘im amali.")
            return
        action, collection_id = match.groups()
        collection = self.repo.get_collection(collection_id)
        if not collection:
            self._send(chat_id, "❌ Yig‘im topilmadi.")
            return
        if action == "remind":
            result = self.reminders.send_collection(
                collection, datetime.now(self.settings.timezone).date(), manual=True
            )
            self._send(chat_id, f"🔔 Eslatma yakunlandi: {result['sent']} ta yuborildi, {result['skipped']} ta o‘tkazildi.")
        elif action == "unpaid":
            recipients = self._unpaid_members(collection)
            self._send(
                chat_id,
                f"📢 <b>TO‘LAMAGANLARGA ESLATMA</b>\n\nQabul qiluvchilar: <b>{len(recipients)} nafar</b>.\n"
                "Cheki tasdiqlash jarayonidagi xodimlar bu ro‘yxatga kiritilmadi. Yuborishni tasdiqlaysizmi?",
                inline([[('✅ Yuborish', f"collection:unpaidconfirm:{collection_id}"), ('❌ Bekor qilish', 'admin:reminders')]]),
            )
        elif action == "unpaidconfirm":
            result = self._send_unpaid_reminders(collection)
            self._send(chat_id, f"✅ Qo‘shimcha eslatma: {result['sent']} ta yuborildi, {result['failed']} ta xatolik.")
        elif action == "edit":
            self._set_admin_state(
                self.settings.admin_id,
                chat_id,
                "admin_edit_collection",
                "✏️ Yangi ma’lumotlarni kiriting:\n"
                "<code>Nomi | nishonlanuvchi ID(lar) | summa | to‘lov muddati | eslatma sanasi</code>",
                {"collection_id": collection_id},
            )
        else:
            status = "closed" if action == "close" else "active"
            self.repo.update_collection(collection_id, {"status": status})
            self._send(chat_id, f"✅ Yig‘im holati: {status}.")

    def _settings_callback(self, chat_id: int, telegram_id: int, data: str) -> None:
        if data == "settings:toggle:greetings":
            current = bool(self.repo.get_setting("birthday_greetings_enabled", False))
            self.repo.set_setting("birthday_greetings_enabled", not current)
        elif data == "settings:toggle:private":
            current = bool(self.repo.get_setting("birthday_private_enabled", True))
            self.repo.set_setting("birthday_private_enabled", not current)
        elif data == "settings:toggle:exclude":
            current = bool(self.repo.get_setting("exclude_celebrants", True))
            self.repo.set_setting("exclude_celebrants", not current)
        elif data == "settings:toggle:automation":
            current = bool(self.repo.get_setting("automation_enabled", False))
            self.repo.set_setting("automation_enabled", not current)
        elif re.fullmatch(r"settings:scope:(private|group|both)", data):
            self.repo.set_setting("notification_scope", data.rsplit(":", 1)[1])
        elif data == "settings:reminder_text":
            self._set_admin_state(
                telegram_id,
                chat_id,
                "admin_reminder_text",
                "✍️ Eslatma matnini kiriting. Quyidagi maydonlar ishlaydi:\n"
                "<code>{birthday_person} {birthday_date} {amount} {deadline} {card_number} {cardholder}</code>",
            )
            return
        elif data == "settings:followups":
            self._set_admin_state(
                telegram_id,
                chat_id,
                "admin_followups",
                "⏰ Asosiy eslatmadan keyingi kunlarni vergul bilan kiriting. Masalan: <code>2,5</code>",
            )
            return
        self._bot_settings(chat_id)

    def _handle_callback(self, callback: dict[str, Any]) -> None:
        callback_id = str(callback.get("id", ""))
        try:
            self.telegram.answer_callback(callback_id)
        except Exception:
            logger.warning("Callback acknowledgement failed")
        data = str(callback.get("data", ""))
        user = callback.get("from") or {}
        telegram_id = int(user.get("id", 0))
        message = callback.get("message") or {}
        chat_id = int((message.get("chat") or {}).get("id", telegram_id))
        if len(data) > 64 or not re.fullmatch(r"[A-Za-z0-9:_-]+", data):
            self._send(chat_id, "❌ Noto‘g‘ri tugma ma’lumoti.")
            return
        member = self._member(telegram_id)
        if data.startswith("register:"):
            action = data.rsplit(":", 1)[1]
            if action == "no":
                self.repo.clear_state(telegram_id)
                self._send(chat_id, "🌷 Ushbu bot Raqamli iqtisodiyot va axborot xavfsizligi kafedrasining ayol xodimlari tug‘ilgan kunlari uchun pul yig‘ishga mo‘ljallangan.\n\n💐 E’tiboringiz uchun tashakkur!")
            elif action in ("yes", "edit"):
                self.repo.set_state(telegram_id, "registration_name")
                self._send(chat_id, "👤 Ismingiz va familiyangizni kiriting.")
            elif action == "confirm":
                state = self.repo.get_state(telegram_id) or {}
                if state.get("state") != "registration_confirm":
                    self._send(chat_id, "❌ Tasdiqlanadigan ma’lumot topilmadi. /start ni qayta yuboring.")
                else:
                    self._submit_registration(chat_id, telegram_id, state)
            return
        if data.startswith(("admin:", "member:", "payment:", "collection:", "settings:")):
            if not self._is_admin(telegram_id):
                self._send(chat_id, "⛔ Administrator ruxsati talab qilinadi.")
                return
            if data.startswith("admin:"):
                self._admin_callback(chat_id, telegram_id, data)
            elif data.startswith("member:"):
                self._member_callback(chat_id, telegram_id, data)
            elif data.startswith("payment:"):
                self._payment_callback(chat_id, data)
            elif data.startswith("collection:"):
                self._collection_callback(chat_id, data)
            else:
                self._settings_callback(chat_id, telegram_id, data)
            return
        if not self._approved(member) and not self._is_admin(telegram_id):
            self._deny_member(chat_id)
            return
        if data == "menu:birthdays":
            self._birthdays(chat_id)
        elif data == "menu:home":
            self._welcome(chat_id, telegram_id, member)
        elif data == "menu:payment":
            if member:
                self._payment(chat_id, member)
            else:
                self._send(chat_id, "ℹ️ Shaxsiy to‘lov holati uchun administrator xodim sifatida ham ro‘yxatda bo‘lishi kerak.")
        elif data == "menu:history":
            if member:
                self._history(chat_id, member)
            else:
                self._send(chat_id, "ℹ️ Shaxsiy tarix uchun administrator xodim sifatida ham ro‘yxatda bo‘lishi kerak.")
        elif data == "menu:calendar":
            self._calendar_menu(chat_id)
        elif data.startswith("calendar:"):
            month = int(data.rsplit(":", 1)[1])
            if 1 <= month <= 12:
                self._calendar_month(chat_id, month)
        elif data.startswith("menu:status:"):
            if member:
                self._status(chat_id, member, int(data.rsplit(":", 1)[1]))
        elif data == "menu:profile":
            if member:
                self._profile(chat_id, member)
        elif data.startswith("history:"):
            if member:
                self._history(chat_id, member, data.rsplit(":", 1)[1])
        elif data.startswith("pay:view:"):
            if member:
                self._payment(chat_id, member, data.rsplit(":", 1)[1])
        elif data.startswith("pay:receipt:"):
            if not member:
                self._send(chat_id, "ℹ️ Chek yuborish uchun xodim sifatida ro‘yxatdan o‘ting.")
                return
            collection_id = data.rsplit(":", 1)[1]
            collection = self.repo.get_collection(collection_id)
            if not collection or collection.get("status") != "active":
                self._send(chat_id, "❌ Yig‘im topilmadi.")
                return
            self._receipt_selection(chat_id, member, collection)
        elif data.startswith("pay:scope:"):
            if not member:
                self._deny_member(chat_id)
                return
            _, _, collection_id, selected_id = data.split(":", 3)
            collection = self.repo.get_collection(collection_id)
            if not collection or collection.get("status") != "active":
                self._send(chat_id, "❌ Yig‘im topilmadi yoki faol emas.")
                return
            entries = self._collection_entries(collection)
            statuses, _, _, _ = self._payment_breakdown(member, collection)
            eligible = [row for row in entries if statuses.get(str(row["id"])) not in ("approved", "exempt")]
            selected = eligible if selected_id == "all" else [row for row in eligible if str(row["id"]) == selected_id]
            if entries and not selected:
                self._send(chat_id, "✅ Tanlangan to‘lov avval tasdiqlangan yoki topilmadi.")
                return
            birthday_ids = [row["id"] for row in selected]
            unit = integer_amount(collection.get("unit_amount"), DEFAULT_UNIT_AMOUNT)
            amount = unit * len(selected) if entries else self.reminders.personal_amount(collection, member)
            scope = "collection" if selected_id == "all" else "birthday"
            self.repo.set_state(
                telegram_id,
                "payment_receipt_confirm",
                {"collection_id": collection_id, "birthday_ids": birthday_ids, "amount": amount, "payment_scope": scope},
            )
            self._send(
                chat_id,
                f"💰 To‘lov miqdori: <b>{money(amount)} so‘m</b>\n\nSummani tasdiqlaysizmi?",
                inline([[('✅ Tasdiqlash', f"pay:confirm:{collection_id}:{selected_id}")], [('⬅️ Orqaga', f"pay:receipt:{collection_id}")]]),
            )
        elif data.startswith("pay:confirm:"):
            state = self.repo.get_state(telegram_id) or {}
            parts = data.split(":", 3)
            state_data = state.get("data") or {}
            if state.get("state") != "payment_receipt_confirm" or str(state_data.get("collection_id")) != parts[2]:
                self._send(chat_id, "❌ To‘lov tanlovi eskirgan. Qayta tanlang.")
                return
            self.repo.set_state(telegram_id, "payment_receipt", state_data)
            self._send(chat_id, "📎 To‘lov chekini rasm yoki PDF hujjat ko‘rinishida yuboring.")

    def _finish_registration(self, chat_id: int, telegram_id: int, state: dict[str, Any], text: str) -> None:
        birthday = valid_birthday_input(text)
        if not birthday:
            self._send(chat_id, "❌ Sana noto‘g‘ri. DD.MM.YYYY formatida qayta kiriting.")
            return
        full_name = str((state.get("data") or {}).get("full_name", "")).strip()
        self.repo.set_state(telegram_id, "registration_confirm", {"full_name": full_name, "birthday": birthday.isoformat()})
        self._send(
            chat_id,
            "🌸 <b>Ma’lumotlaringizni tekshiring!</b>\n\n"
            f"👤 Ism-familiya: {html.escape(full_name)}\n\n"
            f"🎂 Tug‘ilgan sana: {birthday:%d.%m.%Y}",
            inline([[("✅ Tasdiqlash", "register:confirm"), ("✏️ Tahrirlash", "register:edit")]]),
        )

    def _submit_registration(self, chat_id: int, telegram_id: int, state: dict[str, Any]) -> None:
        values = state.get("data") or {}
        full_name = str(values.get("full_name", "")).strip()
        birthday = parse_date(values.get("birthday"))
        if not full_name or not birthday:
            self.repo.clear_state(telegram_id)
            self._send(chat_id, "❌ Ma’lumotlar to‘liq emas. /start ni qayta yuboring.")
            return
        existing = self._member(telegram_id)
        if existing and existing.get("approval_status") == "pending":
            self.repo.clear_state(telegram_id)
            self._send(chat_id, "⏳ So‘rovingiz avval yuborilgan va administrator tasdig‘ini kutmoqda.")
            return
        if existing and existing.get("approval_status") == "rejected":
            member = self.repo.update_member(existing["id"], {"full_name": full_name, "birthday": birthday.isoformat(), "is_active": False, "approval_status": "pending", "requested_at": datetime.now().isoformat()}) or existing
            match_status = "linked"
        else:
            member, match_status = self.repo.request_registration(telegram_id, full_name, birthday.isoformat())
        self.repo.clear_state(telegram_id)
        self._send(chat_id, "✅ Ma’lumotlaringiz qabul qilindi.\n\n⏳ Administrator tasdig‘ini kuting.\n\n💐 Tashakkur!")
        self._send(
            self.settings.admin_id,
            "🔔 <b>YANGI ISHTIROKCHI</b>\n\n"
            f"👤 Ism-familiya: {html.escape(full_name)}\n\n"
            f"🎂 Tug‘ilgan sana: {birthday:%d.%m.%Y}\n\n"
            "🎁 Tug‘ilgan kun uchun pul yig‘ishda ishtiroki: Ha\n\n"
            f"Jadval bilan bog‘lanish: {'aniq moslik' if match_status == 'linked' else 'qo‘lda tekshirish kerak'}",
            inline([[("✅ Tasdiqlash", f"member:approve:{member['id']}"), ("❌ Rad etish", f"member:reject:{member['id']}")]]),
        )

    def _handle_receipt(self, chat_id: int, message: dict[str, Any], member: dict[str, Any], state: dict[str, Any]) -> None:
        photos = message.get("photo") or []
        document = message.get("document") or {}
        mime_type = str(document.get("mime_type") or "")
        if document and mime_type not in ("application/pdf", "image/jpeg", "image/png", "image/webp"):
            self._send(chat_id, "❌ Chek faqat rasm yoki PDF formatida qabul qilinadi.")
            return
        file_id = photos[-1].get("file_id") if photos else document.get("file_id")
        if not file_id:
            self._send(chat_id, "❌ Iltimos, chekni rasm yoki hujjat sifatida yuboring.")
            return
        collection_id = (state.get("data") or {}).get("collection_id")
        collection = self.repo.get_collection(collection_id)
        if not collection or collection.get("status") != "active":
            self.repo.clear_state(int(message["from"]["id"]))
            self._send(chat_id, "❌ Ushbu yig‘im faol emas.")
            return
        state_data = state.get("data") or {}
        amount = integer_amount(state_data.get("amount"), self.reminders.personal_amount(collection, member))
        birthday_ids = state_data.get("birthday_ids") or []
        payment_scope = str(state_data.get("payment_scope") or "collection")
        payment = self.repo.save_receipt(
            member["id"],
            collection_id,
            amount,
            file_id,
            birthday_ids=birthday_ids,
            payment_scope=payment_scope,
        )
        self.repo.clear_state(int(message["from"]["id"]))
        self._send(chat_id, "✅ To‘lov chekingiz qabul qilindi!\n\n⏳ Administrator tasdig‘i kutilmoqda.")
        self.telegram.copy_message(self.settings.admin_id, chat_id, int(message["message_id"]))
        selected_names = []
        for birthday_id in birthday_ids:
            entry = self.repo.get_birthday_entry(birthday_id)
            if entry:
                selected_names.append(str(entry.get("full_name") or "—"))
        self._send(
            self.settings.admin_id,
            "🔔 <b>YANGI TO‘LOV</b>\n\n"
            f"👤 Xodim: {html.escape(str(member.get('full_name', '—')))}\n"
            f"🎂 Yig‘im: {html.escape(str(collection.get('title', '—')))}\n"
            f"💐 Qamrov: {html.escape(', '.join(selected_names) or 'Butun yig‘im')}\n"
            f"💰 Summa: {money(amount)} so‘m\n\n"
            "📎 To‘lov cheki yuqorida biriktirilgan.",
            inline([[("✅ Tasdiqlash", f"payment:approve:{payment['id']}"), ("❌ Rad etish", f"payment:reject:{payment['id']}")]]),
        )

    def _handle_schedule_file(self, chat_id: int, telegram_id: int, message: dict[str, Any]) -> None:
        document = message.get("document") or {}
        file_name = str(document.get("file_name") or "").strip()
        if not file_name.lower().endswith(".xlsx") or not document.get("file_id"):
            self._send(chat_id, "❌ Iltimos, jadvalni .xlsx formatida yuboring.")
            return
        try:
            content = self.telegram.download_file(str(document["file_id"]))
            rows = parse_schedule_xlsx(content)
        except (TelegramError, ScheduleImportError) as exc:
            self._send(chat_id, f"❌ {html.escape(str(exc))}")
            return
        self.repo.set_state(telegram_id, "admin_import_confirm", {"file_name": file_name, "rows": rows})
        preview = []
        for row in rows[:12]:
            year = f".{row['birth_year']}" if row.get("birth_year") else ""
            preview.append(f"• {html.escape(str(row['full_name']))} — {row['birth_day']:02d}.{row['birth_month']:02d}{year}")
        more = f"\n… va yana {len(rows) - 12} ta" if len(rows) > 12 else ""
        self._send(chat_id, f"👁 <b>IMPORTNI OLDINDAN KO‘RISH</b>\n\nJami: {len(rows)} ta xodim\n\n" + "\n".join(preview) + more, inline([[("✅ Importni tasdiqlash", "admin:import_confirm"), ("❌ Bekor qilish", "admin:panel")]]))

    def _handle_admin_state(self, chat_id: int, telegram_id: int, state: dict[str, Any], text: str) -> None:
        name = state.get("state")
        try:
            if name == "admin_payment_rejection_reason":
                reason = text.strip()
                if not 3 <= len(reason) <= 500:
                    raise ValueError
                payment_id = (state.get("data") or {}).get("payment_id")
                payment = self.repo.update_payment(payment_id, "rejected", reason)
                if not payment:
                    raise ValueError
                member = self.repo.get_member(payment.get("member_id")) or {}
                collection = self.repo.get_collection(payment.get("collection_id")) or {}
                if member.get("telegram_id"):
                    self._send(
                        int(member["telegram_id"]),
                        "⚠️ To‘lov chekingiz rad etildi.\n\n"
                        f"📅 Yig‘im: {html.escape(str(collection.get('title', '—')))}\n"
                        f"📝 Sabab: {html.escape(reason)}\n\n"
                        "Iltimos, chekni tuzatib qayta yuboring.",
                        inline([[('📎 Qayta chek yuborish', f"pay:receipt:{payment['collection_id']}")]]),
                    )
                reply = "✅ Chek rad etildi va sabab xodimga yuborildi."
            elif name == "admin_schedule":
                days = [int(value.strip()) for value in text.split(",")]
                if len(days) != 2 or len(set(days)) != 2 or any(day < 1 or day > 31 for day in days):
                    raise ValueError
                self.repo.set_setting("monthly_collection_days", sorted(days))
                reply = f"✅ Yig‘im kunlari: {min(days)} va {max(days)}."
            elif name == "admin_amount":
                amount = integer_amount(text.replace(" ", ""), -1)
                if amount <= 0:
                    raise ValueError
                self.repo.set_setting("default_amount", amount)
                reply = f"✅ Standart to‘lov miqdori: {money(amount)} so‘m."
            elif name == "admin_card":
                number, holder = [value.strip() for value in text.split("|", 1)]
                normalized = re.sub(r"[ -]", "", number)
                if not normalized.isdigit() or not 12 <= len(normalized) <= 19 or len(holder) < 3:
                    raise ValueError
                self.repo.set_setting("payment_card", {"number": number, "holder": holder})
                reply = "✅ Karta ma’lumotlari saqlandi."
            elif name == "admin_group":
                group_id = int(text.strip())
                if group_id >= 0:
                    raise ValueError
                self.repo.set_setting("group_chat_id", group_id)
                reply = "✅ Telegram guruhi saqlandi."
            elif name == "admin_birthday":
                birthday = valid_birthday_input(text)
                if not birthday:
                    raise ValueError
                self.repo.update_member((state.get("data") or {})["member_id"], {"birthday": birthday.isoformat()})
                reply = "✅ Tug‘ilgan sana yangilandi."
            elif name == "admin_member_edit":
                parts = [value.strip() for value in text.split("|")]
                if len(parts) != 3 or len(parts[0]) < 3:
                    raise ValueError
                birthday = valid_birthday_input(parts[1])
                telegram_value = int(parts[2])
                if not birthday:
                    raise ValueError
                current = self.repo.get_member((state.get("data") or {})["member_id"])
                duplicate = self._member(telegram_value)
                if duplicate and current and str(duplicate["id"]) != str(current["id"]):
                    raise ValueError
                self.repo.update_member(
                    (state.get("data") or {})["member_id"],
                    {"full_name": parts[0], "birthday": birthday.isoformat(), "telegram_id": telegram_value},
                )
                reply = "✅ Xodim ma’lumotlari yangilandi."
            elif name == "admin_followups":
                offsets = [int(value.strip()) for value in text.split(",") if value.strip()]
                if not offsets or any(value < 1 or value > 30 for value in offsets):
                    raise ValueError
                self.repo.set_setting("follow_up_offsets", sorted(set(offsets)))
                reply = "✅ Keyingi eslatma oraliqlari saqlandi."
            elif name == "admin_reminder_text":
                if not 10 <= len(text) <= 3000:
                    raise ValueError
                self.repo.set_setting("reminder_message", text)
                reply = "✅ Eslatma matni saqlandi."
            elif name == "admin_test_mode":
                month_text, period_text = [value.strip() for value in text.split("|", 1)]
                year, month = [int(value) for value in month_text.split("-", 1)]
                period = int(period_text)
                if not 2020 <= year <= 2100 or not 1 <= month <= 12 or period not in (1, 2):
                    raise ValueError
                entries = scheduled_entries(self.repo.list_birthday_entries(), year, month, period)
                unit = integer_amount(self.repo.get_setting("default_amount", DEFAULT_UNIT_AMOUNT), DEFAULT_UNIT_AMOUNT)
                if not entries:
                    reply = "🧪 Tanlangan davrda tug‘ilgan kun mavjud emas. Haqiqiy yozuv yaratilmadi."
                else:
                    test_collection = {
                        "id": "test", "title": f"{MONTHS[month - 1]} sinov", "collection_month": month,
                        "collection_period": period, "birthday_entry_ids": [row["id"] for row in entries],
                        "birthday_count": len(entries), "unit_amount": unit, "amount": collection_amount(len(entries), unit),
                        "deadline": f"{year}-{month:02d}-{period_bounds(year, month, period)[1]:02d}", "test_mode": True,
                        "exclude_celebrants": False,
                    }
                    admin_member = self._member(telegram_id) or {"id": "admin", "full_name": "Administrator"}
                    self._send(chat_id, "🧪 <b>SINOV REJIMI</b>\n\nHaqiqiy to‘lov va hisobotlarga yozilmadi.\n\n" + self.reminders._message(test_collection, admin_member))
                    reply = f"✅ Hisob: {len(entries)} × {money(unit)} = {money(collection_amount(len(entries), unit))} so‘m."
            elif name == "admin_add_member":
                parts = [value.strip() for value in text.split("|")]
                if len(parts) not in (2, 3) or len(parts[0]) < 3:
                    raise ValueError
                birthday = valid_birthday_input(parts[1])
                if not birthday:
                    raise ValueError
                telegram_value = int(parts[2]) if len(parts) == 3 and parts[2] else None
                if telegram_value and self._member(telegram_value):
                    raise ValueError
                row = self.repo.create_pending_member(telegram_value, parts[0], birthday.isoformat())
                self.repo.update_member(row["id"], {"is_active": True, "approval_status": "approved"})
                reply = "✅ Xodim qo‘shildi."
            elif name in ("admin_new_collection", "admin_edit_collection"):
                parts = [value.strip() for value in text.split("|")]
                if len(parts) != 5 or len(parts[0]) < 3:
                    raise ValueError
                member_ids = [value.strip() for value in parts[1].split(",") if value.strip()]
                if not member_ids or any(not self.repo.get_member(value) for value in member_ids):
                    raise ValueError
                amount = float(parts[2].replace(" ", "").replace(",", "."))
                deadline = date.fromisoformat(parts[3])
                reminder_date = date.fromisoformat(parts[4])
                if amount <= 0 or reminder_date > deadline:
                    raise ValueError
                follow_offsets = self.repo.get_setting("follow_up_offsets", []) or []
                follow_dates = []
                for offset in follow_offsets:
                    try:
                        follow_dates.append((reminder_date.fromordinal(reminder_date.toordinal() + int(offset))).isoformat())
                    except (TypeError, ValueError):
                        pass
                collection_values = {
                        "title": parts[0],
                        "birthday_member_id": member_ids[0],
                        "birthday_member_ids": member_ids,
                        "amount": amount,
                        "deadline": deadline.isoformat(),
                        "reminder_date": reminder_date.isoformat(),
                        "follow_up_dates": follow_dates,
                        "exclude_celebrants": bool(self.repo.get_setting("exclude_celebrants", True)),
                        "notification_scope": self.repo.get_setting("notification_scope", "private"),
                    }
                if name == "admin_new_collection":
                    collection_values["status"] = "active"
                    collection = self.repo.create_collection(collection_values)
                    reply = f"✅ “{html.escape(str(collection.get('title')))}” yig‘imi yaratildi va faollashtirildi."
                else:
                    collection = self.repo.update_collection(
                        (state.get("data") or {})["collection_id"], collection_values
                    )
                    reply = f"✅ “{html.escape(str((collection or {}).get('title', parts[0])))}” yig‘imi yangilandi."
            else:
                self.repo.clear_state(telegram_id)
                return
        except (ValueError, TypeError, KeyError):
            self._send(chat_id, "❌ Ma’lumot formati noto‘g‘ri. Ko‘rsatilgan formatda qayta kiriting yoki /start bilan bekor qiling.")
            return
        self.repo.clear_state(telegram_id)
        self._send(chat_id, reply)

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
            self._start(chat_id, user)
            return
        member = self._member(telegram_id)
        state = self.repo.get_state(telegram_id)
        if state and state.get("state") == "registration_name":
            if not 3 <= len(text) <= 100 or any(char.isdigit() for char in text):
                self._send(chat_id, "❌ Ism va familiyani to‘liq, raqamlarsiz kiriting.")
                return
            self.repo.set_state(telegram_id, "registration_birthday", {"full_name": text})
            self._send(chat_id, "🎂 Tug‘ilgan sanangizni DD.MM.YYYY formatida kiriting:")
            return
        if state and state.get("state") == "registration_birthday":
            self._finish_registration(chat_id, telegram_id, state, text)
            return
        if state and state.get("state") == "registration_confirm":
            self._send(chat_id, "ℹ️ Ma’lumotni tasdiqlash yoki tahrirlash tugmasini bosing.")
            return
        if state and state.get("state") == "payment_receipt":
            if not self._approved(member):
                self._deny_member(chat_id)
                return
            self._handle_receipt(chat_id, message, member, state)
            return
        if state and str(state.get("state", "")).startswith("admin_"):
            if not self._is_admin(telegram_id):
                self.repo.clear_state(telegram_id)
                self._send(chat_id, "⛔ Administrator ruxsati talab qilinadi.")
                return
            if state.get("state") == "admin_import_file":
                self._handle_schedule_file(chat_id, telegram_id, message)
            elif state.get("state") == "admin_import_confirm":
                self._send(chat_id, "ℹ️ Importni tasdiqlash yoki bekor qilish tugmasini bosing.")
            else:
                self._handle_admin_state(chat_id, telegram_id, state, text)
            return
        if not self._approved(member) and not self._is_admin(telegram_id):
            self._deny_member(chat_id)
            return
        if command == "/birthdays":
            self._birthdays(chat_id)
        elif command == "/payment":
            if member:
                self._payment(chat_id, member)
            else:
                self._send(chat_id, "ℹ️ Shaxsiy to‘lov holati uchun administrator xodim sifatida ham ro‘yxatda bo‘lishi kerak.")
        elif command == "/status":
            if member:
                self._status(chat_id, member)
        elif command == "/history":
            if member:
                self._history(chat_id, member)
            else:
                self._send(chat_id, "ℹ️ Shaxsiy tarix uchun administrator xodim sifatida ham ro‘yxatda bo‘lishi kerak.")
        elif command == "/calendar":
            self._calendar_menu(chat_id)
        elif command == "/profile":
            if member:
                self._profile(chat_id, member)
        elif command:
            self._send(chat_id, "❓ Noma’lum buyruq. /start orqali menyuni oching.")
        else:
            self._welcome(chat_id, telegram_id, member)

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
