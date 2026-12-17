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
        [("🎂 Tug‘ilgan kunlar", "menu:birthdays"), ("💳 To‘lovlar", "menu:payment")],
        [("📊 Mening to‘lov holatim", "menu:status:0")],
        [("📋 To‘lovlar tarixi", "menu:history"), ("📅 Tug‘ilgan kunlar ro‘yxati", "menu:calendar")],
        [("👤 Mening ma’lumotlarim", "menu:profile")],
    ]
    if is_admin:
        rows.append([("⚙️ Administrator paneli", "admin:panel")])
    return inline(rows)


def admin_menu() -> dict[str, Any]:
    return inline(
        [
            [("👥 Xodimlarni boshqarish", "admin:members")],
            [("📝 Ro‘yxatdan o‘tish so‘rovlari", "admin:requests")],
            [("🎂 Tug‘ilgan kunlarni boshqarish", "admin:birthdays")],
            [("📥 Yillik jadvalni yuklash", "admin:import")],
            [("📅 Yig‘im sanalarini belgilash", "admin:schedule")],
            [("💰 To‘lov miqdorini belgilash", "admin:amount")],
            [("💳 Karta ma’lumotlari", "admin:card")],
            [("➕ Yangi yig‘im yaratish", "admin:new_collection")],
            [("✅ To‘lovlarni tasdiqlash", "admin:payments")],
            [("📊 To‘lovlar monitoringi", "admin:dashboard")],
            [("📢 Eslatma yuborish", "admin:reminders")],
            [("💌 Eslatma matnini tahrirlash", "admin:reminder_text")],
            [("👁 Xabarni oldindan ko‘rish", "admin:preview")],
            [("🧪 Sinov rejimi", "admin:test_mode")],
            [("🎁 Tabriklash sozlamalari", "admin:greetings")],
            [("📥 Excel hisobotni yuklash", "admin:excel")],
            [("⚙️ Bot sozlamalari", "admin:settings")],
            [("🏠 Asosiy menyu", "menu:home")],
        ]
    )


def registration_choice() -> dict[str, Any]:
    return inline([[('✅ Ha', 'register:yes'), ('❌ Yo‘q', 'register:no')]])


def navigation(back: str = "menu:home") -> list[list[tuple[str, str]]]:
    return [[("⬅️ Orqaga", back), ("🏠 Asosiy menyu", "menu:home")]]
