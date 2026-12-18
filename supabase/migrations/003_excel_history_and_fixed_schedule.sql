-- RIAX Birthday: Excel history and the fixed 09:00 Asia/Tashkent schedule.
-- Additive/idempotent: no existing table or row is deleted.

alter table public.collections add column if not exists source text not null default 'bot';
alter table public.collections add column if not exists tariff_effective_date date;

alter table public.payments add column if not exists import_key text;
alter table public.payments add column if not exists source text not null default 'telegram';
alter table public.payments add column if not exists payer_birthday_id bigint
  references public.annual_birthdays(id) on delete restrict;
alter table public.payments add column if not exists billing_year integer;
alter table public.payments add column if not exists billing_month smallint;
alter table public.payments add column if not exists expected_amount bigint;
alter table public.payments add column if not exists admin_confirmed boolean not null default false;
-- Excel history may exist before the Telegram account is admin-linked.
-- payer_birthday_id identifies that private row until member_id can safely use
-- its existing foreign key to members(id).
alter table public.payments alter column member_id drop not null;

create unique index if not exists idx_payments_import_key
  on public.payments (import_key) where import_key is not null;
create index if not exists idx_payments_payer_period
  on public.payments (payer_birthday_id, billing_year, billing_month);

insert into public.bot_settings (key, value) values
  ('default_amount', '101000'::jsonb),
  ('historical_unit_amount', '100000'::jsonb),
  ('tariff_effective_date', '"2026-12-18"'::jsonb),
  ('monthly_collection_days', '[15, 28]'::jsonb),
  ('monthly_information_day', '1'::jsonb),
  ('reminder_time', '"09:00"'::jsonb),
  ('timezone', '"Asia/Tashkent"'::jsonb),
  ('exclude_celebrants', 'true'::jsonb),
  ('payment_card', '{"number":"5614688706098539","holder":""}'::jsonb)
on conflict (key) do update set value = excluded.value, updated_at = now();

-- All bot data remains private to PostgREST clients. The server-side
-- service_role used by Vercel bypasses RLS; anon/authenticated receive no policy.
alter table public.members enable row level security;
alter table public.collections enable row level security;
alter table public.payments enable row level security;
alter table public.annual_birthdays enable row level security;
alter table public.payment_birthdays enable row level security;
alter table public.bot_settings enable row level security;
alter table public.notification_deliveries enable row level security;
