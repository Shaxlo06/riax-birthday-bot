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
        [("🗓 Barcha tug‘ilgan kunlar", "menu:calendar")],
        [("💳 Mening to‘lovlarim", "menu:payments")],
        [("📊 To‘lovlar tarixi", "menu:history")],
    ]
    if is_admin:
        rows.append([("⚙️ Admin panel", "admin:panel")])
    return inline(rows)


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


def home_row() -> list[list[tuple[str, str]]]:
    return [[("🔙 Asosiy menyu", "menu:home")]]


def admin_back(back: str = "admin:panel") -> list[list[tuple[str, str]]]:
    if back == "admin:panel":
        return [[("🔙 Admin panel", back)]]
    return [[("🔙 Orqaga", back), ("⚙️ Admin panel", "admin:panel")]]
