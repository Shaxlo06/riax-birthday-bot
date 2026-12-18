"""All names below are fictional: the repository is public."""

from datetime import date, datetime
import io
import json
import pathlib

import pytest
import requests
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import create_app
from riax_bot.config import Settings
from riax_bot.database import DatabaseError, SupabaseRepository
from riax_bot.keyboards import MENU_ACTIONS
from riax_bot.service import BotService, split_message
from riax_bot.telegram import TelegramClient, TelegramError
from tests.fakes import FakeRepository, FakeTelegram, link, seed

ADMIN = 999
DECEMBER = date(2026, 12, 18)
PEOPLE = [
    ("Adminova Asal Olim qizi", date(2000, 5, 6)),       # 1, the administrator
    ("Birinchi Barno Olim qizi", date(1991, 9, 9)),      # 2
    ("Ikkinchi Intizor Olim qizi", date(1993, 12, 5)),   # 3
    ("Uchinchi Umida Olim qizi", date(1996, 12, 30)),    # 4
    ("To‘rtinchi Ra’no Olim qizi", date(1990, 1, 16)),   # 5
    ("Beshinchi Bahor Olim qizi", date(1988, 5, 28)),    # 6
]
PAID = {2: {1, 3, 4, 5, 6}, 3: {1, 2, 4, 5, 6}, 4: {1, 2, 5}, 5: {1, 4}}
FORBIDDEN = ("TO‘LANGAN", "TO‘LANMAGAN", "SHAXSIY TUG‘ILGAN KUN", "PAID", "UNPAID", "EXEMPT", "SO‘M")


class Bot:
    def __init__(self, today=DECEMBER):
        self.settings = Settings("123:test", "https://example.supabase.co", "key", ADMIN, "cron", "webhook")
        self.repo, self.telegram = FakeRepository(), FakeTelegram()
        seed(self.repo, PEOPLE, PAID)
        link(self.repo, 1, ADMIN)
        link(self.repo, 3, 30)
        link(self.repo, 4, 40)
        self.service = BotService(self.settings, self.repo, self.telegram)
        self.service.reminders.pause_seconds = 0
        self.update_id = 0
        self.set_today(today)

    def set_today(self, today):
        self.service.today = lambda: today

    def _process(self, body):
        self.update_id += 1
        self.service.process_update({"update_id": self.update_id, **body})

    def say(self, user, text):
        self._process({"message": {"message_id": 1, "from": {"id": user}, "chat": {"id": user}, "text": text}})
        return self.last["text"]

    def press(self, user, data):
        before = len(self.telegram.edits)
        self._process({"callback_query": {"id": "1", "from": {"id": user}, "data": data, "message": {"message_id": 7, "chat": {"id": user}}}})
        shown = self.telegram.edits if len(self.telegram.edits) > before else self.telegram.messages
        return shown[-1]["text"] if shown else ""

    @property
    def last(self):
        return self.telegram.messages[-1]

    def event_id(self, number):
        return next(row["id"] for row in self.repo.events if row["employee_id"] == 100 + number)


@pytest.fixture
def bot():
    return Bot()


def buttons(message):
    return [button for row in (message["reply_markup"] or {}).get("inline_keyboard", []) for button in row]


def labels(message):
    rows = (message["reply_markup"] or {}).get("keyboard")
    return [button["text"] for row in rows for button in row] if rows else [button["text"] for button in buttons(message)]


# ----- user screens --------------------------------------------------------
def test_start_shows_exact_menu_and_admin_button_only_to_admin(bot):
    menu = ["🎂 Shu oydagi tug‘ilgan kunlar", "🗓 Barcha tug‘ilgan kunlar", "💳 Mening to‘lovlarim", "📊 To‘lovlar tarixi"]
    assert bot.say(30, "/start") == "🌸 Assalomu alaykum!\n\n👇 Kerakli bo‘limni tanlang:"
    assert labels(bot.last) == menu
    bot.say(ADMIN, "/start")
    assert labels(bot.last) == [*menu, "⚙️ Admin panel"]


