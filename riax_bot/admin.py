"""Administrator panel. Every entry point here is reached only after
BotService has verified ADMIN_ID on the server side."""

from __future__ import annotations

import html
import logging
import re
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from .billing import collection_amount, integer_amount, normalize_name, reminder_days, scheduled_entries
from .database import DatabaseError
from .dates import MONTH_ICONS, MONTHS, day_month, money, parse_date, shift_month, valid_birthday_input
from .keyboards import admin_back, admin_menu, inline, main_menu
from .ledger import Ledger
from .reminders import MODE_ACTIVE, MODE_REGISTRATION, REMINDER_PLACEHOLDERS, format_date
from .telegram import TelegramError

if TYPE_CHECKING:  # pragma: no cover
    from .service import BotService


logger = logging.getLogger(__name__)

ACTIVATION_MESSAGE = (
    "🎉🌸 <b>AZIZ HAMKASBLAR!</b> 🌸🎉\n\n"
    "RIAX Birthday botining barcha imkoniyatlari ishga tushirildi!\n\n"
    "Endilikda tug‘ilgan kunlar ro‘yxatini, to‘lovlaringiz holatini va to‘lovlar tarixini kuzatishingiz mumkin.\n\n"
    "🔔 Har oyning 15 va 28-sanalarida soat 09:00 da avtomatik eslatmalar yuboriladi.\n\n"
    "💝 Har bir tug‘ilgan kun — umumiy quvonch!"
)

MEMBER_ACTIONS = re.compile(r"member:(approve|reject|deactivate|toggle|birthday|edit):([A-Za-z0-9_-]+)")
MEMBER_CANDIDATE = re.compile(r"member:cand:([A-Za-z0-9_-]+):(\d)")
PAYMENT_ACTIONS = re.compile(r"payment:(approve|reject|show):([A-Za-z0-9_-]+)")
COLLECTION_ACTIONS = re.compile(r"collection:(remind|remindok|close|activate|edit|unpaid|unpaidconfirm):([A-Za-z0-9_-]+)")
FORMAT_ERROR = "❌ Ma’lumot formati noto‘g‘ri. Ko‘rsatilgan formatda qayta kiriting yoki /admin bilan bekor qiling."


