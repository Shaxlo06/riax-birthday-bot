from datetime import date, datetime
import io

import pytest
import requests
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from app import create_app
from riax_bot.config import Settings
from riax_bot.billing import collection_amount, normalize_name, period_for_day, scheduled_entries
from riax_bot.database import DatabaseError, SupabaseRepository
from riax_bot.dates import next_birthday, upcoming_members
from riax_bot.excel_io import parse_schedule_xlsx
from riax_bot.excel_import import build_private_import_sql, read_private_workbook
from riax_bot.ledger import Ledger
from riax_bot.service import BotService
from riax_bot.telegram import TelegramClient, TelegramError
from tests.fakes import FakeRepository, FakeTelegram


def make_runtime():
    settings = Settings("123:test", "https://example.supabase.co", "key", 999, "cron", "webhook")
    repo = FakeRepository()
    telegram = FakeTelegram()
    service = BotService(settings, repo, telegram)
    return settings, repo, telegram, service


def message(update_id, user_id, text=None, **extra):
    payload = {"update_id": update_id, "message": {"message_id": update_id, "from": {"id": user_id}, "chat": {"id": user_id}}}
    if text is not None:
        payload["message"]["text"] = text
    payload["message"].update(extra)
    return payload


def callback(update_id, user_id, data):
    return {"update_id": update_id, "callback_query": {"id": f"cb-{update_id}", "from": {"id": user_id}, "message": {"chat": {"id": user_id}}, "data": data}}


def approved_member(repo, telegram_id=10, birthday="1990-05-10"):
    row = repo.create_pending_member(telegram_id, "Dilnoza Test", birthday)
    repo.update_member(row["id"], {"is_active": True, "approval_status": "approved"})
    return row


def test_health_webhook_auth_and_cron_auth():
    settings, repo, telegram, _ = make_runtime()
    client = TestClient(create_app(settings, repo, telegram))
    assert client.get("/").status_code == 200
    assert client.get("/api/webhook").text == "RIAX Birthday Bot is running"
    assert client.post("/api/webhook", json={"update_id": 1}).status_code == 403
    assert client.post("/api/webhook", headers={"X-Telegram-Bot-Api-Secret-Token": "webhook"}, json={"update_id": 1}).status_code == 200
    assert client.get("/api/reminder").status_code == 401
    assert client.get("/api/reminder", headers={"Authorization": "Bearer cron"}).status_code == 200


def test_webhook_rejects_invalid_json_and_ignores_malformed_updates():
    settings, repo, telegram, _ = make_runtime()
    client = TestClient(create_app(settings, repo, telegram))
    headers = {"X-Telegram-Bot-Api-Secret-Token": "webhook"}
    assert client.post("/api/webhook", headers=headers, content=b"").status_code == 400
    assert client.post("/api/webhook", headers=headers, json=[]).status_code == 400
    response = client.post(
        "/api/webhook",
        headers=headers,
        json={"update_id": 7, "message": {}},
    )
    assert response.status_code == 200
    assert 7 not in repo.updates
    assert telegram.messages == []


def test_supabase_failure_returns_visible_uzbek_notice_without_authorizing_user():
    settings, _, telegram, _ = make_runtime()

    class UnavailableRepository(FakeRepository):
        def claim_update(self, update_id):
            raise DatabaseError("Supabase POST processed_updates failed (503)", 503)

    client = TestClient(create_app(settings, UnavailableRepository(), telegram))
    response = client.post(
        "/api/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "webhook"},
        json=message(8, 10, "/start"),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "degraded": True}
    assert len(telegram.messages) == 1
    assert "Xizmat vaqtincha mavjud emas" in telegram.messages[0]["text"]
    assert "xush kelibsiz" not in telegram.messages[0]["text"]


def test_registration_and_admin_approval():
    _, repo, telegram, service = make_runtime()
    service.process_update(message(1, 10, "/start"))
    service.process_update(callback(2, 10, "register:yes"))
    service.process_update(message(3, 10, "Madina Karimova"))
    service.process_update(message(4, 10, "14.03.1992"))
    assert len(repo.members) == 0
    assert "Ma’lumotlaringizni tekshiring" in telegram.messages[-1]["text"]
    service.process_update(callback(5, 10, "register:confirm"))
    assert len(repo.members) == 1
    assert repo.members[0]["is_active"] is False
    service.process_update(callback(6, 999, f"member:approve:{repo.members[0]['id']}"))
    assert repo.members[0]["is_active"] is True
    assert any("tasdiqlandi" in item["text"] for item in telegram.messages)