def test_current_month_birthdays(bot):
    assert bot.press(30, "menu:birthdays") == (
        "🎄 <b>Dekabr oyida 2 ta tug‘ilgan kun:</b>\n\n"
        "🎂 1. Ikkinchi Intizor — 5-dekabr\n\n🎂 2. Uchinchi Umida — 30-dekabr"
    )
    bot.set_today(date(2027, 6, 1))
    assert bot.press(30, "menu:birthdays") == "🌸 Ushbu oyda tug‘ilgan kunlar mavjud emas."


def test_all_birthdays_in_one_message_from_september(bot):
    assert bot.press(30, "menu:calendar") == (
        "🎂 <b>TUG‘ILGAN KUNLAR TAQVIMI</b>\n\n🍂 <b>SENTYABR — 1 ta</b>\n\n1. Birinchi Barno — 9-sentyabr\n\n"
        "🍁 <b>OKTYABR — 0 ta</b>\n\n🍂 <b>NOYABR — 0 ta</b>\n\n"
        "🎄 <b>DEKABR — 2 ta</b>\n\n1. Ikkinchi Intizor — 5-dekabr\n2. Uchinchi Umida — 30-dekabr\n\n"
        "❄️ <b>YANVAR — 1 ta</b>\n\n1. To‘rtinchi Ra’no — 16-yanvar\n\n"
        "☃️ <b>FEVRAL — 0 ta</b>\n\n🌷 <b>MART — 0 ta</b>\n\n🌸 <b>APREL — 0 ta</b>\n\n"
        "🌺 <b>MAY — 2 ta</b>\n\n1. Adminova Asal — 6-may\n2. Beshinchi Bahor — 28-may\n\n"
        "☀️ <b>IYUN — 0 ta</b>\n\n🏖 <b>IYUL — 0 ta</b>\n\n🌻 <b>AVGUST — 0 ta</b>\n\n"
        "👥 Jami: 6 nafar ishtirokchi."
    )


def test_my_payments_are_personal_and_use_only_emoji(bot):
    assert bot.press(30, "menu:payments") == "💳 <b>DEKABR</b>\n\n1. Ikkinchi Intizor — 5-dekabr 🎁\n2. Uchinchi Umida — 30-dekabr ❌"
    assert bot.press(40, "menu:payments") == "💳 <b>DEKABR</b>\n\n1. Ikkinchi Intizor — 5-dekabr ✅\n2. Uchinchi Umida — 30-dekabr 🎁"
    assert bot.press(ADMIN, "menu:payments").count("✅") == 2
    bot.set_today(date(2027, 5, 10))
    assert bot.press(ADMIN, "menu:payments") == "💳 <b>MAY</b>\n\n1. Adminova Asal — 6-may 🎁\n2. Beshinchi Bahor — 28-may ❌"


def test_history_is_immediate_and_hides_future_prepayments(bot):
    expected = (
        "📊 <b>TO‘LOVLAR TARIXI</b>\n\n🍂 <b>SENTYABR</b>\n\n1. Birinchi Barno — 9-sentyabr ✅\n\n"
        "🎄 <b>DEKABR</b>\n\n1. Ikkinchi Intizor — 5-dekabr ✅\n2. Uchinchi Umida — 30-dekabr 🎁"
    )
    assert bot.press(40, "menu:history") == expected
    bot.set_today(date(2027, 1, 1))
    assert bot.press(40, "menu:history") == expected + "\n\n❄️ <b>YANVAR</b>\n\n1. To‘rtinchi Ra’no — 16-yanvar ✅"


def test_user_screens_never_contain_status_words(bot):
    for data in ("menu:birthdays", "menu:calendar", "menu:payments", "menu:history"):
        text = bot.press(30, data).upper()
        assert not any(word in text.replace("📊 <B>TO‘LOVLAR TARIXI</B>", "") for word in FORBIDDEN)


