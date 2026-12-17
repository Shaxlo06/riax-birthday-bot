from __future__ import annotations

import os
import sys
from urllib.parse import urlparse

import requests


def main() -> int:
    token = os.getenv("BOT_TOKEN", "").strip()
    secret = os.getenv("WEBHOOK_SECRET", "").strip()
    url = (
        sys.argv[1].strip()
        if len(sys.argv) > 1
        else "https://riax-birthday-bot.vercel.app/api/webhook"
    )
    parsed = urlparse(url)
    if not token or not secret:
        print("BOT_TOKEN va WEBHOOK_SECRET muhit o‘zgaruvchilari talab qilinadi.")
        return 2
    if parsed.scheme != "https" or not parsed.netloc or not parsed.path.endswith("/api/webhook"):
        print("Webhook URL xavfsiz HTTPS /api/webhook manzili bo‘lishi kerak.")
        return 2
    api = f"https://api.telegram.org/bot{token}"
    try:
        response = requests.post(
            f"{api}/setWebhook",
            json={
                "url": url,
                "secret_token": secret,
                "allowed_updates": ["message", "callback_query"],
                "drop_pending_updates": False,
            },
            timeout=20,
        )
        response.raise_for_status()
        if not response.json().get("ok"):
            print("Telegram webhook sozlanmadi.")
            return 1
        commands_response = requests.post(
            f"{api}/setMyCommands",
            json={
                "language_code": "uz",
                "commands": [
                    {"command": "start", "description": "🌸 Botni ishga tushirish"},
                    {"command": "birthdays", "description": "🎂 Tug‘ilgan kunlar"},
                    {"command": "payment", "description": "💳 To‘lovlar"},
                    {"command": "status", "description": "📊 Mening to‘lov holatim"},
                    {"command": "history", "description": "📋 To‘lovlar tarixi"},
                    {"command": "calendar", "description": "📅 Tug‘ilgan kunlar ro‘yxati"},
                    {"command": "profile", "description": "👤 Mening ma’lumotlarim"},
                ],
            },
            timeout=20,
        )
        commands_response.raise_for_status()
        if not commands_response.json().get("ok"):
            print("Telegram command menyusi yangilanmadi.")
            return 1
        info_response = requests.get(f"{api}/getWebhookInfo", timeout=20)
        info_response.raise_for_status()
    except requests.RequestException:
        print("Telegram API bilan xavfsiz ulanish amalga oshmadi.")
        return 1
    result = info_response.json().get("result", {})
    print(f"Webhook URL: {result.get('url', '—')}")
    print(f"Kutilayotgan update: {result.get('pending_update_count', 0)}")
    print(f"Max connections: {result.get('max_connections', '—')}")
    if result.get("last_error_date"):
        print("Telegram oxirgi webhook xatosi mavjud; Vercel runtime logini tekshiring.")
        return 1
    if result.get("url") != url:
        print("Telegram webhook manzili kutilgan URL bilan mos emas.")
        return 1
    print("Webhook faol va Telegram xatosi qayd etilmagan.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
