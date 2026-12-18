"""Administrator panel. Every entry point here is reached only after
BotService has verified ADMIN_ID on the server side."""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .billing import integer_amount, normalize_name
from .database import DatabaseError
from .dates import MONTHS, PERIOD_MONTHS, birthday_in_period, money, parse_date, period_key, period_start_year, shift_month, valid_birthday_input
from .formatting import STATUS_ICONS, birthday_line, month_icon, name_status, short_name
from .keyboards import admin_back, admin_menu, inline, main_menu
from .ledger import Ledger
from .telegram import TelegramError

if TYPE_CHECKING:  # pragma: no cover
    from .service import BotService


logger = logging.getLogger(__name__)

FIRST_PERIOD = 2026
MAX_AMOUNT = 100_000_000
FORMAT_ERROR = "❌ Ma’lumot formati noto‘g‘ri. Ko‘rsatilgan formatda qayta kiriting yoki /admin bilan bekor qiling."
MODES = {
    "mark": "💰 <b>TO‘LOVNI BELGILASH</b>",
    "mon": "📋 <b>TO‘LOVLAR MONITORINGI</b>",
    "unp": "❌ <b>TO‘LAMAGANLAR</b>",
}


def employee_values(full_name: str, birthday: Any) -> dict[str, Any]:
    parts = full_name.split()
    return {
        "full_name": full_name,
        "normalized_name": normalize_name(full_name),
        "last_name": parts[0],
        "first_name": parts[1],
        "birth_day": birthday.day,
        "birth_month": birthday.month,
        "birth_year": birthday.year,
    }


