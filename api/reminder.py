
import os
import requests
import secrets

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from supabase import create_client

BOT_TOKEN = os.environ["BOT_TOKEN"]
CRON_SECRET = os.environ["CRON_SECRET"]

supabase = create_client(
    os.environ["SUPABASE_URL"],
    os.environ["SUPABASE_KEY"]
)


class handler(BaseHTTPRequestHandler):

    def do_GET(self):

        auth = self.headers.get("Authorization", "")

        if not CRON_SECRET or not secrets.compare_digest(
            auth, f"Bearer {CRON_SECRET}"
        ):
            self.send_response(401)
            self.end_headers()
            return

        now = datetime.now(timezone.utc).isoformat()

        reminders = supabase.table("reminders") \
            .select("*, members(*), collections(*)") \
            .eq("is_sent", False) \
            .lte("scheduled_at", now) \
            .execute().data

        sent = 0

        for reminder in reminders:

            member = reminder.get("members")
            collection = reminder.get("collections")

            if not member or not collection:
                continue

            if not member.get("is_active"):
                continue

            chat_id = member.get("telegram_id")

            if not chat_id:
                continue

            if collection["status"] != "active":
                continue

            if member["id"] == collection.get(
                "birthday_member_id"
            ):
                continue

            payment = supabase.table("payments") \
                .select("id") \
                .eq("member_id", member["id"]) \
                .eq("collection_id", collection["id"]) \
                .eq("status", "approved") \
                .execute().data

            if payment:
                continue

            text = (
                "🌸 RIAX Birthday Club 🌸\n\n"
                f"Assalomu alaykum, {member['full_name']}!\n\n"
                "🎂 Navbatdagi tug'ilgan kun uchun "
                "badal to'lovini eslatib o'tamiz.\n\n"
                f"🎁 {collection['title']}\n"
                f"💰 Badal: {collection['amount']:,.0f} so'm\n"
                f"📅 Muddat: {collection['deadline']}\n\n"
                "💐 E'tiboringiz uchun tashakkur!\n"
                "💝 Birgalikda quvonamiz!"
            )

            response = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": text
                },
                timeout=10
            )

            if response.ok and response.json().get("ok"):

                supabase.table("reminders").update({
                    "is_sent": True,
                    "sent_at": datetime.now(
                        timezone.utc
                    ).isoformat()
                }).eq("id", reminder["id"]).execute()

                sent += 1

        self.send_response(200)
        self.end_headers()
        self.wfile.write(
            f"Sent reminders: {sent}".encode()
        )