def test_buttons_and_commands_of_older_versions_still_answer(bot):
    for data in ("menu:profile", "menu:card", "pay:receipt:1", "menu:home"):
        assert bot.press(30, data).startswith("🌸 Assalomu alaykum!")
    assert bot.press(30, "menu:status:0").startswith("💳")
    assert bot.press(30, "history:year:2026").startswith("📊")
    assert bot.press(30, "calendar:5").startswith("🎂 <b>TUG")
    for command in ("/birthdays", "/profile", "salom", "👤 Mening profilim"):
        assert bot.say(30, command).startswith("🌸 Assalomu alaykum!")
    for data in ("admin:cat:payments", "adm:dash:0", "collection:close:1", "settings:toggle:exclude"):
        assert "ADMIN PANEL" in bot.press(ADMIN, data)


def test_reply_keyboard_has_two_columns_and_every_button_works(bot):
    bot.say(ADMIN, "/start")
    assert [len(row) for row in bot.last["reply_markup"]["keyboard"]] == [2, 2, 1]
    for text, data in MENU_ACTIONS.items():
        pressed = bot.press(ADMIN, data)
        bot.repo.set_state(ADMIN, "admin_amount")
        assert bot.say(ADMIN, text) == pressed and ADMIN not in bot.repo.states
    for text in list(MENU_ACTIONS)[:4]:
        bot.say(30, text)
        assert len(labels(bot.last)) == 4
    assert bot.say(30, "⚙️ Admin panel").startswith("🌸 Assalomu alaykum!")
    assert "ochiq" in bot.say(12345, "💳 Mening to‘lovlarim")


def test_registration_texts(bot):
    assert bot.say(51, "/start") == "🌸 Assalomu alaykum!\n\nSiz tug‘ilgan kun uchun pul yig‘ishda ishtirok etasizmi?"
    assert labels(bot.last) == ["✅ Ha", "❌ Yo‘q"]
    assert bot.press(51, "register:no") == "🌸 Bu kafedradagi ayol xodimlarning tug‘ilgan kunlari uchun pul yig‘ishni boshqaruvchi bot."


def test_next_period_opens_in_september(bot):
    bot.set_today(date(2027, 9, 10))
    text = bot.press(40, "menu:history")
    assert "1. Birinchi Barno — 9-sentyabr ❌" in text and "DEKABR" not in text
    assert len([row for row in bot.repo.events if row["accounting_period"] == "2027-2028"]) == 6
    bot.press(40, "menu:history")
    assert len(bot.repo.events) == 12


# ----- access and registration ---------------------------------------------
def test_every_admin_callback_is_refused_for_others(bot):
    pair = f"{bot.event_id(4)}:103"
    snapshot = json.dumps(bot.repo.event_payments)
    for user in (30, 12345):
        for data in ("admin:panel", "admin:people", "admin:excel", "admin:settings", f"adm:ps:paid:{pair}", "adm:pl:mon",
                     "member:reject:1", "payment:approve:1", "adm:auto:0", "adm:remok:2026:12", "admin:amount"):
            assert "ruxsati" in bot.press(user, data)
        assert "ADMIN" not in bot.say(user, "/admin")
    assert json.dumps(bot.repo.event_payments) == snapshot and not bot.telegram.documents


def test_registration_links_to_existing_employee_after_admin_approval(bot):
    assert "ishtirok etasizmi" in bot.say(50, "/start")
    bot.press(50, "register:yes")
    bot.say(50, "Ra’no To‘rtinchi")
    bot.say(50, "16.01.1990")
    bot.press(50, "register:confirm")
    request = bot.last
    assert request["chat_id"] == ADMIN and "To‘rtinchi Ra’no — 16-yanvar" in request["text"]
    assert "tasdig‘ini kutmoqda" in bot.say(50, "/start")
    assert "tasdig‘ini kutmoqda" in bot.press(50, "menu:payments")
    bot.press(ADMIN, buttons(request)[0]["callback_data"])
    assert len(bot.repo.employees) == 6 and bot.repo.employees[4]["linked_member_id"] == "4"
    assert bot.say(50, "/start").startswith("🌸 Assalomu alaykum!")
    assert "Uchinchi Umida — 30-dekabr ✅" in bot.press(50, "menu:payments")


