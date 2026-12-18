from __future__ import annotations

from typing import Any


def inline(rows: list[list[tuple[str, str]]]) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": text, "callback_data": data} for text, data in row] for row in rows
        ]
    }


BIRTHDAYS = "🎂 Shu oydagi tug‘ilgan kunlar"
CALENDAR = "🗓 Barcha tug‘ilgan kunlar"
PAYMENTS = "💳 Mening to‘lovlarim"
HISTORY = "📊 To‘lovlar tarixi"
ADMIN_PANEL = "⚙️ Admin panel"
# Reply keyboard buttons arrive as plain text; they share the callback names.
MENU_ACTIONS = {
    BIRTHDAYS: "menu:birthdays",
    CALENDAR: "menu:calendar",
    PAYMENTS: "menu:payments",
    HISTORY: "menu:history",
    ADMIN_PANEL: "admin:panel",
}


def main_menu(is_admin: bool = False) -> dict[str, Any]:
    rows = [[BIRTHDAYS, CALENDAR], [PAYMENTS, HISTORY]]
    if is_admin:
        rows.append([ADMIN_PANEL])
    return {
        "keyboard": [[{"text": text} for text in row] for row in rows],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def admin_menu() -> dict[str, Any]:
    return inline(
        [
            [("👥 Ishtirokchilar", "admin:people")],
            [("💰 To‘lovni belgilash", "adm:pl:mark")],
            [("📋 To‘lovlar monitoringi", "adm:pl:mon")],
            [("❌ To‘lamaganlar", "adm:pl:unp")],
            [("📥 Excel yuklab olish", "admin:excel")],
            [("📢 Eslatma yuborish", "admin:remind")],
            [("⚙️ Sozlamalar", "admin:settings")],
            [("🔙 Asosiy menyu", "menu:home")],
        ]
    )


def registration_choice() -> dict[str, Any]:
    return inline([[("✅ Ha", "register:yes"), ("❌ Yo‘q", "register:no")]])


def admin_back(back: str = "admin:panel") -> list[list[tuple[str, str]]]:
    if back == "admin:panel":
        return [[("🔙 Admin panel", back)]]
    return [[("🔙 Orqaga", back), ("⚙️ Admin panel", "admin:panel")]]
