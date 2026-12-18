# RIAX Birthday

RIAX kafedrasi xodimlari uchun tug‘ilgan kun, to‘lov va eslatmalarni boshqaruvchi Telegram bot.

## Arxitektura

- `app.py` — Vercel aniqlaydigan yagona FastAPI ASGI entrypoint.
- `riax_bot/` — Telegram, Supabase PostgREST, bot oqimlari va cron logikasi.
- `supabase/migrations/001_riax_bot_runtime.sql` — serverless runtime uchun asosiy qo‘shimchalar.
- `supabase/migrations/002_billing_calendar.sql` — yillik jadval, davriy to‘lov, audit va cron deduplikatsiyasi.
- `supabase/migrations/003_excel_history_and_fixed_schedule.sql` — Excel tarixi, 101 000 so‘mlik tarif va 1/15/28 kunlik jadval.
- `scripts/import_birthday_excel.py` — shaxsiy Excel faylini repoga ko‘chirmasdan idempotent import qiladi.
- `vercel.json` — oy boshidagi axborot hamda 15/28-kun eslatmalari (`04:00 UTC = 09:00 Asia/Tashkent`).

Vercel’da Root Directory bo‘sh qolishi kerak. Framework Preset `Other` yoki auto-detection bo‘lishi mumkin. Eski `api/*.py` build/route qoidalari ishlatilmaydi.

## Muhit o‘zgaruvchilari

Quyidagi nomlar o‘zgartirilmaydi:

- `BOT_TOKEN`
- `SUPABASE_URL`
- `SUPABASE_KEY` — server-side `service_role` kaliti bo‘lishi kerak
- `ADMIN_ID`
- `CRON_SECRET`
- `WEBHOOK_SECRET`

Qiymatlarni `.env` yoki Git tarixiga kiritmang.

## Supabase

Migratsiyalar tartib bilan bajariladi. Ular mavjud `members`, `collections`, `payments`, `reminders` jadvallarini yoki ularning ma’lumotlarini o‘chirmaydi va RLS’ni o‘chirmaydi. Ommaviy avtomatik eslatmalar administrator sinovidan keyin paneldan yoqiladi.

Shaxsiy Excel avval dry-run bilan tekshiriladi, so‘ng faqat lokal yo‘ldan import qilinadi:

```powershell
.\.venv\Scripts\python.exe scripts\import_birthday_excel.py "C:\lokal\fayl.xlsx"
.\.venv\Scripts\python.exe scripts\import_birthday_excel.py "C:\lokal\fayl.xlsx" --apply
```

Faylning o‘zi Git tarixiga qo‘shilmaydi. Tasdiqlangan import to‘lovlari takroriy ishga tushirishda o‘zgartirilmaydi.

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