def test_taken_employee_cannot_be_claimed_by_another_account(bot):
    bot.repo.create_pending_member(66, "Uchinchi Umida", "1996-12-30")
    bot.press(ADMIN, "admin:requests")
    assert "topilmadi" in bot.last["text"] and not any(label.startswith("✅") for label in labels(bot.last))
    assert "boshqa Telegram" in bot.press(ADMIN, "member:link:4:104")
    assert bot.repo.employees[3]["linked_member_id"] == "3"
    assert bot.repo.members[3]["is_active"] is False
    bot.press(ADMIN, "member:reject:4")
    assert bot.repo.members[3]["approval_status"] == "rejected"


def test_approved_but_unlinked_member_keeps_access_and_is_listed_for_admin(bot):
    member = bot.repo.create_pending_member(70, "Beshinchi", "1988-05-28")
    bot.repo.update_member(member["id"], {"is_active": True, "approval_status": "approved"})
    assert bot.say(70, "/start").startswith("🌸")
    assert "administratorga" in bot.press(70, "menu:payments")
    bot.press(ADMIN, "admin:people")
    assert "⏳ Tasdiqlash kutilmoqda: 1" in labels(bot.last)


# ----- admin: payments -----------------------------------------------------
def test_admin_marks_cancels_and_edits_payment(bot):
    event = bot.event_id(4)
    assert "TO‘LOVNI BELGILASH" in bot.press(ADMIN, "adm:pl:mark")
    assert "🎄 Dekabr — 2 ta" in labels(bot.last)
    bot.press(ADMIN, "adm:pm:mark:2026:12")
    assert buttons(bot.telegram.edits[-1])[1]["callback_data"] == f"adm:pe:mark:{event}"
    text = bot.press(ADMIN, f"adm:pe:mark:{event}")
    assert text.startswith("🎂 <b>Uchinchi Umida — 30-dekabr</b>\n\nAdminova Asal ✅\nBirinchi Barno ✅\nIkkinchi Intizor ❌\nUchinchi Umida 🎁")
    bot.press(ADMIN, f"adm:pp:{event}:103")
    assert labels(bot.telegram.edits[-1]) == ["✅ Tasdiqlash", "✏️ Boshqa summa", "🔙 Bekor qilish"]
    assert "💳 To‘lovni tasdiqlaysizmi?\n\nSumma: 101 000 so‘m." in bot.telegram.edits[-1]["text"]
    assert "Ikkinchi Intizor ✅" in bot.press(ADMIN, f"adm:ps:paid:{event}:103")
    assert bot.repo.audit[-1]["amount"] == 101_000
    assert "30-dekabr ✅" in bot.press(30, "menu:payments") and "30-dekabr ✅" in bot.press(30, "menu:history")
    bot.press(ADMIN, f"adm:ps:paid:{event}:103")
    assert len(bot.repo.audit) == 1  # double tap
    assert "❌ To‘lovni bekor qilish" in (bot.press(ADMIN, f"adm:pp:{event}:103") and labels(bot.telegram.edits[-1]))
    assert "Ikkinchi Intizor ❌" in bot.press(ADMIN, f"adm:ps:unpaid:{event}:103")
    assert "30-dekabr ❌" in bot.press(30, "menu:payments")
    bot.press(ADMIN, f"adm:pa:{event}:103")
    assert "noto‘g‘ri" in bot.say(ADMIN, "abc")
    assert "Ikkinchi Intizor ✅" in bot.say(ADMIN, "150 000")
    assert bot.repo.audit[-1]["amount"] == 150_000