def test_birthday_calculation_handles_annual_recurrence_and_leap_day():
    assert next_birthday(date(2000, 2, 29), date(2025, 3, 1)) == date(2026, 2, 28)
    members = [{"full_name": "A", "birthday": "1990-12-20"}, {"full_name": "B", "birthday": "1990-12-18"}]
    result = upcoming_members(members, date(2026, 12, 16))
    assert [item[0]["full_name"] for item in result] == ["B", "A"]
    assert result[0][2] == 2


def test_all_commands_produce_real_responses():
    _, repo, telegram, service = make_runtime()
    member = approved_member(repo, birthday="1990-12-20")
    repo.settings["payment_card"] = {"number": "8600 0000 0000 0000", "holder": "Test"}
    repo.create_collection({"title": "Dekabr", "birthday_member_id": 99, "birthday_member_ids": [99], "amount": 100, "deadline": "2026-12-20", "reminder_date": "2026-12-16", "status": "active", "exclude_celebrants": True})
    for index, command in enumerate(["/start", "/birthdays", "/payment", "/status", "/history", "/calendar", "/profile"], start=1):
        service.process_update(message(index, 10, command))
    all_text = "\n".join(item["text"] for item in telegram.messages)
    assert "🌸🌷 <b>Assalomu alaykum!</b> 🌷🌸" in all_text
    assert "OYIDAGI TUG‘ILGAN KUNLAR" in all_text
    assert "Dekabr" in all_text
    assert "TO‘LOVLAR TARIXI" in all_text
    assert "MENING TO‘LOVLARIM" in all_text
    assert "MENING MA’LUMOTLARIM" in all_text


def test_no_registration_choice_keeps_user_inactive_and_restartable():
    _, repo, telegram, service = make_runtime()
    service.process_update(message(1, 10, "/start"))
    service.process_update(callback(2, 10, "register:no"))
    assert not repo.members
    assert "E’tiboringiz uchun tashakkur" in telegram.messages[-1]["text"]
    service.process_update(message(3, 10, "/start"))
    assert "ishtirok etasizmi" in telegram.messages[-1]["text"]


def test_period_boundaries_and_whole_soum_calculation():
    assert period_for_day(15) == 1
    assert period_for_day(16) == 2
    assert collection_amount(0, 101_000) == 0
    assert collection_amount(2, 101_000) == 202_000
    assert collection_amount(4, 101_000) == 404_000
    entries = [
        {"full_name": "A", "birth_day": 15, "birth_month": 2, "is_active": True},
        {"full_name": "B", "birth_day": 16, "birth_month": 2, "is_active": True},
        {"full_name": "C", "birth_day": 29, "birth_month": 2, "is_active": True},
    ]
    assert [row["full_name"] for row in scheduled_entries(entries, 2028, 2, 1)] == ["A"]
    assert [row["full_name"] for row in scheduled_entries(entries, 2028, 2, 2)] == ["B", "C"]


def test_excel_schedule_import_parser_accepts_missing_year_without_inventing_it():
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["F.I.Sh.", "Kun", "Oy"])
    sheet.append(["Madina Karimova", 15, 5])
    output = io.BytesIO()
    workbook.save(output)
    rows = parse_schedule_xlsx(output.getvalue())
    assert rows[0]["birth_day"] == 15
    assert rows[0]["birth_month"] == 5
    assert rows[0]["birth_year"] is None


def test_automatic_collections_only_on_15_and_28_and_skip_empty_period():
    settings, repo, _, service = make_runtime()
    approved_member(repo, 10, "1990-01-08")
    repo.settings.update({"automation_enabled": True, "default_amount": 101_000})
    first = service.reminders.ensure_period_collection(date(2027, 1, 15))
    assert first and first["amount"] == 101_000 and first["collection_period"] == 1
    assert service.reminders.ensure_period_collection(date(2027, 1, 16)) is None
    assert service.reminders.ensure_period_collection(date(2027, 1, 28)) is None


