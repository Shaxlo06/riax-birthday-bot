# RIAX Birthday

RIAX kafedrasi xodimlari uchun tug‘ilgan kun, to‘lov va eslatmalarni boshqaruvchi Telegram bot.

## Arxitektura

- `app.py` — Vercel aniqlaydigan yagona FastAPI ASGI entrypoint.
- `riax_bot/` — Telegram, Supabase PostgREST, bot oqimlari va cron logikasi.
- `supabase/migrations/001_riax_bot_runtime.sql` — serverless runtime uchun asosiy qo‘shimchalar.
- `supabase/migrations/002_billing_calendar.sql` — yillik jadval, davriy to‘lov, audit va cron deduplikatsiyasi.
- `supabase/migrations/003_excel_history_and_fixed_schedule.sql` — oldingi versiya sozlamalari.
- `supabase/migrations/004_birthday_events_and_payments.sql` — zaxira nusxa, tug‘ilgan kunlar, to‘lovlar va audit jurnali.
- `riax_bot/ledger.py` — to‘lov holatlarining yagona manbai; `riax_bot/formatting.py` — yagona matn formatteri.
- `vercel.json` — 15 va 28-sana eslatmalari (`04:00 UTC = 09:00 Asia/Tashkent`; Hobby tarifida 09:00–09:59 oralig‘ida ishga tushadi).

| Ma’lumot | Jadval |
|---|---|
| Xodimlar | `annual_birthdays` (`source_id` — Excel tartib raqami) |
| Telegram foydalanuvchilari | `members` (`annual_birthdays.linked_member_id` orqali bog‘lanadi) |
| Tug‘ilgan kunlar | `birthday_events` |
| To‘lovlar | `birthday_payments`, `UNIQUE (payer_id, birthday_event_id)` |
| Eslatmalar jurnali | `notification_deliveries`, `cron_runs` |
| Sozlamalar | `bot_settings` |
| Audit | `audit_logs` |

Eski `collections` va `payments` jadvallari o‘chirilmagan; undagi kutilayotgan cheklar admin panelda ko‘rinadi.

Vercel’da Root Directory bo‘sh qolishi kerak. Framework Preset `Other` yoki auto-detection bo‘lishi mumkin. Eski `api/*.py` build/route qoidalari ishlatilmaydi.

## Muhit o‘zgaruvchilari

Quyidagi nomlar o‘zgartirilmaydi:

- `BOT_TOKEN`
- `SUPABASE_URL`
- `SUPABASE_KEY` (yoki `SUPABASE_SERVICE_ROLE_KEY`) — server-side `service_role` kaliti
- `ADMIN_ID`
- `CRON_SECRET`
- `WEBHOOK_SECRET`

Qiymatlarni `.env` yoki Git tarixiga kiritmang.

## Supabase

Migratsiyalar tartib bilan SQL Editor’da bajariladi, takroran bajarish xavfsiz. `004` mavjud jadvallarni avval `riax_backup_004` sxemasiga nusxalaydi va hech narsani o‘chirmaydi. Yangi kod **faqat 004 bajarilgandan keyin** deploy qilinadi.

Xodimlarning shaxsiy ma’lumotlari va to‘lovlar tarixi bo‘lgan seed fayli `supabase/private/` papkasida, faqat lokal saqlanadi: repozitoriy ochiq, shuning uchun uni Git’ga qo‘shmang.

## Lokal test

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

Testlar tashqi Telegram yoki Supabase xizmatlariga real xabar yubormaydi.

## Endpointlar

- `GET /` — health check.
- `GET /api/webhook` — `RIAX Birthday Bot is running`.
- `POST /api/webhook` — faqat `X-Telegram-Bot-Api-Secret-Token` to‘g‘ri bo‘lsa update qabul qiladi.
- `GET /api/reminder` — faqat `Authorization: Bearer $CRON_SECRET` bilan ishlaydi.

## Webhook

Deployment va migration’dan keyin muhit o‘zgaruvchilari mavjud terminalda:

```powershell
python scripts/configure_webhook.py https://riax-birthday-bot.vercel.app/api/webhook
```

Skript token yoki webhook secret’ni konsolga chiqarmaydi.