def test_own_birthday_cannot_be_marked(bot):
    event = bot.event_id(4)
    for data in (f"adm:pp:{event}:104", f"adm:ps:paid:{event}:104", f"adm:pa:{event}:104"):
        assert "Uchinchi Umida 🎁" in bot.press(ADMIN, data)
    assert not bot.repo.audit and not bot.repo.states


def test_monitoring_and_debtors(bot):
    event = bot.event_id(4)
    text = bot.press(ADMIN, f"adm:pe:mon:{event}")
    assert "👥 Ishtirokchilar: 5 nafar\n\n✅ To‘laganlar: 3 nafar\n\n❌ To‘lamaganlar: 2 nafar\n\n💰 Yig‘ilgan: 300 000 so‘m\n\n⏳ Qolgan: 202 000 so‘m" in text
    assert bot.press(ADMIN, f"adm:pe:unp:{event}") == "❌ <b>Uchinchi Umida uchun to‘lamaganlar:</b>\n\n1. Ikkinchi Intizor\n2. Beshinchi Bahor\n\nJami: 2 nafar."
    assert "Barcha xodimlar to‘lagan" in bot.press(ADMIN, f"adm:pe:unp:{bot.event_id(2)}")


def test_invalid_admin_buttons_are_answered(bot):
    for data in ("adm:pe:mark:99999", "adm:pe:bad:1", "adm:pm:mark", "adm:ps:paid:x:y", "adm:rem:2030:1", "adm:emp:1", "member:link:9:9", "payment:approve:9"):
        assert "❌" in bot.press(ADMIN, data)


def test_excel_report_layout(bot):
    bot.press(ADMIN, "admin:excel")
    _, name, content = bot.telegram.documents[0]
    sheet = load_workbook(io.BytesIO(content)).active
    assert name == "RIAX_Birthday_2026-2027.xlsx"
    assert [cell.value for cell in sheet[1]] == [
        "№", "Professor-o‘qituvchining F.I.Sh.", "Tug‘ilgan kuni va oyi", "Tug‘ilgan yili", "Sentyabr", "Oktyabr", "Noyabr",
        "Dekabr", None, "Yanvar", "Fevral", "Mart", "Aprel", "May", None, "Iyun", "Iyul", "Avgust",
    ]
    assert sheet.cell(2, 9).value == "Uchinchi Umida 30.12"
    assert [sheet.cell(row, 2).value for row in range(3, 10)] == [name for name, _ in PEOPLE] + ["JAMI"]
    assert [sheet.cell(row, 9).value for row in range(3, 10)] == [100_000, 100_000, None, "🎁", 100_000, None, "=SUM(I3:I8)"]


def test_old_pending_receipt_can_still_be_approved(bot):
    bot.repo.collections.append({"id": 1, "collection_year": 2026, "collection_month": 12})
    bot.repo.receipts.append({"id": 5, "member_id": 2, "collection_id": 1, "amount": 101_000, "status": "pending", "birthday_ids": [104]})
    assert "Uchinchi Umida — 30-dekabr" in bot.press(ADMIN, "admin:receipts")
    bot.press(ADMIN, "payment:approve:5")
    assert bot.repo.receipts[0]["status"] == "approved"
    assert "30-dekabr ✅" in bot.press(30, "menu:payments")
    assert "ko‘rib chiqilgan" in bot.press(ADMIN, "payment:reject:5")


# ----- admin: participants and settings ------------------------------------
def test_amount_change_keeps_existing_payments_and_past_events(bot):
    bot.press(ADMIN, "admin:amount")
    bot.say(ADMIN, "120 000")
    required = {row["employee_id"]: row["required_amount"] for row in bot.repo.events}
    assert required[102] == 101_000 and required[104] == required[105] == 120_000
    assert {row["amount"] for row in bot.repo.event_payments} == {0, 100_000}
    assert bot.repo.audit == [{"admin_id": ADMIN, "action": "payment_amount_setting", "old": 101_000, "new": 120_000}]
    assert "30-dekabr ✅" in bot.press(ADMIN, "menu:payments")