class AdminController:
    def __init__(self, service: "BotService") -> None:
        self.s = service
        self.repo = service.repo
        self.telegram = service.telegram
        self.settings = service.settings

    def send(self, chat_id: int, text: str, keyboard: dict[str, Any] | None = None) -> None:
        self.s.send(chat_id, text, keyboard)

    def show(self, chat_id: int, text: str, keyboard: dict[str, Any], message_id: int | None) -> None:
        """Update the pressed message in place; fall back to a new message."""
        if message_id and len(text) <= 4096:
            try:
                self.telegram.edit_message(chat_id, message_id, text, keyboard)
                return
            except TelegramError:
                logger.warning("Message edit failed; sending a new one")
        self.send(chat_id, text, keyboard)

    def panel(self, chat_id: int) -> None:
        self.send(chat_id, "⚙️ <b>ADMIN PANEL</b>\n\n👇 Kerakli bo‘limni tanlang:", admin_menu())

    # ------------------------------------------------------------------
    # participants
    # ------------------------------------------------------------------
    def people(self, chat_id: int) -> None:
        employees = self.s.ledger().employees()
        linked = sum(bool(row.get("linked_member_id")) for row in employees)
        waiting = self._waiting_members(employees)
        lines = [
            f"👥 <b>ISHTIROKCHILAR — {len(employees)} nafar</b>\n",
            f"🟢 Telegramga bog‘langan: {linked} · ⚪️ bog‘lanmagan: {len(employees) - linked}\n",
        ]
        lines.extend(f"{row['source_id']}. {birthday_line(row)} {'🟢' if row.get('linked_member_id') else '⚪️'}" for row in employees)
        rows = []
        if waiting:
            rows.append([(f"⏳ Tasdiqlash kutilmoqda: {len(waiting)}", "admin:requests")])
        rows.extend([[("✏️ Tahrirlash", "admin:edit"), ("➕ Xodim qo‘shish", "admin:add")], *admin_back()])
        self.send(chat_id, "\n".join(lines), inline(rows))

    def _waiting_members(self, employees: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Pending requests and approved accounts that no employee is linked to."""
        linked = {str(row["linked_member_id"]) for row in employees if row.get("linked_member_id")}
        return [
            row for row in self.repo.list_members()
            if row.get("telegram_id")
            and (row.get("approval_status") == "pending" or (row.get("is_active") and str(row["id"]) not in linked))
        ]

    def requests(self, chat_id: int) -> None:
        waiting = self._waiting_members(self.s.ledger().employees())
        if not waiting:
            self.send(chat_id, "✅ Kutilayotgan so‘rovlar yo‘q.", inline(admin_back("admin:people")))
        for member in waiting:
            self.show_request(chat_id, member)

    @staticmethod
    def _match(member: dict[str, Any], employees: list[dict[str, Any]]) -> dict[str, Any] | None:
        """The free employee with the same full birth date and a common name part."""
        birthday = parse_date(member.get("birthday"))
        names = set(normalize_name(str(member.get("full_name") or "")).split())
        found = [
            row for row in employees
            if birthday and str(row.get("linked_member_id") or member["id"]) == str(member["id"])
            and (int(row["birth_day"]), int(row["birth_month"]), int(row.get("birth_year") or 0)) == (birthday.day, birthday.month, birthday.year)
            and names & set(normalize_name(short_name(row)).split())
        ]
        return found[0] if len(found) == 1 else None

    def show_request(self, chat_id: int, member: dict[str, Any]) -> None:
        birthday = parse_date(member.get("birthday"))
        match = self._match(member, self.s.ledger().employees())
        rows = []
        if match:
            rows.append([(f"✅ Tasdiqlash: {short_name(match)}", f"member:link:{member['id']}:{match['id']}")])
        rows.append([("🔗 Xodimni tanlash", f"member:pick:{member['id']}")])
        rows.append([("❌ Rad etish", f"member:reject:{member['id']}")])
        self.send(
            chat_id,
            "🔔 <b>YANGI ISHTIROKCHI</b>\n\n"
            f"👤 {html.escape(str(member.get('full_name') or '—'))}\n"
            f"🎂 {birthday.strftime('%d.%m.%Y') if birthday else '—'}\n\n"
            + (f"🔎 Ro‘yxatdagi mos xodim: <b>{birthday_line(match)}</b>" if match else "⚠️ Ro‘yxatda mos bo‘sh xodim topilmadi."),
            inline(rows),
        )

    def _notify_member(self, member: dict[str, Any], text: str, keyboard: dict[str, Any] | None = None) -> None:
        if not member.get("telegram_id"):
            return
        try:
            self.send(int(member["telegram_id"]), text, keyboard)
        except TelegramError:
            logger.warning("Member notification failed")

    def member_callback(self, chat_id: int, data: str) -> None:
        parts = data.split(":")
        action = parts[1]
        back = inline(admin_back("admin:people"))
        member = self.repo.get_member(parts[2]) if len(parts) > 2 else None
        if not member:
            self.send(chat_id, "❌ So‘rov topilmadi.", back)
            return
        name = html.escape(str(member.get("full_name") or "—"))
        ledger = self.s.ledger()
        if action == "link" and len(parts) == 4:
            employee = self.repo.get_employee(int(parts[3]))
            if not employee or not employee.get("is_active", True):
                self.send(chat_id, "❌ Xodim topilmadi.", back)
                return
            current = ledger.employee_of(member)
            if current and str(current["id"]) != str(employee["id"]):
                self.send(chat_id, f"❌ Bu foydalanuvchi allaqachon {html.escape(short_name(current))} bilan bog‘langan.", back)
                return
            if not current and not self.repo.link_employee(employee["id"], member["id"]):
                self.send(chat_id, f"❌ {html.escape(short_name(employee))} boshqa Telegram foydalanuvchisiga bog‘langan.", back)
                return
            self.repo.update_member(member["id"], {"is_active": True, "approval_status": "approved", "full_name": employee["full_name"]})
            self.send(chat_id, f"✅ {html.escape(short_name(employee))} tasdiqlandi.", back)
            self._notify_member(
                member, "🌸 Ma’lumotlaringiz tasdiqlandi!\n\n👇 Kerakli bo‘limni tanlang:",
                main_menu(self.s.is_admin(int(member.get("telegram_id") or 0))),
            )
        elif action in ("pick", "approve"):  # "approve" comes from older messages
            free = [row for row in ledger.employees() if str(row.get("linked_member_id") or member["id"]) == str(member["id"])]
            rows = [[(short_name(row), f"member:link:{member['id']}:{row['id']}")] for row in free]
            text = f"🔗 <b>{name}</b> — ro‘yxatdagi qaysi xodim?" if free else "ℹ️ Barcha xodimlar allaqachon bog‘langan."
            self.send(chat_id, text, inline([*rows, *admin_back("admin:people")]))
        elif action == "reject":
            if member.get("telegram_id") == self.settings.admin_id or ledger.employee_of(member):
                self.send(chat_id, "ℹ️ Bog‘langan foydalanuvchini «Tahrirlash» bo‘limi orqali uzing.", back)
                return
            self.repo.update_member(member["id"], {"is_active": False, "approval_status": "rejected"})
            self.send(chat_id, f"❌ {name} so‘rovi rad etildi.", back)
            self._notify_member(member, "❌ Ro‘yxatdan o‘tish so‘rovingiz rad etildi.\n\nMa’lumotlarni qayta yuborish uchun /start buyrug‘ini bosing.")
        else:
            self.send(chat_id, "ℹ️ Bu tugma eskirgan.", back)

    def edit_list(self, chat_id: int) -> None:
        people = sorted(self.s.ledger().all_employees().values(), key=lambda row: int(row["source_id"]))
        rows = [[(f"{'' if row.get('is_active', True) else '🔴 '}{short_name(row)}", f"adm:emp:{row['id']}")] for row in people]
        self.send(chat_id, "✏️ Xodimni tanlang:", inline([*rows, *admin_back("admin:people")]))

    def employee_card(self, chat_id: int, employee: dict[str, Any], message_id: int | None = None) -> None:
        active = employee.get("is_active", True)
        key = employee["id"]
        rows = [[("✏️ Ism va sanani o‘zgartirish", f"adm:eedit:{key}")]]
        if employee.get("linked_member_id"):
            rows.append([("🔓 Telegramdan uzish", f"adm:eask:unlink:{key}")])
        rows.append([("🔴 Nofaol qilish", f"adm:eask:off:{key}") if active else ("🟢 Faol qilish", f"adm:eset:on:{key}")])
        self.show(
            chat_id,
            f"👤 <b>{html.escape(str(employee['full_name']))}</b>\n\n"
            f"🎂 {int(employee['birth_day']):02d}.{int(employee['birth_month']):02d}.{employee.get('birth_year') or '—'}\n"
            f"📱 Telegram: {'🟢' if employee.get('linked_member_id') else '⚪️'}\n"
            f"📌 Holati: {'faol' if active else 'nofaol'}",
            inline([*rows, *admin_back("admin:edit")]),
            message_id,
        )

    def employee_action(self, chat_id: int, action: str, employee: dict[str, Any], message_id: int | None) -> None:
        member_id = employee.get("linked_member_id")
        if action == "unlink" and member_id:
            # The account may register again; payments belong to the employee and stay.
            self.repo.update_member(member_id, {"is_active": False, "approval_status": "rejected"})
            self.repo.update_employee(employee["id"], {"linked_member_id": None})
        elif action in ("on", "off"):
            self.repo.update_employee(employee["id"], {"is_active": action == "on"})
            if member_id:
                self.repo.update_member(member_id, {"is_active": action == "on", "approval_status": "approved" if action == "on" else "deactivated"})
        self.employee_card(chat_id, self.repo.get_employee(employee["id"]) or employee, message_id)

    # ------------------------------------------------------------------
    # payments: marking, monitoring, debtors
    # ------------------------------------------------------------------
    def month_menu(self, chat_id: int, mode: str, start_year: int, message_id: int | None) -> None:
        current = period_start_year(self.s.today())
        start_year = max(FIRST_PERIOD, min(current, start_year))
        events = self.s.ledger().events(start_year)
        buttons = []
        for month in PERIOD_MONTHS:
            count = sum(event["date"].month == month for event in events)
            if count:
                buttons.append((f"{month_icon(month)} {MONTHS[month - 1]} — {count} ta", f"adm:pm:{mode}:{start_year}:{month}"))
        rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
        around = [
            (f"{'◀️' if year < start_year else '▶️'} {period_key(year)}", f"adm:pl:{mode}:{year}")
            for year in (start_year - 1, start_year + 1) if FIRST_PERIOD <= year <= current
        ]
        if around:
            rows.append(around)
        self.show(chat_id, f"{MODES[mode]}\n\nOyni tanlang:", inline([*rows, *admin_back()]), message_id)

    def event_menu(self, chat_id: int, mode: str, start_year: int, month: int, message_id: int | None) -> None:
        events = [row for row in self.s.ledger().events(start_year) if row["date"].month == month]
        rows = [[(f"🎂 {birthday_line(event['owner'])}", f"adm:pe:{mode}:{event['id']}")] for event in events]
        self.show(
            chat_id, f"{MODES[mode]}\n\n🎂 Tug‘ilgan kun egasini tanlang:",
            inline([*rows, *admin_back(f"adm:pl:{mode}:{start_year}")]), message_id,
        )

    def event_view(self, chat_id: int, mode: str, ledger: Ledger, event: dict[str, Any], message_id: int | None) -> None:
        summary = ledger.event_summary(event)
        title = f"🎂 <b>{birthday_line(event['owner'])}</b>"
        back = admin_back(f"adm:pm:{mode}:{str(event['accounting_period'])[:4]}:{event['date'].month}")
        rows: list[list[tuple[str, str]]] = []
        if mode == "unp":
            names = [html.escape(short_name(person)) for person, status, _ in summary["rows"] if status == "unpaid"]
            if names:
                listing = "\n".join(f"{index}. {name}" for index, name in enumerate(names, 1))
                text = f"❌ <b>{html.escape(short_name(event['owner']))} uchun to‘lamaganlar:</b>\n\n{listing}\n\nJami: {len(names)} nafar."
            else:
                text = f"{title}\n\n🌸 Barcha xodimlar to‘lagan."
        else:
            listing = "\n".join(name_status(person, status) for person, status, _ in summary["rows"])
            if mode == "mon":
                text = (
                    f"{title}\n\n"
                    f"👥 Ishtirokchilar: {summary['paid'] + summary['unpaid']} nafar\n\n"
                    f"✅ To‘laganlar: {summary['paid']} nafar\n\n"
                    f"❌ To‘lamaganlar: {summary['unpaid']} nafar\n\n"
                    f"💰 Yig‘ilgan: {money(summary['collected'])} so‘m\n\n"
                    f"⏳ Qolgan: {money(summary['remaining'])} so‘m\n\n{listing}"
                )
            else:
                text = f"{title}\n\n{listing}\n\n👇 Xodimni tanlang:"
                buttons = [
                    (f"{short_name(person)} {STATUS_ICONS[status]}", f"adm:pp:{event['id']}:{person['id']}")
                    for person, status, _ in summary["rows"]
                ]
                rows = [buttons[index:index + 2] for index in range(0, len(buttons), 2)]
        self.show(chat_id, text, inline([*rows, *back]), message_id)

    def payer_view(self, chat_id: int, ledger: Ledger, event: dict[str, Any], payer: dict[str, Any], message_id: int | None) -> None:
        status = ledger.status(event, payer)
        pair = f"{event['id']}:{payer['id']}"
        text = f"🎂 <b>{birthday_line(event['owner'])}</b>\n\n{name_status(payer, str(status))}\n\n"
        if status == "unpaid":
            text += f"💳 To‘lovni tasdiqlaysizmi?\n\nSumma: {money(event['required_amount'])} so‘m."
            rows = [[("✅ Tasdiqlash", f"adm:ps:paid:{pair}")], [("✏️ Boshqa summa", f"adm:pa:{pair}")]]
        else:
            row = ledger.payment(event, payer) or {}
            text += f"💰 {money(row.get('amount'))} so‘m"
            rows = [[("✏️ Summani o‘zgartirish", f"adm:pa:{pair}")], [("❌ To‘lovni bekor qilish", f"adm:ps:unpaid:{pair}")]]
        back = "🔙 Bekor qilish" if status == "unpaid" else "🔙 Orqaga"
        self.show(chat_id, text, inline([*rows, [(back, f"adm:pe:mark:{event['id']}")]]), message_id)

    def payment_flow(self, chat_id: int, telegram_id: int, parts: list[str], message_id: int | None) -> None:
        action = parts[1]
        if action in ("pl", "pm", "pe") and parts[2] not in MODES:
            raise ValueError
        if action == "pl":
            # Without a year the button belongs to the panel, whose message stays.
            year = int(parts[3]) if len(parts) > 3 else period_start_year(self.s.today())
            self.month_menu(chat_id, parts[2], year, message_id if len(parts) > 3 else None)
            return
        if action == "pm":
            self.event_menu(chat_id, parts[2], int(parts[3]), int(parts[4]), message_id)
            return
        ledger = self.s.ledger()
        event = ledger.find_event(int(parts[3] if action == "pe" else parts[-2]))
        if not event:
            self.send(chat_id, "❌ Ma’lumot topilmadi.", inline(admin_back()))
            return
        if action == "pe":
            self.event_view(chat_id, parts[2], ledger, event, message_id)
            return
        payer = ledger.all_employees().get(str(int(parts[-1])))
        status = ledger.status(event, payer) if payer else None
        if payer is None or status not in ("paid", "unpaid"):
            self.event_view(chat_id, "mark", ledger, event, message_id)  # 🎁 has nothing to mark
        elif action == "pp":
            self.payer_view(chat_id, ledger, event, payer, message_id)
        elif action == "pa":
            self.ask(
                chat_id, telegram_id, "admin_pay_amount", "💰 To‘lov summasini kiriting. Masalan: <code>101000</code>",
                {"event_id": event["id"], "payer_id": payer["id"]},
            )
        elif parts[2] in ("paid", "unpaid"):
            # A repeated tap must never overwrite an already recorded amount.
            if parts[2] != status:
                amount = int(event["required_amount"]) if parts[2] == "paid" else 0
                self.repo.set_payment(telegram_id, payer["id"], event["id"], parts[2], amount)
            fresh = self.s.ledger()
            self.event_view(chat_id, "mark", fresh, fresh.find_event(event["id"]) or event, message_id)
        else:
            raise ValueError

    # ------------------------------------------------------------------
    # receipts sent through the previous version of the bot
    # ------------------------------------------------------------------
    def receipts(self, chat_id: int) -> None:
        pending = self.repo.list_payments(status="pending")
        if not pending:
            self.send(chat_id, "✅ Kutilayotgan cheklar yo‘q.", inline(admin_back("admin:settings")))
        for payment in pending[:20]:
            member = self.repo.get_member(payment.get("member_id")) or {}
            names = "\n".join(birthday_line(event["owner"]) for event in self._receipt_events(payment)) or "—"
            self.send(
                chat_id,
                f"🧾 <b>{html.escape(str(member.get('full_name') or '—'))}</b>\n\n{names}\n\n💰 {money(payment.get('amount'))} so‘m",
                inline([
                    [("✅ Tasdiqlash", f"payment:approve:{payment['id']}"), ("❌ Rad etish", f"payment:reject:{payment['id']}")],
                    [("📎 Chekni ko‘rish", f"payment:show:{payment['id']}")],
                ]),
            )

    def _receipt_events(self, payment: dict[str, Any]) -> list[dict[str, Any]]:
        collection = self.repo.get_collection(payment.get("collection_id")) or {}
        year, month = collection.get("collection_year"), collection.get("collection_month")
        if not year or not month:
            return []
        ids = {str(value) for value in self.repo.receipt_employee_ids(payment, collection)}
        return [event for event in self.s.ledger().month_events(int(year), int(month)) if str(event["employee_id"]) in ids]

    def receipt_callback(self, chat_id: int, telegram_id: int, data: str) -> None:
        match = re.fullmatch(r"payment:(approve|reject|show):([A-Za-z0-9-]+)", data)
        payment = self.repo.get_payment_by_id(match.group(2)) if match else None
        back = inline(admin_back())
        if not match or not payment:
            self.send(chat_id, "❌ To‘lov topilmadi.", back)
            return
        action = match.group(1)
        if action == "show":
            try:
                self.telegram.send_file_by_id(chat_id, str(payment.get("receipt_file_id") or ""))
            except TelegramError:
                self.send(chat_id, "❌ Chekni ko‘rsatib bo‘lmadi.")
            return
        if payment.get("status") != "pending":
            self.send(chat_id, "ℹ️ Bu chek allaqachon ko‘rib chiqilgan.", back)
            return
        member = self.repo.get_member(payment.get("member_id")) or {}
        if action == "reject":
            self.repo.update_payment(payment["id"], "rejected")
            self.send(chat_id, "❌ Chek rad etildi.", back)
            self._notify_member(member, "⚠️ To‘lov chekingiz rad etildi. Iltimos, administratorga murojaat qiling.")
            return
        ledger = self.s.ledger()
        payer = ledger.employee_of(member) if member else None
        events = self._receipt_events(payment)
        if not payer or not events:
            self.send(chat_id, "⚠️ Chekni tug‘ilgan kunga bog‘lab bo‘lmadi. To‘lovni «💰 To‘lovni belgilash» orqali belgilang.", back)
            return
        amount = integer_amount(payment.get("amount")) // len(events)
        for event in events:
            if ledger.status(event, payer) == "unpaid":
                self.repo.set_payment(telegram_id, payer["id"], event["id"], "paid", amount or int(event["required_amount"]))
        self.repo.update_payment(payment["id"], "approved")
        self.send(chat_id, "✅ To‘lov tasdiqlandi.", back)
        self._notify_member(member, "🌸 To‘lovingiz tasdiqlandi. Tashakkur! 💐")

    # ------------------------------------------------------------------
    # Excel, reminders, settings
    # ------------------------------------------------------------------
    def export_excel(self, chat_id: int) -> None:
        start = period_start_year(self.s.today())
        try:
            from .reports import build_payment_report

            content = build_payment_report(self.s.ledger(), start)
        except DatabaseError:
            raise
        except Exception:
            logger.exception("Excel report build failed")
            self.send(chat_id, "⚠️ Excel hisobotni tayyorlashda xatolik yuz berdi.", inline(admin_back()))
            return
        self.telegram.send_document(
            chat_id, content, f"RIAX_Birthday_{period_key(start)}.xlsx", "📥 RIAX Birthday — to‘lovlar hisoboti"
        )

    def _reminder_month(self, offset: int) -> tuple[int, int]:
        today = self.s.today()
        return shift_month(today.year, today.month, offset)

    def remind_menu(self, chat_id: int) -> None:
        rows = []
        for offset in (0, 1):
            year, month = self._reminder_month(offset)
            rows.append([(f"{month_icon(month)} {MONTHS[month - 1]}", f"adm:rem:{year}:{month}")])
        self.send(chat_id, "📢 <b>ESLATMA YUBORISH</b>\n\nOyni tanlang:", inline([*rows, *admin_back()]))

    def remind(self, chat_id: int, year: int, month: int, confirmed: bool) -> None:
        if (year, month) not in (self._reminder_month(0), self._reminder_month(1)):
            raise ValueError
        engine, ledger = self.s.reminders, self.s.ledger()
        if confirmed:
            # The minute in the key turns a double tap into a no-op.
            stamp = datetime.now(self.settings.timezone).strftime("%Y%m%d%H%M")
            stats = engine.send_month(ledger, year, month, f"manual:{stamp}", "manual_reminder")
            self.send(chat_id, f"📢 Yuborildi: {stats['sent']}\n❌ Xatolik: {stats['failed'] + stats['uncertain']}", inline(admin_back()))
            return
        recipients = engine.recipients(ledger, year, month)
        if not recipients:
            self.send(chat_id, "🌸 Bu oy uchun eslatma yuboriladigan foydalanuvchi yo‘q.", inline(admin_back("admin:remind")))
            return
        self.send(chat_id, recipients[0][1])
        self.send(
            chat_id,
            f"👆 Xabar namunasi. Eslatma to‘lovi qolgan <b>{len(recipients)} nafar</b> foydalanuvchiga yuborilsinmi?",
            inline([[("✅ Yuborish", f"adm:remok:{year}:{month}")], *admin_back("admin:remind")]),
        )

    def settings_menu(self, chat_id: int) -> None:
        automatic = bool(self.repo.get_setting("automation_enabled", False))
        self.send(
            chat_id,
            "⚙️ <b>SOZLAMALAR</b>\n\n"
            f"💰 To‘lov summasi: <b>{money(self.s.ledger().unit_amount())} so‘m</b>\n"
            f"💳 Karta: <code>{html.escape(self.s.reminders.card_number())}</code>\n"
            f"🔔 Avtomatik eslatma: {'✅' if automatic else '❌'}\n"
            "📅 Har oyning 15 va 28-sanasi, 09:00 (Toshkent)",
            inline([
                [("💰 To‘lov summasi", "admin:amount"), ("💳 Karta raqami", "admin:card")],
                [(f"🔔 Avtomatik eslatmani {'o‘chirish' if automatic else 'yoqish'}", f"adm:auto:{'0' if automatic else '1'}")],
                [("🧾 Kutilayotgan cheklar", "admin:receipts"), ("🩺 Tizim tekshiruvi", "admin:diag")],
                *admin_back(),
            ]),
        )

    def diagnostics(self, chat_id: int) -> None:
        lines = ["🩺 <b>TIZIM TEKSHIRUVI</b>\n"]
        lines.extend(f"{'✅' if ok else '❌'} {name}" for name, ok in self.repo.schema_report())
        try:
            info = self.telegram.webhook_info()
            url = str(info.get("url") or "—")
            lines.append(f"\n{'✅' if url.endswith('/api/webhook') else '❌'} Webhook · kutilayotgan: {info.get('pending_update_count', 0)}")
            if info.get("last_error_message"):
                lines.append(f"⚠️ Oxirgi xato: {html.escape(str(info['last_error_message'])[:120])}")
        except TelegramError:
            lines.append("\n❌ Webhook ma’lumotini olib bo‘lmadi")
        self.send(chat_id, "\n".join(lines), inline(admin_back("admin:settings")))

    # ------------------------------------------------------------------
    # dispatch
    # ------------------------------------------------------------------
    def ask(self, chat_id: int, telegram_id: int, state: str, prompt: str, data: dict[str, Any] | None = None) -> None:
        self.repo.set_state(telegram_id, state, data)
        self.send(chat_id, f"{prompt}\n\n↩️ Bekor qilish: /admin")

    def handle_callback(self, chat_id: int, telegram_id: int, data: str, message_id: int | None = None) -> None:
        try:
            self._dispatch(chat_id, telegram_id, data, message_id)
        except (ValueError, IndexError):
            self.send(chat_id, "❌ Noto‘g‘ri tugma ma’lumoti.", inline(admin_back()))

    def _dispatch(self, chat_id: int, telegram_id: int, data: str, message_id: int | None) -> None:
        if data.startswith("member:"):
            self.member_callback(chat_id, data)
            return
        if data.startswith("payment:"):
            self.receipt_callback(chat_id, telegram_id, data)
            return
        simple = {
            "admin:people": self.people,
            "admin:requests": self.requests,
            "admin:edit": self.edit_list,
            "admin:excel": self.export_excel,
            "admin:remind": self.remind_menu,
            "admin:settings": self.settings_menu,
            "admin:receipts": self.receipts,
            "admin:diag": self.diagnostics,
        }
        if data in simple:
            simple[data](chat_id)
            return
        person_format = "<code>Familiya Ism Otasining ismi | KK.OO.YYYY</code>"
        prompts = {
            "admin:add": ("admin_add", f"➕ Yangi xodimni quyidagi formatda kiriting:\n{person_format}"),
            "admin:amount": ("admin_amount", "💰 Yangi summani kiriting. Masalan: <code>101000</code>\n\nJoriy va keyingi oylar uchun qo‘llanadi, amalga oshirilgan to‘lovlar o‘zgarmaydi."),
            "admin:card": ("admin_card", "💳 Karta raqamini kiriting (16 ta raqam):"),
        }
        if data in prompts:
            self.ask(chat_id, telegram_id, *prompts[data])
            return
        parts = data.split(":")
        action = parts[1] if parts[0] == "adm" else ""
        if action in ("pl", "pm", "pe", "pp", "ps", "pa"):
            self.payment_flow(chat_id, telegram_id, parts, message_id)
        elif action in ("emp", "eedit", "eask", "eset"):
            employee = self.repo.get_employee(int(parts[-1]))
            if not employee:
                self.send(chat_id, "❌ Xodim topilmadi.", inline(admin_back("admin:edit")))
            elif action == "emp":
                self.employee_card(chat_id, employee)
            elif action == "eedit":
                self.ask(
                    chat_id, telegram_id, "admin_edit",
                    f"✏️ <b>{html.escape(employee['full_name'])}</b>\n\nYangi ma’lumotni kiriting:\n{person_format}",
                    {"employee_id": employee["id"]},
                )
            elif action == "eask":
                question = (
                    "Telegramdan uzilsinmi? Foydalanuvchi qayta ro‘yxatdan o‘tishi kerak bo‘ladi."
                    if parts[2] == "unlink" else "Nofaol qilinsinmi? To‘lov tarixi saqlanadi."
                )
                buttons = [("✅ Ha", f"adm:eset:{parts[2]}:{employee['id']}"), ("❌ Yo‘q", f"adm:emp:{employee['id']}")]
                self.show(chat_id, f"👤 <b>{html.escape(employee['full_name'])}</b>\n\n{question}", inline([buttons]), message_id)
            else:
                self.employee_action(chat_id, parts[2], employee, message_id)
        elif action in ("rem", "remok"):
            self.remind(chat_id, int(parts[2]), int(parts[3]), confirmed=action == "remok")
        elif action == "auto":
            self.repo.set_setting("automation_enabled", parts[2] == "1")
            self.settings_menu(chat_id)
        else:
            self.panel(chat_id)  # "admin:panel" and buttons of removed sections

    # ------------------------------------------------------------------
    # text input
    # ------------------------------------------------------------------
    @staticmethod
    def _amount(text: str) -> int:
        amount = integer_amount(re.sub(r"\s", "", text), 0)
        if not 1000 <= amount <= MAX_AMOUNT:
            raise ValueError
        return amount

    def _person(self, text: str) -> dict[str, Any]:
        name, birthday_text = [value.strip() for value in text.split("|", 1)]
        name = re.sub(r"\s+", " ", name)
        birthday = valid_birthday_input(birthday_text, self.s.today())
        if not birthday or len(name.split()) < 2 or len(name) > 150 or not normalize_name(name):
            raise ValueError
        return employee_values(name, birthday)

    def _is_known(self, values: dict[str, Any]) -> bool:
        """Same birth date and a common name part: the employee already exists."""
        keys = ("birth_day", "birth_month", "birth_year")
        return any(
            all(row.get(key) == values[key] for key in keys)
            and set(normalize_name(short_name(row)).split()) & set(values["normalized_name"].split())
            for row in self.s.ledger().all_employees().values()
        )

    def handle_state(self, chat_id: int, telegram_id: int, state: dict[str, Any], text: str) -> None:
        name, data = state.get("state"), state.get("data") or {}
        back = "admin:settings"
        try:
            if name == "admin_pay_amount":
                amount = self._amount(text)
                self.repo.set_payment(telegram_id, data["payer_id"], data["event_id"], "paid", amount)
                self.repo.clear_state(telegram_id)
                ledger = self.s.ledger()
                event = ledger.find_event(data["event_id"])
                if event:
                    self.event_view(chat_id, "mark", ledger, event, None)
                return
            if name == "admin_amount":
                amount = self._amount(text)
                self.repo.add_audit(telegram_id, "payment_amount_setting", self.repo.get_setting("default_amount"), amount)
                self.repo.set_setting("default_amount", amount)
                self.repo.set_required_amount(amount, self.s.today().replace(day=1).isoformat())
                reply = f"✅ To‘lov summasi: {money(amount)} so‘m."
            elif name == "admin_card":
                number = re.sub(r"[\s-]", "", text)
                if not re.fullmatch(r"[0-9]{16}", number):
                    raise ValueError
                self.repo.add_audit(telegram_id, "payment_card_setting", self.s.reminders.card_number(), number)
                self.repo.set_setting("payment_card", {"number": number})
                reply = "✅ Karta raqami saqlandi."
            elif name in ("admin_add", "admin_edit"):
                back = "admin:people"
                values = self._person(text)
                if name == "admin_add" and self._is_known(values):
                    self.send(chat_id, "❌ Bu xodim ro‘yxatda mavjud.")
                    return
                if name == "admin_add":
                    self.repo.create_employee(values)
                    reply = "✅ Xodim qo‘shildi."
                else:
                    self.repo.update_employee(data["employee_id"], values)
                    start = period_start_year(self.s.today())
                    when = birthday_in_period(values["birth_day"], values["birth_month"], start)
                    self.repo.update_event_date(data["employee_id"], period_key(start), when.isoformat())
                    reply = "✅ Ma’lumotlar yangilandi."
            else:
                self.repo.clear_state(telegram_id)
                self.panel(chat_id)
                return
        except (ValueError, TypeError, KeyError):
            self.send(chat_id, FORMAT_ERROR)
            return
        except DatabaseError as exc:
            if exc.status_code != 409:
                raise
            self.send(chat_id, "❌ Bu xodim ro‘yxatda mavjud.")
            return
        self.repo.clear_state(telegram_id)
        self.send(chat_id, reply, inline(admin_back(back)))