def test_receipt_submission_and_approval_rejection():
    _, repo, telegram, service = make_runtime()
    member = approved_member(repo)
    collection = repo.create_collection({"title": "May", "birthday_member_id": 50, "birthday_member_ids": [50], "amount": 100, "deadline": "2026-05-10", "reminder_date": "2026-05-01", "status": "active", "exclude_celebrants": True})
    service.process_update(callback(1, 10, f"pay:receipt:{collection['id']}"))
    service.process_update(callback(2, 10, f"pay:confirm:{collection['id']}:all"))
    service.process_update(message(3, 10, photo=[{"file_id": "small"}, {"file_id": "large"}]))
    assert repo.payments[0]["receipt_file_id"] == "large"
    assert telegram.copies == [(999, 10, 3)]
    payment_id = repo.payments[0]["id"]
    service.process_update(callback(4, 999, f"payment:approve:{payment_id}"))
    assert repo.payments[0]["status"] == "approved"
    second_collection = repo.create_collection({"title": "Iyun", "birthday_member_id": 51, "birthday_member_ids": [51], "amount": 100, "deadline": "2026-06-10", "reminder_date": "2026-06-01", "status": "active", "exclude_celebrants": True})
    service.process_update(callback(5, 10, f"pay:receipt:{second_collection['id']}"))
    service.process_update(callback(6, 10, f"pay:confirm:{second_collection['id']}:all"))
    service.process_update(message(7, 10, document={"file_id": "pdf", "mime_type": "application/pdf"}))
    rejected_id = repo.payments[-1]["id"]
    service.process_update(callback(8, 999, f"payment:reject:{rejected_id}"))
    assert repo.payments[-1]["status"] == "pending"
    service.process_update(message(9, 999, "Chekdagi summa ko‘rinmayapti"))
    assert repo.payments[-1]["status"] == "rejected"
    assert repo.payments[-1]["rejection_reason"] == "Chekdagi summa ko‘rinmayapti"
    assert "Qayta chek yuborish" in telegram.messages[-2]["reply_markup"]["inline_keyboard"][0][0]["text"]


def test_individual_and_combined_receipts_update_only_selected_birthdays():
    _, repo, telegram, service = make_runtime()
    member = approved_member(repo, birthday="1990-05-30")
    first = {"id": repo._id("birthday"), "full_name": "Birinchi Xodim", "birth_day": 8, "birth_month": 5, "linked_member_id": None, "is_active": True}
    second = {"id": repo._id("birthday"), "full_name": "Ikkinchi Xodim", "birth_day": 12, "birth_month": 5, "linked_member_id": None, "is_active": True}
    repo.birthdays.extend([first, second])
    collection = repo.create_collection({
        "title": "May 1–15", "birthday_entry_ids": [first["id"], second["id"]],
        "birthday_count": 2, "unit_amount": 101_000, "amount": 202_000,
        "deadline": "2027-05-15", "status": "active", "exclude_celebrants": False,
    })

    service.process_update(callback(1, 10, f"pay:receipt:{collection['id']}"))
    service.process_update(callback(2, 10, f"pay:scope:{collection['id']}:{first['id']}"))
    service.process_update(callback(3, 10, f"pay:confirm:{collection['id']}:{first['id']}"))
    service.process_update(message(4, 10, photo=[{"file_id": "first"}]))
    service.process_update(callback(5, 999, f"payment:approve:{repo.payments[-1]['id']}"))
    statuses, approved, pending, _ = service._payment_breakdown(member, collection)
    assert statuses[str(first["id"])] == "approved"
    assert statuses[str(second["id"])] == "unpaid"
    assert approved == 101_000 and pending == 0

    service.process_update(callback(6, 10, f"pay:receipt:{collection['id']}"))
    service.process_update(callback(7, 10, f"pay:scope:{collection['id']}:all"))
    service.process_update(callback(8, 10, f"pay:confirm:{collection['id']}:all"))
    service.process_update(message(9, 10, photo=[{"file_id": "remaining"}]))
    assert repo.payments[-1]["amount"] == 101_000
    assert repo.payments[-1]["birthday_ids"] == [str(second["id"])]
    service.process_update(callback(10, 999, f"payment:approve:{repo.payments[-1]['id']}"))
    statuses, approved, _, _ = service._payment_breakdown(member, collection)
    assert set(statuses.values()) == {"approved"}
    assert approved == 202_000


def test_history_is_private_and_filtered_to_member():
    _, repo, telegram, service = make_runtime()
    member = approved_member(repo)
    other = repo.create_pending_member(11, "Other User", "1990-01-01")
    repo.update_member(other["id"], {"is_active": True})
    collection = repo.create_collection({"title": "Private Collection", "status": "closed"})
    repo.payments.extend([
        {"id": 1, "member_id": member["id"], "collection_id": collection["id"], "amount": 100, "status": "approved", "paid_at": datetime.now().isoformat()},
        {"id": 2, "member_id": other["id"], "collection_id": collection["id"], "amount": 999, "status": "approved", "paid_at": datetime.now().isoformat()},
    ])
    service.process_update(message(1, 10, "/history"))
    service.process_update(callback(2, 10, f"history:year:{datetime.now().year}"))
    service.process_update(callback(3, 10, f"history:month:{datetime.now().year}:{datetime.now().month}"))
    assert "100 so‘m" in telegram.messages[-1]["text"]
    assert "999 so‘m" not in telegram.messages[-1]["text"]