def test_people_management_never_duplicates(bot):
    text = bot.press(ADMIN, "admin:people")
    assert "6 nafar" in text and "1. Adminova Asal — 6-may 🟢" in text and "2. Birinchi Barno — 9-sentyabr ⚪️" in text
    bot.press(ADMIN, "admin:add")
    assert "mavjud" in bot.say(ADMIN, "Uchinchi Umida | 30.12.1996")
    assert "qo‘shildi" in bot.say(ADMIN, "Yettinchi Yulduz | 01.02.1990")
    assert bot.repo.employees[-1]["source_id"] == 7
    bot.press(ADMIN, "adm:eedit:104")
    bot.say(ADMIN, "Uchinchi Umida Olim qizi | 29.12.1996")
    assert "29-dekabr" in bot.press(30, "menu:payments")
    bot.press(ADMIN, "adm:eask:unlink:104")
    assert bot.repo.employees[3]["linked_member_id"]
    bot.press(ADMIN, "adm:eset:unlink:104")
    assert bot.repo.employees[3]["linked_member_id"] is None
    assert "ishtirok etasizmi" in bot.say(40, "/start")
    bot.press(ADMIN, "adm:eset:off:103")
    assert "to‘xtatilgan" in bot.say(30, "/start")
    assert "Ikkinchi Intizor" in bot.press(ADMIN, "menu:history")  # a past birthday stays in the history


def test_settings_and_remaining_admin_screens(bot):
    assert "101 000 so‘m" in bot.press(ADMIN, "admin:settings")
    bot.press(ADMIN, "adm:auto:0")
    assert bot.repo.settings["automation_enabled"] is False
    bot.press(ADMIN, "admin:card")
    bot.say(ADMIN, "1234 5678 1234 5678")
    assert bot.repo.settings["payment_card"] == {"number": "1234567812345678"}
    assert "✅ Webhook" in bot.press(ADMIN, "admin:diag")
    assert "Xodimni tanlang" in bot.press(ADMIN, "admin:edit")
    bot.press(ADMIN, "admin:amount")
    bot.press(ADMIN, "admin:panel")
    assert bot.say(ADMIN, "5000").startswith("🌸")  # a pressed button cancels the input
    assert bot.repo.settings["default_amount"] == 101_000


# ----- reminders -----------------------------------------------------------
def run(bot, *moment):
    bot.telegram.messages.clear()
    result = bot.service.reminders.run(datetime(*moment, 9, 0, tzinfo=bot.settings.timezone))
    return result, {row["chat_id"]: row["text"] for row in bot.telegram.messages}


def test_reminder_on_15th_covers_unpaid_birthdays_of_this_month_once(bot):
    result, sent = run(bot, 2026, 12, 15)
    # The administrator and employee 4 owe nothing in December.
    assert set(sent) == {30} and result["sent"] == 1
    assert sent[30] == (
        "🌸 <b>RIAX BIRTHDAY</b>\n\n🎄 <b>Dekabr oyida to‘lov qilinadigan 1 ta tug‘ilgan kun:</b>\n\n"
        "🎂 1. Uchinchi Umida — 30-dekabr\n\n💰 Har bir tug‘ilgan kun uchun: 101 000 so‘m.\n\n"
        "💳 To‘lovlar faqat karta orqali qabul qilinadi.\n\n<b>Karta raqami:</b>\n\n<code>5614688706098539</code>"
    )
    result, sent = run(bot, 2026, 12, 15)
    assert result["duplicate"] and not sent


def test_reminder_on_28th_covers_next_month_across_the_year(bot):
    _, sent = run(bot, 2026, 12, 28)
    assert set(sent) == {30}  # 1 and 4 prepaid January
    assert "❄️ <b>Yanvar oyida 1 ta tug‘ilgan kun:</b>" in sent[30]


