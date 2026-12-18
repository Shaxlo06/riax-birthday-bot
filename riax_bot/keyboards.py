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
        [("🎂 Shu oydagi tug‘ilgan kunlar", "menu:birthdays")],
        [("📅 Barcha tug‘ilgan kunlar", "menu:calendar")],
        [("💳 Mening to‘lovlarim", "menu:status:0"), ("📊 To‘lovlar tarixi", "menu:history")],
        [("💰 Karta raqami", "menu:card"), ("👤 Mening profilim", "menu:profile")],
    ]
    if is_admin:
        rows.append([("⚙️ Admin panel", "admin:panel")])
    return inline(rows)


def admin_menu() -> dict[str, Any]:
    return inline(
        [
            [("👥 Xodimlar", "admin:cat:members")],
            [("📅 Tug‘ilgan kunlar va jadval", "admin:cat:calendar")],
            [("💳 To‘lovlarni boshqarish", "admin:cat:payments")],
            [("📊 Monitoring va hisobotlar", "admin:cat:reports")],
            [("🔔 Avtomatik eslatmalar", "admin:cat:reminders")],
            [("⚙️ Bot sozlamalari", "admin:settings")],
            [("🚀 Botni faollashtirish", "admin:activate")],
            [("🩺 Tizim tekshiruvi", "admin:diag")],
            [("🏠 Asosiy menyu", "menu:home")],
        ]
    )


def registration_choice() -> dict[str, Any]:
    return inline([[("✅ Ha", "register:yes"), ("❌ Yo‘q", "register:no")]])


def navigation(back: str = "menu:home") -> list[list[tuple[str, str]]]:
    return [[("🔙 Orqaga", back), ("🏠 Asosiy menyu", "menu:home")]]


def admin_back(back: str = "admin:panel") -> list[list[tuple[str, str]]]:
    return [[("🔙 Orqaga", back), ("⚙️ Admin panel", "admin:panel")]]
