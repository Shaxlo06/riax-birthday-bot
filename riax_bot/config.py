from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo


class ConfigurationError(RuntimeError):
    """Raised when a required runtime setting is unavailable or invalid."""


@dataclass(frozen=True)
class Settings:
    bot_token: str
    supabase_url: str
    supabase_key: str
    admin_id: int
    cron_secret: str
    webhook_secret: str
    timezone_name: str = "Asia/Tashkent"

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone_name)

    @classmethod
    def from_env(cls) -> "Settings":
        names = (
            "BOT_TOKEN",
            "SUPABASE_URL",
            "SUPABASE_KEY",
            "ADMIN_ID",
            "CRON_SECRET",
            "WEBHOOK_SECRET",
        )
        values = {name: os.getenv(name, "").strip() for name in names}
        # SUPABASE_KEY is the existing name; the explicit one is accepted too.
        values["SUPABASE_KEY"] = values["SUPABASE_KEY"] or os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise ConfigurationError(
                "Majburiy muhit sozlamalari topilmadi: " + ", ".join(missing)
            )
        try:
            admin_id = int(values["ADMIN_ID"])
        except ValueError as exc:
            raise ConfigurationError("ADMIN_ID butun son bo‘lishi kerak") from exc
        return cls(
            bot_token=values["BOT_TOKEN"],
            supabase_url=values["SUPABASE_URL"],
            supabase_key=values["SUPABASE_KEY"],
            admin_id=admin_id,
            cron_secret=values["CRON_SECRET"],
            webhook_secret=values["WEBHOOK_SECRET"],
        )
