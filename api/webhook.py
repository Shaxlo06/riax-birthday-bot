
import os
import json
import requests
import secrets
from http.server import BaseHTTPRequestHandler

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
API_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"


def send_message(chat_id, text, keyboard=None):
    data = {
        "chat_id": chat_id,
        "text": text
    }

    if keyboard:
        data["reply_markup"] = keyboard

    response = requests.post(
        f"{API_URL}/sendMessage",
        json=data,
        timeout=10
    )
    response.raise_for_status()


class handler(BaseHTTPRequestHandler):

    def do_POST(self):
        secret = self.headers.get(
            "X-Telegram-Bot-Api-Secret-Token", ""
        )

        if not WEBHOOK_SECRET or not secrets.compare_digest(
            secret, WEBHOOK_SECRET
        ):
            self.send_response(403)
            self.end_headers()
            return

        length = int(self.headers.get("Content-Length", 0))
        update = json.loads(self.rfile.read(length))

        message = update.get("message", {})

        if message:
            chat_id = message["chat"]["id"]
            text = message.get("text", "")
            name = message["from"].get("first_name", "")

            keyboard = {
                "keyboard": [
                    ["🎂 Tug'ilgan kunlar"],
                    ["💳 Badal to'lovi", "📎 Chek yuborish"],
                    ["📋 To'lovlarim", "👥 Hamkasblar"],
                    ["💬 Yordam"]
                ],
                "resize_keyboard": True
            }

            if text == "/start":
                send_message(
                    chat_id,
                    f"🌸 RIAX Birthday Club 🌸\n\n"
                    f"Assalomu alaykum, {name}!\n\n"
                    "🎂 Har bir tug'ilgan kun — umumiy quvonch!\n"
                    "Kerakli bo'limni tanlang.",
                    keyboard
                )
            elif text in ["/help", "💬 Yordam"]:
                send_message(
                    chat_id,
                    "Savollar bo'yicha administratorga murojaat qiling."
                )
            else:
                send_message(
                    chat_id,
                    "🌸 Ushbu bo'lim hozircha sozlanmoqda."
                )

        self.send_response(200)
        self.end_headers()

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"RIAX Birthday Club Bot")