def test_admin_authorization_and_monthly_schedule():
    _, repo, telegram, service = make_runtime()
    approved_member(repo)
    service.process_update(callback(1, 10, "admin:panel"))
    assert "ruxsati" in telegram.messages[-1]["text"]
    service.process_update(callback(2, 999, "admin:schedule"))
    service.process_update(message(3, 999, "5,20"))
    assert repo.settings["monthly_collection_days"] == [5, 20]


def test_scheduled_reminder_is_deduplicated_and_skips_paid_member():
    settings, repo, telegram, service = make_runtime()
    first = approved_member(repo, 10)
    second = approved_member(repo, 11)
    birthday = {"id": repo._id("birthday"), "full_name": "Dekabr Xodim", "birth_day": 5, "birth_month": 12, "linked_member_id": None, "is_active": True}
    repo.birthdays.append(birthday)
    collection = repo.create_collection({"title": "Yig‘im", "birthday_entry_ids": [birthday["id"]], "birthday_count": 1, "unit_amount": 101_000, "amount": 101_000, "collection_year": 2026, "collection_month": 12, "collection_period": 1, "deadline": "2026-12-15", "reminder_date": "2026-12-15", "status": "active", "exclude_celebrants": True, "notification_scope": "private", "automated": True, "test_mode": False})
    repo.payments.append({"id": 1, "member_id": first["id"], "collection_id": collection["id"], "amount": 101_000, "status": "approved", "paid_at": "2026-12-14"})
    repo.payment_birthdays.append({"payment_id": 1, "birthday_id": birthday["id"], "amount": 101_000})
    now = datetime(2026, 12, 15, 9, 0, tzinfo=settings.timezone)
    result1 = service.reminders.run(now)
    result2 = service.reminders.run(now)
    assert result1["sent"] == 1
    assert result2["sent"] == 0
    assert any(item["chat_id"] == second["telegram_id"] for item in telegram.messages)


def test_additional_reminder_previews_count_and_excludes_pending_receipts():
    _, repo, telegram, service = make_runtime()
    unpaid = approved_member(repo, 10)
    pending = approved_member(repo, 11)
    collection = repo.create_collection({
        "title": "May yig‘imi", "amount": 101_000, "unit_amount": 101_000,
        "birthday_count": 1, "deadline": "2027-05-15", "status": "active",
    })
    repo.save_receipt(pending["id"], collection["id"], 101_000, "pending")
    service.process_update(callback(1, 999, f"collection:unpaid:{collection['id']}"))
    assert "1 nafar" in telegram.messages[-1]["text"]
    service.process_update(callback(2, 999, f"collection:unpaidconfirm:{collection['id']}"))
    reminder_chats = [item["chat_id"] for item in telegram.messages if "Qolgan to‘lov" in item["text"]]
    assert reminder_chats == [unpaid["telegram_id"]]


def test_excel_export():
    _, repo, telegram, service = make_runtime()
    approved_member(repo)
    service.process_update(callback(1, 999, "admin:excel"))
    service.process_update(callback(2, 999, "adm:xls:all"))
    assert telegram.documents and telegram.documents[0][1].endswith(".xlsx")


def test_excel_report_contains_all_required_report_sections():
    from riax_bot.reports import build_admin_report

    _, repo, _, _ = make_runtime()
    approved_member(repo)
    content = build_admin_report(repo, date(2027, 5, 1))
    workbook = load_workbook(io.BytesIO(content), data_only=False)
    assert {
        "Yillik jadval",
        "May 2027",
        "Yillik to‘lovlar 2027",
        "To‘laganlar",
        "To‘lamaganlar",
        "Xabarlar hisoboti",
    } <= set(workbook.sheetnames)


def test_duplicate_update_processed_once():
    _, repo, telegram, service = make_runtime()
    approved_member(repo)
    update = message(1, 10, "/start")
    service.process_update(update)
    service.process_update(update)
    assert len(telegram.messages) == 1