class AdminController:
    def __init__(self, service: "BotService") -> None:
        self.s = service
        self.repo = service.repo
        self.telegram = service.telegram
        self.settings = service.settings

    def send(self, chat_id: int, text: str, keyboard: dict[str, Any] | None = None) -> None:
        self.s.send(chat_id, text, keyboard)

    # ------------------------------------------------------------------
    # registration statistics
    # ------------------------------------------------------------------
    def registration_stats(self) -> dict[str, Any]:
        from .service import member_approved

        members = self.repo.list_members()
        telegram_counts: dict[Any, int] = {}
        for member in members:
            if member.get("telegram_id"):
                telegram_counts[member["telegram_id"]] = telegram_counts.get(member["telegram_id"], 0) + 1
        seen: set[str] = set()
        approved: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        for group, predicate in (
            (approved, member_approved),
            (pending, lambda row: not row.get("is_active") and row.get("approval_status") == "pending"),
        ):
            for member in members:
                key = f"tg:{member['telegram_id']}" if member.get("telegram_id") else f"id:{member['id']}"
                if key in seen or not predicate(member):
                    continue
                seen.add(key)
                group.append(member)
        planned = self.s.planned_participants()
        registered = len(approved) + len(pending)
        return {
            "planned": planned,
            "approved": len(approved),
            "pending": len(pending),
            "registered": registered,
            "remaining": max(0, planned - registered),
            "percentage": min(100, round(len(approved) / planned * 100)) if planned else 0,
            "approved_members": approved,
            "pending_members": pending,
            "duplicate_telegram": [value for value, count in telegram_counts.items() if count > 1],
        }

    def panel(self, chat_id: int) -> None:
        stats = self.registration_stats()
        mode = self.s.mode()
        mode_text = "🚀 Faol (ACTIVE_MODE)" if mode == MODE_ACTIVE else "📝 Ro‘yxatdan o‘tish (REGISTRATION_MODE)"
        self.send(
            chat_id,
            "⚙️ <b>ADMINISTRATOR PANELI</b>\n\n"
            f"🛠 Rejim: <b>{mode_text}</b>\n"
            f"✅ Tasdiqlangan ishtirokchilar: <b>{stats['approved']}/{stats['planned']}</b>\n"
            f"⏳ Tasdiqlash kutilmoqda: <b>{stats['pending']}</b>\n\n"
            "Kerakli bo‘limni tanlang:",
            admin_menu(),
        )

    _admin_panel = panel

    def registration_monitor(self, chat_id: int) -> None:
        stats = self.registration_stats()
        rows = [
            [("✅ Tasdiqlanganlar ro‘yxati", "admin:reg:approved")],
            [("📝 Tasdiqlash kutilayotganlar", "admin:requests")],
            [("👥 Xodimlar ro‘yxati", "admin:members")],
            [("🔢 Ishtirokchilar sonini o‘zgartirish", "admin:planned")],
            [("🔄 Yangilash", "admin:reg")],
            [("🚀 Botni to‘liq faollashtirish", "admin:activate")],
            *admin_back("admin:cat:members"),
        ]
        warning = ""
        if stats["duplicate_telegram"]:
            warning = f"\n\n⚠️ Takroriy Telegram ID: {len(stats['duplicate_telegram'])} ta — xodimlar ro‘yxatini tekshiring."
        self.send(
            chat_id,
            "🌸 <b>RIAX BIRTHDAY — RO‘YXATDAN O‘TISH</b>\n\n"
            f"👥 Jami ishtirokchilar: {stats['planned']} nafar\n\n"
            f"📝 Ro‘yxatdan o‘tganlar: {stats['registered']}\n\n"
            f"✅ Tasdiqlanganlar: {stats['approved']}\n\n"
            f"⏳ Tasdiqlash kutilmoqda: {stats['pending']}\n\n"
            f"❌ Ro‘yxatdan o‘tmaganlar: {stats['remaining']}\n\n"
            f"📊 Bajarilishi: {stats['percentage']}%" + warning,
            inline(rows),
        )

    def approved_list(self, chat_id: int) -> None:
        stats = self.registration_stats()
        lines = [f"✅ <b>TASDIQLANGAN ISHTIROKCHILAR</b> — {stats['approved']}/{stats['planned']}\n"]
        for index, member in enumerate(sorted(stats["approved_members"], key=lambda row: str(row.get("full_name", ""))), 1):
            birthday = parse_date(member.get("birthday"))
            marks = ("👑 " if member.get("telegram_id") == self.settings.admin_id else "") + ("" if member.get("telegram_id") else " ⚠️ Telegram ID yo‘q")
            lines.append(f"{index}. {marks}{html.escape(str(member.get('full_name', '—')))} — {birthday:%d.%m.%Y}" if birthday else f"{index}. {marks}{html.escape(str(member.get('full_name', '—')))}")
        if not stats["approved_members"]:
            lines.append("Hozircha tasdiqlangan ishtirokchi yo‘q.")
        self.send(chat_id, "\n".join(lines), inline(admin_back("admin:reg")))

    # ------------------------------------------------------------------
    # new participant / candidates
    # ------------------------------------------------------------------
    def candidates(self, member: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
        """Possible existing records of the same person (admin decides the link)."""
        birthday = parse_date(member.get("birthday"))
        if not birthday:
            return []
        result: list[tuple[str, dict[str, Any]]] = []
        for entry in self.repo.list_birthday_entries():
            if entry.get("linked_member_id") or (int(entry.get("birth_day") or 0), int(entry.get("birth_month") or 0)) != (birthday.day, birthday.month):
                continue
            result.append(("entry", entry))
        for other in self.repo.list_members():
            other_birthday = parse_date(other.get("birthday"))
            if (
                str(other.get("id")) == str(member.get("id"))
                or other.get("telegram_id")
                or not other_birthday
                or (other_birthday.day, other_birthday.month) != (birthday.day, birthday.month)
                or other.get("approval_status") in ("merged", "rejected")
            ):
                continue
            result.append(("member", other))
        result.sort(key=lambda item: (item[0], str(item[1].get("full_name", "")), str(item[1].get("id"))))
        return result[:4]

    def _member_buttons(self, member: dict[str, Any]) -> list[list[tuple[str, str]]]:
        rows = [[("✅ Tasdiqlash", f"member:approve:{member['id']}"), ("❌ Rad etish", f"member:reject:{member['id']}")]]
        for index, (kind, row) in enumerate(self.candidates(member)):
            label = "📄 Jadvaldagi" if kind == "entry" else "👤 Mavjud xodim"
            rows.append([(f"🔗 {label}: {str(row.get('full_name', '—'))[:22]}", f"member:cand:{member['id']}:{index}")])
        return rows

    def notify_new_participant(self, member: dict[str, Any], birthday: date, match_status: str) -> None:
        stats = self.registration_stats()
        link = {
            "linked": "🔗 Yillik jadvaldagi yozuv bilan aniq moslik topildi.",
            "updated": "♻️ Oldingi so‘rov yangilandi (takroriy yozuv yaratilmadi).",
        }.get(match_status, "ℹ️ Jadvalda aniq moslik topilmadi — tasdiqlanganda yangi yozuv qo‘shiladi.")
        candidates = self.candidates(member)
        if candidates:
            link += "\n🔎 O‘xshash yozuvlar topildi — kerak bo‘lsa pastdagi tugma orqali bog‘lang."
        self.send(
            self.settings.admin_id,
            "🔔 <b>YANGI ISHTIROKCHI</b>\n\n"
            f"👤 Ism-familiya: {html.escape(str(member.get('full_name', '—')))}\n\n"
            f"🎂 Tug‘ilgan sana: {birthday:%d.%m.%Y}\n\n"
            "🎁 Tug‘ilgan kun uchun pul yig‘ishda ishtiroki: Ha\n\n"
            f"{link}\n\n"
            f"📊 Tasdiqlangan: {stats['approved']}/{stats['planned']} · Kutilmoqda: {stats['pending']}",
            inline(self._member_buttons(member)),
        )

    def requests(self, chat_id: int) -> None:
        pending = self.repo.list_pending_members()
        if not pending:
            self.send(chat_id, "📝 Tasdiqlash kutilayotgan so‘rovlar yo‘q.", inline(admin_back("admin:reg")))
            return
        for member in pending:
            birthday = parse_date(member.get("birthday"))
            self.send(
                chat_id,
                "📝 <b>Tasdiqlash kutilmoqda</b>\n\n"
                f"👤 {html.escape(str(member.get('full_name', '—')))}\n"
                f"🎂 {birthday.strftime('%d.%m.%Y') if birthday else '—'}",
                inline(self._member_buttons(member)),
            )

    def _notify_member(self, member: dict[str, Any], text: str, keyboard: dict[str, Any] | None = None) -> bool:
        if not member.get("telegram_id"):
            return False
        try:
            self.send(int(member["telegram_id"]), text, keyboard)
            return True
        except TelegramError:
            logger.warning("Member notification failed")
            return False

    def _approve(self, chat_id: int, member: dict[str, Any]) -> None:
        from .service import APPROVED_WAITING, member_approved

        if member_approved(member):
            self.send(chat_id, f"ℹ️ {html.escape(str(member.get('full_name')))} allaqachon tasdiqlangan.")
            return
        updated = self.repo.update_member(member["id"], {"is_active": True, "approval_status": "approved"}) or {**member, "is_active": True, "approval_status": "approved"}
        if hasattr(self.repo, "sync_member_birthday"):
            self.repo.sync_member_birthday(updated)
        if self.s.mode() == MODE_ACTIVE:
            delivered = self._notify_member(updated, "🌸 <b>Ma’lumotlaringiz tasdiqlandi!</b>\n\n🎉 Botning barcha imkoniyatlaridan foydalanishingiz mumkin.\n\n💐 Tashakkur!", main_menu(False))
        else:
            delivered = self._notify_member(updated, APPROVED_WAITING)
        stats = self.registration_stats()
        text = f"✅ {html.escape(str(member.get('full_name')))} tasdiqlandi.\n\n✅ Tasdiqlanganlar: {stats['approved']}/{stats['planned']}"
        if not delivered and member.get("telegram_id"):
            text += "\n⚠️ Xodimga xabar yetkazilmadi (bot bloklangan bo‘lishi mumkin)."
        keyboard = None
        if self.s.mode() != MODE_ACTIVE and stats["approved"] >= stats["planned"]:
            text += "\n\n🎉 Barcha ishtirokchilar tasdiqlandi! Endi botni to‘liq faollashtirishingiz mumkin."
            keyboard = inline([[("🚀 Botni to‘liq faollashtirish", "admin:activate")]])
        self.send(chat_id, text, keyboard)

    def member_callback(self, chat_id: int, telegram_id: int, data: str) -> None:
        candidate = MEMBER_CANDIDATE.fullmatch(data)
        if candidate:
            self._link_candidate(chat_id, candidate.group(1), int(candidate.group(2)))
            return
        match = MEMBER_ACTIONS.fullmatch(data)
        if not match:
            self.send(chat_id, "❌ Noto‘g‘ri amal.")
            return
        action, member_id = match.groups()
        member = self.repo.get_member(member_id)
        if not member:
            self.send(chat_id, "❌ Xodim topilmadi.")
            return
        name = html.escape(str(member.get("full_name")))
        if action == "approve":
            self._approve(chat_id, member)
        elif action == "reject":
            if member.get("telegram_id") == self.settings.admin_id:
                self.send(chat_id, "ℹ️ Administrator yozuvini rad etib bo‘lmaydi.")
                return
            if member.get("approval_status") == "rejected":
                self.send(chat_id, "ℹ️ Bu so‘rov allaqachon rad etilgan.")
                return
            self.repo.update_member(member_id, {"is_active": False, "approval_status": "rejected"})
            if hasattr(self.repo, "release_member_birthday"):
                self.repo.release_member_birthday(member_id, deactivate=False)
            self.send(chat_id, f"❌ {name} so‘rovi rad etildi. Unga avtomatik eslatmalar yuborilmaydi.")
            self._notify_member(member, "❌ Ro‘yxatdan o‘tish so‘rovingiz rad etildi.\n\nMa’lumotlarni qayta yuborish uchun /start buyrug‘ini bosing.")
        elif action in ("deactivate", "toggle"):
            from .service import member_approved

            if action == "deactivate" or member_approved(member):
                self.repo.update_member(member_id, {"is_active": False, "approval_status": "deactivated"})
                if hasattr(self.repo, "release_member_birthday"):
                    self.repo.release_member_birthday(member_id, deactivate=True)
                self.send(chat_id, f"🔴 {name} nofaol qilindi (yig‘imlarga kiritilmaydi).", inline(admin_back("admin:members")))
            else:
                updated = self.repo.update_member(member_id, {"is_active": True, "approval_status": "approved"}) or member
                if hasattr(self.repo, "sync_member_birthday"):
                    self.repo.sync_member_birthday(updated)
                self.send(chat_id, f"🟢 {name} faol qilindi.", inline(admin_back("admin:members")))
        elif action == "birthday":
            self.set_state(telegram_id, chat_id, "admin_birthday", f"🎂 {name} uchun yangi sanani DD.MM.YYYY formatida kiriting:", {"member_id": member_id})
        else:
            self.set_state(
                telegram_id, chat_id, "admin_member_edit",
                f"✏️ {name}\n\nYangi ma’lumotlarni kiriting:\n<code>F.I.Sh. | DD.MM.YYYY | Telegram ID (ixtiyoriy)</code>",
                {"member_id": member_id},
            )

    def _link_candidate(self, chat_id: int, member_id: str, index: int) -> None:
        member = self.repo.get_member(member_id)
        if not member:
            self.send(chat_id, "❌ Xodim topilmadi.")
            return
        options = self.candidates(member)
        if index >= len(options):
            self.send(chat_id, "❌ Bog‘lanadigan yozuv topilmadi (ro‘yxat o‘zgargan bo‘lishi mumkin).")
            return
        kind, target = options[index]
        if kind == "entry":
            self.repo.link_member_entry(member["id"], target["id"])
            self.send(chat_id, f"🔗 {html.escape(str(member.get('full_name')))} jadvaldagi “{html.escape(str(target.get('full_name')))}” yozuviga bog‘landi.")
            self._approve(chat_id, member)
            return
        # Merge the Telegram registration into the existing employee record.
        telegram_value = member.get("telegram_id")
        self.repo.update_member(member["id"], {"telegram_id": None, "is_active": False, "approval_status": "merged"})
        self.repo.release_member_birthday(member["id"], deactivate=True)
        merged = self.repo.update_member(
            target["id"],
            {"telegram_id": telegram_value, "full_name": member.get("full_name"), "birthday": member.get("birthday"), "is_active": False, "approval_status": "pending"},
        ) or {**target, "telegram_id": telegram_value}
        self.send(chat_id, f"🔗 Telegram yozuvi mavjud xodim “{html.escape(str(target.get('full_name')))}” bilan birlashtirildi.")
        self._approve(chat_id, merged)

    def members_list(self, chat_id: int, birthdays: bool = False) -> None:
        from .service import member_approved

        members = [row for row in self.repo.list_members() if row.get("approval_status") != "merged"]
        title = "🎂 TUG‘ILGAN SANALARNI TAHRIRLASH" if birthdays else "👥 XODIMLAR RO‘YXATI"
        lines = [f"<b>{title}</b>\n", "🟢 faol · ⏳ kutilmoqda · 🔴 nofaol/rad etilgan\n"]
        rows = []
        for member in members:
            birthday = parse_date(member.get("birthday"))
            approved = member_approved(member)
            icon = "🟢" if approved else "⏳" if member.get("approval_status") == "pending" else "🔴"
            crown = "👑 " if member.get("telegram_id") == self.settings.admin_id else ""
            lines.append(f"{icon} {crown}{html.escape(str(member.get('full_name', '—')))} — {birthday.strftime('%d.%m.%Y') if birthday else '—'}")
            short = str(member.get("full_name", "—"))[:18]
            if birthdays:
                if approved:
                    rows.append([(f"🎂 {short}", f"member:birthday:{member['id']}")])
            else:
                rows.append([
                    (f"✏️ {short}", f"member:edit:{member['id']}"),
                    ("🎂", f"member:birthday:{member['id']}"),
                    ("🔴 Nofaol" if approved else "🟢 Faol", f"member:toggle:{member['id']}"),
                ])
        if not members:
            lines.append("Hozircha xodimlar yo‘q.")
        if not birthdays:
            rows.append([("➕ Xodim qo‘shish", "admin:add_member")])
        rows.extend(admin_back("admin:cat:calendar" if birthdays else "admin:cat:members"))
        self.send(chat_id, "\n".join(lines), inline(rows))

    _admin_members = members_list

    # ------------------------------------------------------------------
    # activation & mode
    # ------------------------------------------------------------------
    def activation_checks(self) -> tuple[list[tuple[bool | None, str]], bool]:
        from .service import member_approved

        stats = self.registration_stats()
        ledger = self.s.ledger()
        checks: list[tuple[bool | None, str]] = []
        checks.append((stats["approved"] >= stats["planned"], f"Tasdiqlangan ishtirokchilar: {stats['approved']}/{stats['planned']}"))
        if stats["pending"]:
            checks.append((None, f"Tasdiqlash kutilayotganlar: {stats['pending']} ta"))
        admin_member = self.s.member_by_telegram(self.settings.admin_id)
        checks.append((member_approved(admin_member), "Administrator ishtirokchi sifatida ro‘yxatda"))
        no_telegram = [row for row in stats["approved_members"] if not row.get("telegram_id")]
        checks.append((not no_telegram, "Barcha ishtirokchilarda Telegram ID mavjud" if not no_telegram else f"{len(no_telegram)} ta ishtirokchida Telegram ID yo‘q"))
        checks.append((not stats["duplicate_telegram"], "Takroriy Telegram ID yo‘q" if not stats["duplicate_telegram"] else f"Takroriy Telegram ID: {len(stats['duplicate_telegram'])} ta"))
        entries = ledger.active_entries()
        linked = {str(row.get("linked_member_id")) for row in entries if row.get("linked_member_id")}
        missing = [row for row in stats["approved_members"] if str(row["id"]) not in linked]
        checks.append((not missing and bool(entries), f"Tug‘ilgan kunlar jadvali: {len(entries)} ta yozuv" if not missing else f"{len(missing)} ta ishtirokchi jadvalga bog‘lanmagan"))
        unlinked = [row for row in entries if not row.get("linked_member_id")]
        if unlinked:
            checks.append((None, f"{len(unlinked)} ta jadval yozuvi ishtirokchiga bog‘lanmagan (yig‘imlarga kiradi)"))
        unit = ledger.unit_amount()
        checks.append((unit > 0, f"Bitta tug‘ilgan kun uchun to‘lov: {money(unit)} so‘m"))
        card = self.s.reminders.card()
        checks.append((bool(card.get("number") and card.get("holder")), "Karta ma’lumotlari kiritilgan" if card.get("number") else "Karta ma’lumotlari kiritilmagan"))
        first, second = reminder_days(self.repo.get_setting("monthly_collection_days", [15, 28]))
        checks.append(((first, second) == (15, 28) or None, f"Eslatma sanalari: har oyning {first} va {second}-sanalari"))
        checks.append((True, "Cron: oy boshida hamda 15/28-kunlari 04:00 UTC (09:00 Toshkent), CRON_SECRET bilan himoyalangan"))
        checks.append((True, "Avtomatik xabarlar: faqat shaxsiy Telegram, takrorlanishdan himoyalangan"))
        try:
            schema = self.repo.schema_report() if hasattr(self.repo, "schema_report") else []
            broken = [name for name, ok in schema if not ok]
            checks.append((not broken, "Ma’lumotlar bazasi jadvallari to‘liq" if not broken else "Bazada yetishmayotgan jadval/ustunlar: " + ", ".join(broken)))
        except DatabaseError:
            checks.append((False, "Ma’lumotlar bazasini tekshirib bo‘lmadi"))
        ready = all(ok is not False for ok, _ in checks)
        return checks, ready

    @staticmethod
    def _checks_text(checks: list[tuple[bool | None, str]]) -> str:
        return "\n".join(f"{'✅' if ok else '⚠️' if ok is None else '❌'} {html.escape(text)}" for ok, text in checks)

    def activate(self, chat_id: int) -> None:
        if self.s.mode() == MODE_ACTIVE:
            self.send(
                chat_id,
                "🚀 Bot allaqachon to‘liq faol rejimda (ACTIVE_MODE).",
                inline([[("↩️ Ro‘yxatdan o‘tish rejimiga qaytarish", "adm:mode_reg")], *admin_back()]),
            )
            return
        checks, ready = self.activation_checks()
        text = "🚀 <b>BOTNI TO‘LIQ FAOLLASHTIRISH — TEKSHIRUV</b>\n\n" + self._checks_text(checks)
        if ready:
            text += "\n\n✅ Barcha shartlar bajarildi. Faollashtirilgach barcha tasdiqlangan ishtirokchilarga bir martalik xabar yuboriladi."
            rows = [[("🚀 Ha, faollashtirish", "adm:activate_ok")], *admin_back()]
        else:
            text += "\n\n❌ Faollashtirish hozircha mumkin emas. Yuqoridagi ❌ bandlarni bartaraf eting."
            rows = [[("🔄 Qayta tekshirish", "admin:activate")], [("📝 Ro‘yxatdan o‘tish monitoringi", "admin:reg")], *admin_back()]
        self.send(chat_id, text, inline(rows))

    def activate_confirm(self, chat_id: int) -> None:
        if self.s.mode() == MODE_ACTIVE:
            self.send(chat_id, "ℹ️ Bot allaqachon faol.")
            return
        checks, ready = self.activation_checks()
        if not ready:
            self.send(chat_id, "❌ Shartlar bajarilmagan:\n\n" + self._checks_text(checks))
            return
        now = datetime.now(self.settings.timezone)
        self.repo.set_setting("bot_mode", MODE_ACTIVE)
        self.repo.set_setting("activated_at", now.isoformat())
        self.repo.set_setting("automation_enabled", True)
        try:
            self.s.sync_commands(force=True)
        except (TelegramError, DatabaseError):
            logger.warning("Command menu sync after activation failed")
        stats = {"sent": 0, "failed": 0, "skipped": 0, "uncertain": 0}
        for member in self.repo.list_active_members():
            if not member.get("telegram_id"):
                continue
            outcome = self.s.reminders.send_once(
                f"activation:member:{member['id']}", "activation", member["telegram_id"], ACTIVATION_MESSAGE,
                member_id=member["id"], keyboard=main_menu(member.get("telegram_id") == self.settings.admin_id),
            )
            stats[outcome] += 1
        self.send(
            chat_id,
            "🎉 <b>Bot to‘liq faollashtirildi!</b>\n\n"
            f"📨 Xabar yuborildi: {stats['sent']}\n❌ Xatolik: {stats['failed']}\n❔ Noaniq: {stats['uncertain']}\n⏭ Avval yuborilgan: {stats['skipped']}\n\n"
            "🔔 Keyingi avtomatik eslatmalar 15 va 28-sanalarda yuboriladi. Bugungi davr yig‘imi avtomatik boshlanmaydi — "
            "kerak bo‘lsa “🔔 Avtomatik eslatmalar → ▶️ Joriy davr yig‘imini boshlash” dan foydalaning.",
            inline(admin_back()),
        )

    # ------------------------------------------------------------------
    # monitoring
    # ------------------------------------------------------------------
    def next_reminder(self, ledger: Ledger, today: date) -> str:
        for offset in range(0, 13):
            year, month = shift_month(today.year, today.month, offset)
            collections = ledger.month_collections(year, month) if offset < 2 else {}
            for period in (1, 2):
                when = ledger.reminder_date(year, month, period)
                if when < today or (when == today and period in collections):
                    continue
                if scheduled_entries(ledger.active_entries(), year, month, period):
                    suffix = "" if self.s.mode() == MODE_ACTIVE else " (faollashtirilgandan keyin)"
                    return f"{when:%d.%m.%Y}{suffix}"
        return "—"

    def dashboard(self, chat_id: int, offset: int = 0) -> None:
        offset = max(-24, min(24, offset))
        today = self.s.today()
        year, month = shift_month(today.year, today.month, offset)
        ledger = self.s.ledger()
        collections = ledger.month_collections(year, month)
        ledger.preload_payments([row["id"] for row in collections.values()])
        members = self.repo.list_active_members()
        entries = ledger.active_entries()
        month_entries = [row for row in entries if int(row.get("birth_month") or 0) == month]
        lines = [
            "🌸 <b>RIAX BIRTHDAY — MONITORING</b> 🌸\n",
            f"📅 Oy: {MONTHS[month - 1]} {year}",
            f"👥 Jami ishtirokchilar: {len(members)}",
            f"🎂 Tug‘ilgan kunlar: {len(month_entries)}",
            f"💰 Bir tug‘ilgan kun uchun to‘lov: {money(ledger.unit_amount())} so‘m\n",
            "━━━━━━━━━━━━━━",
        ]
        expected_total = approved_total = 0
        for period in (1, 2):
            lines.append(f"🌷 <b>{'Birinchi' if period == 1 else 'Ikkinchi'} yig‘im</b>")
            collection = collections.get(period)
            if not collection:
                count = len(scheduled_entries(entries, year, month, period))
                lines.append("➖ Tug‘ilgan kun mavjud emas" if not count else f"🕒 Yig‘im hali boshlanmagan ({count} ta tug‘ilgan kun, eslatma {ledger.reminder_date(year, month, period):%d.%m.%Y})")
            else:
                paid = unpaid = pending = collected = 0
                for member in members:
                    view = ledger.breakdown(member, collection)
                    expected_total += view["expected"]
                    approved_total += view["approved"]
                    collected += view["approved"]
                    if view["expected"] == 0:
                        continue
                    if view["status"] == "paid":
                        paid += 1
                    elif view["pending"]:
                        pending += 1
                    else:
                        unpaid += 1
                lines.extend([
                    f"✅ To‘laganlar: {paid}",
                    f"❌ To‘lamaganlar: {unpaid}",
                    f"⏳ Tasdiqlash kutilmoqda: {pending}",
                    f"💵 Yig‘ilgan mablag‘: {money(collected)} so‘m",
                ])
            lines.append("━━━━━━━━━━━━━━")
        remaining = max(0, expected_total - approved_total)
        completion = round(approved_total / expected_total * 100) if expected_total else 0
        lines.extend([
            f"💰 Jami hisoblangan to‘lovlar: {money(expected_total)} so‘m",
            f"✅ Yig‘ilgan mablag‘: {money(approved_total)} so‘m",
            f"❌ Qolgan to‘lovlar: {money(remaining)} so‘m",
            f"📊 Bajarilishi: {completion}%\n",
            f"📅 Keyingi eslatma: {self.next_reminder(ledger, today)}",
        ])
        rows = [
            [("◀️ Oldingi oy", f"adm:dash:{offset - 1}"), ("▶️ Keyingi oy", f"adm:dash:{offset + 1}")],
            [("✅ To‘laganlar", f"adm:paid:{offset}"), ("❌ To‘lamaganlar", f"adm:unpaid:{offset}")],
            [("👤 Xodim bo‘yicha holat", f"adm:mlist:{offset}"), ("🔄 Yangilash", f"adm:dash:{offset}")],
            *admin_back("admin:cat:reports"),
        ]
        self.send(chat_id, "\n".join(lines), inline(rows))

    _dashboard = dashboard

    def paid_unpaid(self, chat_id: int, offset: int, which: str) -> None:
        today = self.s.today()
        year, month = shift_month(today.year, today.month, max(-24, min(24, offset)))
        ledger = self.s.ledger()
        ledger.preload_payments([row["id"] for row in ledger.month_collections(year, month).values()])
        paid, unpaid, pending = [], [], []
        for member in self.repo.list_active_members():
            view = ledger.month_view(member, year, month)
            started = sum(item["expected"] for item in view["periods"] if item["started"])
            name = html.escape(str(member.get("full_name", "—")))
            if started and view["approved"] >= started:
                paid.append(f"✅ {name} — {money(view['approved'])} so‘m")
            if view["due"]:
                unpaid.append(f"❌ {name} — {money(view['due'])} so‘m")
            if view["pending"]:
                pending.append(f"⏳ {name} — {money(view['pending'])} so‘m")
        if which == "paid":
            lines = [f"✅ <b>TO‘LAGANLAR — {MONTHS[month - 1]} {year}</b>\n", *(paid or ["Hozircha yo‘q."])]
        else:
            lines = [f"❌ <b>TO‘LAMAGANLAR — {MONTHS[month - 1]} {year}</b>\n", *(unpaid or ["Qarzdorlik yo‘q."])]
            if pending:
                lines.extend(["\n⏳ <b>Tasdiqlash kutilmoqda:</b>", *pending])
        self.send(chat_id, "\n".join(lines), inline(admin_back(f"adm:dash:{offset}")))

    def member_pick(self, chat_id: int, offset: int) -> None:
        rows = [[(f"👤 {str(member.get('full_name', '—'))[:30]}", f"adm:ms:{member['id']}:{offset}")] for member in self.repo.list_active_members()]
        rows.extend(admin_back(f"adm:dash:{offset}"))
        self.send(chat_id, "👤 <b>Xodimni tanlang:</b>", inline(rows))

    def member_status(self, chat_id: int, member_id: str, offset: int) -> None:
        member = self.repo.get_member(member_id)
        if not member:
            self.send(chat_id, "❌ Xodim topilmadi.")
            return
        offset = max(-24, min(24, offset))
        today = self.s.today()
        year, month = shift_month(today.year, today.month, offset)
        text, _ = self.s.status_text(member, year, month, self.s.ledger(), "XODIM TO‘LOV HOLATI")
        rows = [
            [("◀️ Oldingi oy", f"adm:ms:{member_id}:{offset - 1}"), ("▶️ Keyingi oy", f"adm:ms:{member_id}:{offset + 1}")],
            *admin_back(f"adm:mlist:{offset}"),
        ]
        self.send(chat_id, text, inline(rows))

    def yearly(self, chat_id: int, year: int) -> None:
        today = self.s.today()
        if not today.year - 5 <= year <= today.year + 1:
            year = today.year
        ledger = self.s.ledger()
        ledger.preload_year(year)
        members = self.repo.list_active_members()
        lines = [f"📈 <b>YILLIK MONITORING — {year}</b>\n"]
        total_expected = total_approved = 0
        for month in range(1, 13):
            expected = approved = 0
            started_any = False
            for member in members:
                view = ledger.month_view(member, year, month)
                for period in view["periods"]:
                    if period["started"]:
                        started_any = True
                        expected += period["expected"]
                        approved += period["approved"]
            total_expected += expected
            total_approved += approved
            count = sum(1 for row in ledger.active_entries() if int(row.get("birth_month") or 0) == month)
            if started_any:
                lines.append(f"{MONTH_ICONS[month - 1]} {MONTHS[month - 1]}: 🎂 {count} · 💰 {money(expected)} · ✅ {money(approved)} · ❌ {money(max(0, expected - approved))}")
            else:
                lines.append(f"{MONTH_ICONS[month - 1]} {MONTHS[month - 1]}: 🎂 {count} · 🕒 boshlanmagan")
        lines.extend([
            "\n━━━━━━━━━━━━━━",
            f"💰 Jami hisoblangan: {money(total_expected)} so‘m",
            f"✅ Yig‘ilgan: {money(total_approved)} so‘m",
            f"❌ Qolgan: {money(max(0, total_expected - total_approved))} so‘m",
        ])
        rows = [[(f"◀️ {year - 1}", f"adm:year:{year - 1}"), (f"▶️ {year + 1}", f"adm:year:{year + 1}")], *admin_back("admin:cat:reports")]
        self.send(chat_id, "\n".join(lines), inline(rows))

    # ------------------------------------------------------------------
    # payments
    # ------------------------------------------------------------------
    def _payment_summary(self, payment: dict[str, Any], ledger: Ledger | None = None) -> str:
        ledger = ledger or self.s.ledger()
        member = self.repo.get_member(payment.get("member_id")) or {}
        collection = self.repo.get_collection(payment.get("collection_id")) or {}
        deadline = parse_date(collection.get("deadline"))
        month = int(collection.get("collection_month") or (deadline.month if deadline else 0) or 0)
        entries = ledger.all_entries()
        birthday_ids = payment.get("birthday_ids")
        if birthday_ids is None:
            birthday_ids = [row["birthday_id"] for row in self.repo.list_payment_birthdays(payment_id=payment["id"])]
        names = [
            f"{day_month(entries[str(value)]['birth_day'], entries[str(value)]['birth_month'])} — {html.escape(str(entries[str(value)]['full_name']))}"
            for value in birthday_ids if str(value) in entries
        ]
        return (
            f"👤 Xodim: {html.escape(str(member.get('full_name', '—')))}\n"
            f"📅 Oy: {MONTHS[month - 1] if 1 <= month <= 12 else '—'} ({html.escape(str(collection.get('title', '—')))})\n"
            f"🎂 Tug‘ilgan kunlar: {'; '.join(names) or 'Butun yig‘im'}\n"
            f"💰 To‘lov: <b>{money(payment.get('amount'))} so‘m</b>"
        )

    def notify_new_payment(self, payment: dict[str, Any], member: dict[str, Any], collection: dict[str, Any], from_chat: int, message_id: int, ledger: Ledger) -> None:
        caption = (
            "🔔 <b>YANGI TO‘LOV</b>\n\n" + self._payment_summary(payment, ledger) +
            "\n📎 To‘lov cheki\n\nℹ️ Bank tranzaksiyasi bot tomonidan tekshirilmaydi — chekni ko‘zdan kechiring."
        )
        keyboard = inline([[("✅ Tasdiqlash", f"payment:approve:{payment['id']}"), ("❌ Rad etish", f"payment:reject:{payment['id']}")]])
        try:
            self.telegram.copy_message(self.settings.admin_id, from_chat, message_id, caption=caption, reply_markup=keyboard)
        except TelegramError:
            logger.warning("Receipt copy with caption failed; sending separately")
            try:
                self.telegram.copy_message(self.settings.admin_id, from_chat, message_id)
            except TelegramError:
                logger.warning("Receipt copy failed")
            self.send(self.settings.admin_id, caption, keyboard)

    def pending_payments(self, chat_id: int) -> None:
        pending = self.repo.list_payments(status="pending")
        if not pending:
            self.send(chat_id, "✅ Tasdiqlash kutilayotgan cheklar yo‘q.", inline(admin_back("admin:cat:payments")))
            return
        ledger = self.s.ledger()
        for payment in pending[:20]:
            self.send(
                chat_id,
                "🧾 <b>Chek tasdiqlanishi kutilmoqda</b>\n\n" + self._payment_summary(payment, ledger),
                inline([
                    [("✅ Tasdiqlash", f"payment:approve:{payment['id']}"), ("❌ Rad etish", f"payment:reject:{payment['id']}")],
                    [("📎 Chekni ko‘rish", f"payment:show:{payment['id']}")],
                ]),
            )

    _pending_payments = pending_payments

    def payment_callback(self, chat_id: int, telegram_id: int, data: str) -> None:
        match = PAYMENT_ACTIONS.fullmatch(data)
        if not match:
            self.send(chat_id, "❌ Noto‘g‘ri to‘lov amali.")
            return
        action, payment_id = match.groups()
        payment = self.repo.get_payment_by_id(payment_id)
        if not payment:
            self.send(chat_id, "❌ To‘lov topilmadi.")
            return
        if action == "show":
            file_id = payment.get("receipt_file_id")
            if not file_id:
                self.send(chat_id, "❌ Chek fayli topilmadi.")
                return
            try:
                self.telegram.send_file_by_id(chat_id, str(file_id))
            except TelegramError:
                self.send(chat_id, "❌ Chekni ko‘rsatib bo‘lmadi.")
            return
        if payment.get("status") != "pending":
            labels = {"approved": "tasdiqlangan", "rejected": "rad etilgan"}
            self.send(chat_id, f"ℹ️ Bu to‘lov allaqachon ko‘rib chiqilgan ({labels.get(payment.get('status'), payment.get('status'))}).")
            return
        if action == "reject":
            self.repo.set_state(telegram_id, "admin_payment_rejection_reason", {"payment_id": payment_id})
            self.send(chat_id, "✍️ Chekni rad etish sababini yozing.")
            return
        updated = self.repo.update_payment(payment_id, "approved") or payment
        self.send(chat_id, "✅ To‘lov tasdiqlandi. Xodimning to‘lov holati yangilandi.")
        member = self.repo.get_member(updated.get("member_id")) or {}
        self._notify_member(
            member,
            "🌸 To‘lovingiz muvaffaqiyatli tasdiqlandi!\n\n"
            f"💰 Summa: {money(updated.get('amount'))} so‘m\n\n"
            "💐 E’tiboringiz uchun tashakkur!",
            inline([[("📊 Mening to‘lov holatim", "menu:status:0")]]),
        )

    # ------------------------------------------------------------------
    # collections (manual management)
    # ------------------------------------------------------------------
    def collections(self, chat_id: int) -> None:
        collections = [row for row in self.repo.list_collections() if not row.get("test_mode")][:12]
        if not collections:
            self.send(chat_id, "📂 Yig‘imlar hali yaratilmagan.\n\nYig‘imlar ACTIVE_MODE’da har oyning 15 va 28-sanalarida avtomatik yaratiladi.", inline(admin_back("admin:cat:payments")))
            return
        rows = []
        for item in collections:
            title = str(item.get("title", "Yig‘im"))[:24]
            if item.get("status") == "active":
                rows.append([(f"🔔 {title}", f"collection:remind:{item['id']}"), ("🔒 Yopish", f"collection:close:{item['id']}")])
                rows.append([("📢 To‘lamaganlarga eslatma", f"collection:unpaid:{item['id']}")])
            else:
                rows.append([(f"▶️ {title} (yopiq)", f"collection:activate:{item['id']}")])
        rows.extend(admin_back("admin:cat:payments"))
        self.send(chat_id, "📂 <b>YIG‘IMLAR</b>\n\n🔔 — eslatmani qayta yuborish · 🔒 — yopish · ▶️ — qayta ochish", inline(rows))

    _admin_reminders = collections

    def unpaid_recipients(self, collection: dict[str, Any]) -> list[tuple[dict[str, Any], int]]:
        ledger = self.s.ledger()
        result = []
        for member in self.repo.list_active_members():
            if not member.get("telegram_id"):
                continue
            view = ledger.breakdown(member, collection)
            remaining = max(0, view["expected"] - view["approved"])
            if remaining and view["pending"] == 0:
                result.append((member, remaining))
        return result

    _unpaid_members = unpaid_recipients

    def send_unpaid(self, collection: dict[str, Any]) -> dict[str, int]:
        card = self.s.reminders.card()
        stats = {"sent": 0, "failed": 0, "skipped": 0, "uncertain": 0}
        stamp = datetime.now(self.settings.timezone).strftime("%Y%m%d%H%M")
        for member, remaining in self.unpaid_recipients(collection):
            text = (
                f"🌸 Hurmatli {html.escape(str(member.get('full_name', 'hamkasb')))}!\n\n"
                "🎂 Navbatdagi tug‘ilgan kunlar uchun to‘lovingizni eslatib o‘tamiz.\n\n"
                f"💰 Qolgan to‘lov: {money(remaining)} so‘m.\n\n"
                f"💳 Karta raqami: <code>{html.escape(str(card.get('number', '—')))}</code>\n\n"
                "💐 E’tiboringiz uchun tashakkur!"
            )
            outcome = self.s.reminders.send_once(
                f"extra:collection:{collection['id']}:member:{member['id']}:{stamp}", "unpaid_extra",
                member["telegram_id"], text, collection["id"], member["id"], self.s.reminders.keyboard(collection),
            )
            stats[outcome] += 1
        return stats

    _send_unpaid_reminders = send_unpaid

    def collection_callback(self, chat_id: int, telegram_id: int, data: str) -> None:
        match = COLLECTION_ACTIONS.fullmatch(data)
        if not match:
            self.send(chat_id, "❌ Noto‘g‘ri yig‘im amali.")
            return
        action, collection_id = match.groups()
        collection = self.repo.get_collection(collection_id)
        if not collection:
            self.send(chat_id, "❌ Yig‘im topilmadi.")
            return
        if action == "remind":
            count = len(self.s.reminders.collection_recipients(collection, self.s.ledger()))
            self.send(
                chat_id,
                f"🔔 <b>ESLATMANI QAYTA YUBORISH</b>\n\n📅 {html.escape(str(collection.get('title')))}\nQabul qiluvchilar: <b>{count} nafar</b> (to‘liq to‘laganlar va cheki tekshiruvdagilar kiritilmaydi).\n\nYuborishni tasdiqlaysizmi?",
                inline([[("✅ Yuborish", f"collection:remindok:{collection_id}"), ("❌ Bekor qilish", "admin:collections")]]),
            )
        elif action == "remindok":
            result = self.s.reminders.send_collection(collection, self.s.today(), manual=True)
            self.send(chat_id, f"🔔 Eslatma yakunlandi: {result['sent']} ta yuborildi, {result['failed']} ta xatolik, {result['skipped']} ta o‘tkazildi.", inline(admin_back("admin:collections")))
        elif action == "unpaid":
            recipients = self.unpaid_recipients(collection)
            self.send(
                chat_id,
                f"📢 <b>TO‘LAMAGANLARGA QO‘SHIMCHA ESLATMA</b>\n\n📅 {html.escape(str(collection.get('title')))}\nQabul qiluvchilar: <b>{len(recipients)} nafar</b>.\n"
                "Cheki tasdiqlash jarayonidagi xodimlar bu ro‘yxatga kiritilmadi. Yuborishni tasdiqlaysizmi?",
                inline([[("✅ Yuborish", f"collection:unpaidconfirm:{collection_id}"), ("❌ Bekor qilish", "admin:collections")]]),
            )
        elif action == "unpaidconfirm":
            result = self.send_unpaid(collection)
            self.send(chat_id, f"✅ Qo‘shimcha eslatma: {result['sent']} ta yuborildi, {result['failed']} ta xatolik.", inline(admin_back("admin:collections")))
        elif action == "edit":
            self.set_state(
                telegram_id, chat_id, "admin_edit_collection",
                "✏️ Yangi ma’lumotlarni kiriting:\n<code>Nomi | nishonlanuvchi ID(lar) | summa | to‘lov muddati | eslatma sanasi</code>",
                {"collection_id": collection_id},
            )
        else:
            status = "closed" if action == "close" else "active"
            self.repo.update_collection(collection_id, {"status": status})
            self.send(chat_id, "🔒 Yig‘im yopildi." if status == "closed" else "▶️ Yig‘im qayta ochildi.", inline(admin_back("admin:collections")))

    # ------------------------------------------------------------------
    # reminders / test mode
    # ------------------------------------------------------------------
    def _admin_member(self, telegram_id: int) -> dict[str, Any]:
        return self.s.member_by_telegram(telegram_id) or {"id": "admin", "full_name": "Administrator"}

    def _sample_collection(self, year: int, month: int, period: int) -> dict[str, Any] | None:
        start = self.s.ledger().reminder_date(year, month, period)
        values = self.s.reminders.build_collection_values(year, month, period, start, test_mode=True)
        return {**values, "id": "test"} if values else None

    def _next_sample(self) -> dict[str, Any] | None:
        today = self.s.today()
        for offset in range(0, 13):
            year, month = shift_month(today.year, today.month, offset)
            for period in (1, 2):
                sample = self._sample_collection(year, month, period)
                if sample:
                    return sample
        return None

    def preview(self, chat_id: int, telegram_id: int, send_test: bool = False) -> None:
        active = [row for row in self.repo.list_collections("active") if not row.get("test_mode")]
        collection = active[0] if active else self._next_sample()
        if not collection:
            self.send(chat_id, "ℹ️ Oldindan ko‘rish uchun tug‘ilgan kunlar jadvali hali bo‘sh.", inline(admin_back("admin:cat:reminders")))
            return
        text = self.s.reminders.message(collection, self._admin_member(telegram_id))
        source = "faol yig‘im" if active else "namuna — haqiqiy yig‘im yaratilmagan"
        if send_test:
            self.send(chat_id, f"🧪 <b>SINOV XABARI</b> (faqat sizga · {source})")
            self.send(chat_id, text, self.s.reminders.keyboard(collection))
        else:
            self.send(chat_id, f"👁 <b>XABARNI OLDINDAN KO‘RISH</b> ({source})\n\n" + text, inline(admin_back("admin:cat:reminders")))

    def test_mode_menu(self, chat_id: int) -> None:
        year = self.s.today().year
        rows = [[(str(value), f"adm:t:y:{value}") for value in range(year - 1, year + 3)]]
        rows.append([("✍️ Qo‘lda kiritish (YYYY-MM | davr)", "adm:t:manual")])
        rows.extend(admin_back("admin:settings"))
        self.send(
            chat_id,
            "🧪 <b>SINOV REJIMI</b>\n\nYilni tanlang. Sinov hisob-kitoblari haqiqiy to‘lov va hisobotlarga yozilmaydi, xabar faqat sizga yuboriladi.",
            inline(rows),
        )

    def test_mode_year(self, chat_id: int, year: int) -> None:
        entries = self.repo.list_birthday_entries()
        rows = []
        buttons = []
        for month in range(1, 13):
            count = sum(1 for row in entries if int(row.get("birth_month") or 0) == month)
            buttons.append((f"{MONTH_ICONS[month - 1]} {MONTHS[month - 1][:3]} · {count}", f"adm:t:m:{year}:{month}"))
        rows = [buttons[index:index + 3] for index in range(0, 12, 3)]
        rows.extend(admin_back("admin:test_mode"))
        self.send(chat_id, f"🧪 <b>SINOV — {year}</b>\n\nOyni tanlang:", inline(rows))

    def test_mode_month(self, chat_id: int, year: int, month: int) -> None:
        entries = self.repo.list_birthday_entries()
        rows = []
        for period in (1, 2):
            count = len(scheduled_entries(entries, year, month, period))
            rows.append([(f"🌷 {period}-davr ({'1–15' if period == 1 else '16–oxiri'}) · {count} ta", f"adm:t:p:{year}:{month}:{period}")])
        rows.append([("📊 Namunaviy to‘lov holati", f"adm:t:st:{year}:{month}")])
        rows.extend(admin_back(f"adm:t:y:{year}"))
        self.send(chat_id, f"🧪 <b>SINOV — {MONTHS[month - 1]} {year}</b>\n\nDavrni tanlang:", inline(rows))

    def test_mode_period(self, chat_id: int, telegram_id: int, year: int, month: int, period: int, send: bool = False) -> None:
        sample = self._sample_collection(year, month, period)
        back = inline(admin_back(f"adm:t:m:{year}:{month}"))
        if not sample:
            self.send(chat_id, "🧪 Tanlangan davrda tug‘ilgan kun mavjud emas.\n\n➖ Yig‘im yaratilmaydi, xabar yuborilmaydi, to‘lov 0 so‘m.", back)
            return
        admin_member = self._admin_member(telegram_id)
        text = self.s.reminders.message(sample, admin_member)
        if send:
            self.send(chat_id, "🧪 <b>SINOV XABARI</b> — faqat sizga yuborildi, haqiqiy ishtirokchilarga yuborilmadi.")
            self.send(chat_id, text, self.s.reminders.keyboard(sample))
            return
        unit = sample["unit_amount"]
        personal = self.s.reminders.personal_amount(sample, admin_member, self.s.ledger())
        self.send(
            chat_id,
            f"🧪 <b>SINOV — {MONTHS[month - 1]} {year}, {period}-davr</b>\n\n"
            f"🎂 Tug‘ilgan kunlar soni: {sample['birthday_count']} ta\n"
            f"🧮 Hisob: {sample['birthday_count']} × {money(unit)} = <b>{money(collection_amount(sample['birthday_count'], unit))} so‘m</b>\n"
            f"👤 Sizning shaxsiy to‘lovingiz: {money(personal)} so‘m\n"
            f"🔔 Eslatma sanasi: {format_date(sample['reminder_date'])}\n"
            f"📅 To‘lov muddati: {format_date(sample['deadline'])}\n\n"
            "━━━━━━━━━━━━━━\n" + text,
            inline([
                [("📨 Sinov xabarini o‘zimga yuborish", f"adm:t:s:{year}:{month}:{period}")],
                *admin_back(f"adm:t:m:{year}:{month}"),
            ]),
        )

    def test_mode_status(self, chat_id: int, telegram_id: int, year: int, month: int) -> None:
        member = self._admin_member(telegram_id)
        text, _ = self.s.status_text(member, year, month, self.s.ledger(), "🧪 NAMUNAVIY TO‘LOV HOLATI")
        self.send(chat_id, text, inline(admin_back(f"adm:t:m:{year}:{month}")))

    def start_period(self, chat_id: int) -> None:
        if self.s.mode() != MODE_ACTIVE:
            self.send(chat_id, "ℹ️ Yig‘imni boshlash faqat ACTIVE_MODE’da mumkin. Sinov uchun 🧪 Sinov rejimidan foydalaning.", inline(admin_back("admin:cat:reminders")))
            return
        today = self.s.today()
        period = 1 if today.day <= 15 else 2
        ledger = self.s.ledger()
        if ledger.month_collections(today.year, today.month).get(period):
            self.send(chat_id, "ℹ️ Joriy davr yig‘imi allaqachon boshlangan.", inline(admin_back("admin:cat:reminders")))
            return
        values = self.s.reminders.build_collection_values(today.year, today.month, period, today)
        if not values:
            self.send(chat_id, "➖ Joriy davrda tug‘ilgan kun mavjud emas — yig‘im yaratilmaydi.", inline(admin_back("admin:cat:reminders")))
            return
        members = [row for row in self.repo.list_active_members() if row.get("telegram_id")]
        self.send(
            chat_id,
            f"▶️ <b>JORIY DAVR YIG‘IMINI BOSHLASH</b>\n\n📅 {html.escape(values['title'])}\n🎂 Tug‘ilgan kunlar: {values['birthday_count']} ta\n"
            f"💰 Jami: {money(values['amount'])} so‘m\n👥 Qabul qiluvchilar: {len(members)} nafar\n\nBoshlashni tasdiqlaysizmi?",
            inline([[("✅ Boshlash", f"adm:sp:{today.year}:{today.month}:{period}")], *admin_back("admin:cat:reminders")]),
        )

    def start_period_confirm(self, chat_id: int, year: int, month: int, period: int) -> None:
        today = self.s.today()
        if (year, month) != (today.year, today.month) or period != (1 if today.day <= 15 else 2):
            self.send(chat_id, "❌ Bu tasdiq eskirgan. Qaytadan urinib ko‘ring.")
            return
        collection = self.s.reminders.ensure_period_collection(today, period)
        if not collection:
            self.send(chat_id, "➖ Yig‘im yaratilmadi.")
            return
        result = self.s.reminders.send_collection(collection, today)
        self.send(chat_id, f"✅ Yig‘im boshlandi: {result['sent']} ta yuborildi, {result['failed']} ta xatolik, {result['skipped']} ta o‘tkazildi.", inline(admin_back("admin:cat:reminders")))

    def deliveries(self, chat_id: int) -> None:
        rows = self.repo.list_notification_deliveries(limit=20) if _accepts_limit(self.repo) else self.repo.list_notification_deliveries()[:20]
        names = {str(row["id"]): row.get("full_name") for row in self.repo.list_members()}
        kinds = {"collection_private": "Eslatma", "unpaid_extra": "Qo‘shimcha", "activation": "Faollashtirish", "birthday_private": "Tabrik"}
        icons = {"sent": "✅", "failed": "❌", "processing": "⏳"}
        lines = ["📜 <b>XABAR YUBORILISHI TARIXI</b> (oxirgi 20 ta)\n"]
        for row in rows:
            when = str(row.get("sent_at") or row.get("created_at") or "")[:16].replace("T", " ")
            uncertain = " ❔noaniq" if str(row.get("last_error") or "").startswith("noaniq") else ""
            lines.append(f"{icons.get(row.get('status'), '•')} {when} · {kinds.get(row.get('kind'), row.get('kind'))} · {html.escape(str(names.get(str(row.get('member_id')), '—')))}{uncertain}")
        if not rows:
            lines.append("Hozircha xabar yuborilmagan.")
        self.send(chat_id, "\n".join(lines), inline(admin_back("admin:cat:reminders")))

    # ------------------------------------------------------------------
    # schedule & Excel
    # ------------------------------------------------------------------
    def schedule_view(self, chat_id: int) -> None:
        entries = sorted(self.repo.list_birthday_entries(), key=lambda row: (int(row.get("birth_month") or 0), int(row.get("birth_day") or 0)))
        lines = [f"📅 <b>YILLIK TUG‘ILGAN KUNLAR JADVALI</b> — {len(entries)} ta\n", "🔗 ishtirokchiga bog‘langan · 📄 faqat jadvalda\n"]
        current = 0
        for row in entries:
            month = int(row.get("birth_month") or 0)
            if month != current:
                current = month
                lines.append(f"\n{MONTH_ICONS[month - 1]} <b>{MONTHS[month - 1]}</b>")
            year = f".{row['birth_year']}" if row.get("birth_year") else ""
            mark = "🔗" if row.get("linked_member_id") else "📄"
            lines.append(f"{mark} {int(row.get('birth_day') or 0):02d}.{month:02d}{year} — {html.escape(str(row.get('full_name', '—')))}")
        if not entries:
            lines.append("Jadval hali bo‘sh. Ishtirokchilar tasdiqlangach yoki Excel import qilingach shakllanadi.")
        self.send(chat_id, "\n".join(lines)[:4000], inline(admin_back("admin:cat:calendar")))

    def month_stats(self, chat_id: int) -> None:
        ledger = self.s.ledger()
        entries = ledger.active_entries()
        unit = ledger.unit_amount()
        year = self.s.today().year
        lines = [f"📊 <b>OYLAR BO‘YICHA STATISTIKA</b> ({money(unit)} so‘m/tug‘ilgan kun)\n"]
        total = 0
        for month in range(1, 13):
            first = len(scheduled_entries(entries, year, month, 1))
            second = len(scheduled_entries(entries, year, month, 2))
            amount = collection_amount(first + second, unit)
            total += amount
            lines.append(f"{MONTH_ICONS[month - 1]} {MONTHS[month - 1]}: 1-davr {first} · 2-davr {second} · 💰 {money(amount)}")
        lines.append(f"\n💵 Yillik jami (bir ishtirokchi uchun): <b>{money(total)} so‘m</b>")
        self.send(chat_id, "\n".join(lines), inline(admin_back("admin:cat:calendar")))

    def excel_menu(self, chat_id: int) -> None:
        rows = [
            [("📅 Yillik tug‘ilgan kunlar jadvali", "adm:xls:calendar")],
            [("📊 Oylik to‘lovlar hisoboti", "adm:xls:monthly")],
            [("📈 Yillik to‘lovlar hisoboti", "adm:xls:yearly")],
            [("✅ To‘laganlar", "adm:xls:paid"), ("❌ To‘lamaganlar", "adm:xls:unpaid")],
            [("📜 Eslatma yuborilishi hisoboti", "adm:xls:deliveries")],
            [("📦 To‘liq hisobot (barcha varaqlar)", "adm:xls:all")],
            *admin_back("admin:cat:reports"),
        ]
        self.send(chat_id, "📥 <b>EXCEL HISOBOTLAR</b>\n\nKerakli hisobotni tanlang:", inline(rows))

    def export_excel(self, chat_id: int, section: str = "all") -> None:
        try:
            from .reports import SECTION_TITLES, SECTIONS, build_admin_report
        except Exception:  # openpyxl unavailable: keep the bot alive
            logger.exception("Excel module import failed")
            self.send(chat_id, "⚠️ Excel moduli vaqtincha ishlamayapti. Botning boshqa funksiyalari odatdagidek ishlaydi.")
            return
        if section != "all" and section not in SECTIONS:
            section = "all"
        today = self.s.today()
        try:
            content = build_admin_report(self.repo, today, section)
        except DatabaseError:
            raise
        except Exception:
            logger.exception("Excel report build failed")
            self.send(chat_id, "⚠️ Excel hisobotni tayyorlashda xatolik yuz berdi.")
            return
        filename = f"riax-birthday-{section}-{today:%Y-%m-%d}.xlsx"
        self.telegram.send_document(chat_id, content, filename, f"📊 {SECTION_TITLES.get(section, 'Hisobot')}")

    _export_excel = export_excel

    def handle_schedule_file(self, chat_id: int, telegram_id: int, message: dict[str, Any]) -> None:
        document = message.get("document") or {}
        file_name = str(document.get("file_name") or "").strip()
        if not file_name.lower().endswith(".xlsx") or not document.get("file_id"):
            self.send(chat_id, "❌ Iltimos, jadvalni .xlsx formatida yuboring. Bekor qilish: /admin")
            return
        try:
            from .excel_io import ScheduleImportError, parse_schedule_xlsx
        except Exception:
            logger.exception("Excel import module failed")
            self.send(chat_id, "⚠️ Excel moduli vaqtincha ishlamayapti.")
            return
        try:
            content = self.telegram.download_file(str(document["file_id"]))
            rows = parse_schedule_xlsx(content)
        except (TelegramError, ScheduleImportError) as exc:
            self.send(chat_id, f"❌ {html.escape(str(exc))}")
            return
        existing = {(row.get("normalized_name"), int(row.get("birth_day") or 0), int(row.get("birth_month") or 0)) for row in self.repo.list_birthday_entries(active_only=False)}
        new_count = sum(1 for row in rows if (row["normalized_name"], row["birth_day"], row["birth_month"]) not in existing)
        self.repo.set_state(telegram_id, "admin_import_confirm", {"file_name": file_name, "rows": rows})
        preview = []
        for row in rows[:15]:
            year = f".{row['birth_year']}" if row.get("birth_year") else ""
            preview.append(f"• {html.escape(str(row['full_name']))} — {row['birth_day']:02d}.{row['birth_month']:02d}{year}")
        more = f"\n… va yana {len(rows) - 15} ta" if len(rows) > 15 else ""
        self.send(
            chat_id,
            f"👁 <b>IMPORTNI OLDINDAN KO‘RISH</b>\n\nJami: {len(rows)} ta · yangi: {new_count} ta · mavjudi yangilanadi: {len(rows) - new_count} ta\n\n"
            + "\n".join(preview) + more + "\n\nℹ️ Takroriy yozuvlar yaratilmaydi; ro‘yxatdan o‘tgan xodimlar bilan bog‘lanish tasdiqlashda amalga oshiriladi.",
            inline([[("✅ Importni tasdiqlash", "admin:import_confirm"), ("❌ Bekor qilish", "admin:import_cancel")]]),
        )

    _handle_schedule_file = handle_schedule_file

    # ------------------------------------------------------------------
    # categories & settings
    # ------------------------------------------------------------------
    def category(self, chat_id: int, name: str) -> None:
        if name == "members":
            stats = self.registration_stats()
            rows = [
                [("📝 Ro‘yxatdan o‘tish monitoringi", "admin:reg")],
                [("✅ Tasdiqlangan xodimlar", "admin:reg:approved")],
                [(f"⏳ Tasdiqlash kutilayotganlar ({stats['pending']})", "admin:requests")],
                [("➕ Xodim qo‘shish", "admin:add_member")],
                [("✏️ Tahrirlash / faol-nofaol qilish", "admin:members")],
                *admin_back(),
            ]
            self.send(chat_id, "👥 <b>XODIMLAR</b>", inline(rows))
        elif name == "calendar":
            rows = [
                [("📅 Yillik jadval", "admin:schedule_view")],
                [("📥 Excel import", "admin:import")],
                [("📤 Excel eksport", "adm:xls:calendar")],
                [("🎂 Tug‘ilgan sanalarni tahrirlash", "admin:birthdays")],
                [("📊 Oylar bo‘yicha statistika", "admin:month_stats")],
                *admin_back(),
            ]
            self.send(chat_id, "📅 <b>TUG‘ILGAN KUNLAR VA JADVAL</b>", inline(rows))
        elif name == "payments":
            ledger = self.s.ledger()
            card = self.s.reminders.card()
            try:
                deadline_days = int(self.repo.get_setting("deadline_days", 0) or 0)
            except (TypeError, ValueError):
                deadline_days = 0
            rows = [
                [("💰 Bitta tug‘ilgan kun uchun to‘lov miqdori", "admin:amount")],
                [("💳 Karta ma’lumotlari", "admin:card")],
                [("📅 To‘lov muddatlari", "admin:deadline")],
                [("📂 Faol yig‘imlar", "admin:collections")],
                [("✅ To‘lovlarni tasdiqlash / rad etish", "admin:payments")],
                [("➕ Qo‘lda yig‘im yaratish", "admin:new_collection")],
                *admin_back(),
            ]
            self.send(
                chat_id,
                "💳 <b>TO‘LOVLARNI BOSHQARISH</b>\n\n"
                f"💰 Bitta tug‘ilgan kun uchun: <b>{money(ledger.unit_amount())} so‘m</b>\n"
                f"💳 Karta: {html.escape(str(card.get('number') or 'kiritilmagan'))}\n"
                f"👤 Karta egasi: {html.escape(str(card.get('holder') or '—'))}\n"
                f"📅 To‘lov muddati: {'davr oxirigacha' if deadline_days <= 0 else f'eslatmadan keyin {deadline_days} kun'}",
                inline(rows),
            )
        elif name == "reports":
            year = self.s.today().year
            rows = [
                [("📊 Oylik monitoring", "adm:dash:0"), ("📈 Yillik monitoring", f"adm:year:{year}")],
                [("✅ To‘laganlar", "adm:paid:0"), ("❌ To‘lamaganlar", "adm:unpaid:0")],
                [("⏳ Tasdiqlanmagan cheklar", "admin:payments")],
                [("👤 Xodim bo‘yicha holat", "adm:mlist:0")],
                [("📥 Excel hisobot", "admin:excel")],
                *admin_back(),
            ]
            self.send(chat_id, "📊 <b>MONITORING VA HISOBOTLAR</b>", inline(rows))
        elif name == "reminders":
            first, second = reminder_days(self.repo.get_setting("monthly_collection_days", [15, 28]))
            automation = bool(self.repo.get_setting("automation_enabled", False))
            rows = [
                [("📅 Eslatma sanalari", "admin:schedule"), ("⏰ Eslatma vaqti", "admin:time_info")],
                [("✍️ Xabar matni", "admin:reminder_text")],
                [("👁 Oldindan ko‘rish", "admin:preview"), ("📨 O‘zimga sinov", "admin:test_send")],
                [("📜 Yuborilish tarixi", "admin:deliveries")],
                [("📢 To‘lamaganlarga qo‘shimcha eslatma", "admin:collections")],
                [("▶️ Joriy davr yig‘imini boshlash", "admin:start_period")],
                [(f"🚦 Avtomatik eslatmalar: {'✅ yoqilgan' if automation else '❌ o‘chirilgan'}", "settings:toggle:automation")],
                *admin_back(),
            ]
            mode_note = "" if self.s.mode() == MODE_ACTIVE else "\n\n⚠️ REGISTRATION_MODE: haqiqiy eslatmalar bot faollashtirilgandan keyin yuboriladi."
            self.send(
                chat_id,
                "🔔 <b>AVTOMATIK ESLATMALAR</b>\n\n"
                f"📅 1-davr (1–15): har oyning <b>{first}</b>-sanasi\n"
                f"📅 2-davr (16–oxiri): har oyning <b>{second}</b>-sanasi\n"
                "⏰ Vaqt: ≈09:00 (Toshkent)\n📨 Kanal: faqat shaxsiy Telegram" + mode_note,
                inline(rows),
            )

    def bot_settings(self, chat_id: int) -> None:
        mode = self.s.mode()
        greetings = bool(self.repo.get_setting("birthday_greetings_enabled", False))
        exclude = bool(self.repo.get_setting("exclude_celebrants", False))
        rows = [
            [("🔄 Rejimni o‘zgartirish", "admin:mode")],
            [(f"👥 Ishtirokchilar soni: {self.s.planned_participants()}", "admin:planned")],
            [("🎂 Tug‘ilgan kun egasi to‘lov qoidasi", "settings:toggle:exclude")],
            [(f"🎉 Tabriklash: {'✅' if greetings else '❌'}", "settings:toggle:greetings"), ("👁 Tabrik namunasi", "adm:greet_test")],
            [("🧪 Sinov rejimi", "admin:test_mode")],
            *admin_back(),
        ]
        self.send(
            chat_id,
            "⚙️ <b>BOT SOZLAMALARI</b>\n\n"
            f"🛠 Rejim: <b>{'ACTIVE_MODE' if mode == MODE_ACTIVE else 'REGISTRATION_MODE'}</b>\n"
            f"👥 Rejalashtirilgan ishtirokchilar: <b>{self.s.planned_participants()}</b>\n"
            f"🎂 Tug‘ilgan kun egasi o‘z tug‘ilgan kuni uchun: <b>{'to‘lamaydi (ozod)' if exclude else 'to‘laydi'}</b>\n"
            f"🎉 Avtomatik tabrik: <b>{'yoqilgan' if greetings else 'o‘chirilgan'}</b>\n\n"
            "ℹ️ To‘lov qoidasi o‘zgarishi faqat keyingi yangi yig‘imlarga ta’sir qiladi.",
            inline(rows),
        )

    _bot_settings = bot_settings

    def settings_callback(self, chat_id: int, data: str) -> None:
        keys = {
            "settings:toggle:greetings": ("birthday_greetings_enabled", False),
            "settings:toggle:exclude": ("exclude_celebrants", False),
            "settings:toggle:automation": ("automation_enabled", False),
        }
        if data not in keys:
            self.send(chat_id, "❌ Noto‘g‘ri sozlama.")
            return
        key, default = keys[data]
        self.repo.set_setting(key, not bool(self.repo.get_setting(key, default)))
        if data.endswith("automation"):
            self.category(chat_id, "reminders")
        else:
            self.bot_settings(chat_id)

    def mode_menu(self, chat_id: int) -> None:
        mode = self.s.mode()
        rows = [[("🚀 ACTIVE_MODE (tekshiruv bilan)", "admin:activate")]] if mode != MODE_ACTIVE else [[("↩️ REGISTRATION_MODE ga qaytarish", "adm:mode_reg")]]
        rows.extend(admin_back("admin:settings"))
        self.send(
            chat_id,
            "🔄 <b>ISH REJIMI</b>\n\n"
            f"Joriy rejim: <b>{'ACTIVE_MODE' if mode == MODE_ACTIVE else 'REGISTRATION_MODE'}</b>\n\n"
            "📝 REGISTRATION_MODE — xodimlar uchun faqat /start va ro‘yxatdan o‘tish; pul yig‘ish eslatmalari yuborilmaydi.\n"
            "🚀 ACTIVE_MODE — barcha funksiyalar va 5/15-sanadagi avtomatik eslatmalar.",
            inline(rows),
        )

    # ------------------------------------------------------------------
    # dispatch
    # ------------------------------------------------------------------
    def set_state(self, telegram_id: int, chat_id: int, state: str, prompt: str, data: dict[str, Any] | None = None) -> None:
        self.repo.set_state(telegram_id, state, data)
        self.send(chat_id, prompt + "\n\n↩️ Bekor qilish: /admin")

    _set_admin_state = set_state

    def handle_callback(self, chat_id: int, telegram_id: int, data: str) -> None:
        try:
            self._dispatch(chat_id, telegram_id, data)
        except ValueError:
            self.send(chat_id, "❌ Noto‘g‘ri tugma ma’lumoti.")

    def _dispatch(self, chat_id: int, telegram_id: int, data: str) -> None:
        if data.startswith("member:"):
            self.member_callback(chat_id, telegram_id, data)
            return
        if data.startswith("payment:"):
            self.payment_callback(chat_id, telegram_id, data)
            return
        if data.startswith("collection:"):
            self.collection_callback(chat_id, telegram_id, data)
            return
        if data.startswith("settings:"):
            self.settings_callback(chat_id, data)
            return
        parts = data.split(":")
        if data.startswith("adm:"):
            action = parts[1] if len(parts) > 1 else ""
            if action == "dash":
                self.dashboard(chat_id, int(parts[2]))
            elif action in ("paid", "unpaid"):
                self.paid_unpaid(chat_id, int(parts[2]), action)
            elif action == "mlist":
                self.member_pick(chat_id, int(parts[2]))
            elif action == "ms" and len(parts) == 4:
                self.member_status(chat_id, parts[2], int(parts[3]))
            elif action == "year":
                self.yearly(chat_id, int(parts[2]))
            elif action == "xls":
                self.export_excel(chat_id, parts[2])
            elif action == "activate_ok":
                self.activate_confirm(chat_id)
            elif action == "mode_reg":
                self.send(chat_id, "↩️ Botni REGISTRATION_MODE ga qaytarasizmi? Xodimlar uchun faqat /start ochiq qoladi, avtomatik eslatmalar to‘xtaydi.", inline([[("✅ Ha, qaytarish", "adm:mode_reg_ok")], *admin_back("admin:settings")]))
            elif action == "mode_reg_ok":
                self.repo.set_setting("bot_mode", MODE_REGISTRATION)
                try:
                    self.s.sync_commands(force=True)
                except TelegramError:
                    logger.warning("Command sync failed")
                self.send(chat_id, "📝 Bot REGISTRATION_MODE ga qaytarildi.", inline(admin_back()))
            elif action == "rtext_reset":
                self.repo.set_setting("reminder_message", "")
                self.send(chat_id, "✅ Eslatma matni standart holatga qaytarildi.", inline(admin_back("admin:cat:reminders")))
            elif action == "greet_test":
                self.send(chat_id, "🧪 Tabrik namunasi (faqat sizga):")
                self.send(chat_id, self.s.reminders.greeting_text(str(self._admin_member(telegram_id).get("full_name", "Administrator"))))
            elif action == "sp" and len(parts) == 5:
                self.start_period_confirm(chat_id, int(parts[2]), int(parts[3]), int(parts[4]))
            elif action == "t":
                self._test_dispatch(chat_id, telegram_id, parts)
            elif action == "cmds":
                try:
                    self.s.sync_commands(force=True)
                    self.send(chat_id, "✅ Telegram command menyulari yangilandi.", inline(admin_back("admin:diag")))
                except TelegramError:
                    self.send(chat_id, "❌ Command menyularini yangilab bo‘lmadi.")
            else:
                self.send(chat_id, "❌ Noto‘g‘ri amal.")
            return
        simple = {
            "admin:panel": lambda: self.panel(chat_id),
            "admin:reg": lambda: self.registration_monitor(chat_id),
            "admin:reg:approved": lambda: self.approved_list(chat_id),
            "admin:requests": lambda: self.requests(chat_id),
            "admin:members": lambda: self.members_list(chat_id),
            "admin:birthdays": lambda: self.members_list(chat_id, birthdays=True),
            "admin:activate": lambda: self.activate(chat_id),
            "admin:diag": lambda: self.diagnostics(chat_id),
            "admin:dashboard": lambda: self.dashboard(chat_id),
            "admin:payments": lambda: self.pending_payments(chat_id),
            "admin:collections": lambda: self.collections(chat_id),
            "admin:reminders": lambda: self.collections(chat_id),
            "admin:excel": lambda: self.excel_menu(chat_id),
            "admin:settings": lambda: self.bot_settings(chat_id),
            "admin:greetings": lambda: self.bot_settings(chat_id),
            "admin:mode": lambda: self.mode_menu(chat_id),
            "admin:schedule_view": lambda: self.schedule_view(chat_id),
            "admin:month_stats": lambda: self.month_stats(chat_id),
            "admin:preview": lambda: self.preview(chat_id, telegram_id),
            "admin:test_send": lambda: self.preview(chat_id, telegram_id, send_test=True),
            "admin:test_mode": lambda: self.test_mode_menu(chat_id),
            "admin:deliveries": lambda: self.deliveries(chat_id),
            "admin:start_period": lambda: self.start_period(chat_id),
            "admin:time_info": lambda: self.send(
                chat_id,
                "⏰ <b>ESLATMA VAQTI</b>\n\nOy boshidagi axborot xabari hamda 15/28-kun eslatmalari <b>04:00 UTC</b> (Toshkent vaqti bilan <b>09:00</b>) da ishga tushadi.\n\n"
                "📅 Cron: <code>0 4 1 * *</code> va <code>0 4 15,28 * *</code>.\n"
                "Vaqtni o‘zgartirish uchun <code>vercel.json</code> dagi cron jadvalini yangilash va qayta deploy qilish kerak.",
                inline(admin_back("admin:cat:reminders")),
            ),
            "admin:import_confirm": lambda: self._import_confirm(chat_id, telegram_id),
            "admin:import_cancel": lambda: self._import_cancel(chat_id, telegram_id),
        }
        if data in simple:
            simple[data]()
            return
        if data.startswith("admin:cat:"):
            self.category(chat_id, data.split(":", 2)[2])
            return
        prompts = {
            "admin:import": ("admin_import_file", "📥 Yillik tug‘ilgan kunlar jadvalini <b>.xlsx</b> fayl shaklida yuboring.\n\nUstunlar: <b>F.I.Sh.</b> va <b>Tug‘ilgan sana</b> (yoki Kun/Oy/Yil). Fayl avval ko‘rib chiqiladi; tasdiqsiz import qilinmaydi."),
            "admin:schedule": ("admin_schedule", f"📅 Eslatma kunlarini kiriting (1–28). Hozirgi: <code>{','.join(str(day) for day in reminder_days(self.repo.get_setting('monthly_collection_days', [15, 28])))}</code>\nStandart: <code>15,28</code>"),
            "admin:amount": ("admin_amount", f"💰 Miqdor va kuchga kirish sanasini kiriting:\n<code>101000 | YYYY-MM-DD</code>\nHozirgi: <b>{money(self.s.ledger().unit_amount())} so‘m</b>\n\nℹ️ Avvalgi yig‘imlar summasi o‘zgarmaydi."),
            "admin:card": ("admin_card", "💳 Karta raqami va egasini quyidagicha kiriting:\n<code>8600 1234 5678 9012 | F.I.Sh.</code>"),
            "admin:deadline": ("admin_deadline", "📅 To‘lov muddatini kiriting:\n<code>0</code> — davr oxirigacha (1-davr: 15-sana, 2-davr: oy oxiri)\n<code>N</code> — eslatmadan keyin N kun (1–31)"),
            "admin:planned": ("admin_planned", f"🔢 Rejalashtirilgan ishtirokchilar sonini kiriting (administrator bilan birga). Hozirgi: <b>{self.s.planned_participants()}</b>"),
            "admin:add_member": ("admin_add_member", "➕ <code>F.I.Sh. | DD.MM.YYYY | Telegram ID (ixtiyoriy)</code> formatida kiriting:"),
            "admin:new_collection": ("admin_new_collection", "➕ Qo‘lda yig‘im (odatda kerak emas — yig‘imlar avtomatik yaratiladi):\n<code>Nomi | nishonlanuvchi ID(lar) | summa | to‘lov muddati | eslatma sanasi</code>\n\nSanalar YYYY-MM-DD formatida."),
        }
        if data in prompts:
            state, prompt = prompts[data]
            self.set_state(telegram_id, chat_id, state, prompt)
            return
        if data == "admin:reminder_text":
            current = self.repo.get_setting("reminder_message", "") or ""
            placeholders = " ".join("{" + name + "}" for name in REMINDER_PLACEHOLDERS)
            self.repo.set_state(telegram_id, "admin_reminder_text", {})
            self.send(
                chat_id,
                "✍️ <b>ESLATMA MATNI</b>\n\n"
                f"Hozirgi: {'<i>maxsus matn</i>' if current else '<i>standart matn</i>'}\n\n"
                f"Yangi matnni yuboring. Maydonlar:\n<code>{html.escape(placeholders)}</code>\n\n↩️ Bekor qilish: /admin",
                inline([[("♻️ Standart matnga qaytarish", "adm:rtext_reset")]]),
            )
            return
        self.send(chat_id, "❌ Noto‘g‘ri amal.")

    def _test_dispatch(self, chat_id: int, telegram_id: int, parts: list[str]) -> None:
        kind = parts[2] if len(parts) > 2 else ""
        if kind == "manual":
            self.set_state(telegram_id, chat_id, "admin_test_mode", "🧪 <code>YYYY-MM | davr</code> formatida kiriting. Masalan: <code>2027-01 | 1</code>")
            return
        numbers = [int(value) for value in parts[3:]]
        if kind == "y" and len(numbers) == 1 and 2000 <= numbers[0] <= 2100:
            self.test_mode_year(chat_id, numbers[0])
        elif kind == "m" and len(numbers) == 2 and 1 <= numbers[1] <= 12:
            self.test_mode_month(chat_id, numbers[0], numbers[1])
        elif kind in ("p", "s") and len(numbers) == 3 and 1 <= numbers[1] <= 12 and numbers[2] in (1, 2):
            self.test_mode_period(chat_id, telegram_id, numbers[0], numbers[1], numbers[2], send=kind == "s")
        elif kind == "st" and len(numbers) == 2 and 1 <= numbers[1] <= 12:
            self.test_mode_status(chat_id, telegram_id, numbers[0], numbers[1])
        else:
            self.send(chat_id, "❌ Noto‘g‘ri amal.")

    def _import_confirm(self, chat_id: int, telegram_id: int) -> None:
        state = self.repo.get_state(telegram_id) or {}
        if state.get("state") != "admin_import_confirm":
            self.send(chat_id, "❌ Tasdiqlanadigan import topilmadi.")
            return
        values = state.get("data") or {}
        result = self.repo.import_birthday_entries(values.get("rows") or [], values.get("file_name", "schedule.xlsx"), telegram_id)
        self.repo.clear_state(telegram_id)
        self.send(chat_id, f"✅ Yillik jadval import qilindi.\n\n🆕 Yangi: {result['created']} ta\n♻️ Yangilangan: {result['updated']} ta", inline(admin_back("admin:cat:calendar")))

    def _import_cancel(self, chat_id: int, telegram_id: int) -> None:
        self.repo.clear_state(telegram_id)
        self.send(chat_id, "❌ Import bekor qilindi.", inline(admin_back("admin:cat:calendar")))

    def diagnostics(self, chat_id: int) -> None:
        lines = ["🩺 <b>TIZIM TEKSHIRUVI</b>\n", f"🛠 Rejim: {'ACTIVE_MODE' if self.s.mode() == MODE_ACTIVE else 'REGISTRATION_MODE'}"]
        try:
            report = self.repo.schema_report() if hasattr(self.repo, "schema_report") else []
            lines.append("\n🗄 <b>Supabase jadvallari:</b>")
            lines.extend(f"{'✅' if ok else '❌'} {name}" for name, ok in report)
            if any(not ok for _, ok in report):
                lines.append("⚠️ supabase/migrations dagi 001, 002, 003 fayllarini SQL Editor’da ketma-ket bajaring (xavfsiz, takroran bajarsa bo‘ladi).")
        except DatabaseError:
            lines.append("❌ Supabase’ni tekshirib bo‘lmadi")
        try:
            info = self.telegram.webhook_info() if hasattr(self.telegram, "webhook_info") else {}
            url = str(info.get("url") or "—")
            lines.append("\n🔗 <b>Telegram webhook:</b>")
            lines.append(f"{'✅' if url.endswith('/api/webhook') else '❌'} {html.escape(url)}")
            lines.append(f"📨 Kutilayotgan update: {info.get('pending_update_count', 0)}")
            if info.get("last_error_message"):
                lines.append(f"⚠️ Oxirgi xato: {html.escape(str(info['last_error_message'])[:120])}")
        except TelegramError:
            lines.append("❌ Webhook ma’lumotini olib bo‘lmadi")
        lines.append(f"\n📋 Command menyu holati: {html.escape(str(self.repo.get_setting('telegram_commands_state', '—')))}")
        self.send(chat_id, "\n".join(lines), inline([[("🔄 Command menyularini yangilash", "adm:cmds")], *admin_back()]))

    # ------------------------------------------------------------------
    # text input states
    # ------------------------------------------------------------------
    def handle_state(self, chat_id: int, telegram_id: int, state: dict[str, Any], message: dict[str, Any], text: str) -> None:
        name = state.get("state")
        if name == "admin_import_file":
            self.handle_schedule_file(chat_id, telegram_id, message)
            return
        if name == "admin_import_confirm":
            self.send(chat_id, "ℹ️ Importni tasdiqlash yoki bekor qilish tugmasini bosing.")
            return
        data = state.get("data") or {}
        keyboard = None
        try:
            if name == "admin_payment_rejection_reason":
                reason = text.strip()
                if not 3 <= len(reason) <= 500:
                    raise ValueError
                payment = self.repo.get_payment_by_id(data.get("payment_id"))
                if not payment or payment.get("status") != "pending":
                    self.repo.clear_state(telegram_id)
                    self.send(chat_id, "ℹ️ Bu to‘lov allaqachon ko‘rib chiqilgan.")
                    return
                payment = self.repo.update_payment(payment["id"], "rejected", reason) or payment
                member = self.repo.get_member(payment.get("member_id")) or {}
                collection = self.repo.get_collection(payment.get("collection_id")) or {}
                self._notify_member(
                    member,
                    "⚠️ To‘lov chekingiz rad etildi.\n\n"
                    f"📅 Yig‘im: {html.escape(str(collection.get('title', '—')))}\n"
                    f"📝 Sabab: {html.escape(reason)}\n\n"
                    "Iltimos, chekni tuzatib qayta yuboring.",
                    inline([[("📎 Qayta chek yuborish", f"pay:receipt:{payment['collection_id']}")]]),
                )
                reply = "✅ Chek rad etildi va sabab xodimga yuborildi."
            elif name == "admin_schedule":
                days = [int(value.strip()) for value in text.split(",")]
                if len(days) != 2 or len(set(days)) != 2 or any(day < 1 or day > 28 for day in days):
                    raise ValueError
                self.repo.set_setting("monthly_collection_days", sorted(days))
                reply = f"✅ Eslatma kunlari: {min(days)} va {max(days)}-sanalar."
            elif name == "admin_amount":
                amount_text, *date_text = [value.strip() for value in text.split("|", 1)]
                amount = integer_amount(amount_text.replace(" ", "").replace("so‘m", "").replace("som", ""), -1)
                if amount <= 0 or amount > 100_000_000:
                    raise ValueError
                effective = date.fromisoformat(date_text[0]) if date_text else self.s.today()
                self.repo.set_setting("default_amount", amount)
                self.repo.set_setting("tariff_effective_date", effective.isoformat())
                reply = f"✅ Bitta tug‘ilgan kun uchun to‘lov: {money(amount)} so‘m.\n📅 Kuchga kirish sanasi: {effective:%d.%m.%Y}\nℹ️ Avvalgi yig‘imlar o‘zgarmaydi."
            elif name == "admin_card":
                number, holder = [value.strip() for value in text.split("|", 1)]
                normalized = re.sub(r"[ -]", "", number)
                if not normalized.isdigit() or not 12 <= len(normalized) <= 19 or len(holder) < 3:
                    raise ValueError
                self.repo.set_setting("payment_card", {"number": number, "holder": holder})
                reply = "✅ Karta ma’lumotlari saqlandi."
            elif name == "admin_deadline":
                days = int(text.strip())
                if not 0 <= days <= 31:
                    raise ValueError
                self.repo.set_setting("deadline_days", days)
                reply = "✅ To‘lov muddati: " + ("davr oxirigacha." if days == 0 else f"eslatmadan keyin {days} kun.")
            elif name == "admin_planned":
                planned = int(text.strip())
                if not 1 <= planned <= 500:
                    raise ValueError
                self.repo.set_setting("planned_participants", planned)
                reply = f"✅ Rejalashtirilgan ishtirokchilar soni: {planned}."
            elif name == "admin_birthday":
                birthday = valid_birthday_input(text, self.s.today())
                if not birthday:
                    raise ValueError
                member = self.repo.update_member(data["member_id"], {"birthday": birthday.isoformat()})
                if member:
                    self.repo.sync_member_birthday(member, active=bool(member.get("is_active")))
                reply = "✅ Tug‘ilgan sana yangilandi. Yillik jadval ham yangilandi."
            elif name in ("admin_member_edit", "admin_add_member"):
                parts = [value.strip() for value in text.split("|")]
                if len(parts) not in (2, 3) or len(parts[0]) < 3 or len(normalize_name(parts[0])) < 3:
                    raise ValueError
                birthday = valid_birthday_input(parts[1], self.s.today())
                if not birthday:
                    raise ValueError
                telegram_value = int(parts[2]) if len(parts) == 3 and parts[2] else None
                current_id = data.get("member_id") if name == "admin_member_edit" else None
                duplicate = self.s.member_by_telegram(telegram_value) if telegram_value else None
                if duplicate and str(duplicate["id"]) != str(current_id):
                    self.send(chat_id, "❌ Bu Telegram ID boshqa xodimga biriktirilgan.")
                    return
                if name == "admin_add_member":
                    row = self.repo.create_pending_member(telegram_value, parts[0], birthday.isoformat())
                    member = self.repo.update_member(row["id"], {"is_active": True, "approval_status": "approved"}) or row
                    reply = "✅ Xodim qo‘shildi va yillik jadvalga kiritildi."
                else:
                    values: dict[str, Any] = {"full_name": parts[0], "birthday": birthday.isoformat()}
                    if len(parts) == 3:
                        values["telegram_id"] = telegram_value
                    member = self.repo.update_member(current_id, values)
                    reply = "✅ Xodim ma’lumotlari yangilandi."
                if member:
                    self.repo.sync_member_birthday(member, active=bool(member.get("is_active")))
                keyboard = inline(admin_back("admin:members"))
            elif name == "admin_followups":
                offsets = [int(value.strip()) for value in text.split(",") if value.strip()]
                if not offsets or any(value < 1 or value > 30 for value in offsets):
                    raise ValueError
                self.repo.set_setting("follow_up_offsets", sorted(set(offsets)))
                reply = "✅ Keyingi eslatma oraliqlari saqlandi."
            elif name == "admin_reminder_text":
                if not 10 <= len(text) <= 3000:
                    raise ValueError
                template = html.escape(text, quote=False)
                sample = {key: "x" for key in REMINDER_PLACEHOLDERS}
                try:
                    template.format(**sample)
                except (KeyError, ValueError, IndexError):
                    self.send(chat_id, "❌ Matnda noma’lum maydon bor. Faqat ko‘rsatilgan {maydon}lardan foydalaning.")
                    return
                self.repo.set_setting("reminder_message", template)
                reply = "✅ Eslatma matni saqlandi. 👁 Oldindan ko‘rish orqali tekshiring."
                keyboard = inline([[("👁 Oldindan ko‘rish", "admin:preview")], *admin_back("admin:cat:reminders")])
            elif name == "admin_test_mode":
                month_text, period_text = [value.strip() for value in text.split("|", 1)]
                year, month = [int(value) for value in month_text.split("-", 1)]
                period = int(period_text)
                if not 2000 <= year <= 2100 or not 1 <= month <= 12 or period not in (1, 2):
                    raise ValueError
                self.repo.clear_state(telegram_id)
                self.test_mode_period(chat_id, telegram_id, year, month, period)
                return
            elif name in ("admin_new_collection", "admin_edit_collection"):
                reply = self._manual_collection(name, data, text)
            else:
                self.repo.clear_state(telegram_id)
                return
        except (ValueError, TypeError, KeyError):
            self.send(chat_id, FORMAT_ERROR)
            return
        self.repo.clear_state(telegram_id)
        self.send(chat_id, reply, keyboard or inline(admin_back()))

    def _manual_collection(self, name: str, data: dict[str, Any], text: str) -> str:
        parts = [value.strip() for value in text.split("|")]
        if len(parts) != 5 or len(parts[0]) < 3:
            raise ValueError
        member_ids = [value.strip() for value in parts[1].split(",") if value.strip()]
        if not member_ids or any(not self.repo.get_member(value) for value in member_ids):
            raise ValueError
        amount = integer_amount(parts[2].replace(" ", ""), -1)
        deadline = date.fromisoformat(parts[3])
        reminder_date = date.fromisoformat(parts[4])
        if amount <= 0 or reminder_date > deadline:
            raise ValueError
        follow_dates = []
        for offset in self.repo.get_setting("follow_up_offsets", []) or []:
            try:
                follow_dates.append(date.fromordinal(reminder_date.toordinal() + int(offset)).isoformat())
            except (TypeError, ValueError):
                pass
        values = {
            "title": parts[0],
            "birthday_member_id": member_ids[0],
            "birthday_member_ids": member_ids,
            "amount": amount,
            "deadline": deadline.isoformat(),
            "reminder_date": reminder_date.isoformat(),
            "follow_up_dates": follow_dates,
            "exclude_celebrants": bool(self.repo.get_setting("exclude_celebrants", False)),
            "notification_scope": "private",
        }
        if name == "admin_new_collection":
            values["status"] = "active"
            collection = self.repo.create_collection(values)
            return f"✅ “{html.escape(str(collection.get('title')))}” yig‘imi yaratildi va faollashtirildi."
        collection = self.repo.update_collection(data["collection_id"], values)
        return f"✅ “{html.escape(str((collection or {}).get('title', parts[0])))}” yig‘imi yangilandi."


def _accepts_limit(repo: Any) -> bool:
    import inspect

    try:
        return "limit" in inspect.signature(repo.list_notification_deliveries).parameters
    except (TypeError, ValueError):
        return False
