from __future__ import annotations

from typing import Any


def inline(rows: list[list[tuple[str, str]]]) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": text, "callback_data": data} for text, data in row] for row in rows
        ]
    }


def main_menu(is_admin: bool = False) -> dict[str, Any]:
    rows = [
        [("🎂 Tug‘ilgan kunlar", "menu:birthdays")],
        [("💳 To‘lovlar", "menu:payment"), ("📜 To‘lovlar tarixi", "menu:history")],
        [("🗓 Tug‘ilgan kunlar ro‘yhati", "menu:calendar:0")],
    ]
    if is_admin:
        rows.append([("⚙️ Administrator paneli", "admin:panel")])
    return inline(rows)


def admin_menu() -> dict[str, Any]:
    return inline(
        [
            [("👥 Xodimlarni boshqarish", "admin:members")],
            [("📨 Ro‘yxatdan o‘tish so‘rovlari", "admin:requests")],
            [("🎂 Tug‘ilgan kunlarni boshqarish", "admin:birthdays")],
            [("📅 Yig‘im sanalarini belgilash", "admin:schedule")],
            [("💰 Badal miqdorini belgilash", "admin:amount")],
            [("💳 Karta ma’lumotlari", "admin:card")],
            [("➕ Yangi yig‘im yaratish", "admin:new_collection")],
            [("✅ To‘lovlarni tasdiqlash", "admin:payments")],
            [("📊 To‘lovlar monitoringi", "admin:dashboard")],
            [("🔔 Eslatma yuborish", "admin:reminders")],
            [("💬 Telegram guruhini sozlash", "admin:group")],
            [("📥 Excel hisobotni yuklash", "admin:excel")],
            [("⚙️ Bot sozlamalari", "admin:settings")],
        ]
    )