def test_failed_update_is_released_and_can_be_retried():
    settings, repo, _, _ = make_runtime()
    approved_member(repo)

    class FailOnceTelegram(FakeTelegram):
        def __init__(self):
            super().__init__()
            self.attempts = 0

        def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML"):
            self.attempts += 1
            if self.attempts == 1:
                raise TelegramError("Telegram sendMessage so‘rovi bajarilmadi")
            return super().send_message(chat_id, text, reply_markup, parse_mode)

    telegram = FailOnceTelegram()
    service = BotService(settings, repo, telegram)
    update = message(9, 10, "/start")
    with pytest.raises(TelegramError):
        service.process_update(update)
    assert 9 not in repo.updates
    service.process_update(update)
    assert telegram.attempts == 2
    assert len(telegram.messages) == 1


def test_start_survives_conversation_state_cleanup_failure_for_approved_member():
    settings, repo, telegram, _ = make_runtime()
    approved_member(repo)

    def unavailable_clear_state(_telegram_id):
        raise DatabaseError("Supabase DELETE conversation_states failed (404)", 404)

    repo.clear_state = unavailable_clear_state
    BotService(settings, repo, telegram).process_update(message(10, 10, "/start"))
    assert telegram.messages[-1]["text"] == (
        "🌸🌷 <b>Assalomu alaykum!</b> 🌷🌸\n\n👇 Kerakli bo‘limni tanlang:"
    )
    labels = [button["text"] for row in telegram.messages[-1]["reply_markup"]["inline_keyboard"] for button in row]
    assert "📅 Barcha tug‘ilgan kunlar" in labels


def test_telegram_send_message_payload_and_sanitized_network_error():
    class Response:
        ok = True
        status_code = 200

        @staticmethod
        def json():
            return {"ok": True, "result": {"message_id": 1}}

    class Session:
        def __init__(self):
            self.calls = []

        def post(self, url, json, timeout):
            self.calls.append((url, json, timeout))
            return Response()

    client = TelegramClient("secret-token")
    client.session = Session()
    result = client.send_message(10, "Salom", {"keyboard": [["Test"]]})
    assert result["ok"] is True
    _, payload, timeout = client.session.calls[0]
    assert payload["chat_id"] == 10
    assert payload["text"] == "Salom"
    assert payload["reply_markup"] == {"keyboard": [["Test"]]}
    assert timeout == 15

    class FailedSession:
        @staticmethod
        def post(url, json, timeout):
            raise requests.ConnectionError(f"failed to connect to {url}")

    client.session = FailedSession()
    with pytest.raises(TelegramError) as exc_info:
        client.send_message(10, "Salom")
    assert "secret-token" not in str(exc_info.value)


def test_supabase_headers_support_legacy_jwt_and_new_api_keys():
    legacy_key = "header.payload.signature"
    legacy = SupabaseRepository("https://example.supabase.co", legacy_key)
    assert legacy.headers["apikey"] == legacy_key
    assert legacy.headers["Authorization"] == f"Bearer {legacy_key}"

    new_key = "sb_secret_test-placeholder"
    modern = SupabaseRepository("https://example.supabase.co", new_key)
    assert modern.headers["apikey"] == new_key
    assert "Authorization" not in modern.headers


def test_admin_creates_edits_closes_and_activates_collection():
    _, repo, telegram, service = make_runtime()
    celebrant = approved_member(repo)
    repo.settings["follow_up_offsets"] = [2, 5]
    service.process_update(callback(1, 999, "admin:new_collection"))
    service.process_update(
        message(2, 999, f"Mart yig‘imi | {celebrant['id']} | 150000 | 2027-03-20 | 2027-03-10")
    )
    collection = repo.collections[0]
    assert collection["status"] == "active"
    assert collection["follow_up_dates"] == ["2027-03-12", "2027-03-15"]
    service.process_update(callback(3, 999, f"collection:edit:{collection['id']}"))
    service.process_update(
        message(4, 999, f"Yangilangan | {celebrant['id']} | 175000 | 2027-03-22 | 2027-03-11")
    )
    assert collection["title"] == "Yangilangan"
    service.process_update(callback(5, 999, f"collection:close:{collection['id']}"))
    assert collection["status"] == "closed"
    service.process_update(callback(6, 999, f"collection:activate:{collection['id']}"))
    assert collection["status"] == "active"