def test_reminder_opens_next_period_in_august(bot):
    _, sent = run(bot, 2027, 8, 28)
    assert set(sent) == {ADMIN, 30, 40} and "Sentyabr oyida 1 ta" in sent[30]


def test_no_reminder_on_other_days_empty_months_or_when_disabled(bot):
    for moment in ((2026, 12, 1), (2026, 12, 14), (2026, 12, 16), (2027, 6, 15), (2027, 1, 28)):
        assert run(bot, *moment)[1] == {}
    bot.repo.settings["automation_enabled"] = False
    assert run(bot, 2026, 12, 15)[1] == {}


def test_blocked_user_does_not_stop_the_others(bot):
    bot.telegram.blocked.add(30)
    result, sent = run(bot, 2027, 5, 15)
    assert result["failed"] == 1 and set(sent) == {ADMIN, 40}
    assert "28-may" in sent[ADMIN] and "6-may" not in sent[ADMIN]


def test_failed_delivery_is_retried_once_without_duplicates(bot):
    original, attempts = bot.telegram.send_message, []

    def flaky(chat_id, *args, **kwargs):
        attempts.append(chat_id)
        if attempts == [chat_id]:
            raise TelegramError("Telegram sendMessage: internal error", error_code=500)
        return original(chat_id, *args, **kwargs)

    bot.telegram.send_message = flaky
    result, sent = run(bot, 2027, 5, 15)
    assert result["failed"] == 0 and result["sent"] == 3
    assert sorted(row["chat_id"] for row in bot.telegram.messages) == [30, 40, ADMIN]


def test_manual_reminder_needs_confirmation(bot):
    bot.press(ADMIN, "admin:remind")
    assert labels(bot.last)[:2] == ["🎄 Dekabr", "❄️ Yanvar"]
    assert "1 nafar" in bot.press(ADMIN, "adm:rem:2026:12")
    assert all(row["chat_id"] == ADMIN for row in bot.telegram.messages)
    assert "Yuborildi: 1" in bot.press(ADMIN, "adm:remok:2026:12")
    assert any(row["chat_id"] == 30 for row in bot.telegram.messages)


def test_cron_schedule_is_0900_tashkent():
    crons = json.loads((pathlib.Path(__file__).parent.parent / "vercel.json").read_text(encoding="utf-8"))["crons"]
    assert [(row["path"], row["schedule"]) for row in crons] == [("/api/reminder", "0 4 15 * *"), ("/api/reminder", "0 4 28 * *")]
    assert datetime.fromisoformat("2026-12-15T04:00:00+00:00").astimezone(Settings("", "", "", 1, "", "").timezone).hour == 9


# ----- HTTP layer and infrastructure ---------------------------------------
def client_for(bot, repo=None):
    return TestClient(create_app(bot.settings, repo or bot.repo, bot.telegram))


SECRET = {"X-Telegram-Bot-Api-Secret-Token": "webhook"}


def test_webhook_and_cron_require_secrets(bot):
    client = client_for(bot)
    assert client.get("/").status_code == 200
    assert client.get("/api/webhook").text == "RIAX Birthday Bot is running"
    assert client.post("/api/webhook", json={"update_id": 1}).status_code == 403
    assert client.post("/api/webhook", headers=SECRET, json={"update_id": 1}).status_code == 200
    assert client.post("/api/webhook", headers=SECRET, content=b"").status_code == 400
    assert client.post("/api/webhook", headers=SECRET, json=[]).status_code == 400
    assert client.post("/api/webhook", headers=SECRET, json={"update_id": 7, "message": {}}).status_code == 200
    assert 7 not in bot.repo.updates
    assert client.get("/api/reminder").status_code == 401
    assert client.get("/api/reminder", headers={"Authorization": "Bearer cron"}).status_code == 200
    assert len(bot.telegram.commands) == 4  # default and administrator scope, two languages
    assert all(row["commands"] == [{"command": "start", "description": "Asosiy menyu"}] for row in bot.telegram.commands)