def test_birthday_greeting_is_deduplicated():
    settings, repo, telegram, service = make_runtime()
    approved_member(repo, birthday="1990-12-16")
    repo.settings["birthday_greetings_enabled"] = True
    repo.settings["birthday_private_enabled"] = True
    today = datetime(2026, 12, 16, 9, 0, tzinfo=settings.timezone)
    assert service.reminders.send_birthday_greetings(today.date()) == 1
    assert service.reminders.send_birthday_greetings(today.date()) == 0


def test_private_excel_import_reads_exact_25_rows_and_ignores_total_row(tmp_path):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "2026-2027"
    sheet.cell(1, 2, "Professor o‘qituvchining F.I.Sh.")
    sheet.cell(1, 3, "oyi")
    sheet.cell(1, 4, "yili")
    people = [(f"Familiya{index:02d} Ism{index:02d}", (index % 28) + 1, (index % 12) + 1) for index in range(1, 26)]
    for column, (_, day, month) in enumerate(people, start=5):
        event_index = column - 4
        sheet.cell(2, column, f"Ism{event_index:02d} opa {day:02d}.{month:02d}")
    for index, (name, day, month) in enumerate(people, start=3):
        sheet.cell(index, 2, name)
        sheet.cell(index, 3, f"{day:02d}.{month:02d}.")
        sheet.cell(index, 4, 1980 + (index % 20))
        sheet.cell(index, 5, 100)
        if index == 3:
            sheet.cell(index, 6, "*")
    sheet.cell(28, 5, 2400)  # aggregate row: must never become a payment
    path = tmp_path / "private.xlsx"
    workbook.save(path)
    rows = read_private_workbook(path)
    assert len(rows) == 25
    assert sum(value == "paid" for row in rows for value in row.payments) == 25
    assert sum(value == "exempt" for row in rows for value in row.payments) == 1
    sql = build_private_import_sql(path)
    assert "on conflict (import_key)" in sql
    assert "where public.payments.status is distinct from 'approved'" in sql
    assert "employee:" not in sql
    assert "x.linked_member_id::bigint" in sql
    assert "243" not in sql  # the aggregate row is never serialized


def test_historical_100k_payment_is_fully_paid_under_new_101k_tariff():
    _, repo, _, service = make_runtime()
    member = approved_member(repo, birthday="1990-06-01")
    event = {"id": repo._id("birthday"), "full_name": "Tarixiy Xodim", "birth_day": 5, "birth_month": 12, "linked_member_id": None, "is_active": True}
    repo.birthdays.append(event)
    collection = repo.create_collection({
        "title": "Dekabr", "birthday_entry_ids": [event["id"]], "unit_amount": 101_000,
        "collection_year": 2026, "collection_month": 12, "collection_period": 1,
        "reminder_date": "2026-12-15", "status": "closed", "exclude_celebrants": True,
    })
    payment = {"id": repo._id("payment"), "member_id": member["id"], "collection_id": collection["id"], "amount": 100_000, "status": "approved", "source": "excel"}
    repo.payments.append(payment)
    repo.payment_birthdays.append({"payment_id": payment["id"], "birthday_id": event["id"], "amount": 100_000})
    view = Ledger(repo, date(2026, 12, 18)).breakdown(member, collection)
    assert view["expected"] == 100_000
    assert view["approved"] == 100_000
    assert view["status"] == "paid"


def test_monthly_information_excludes_own_birthday_and_has_copy_text():
    settings, repo, _, service = make_runtime()
    member = approved_member(repo, birthday="1990-12-20")
    other = {"id": repo._id("birthday"), "full_name": "Boshqa Xodim", "birth_day": 30, "birth_month": 12, "linked_member_id": None, "is_active": True}
    repo.birthdays.append(other)
    today = date(2026, 12, 1)
    text = service.reminders.monthly_information_text(member, today)
    assert "2 nafar" in text
    assert "101 000 so‘m" in text
    assert "Sizning ushbu oy uchun jami to‘lovingiz: <b>101 000 so‘m</b>" in text
    assert "To‘lovlar faqat karta orqali qabul qilinadi" in text
    copy_button = service.reminders.information_keyboard()["inline_keyboard"][1][0]
    assert copy_button["copy_text"]["text"] == "5614688706098539"


def test_fixed_cron_does_not_send_payment_reminders_on_other_days():
    settings, repo, telegram, service = make_runtime()
    approved_member(repo, birthday="1990-12-20")
    ordinary = datetime(2026, 12, 14, 9, 0, tzinfo=settings.timezone)
    result = service.reminders.run(ordinary)
    assert result["sent"] == 0
    assert telegram.messages == []