def test_database_failure_shows_notice(bot):
    def unavailable(_):
        raise DatabaseError("down", 503)

    bot.repo.claim_update = unavailable
    body = {"update_id": 8, "message": {"message_id": 1, "from": {"id": 30}, "chat": {"id": 30}, "text": "/start"}}
    response = client_for(bot).post("/api/webhook", headers=SECRET, json=body)
    assert response.json() == {"ok": True, "degraded": True}
    assert "vaqtincha mavjud emas" in bot.last["text"]


def test_duplicate_update_is_processed_once_and_failed_one_is_retried(bot):
    body = {"update_id": 900, "message": {"message_id": 1, "from": {"id": 30}, "chat": {"id": 30}, "text": "/start"}}
    bot.telegram.blocked.add(30)
    with pytest.raises(TelegramError):
        bot.service.process_update(body)
    bot.telegram.blocked.clear()
    bot.service.process_update(body)
    bot.service.process_update(body)
    assert len(bot.telegram.messages) == 1


def test_groups_are_ignored(bot):
    bot._process({"message": {"message_id": 1, "from": {"id": ADMIN}, "chat": {"id": -5, "type": "group"}, "text": "/admin"}})
    assert not bot.telegram.messages


def test_long_messages_are_split_on_lines():
    text = "\n".join(f"<b>{index}</b> " + "x" * 90 for index in range(120))
    parts = split_message(text)
    assert len(parts) > 1 and all(len(part) <= 4096 for part in parts) and "\n".join(parts) == text


def test_settings_accept_both_supabase_key_names(monkeypatch):
    for name in ("BOT_TOKEN", "SUPABASE_URL", "CRON_SECRET", "WEBHOOK_SECRET"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("ADMIN_ID", "5")
    monkeypatch.delenv("SUPABASE_KEY", raising=False)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "role")
    assert Settings.from_env().supabase_key == "role"


class RecordingSession:
    def __init__(self, *responses):
        self.calls, self.responses = [], list(responses)

    def request(self, method, url, headers, params, json, timeout):
        self.calls.append((method, url.rsplit("/v1/", 1)[1], params, json, headers))
        data = self.responses.pop(0)

        class Response:
            ok, status_code, content = True, 200, b"x"

            @staticmethod
            def json():
                return data

        return Response()


def test_repository_requests():
    session = RecordingSession([{"id": index} for index in range(500)], [{"id": 501}], [], [{"id": 1}], {"status": "paid"})
    repo = SupabaseRepository("https://example.supabase.co", "a.b.c", session)
    assert repo.headers["Authorization"] == "Bearer a.b.c"
    assert "Authorization" not in SupabaseRepository("https://example.supabase.co", "sb_secret_x").headers
    assert len(repo.list_event_payments([1, 2])) == 501
    assert [call[2]["offset"] for call in session.calls] == ["0", "500"]
    assert session.calls[0][2]["birthday_event_id"] == "in.(1,2)"
    assert repo.link_employee(5, 7) is False  # nobody free matched
    assert session.calls[2][2] == {"id": "eq.5", "linked_member_id": "is.null"}
    repo.create_events([{"employee_id": 1}])
    assert session.calls[3][2] == {"on_conflict": "employee_id,accounting_period"} and "ignore-duplicates" in session.calls[3][4]["Prefer"]
    repo.set_payment(1, 2, 3, "paid", 101_000)
    assert session.calls[4][1] == "rpc/set_birthday_payment"


def test_telegram_errors_never_contain_the_token():
    class FailedSession:
        @staticmethod
        def post(url, json, timeout):
            raise requests.ConnectionError(f"failed to connect to {url}")

    client = TelegramClient("secret-token")
    client.session = FailedSession()
    with pytest.raises(TelegramError) as error:
        client.send_message(10, "Salom")
    assert "secret-token" not in str(error.value)
