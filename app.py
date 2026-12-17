from __future__ import annotations

import logging
import secrets
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from riax_bot.config import ConfigurationError, Settings
from riax_bot.database import DatabaseError, SupabaseRepository
from riax_bot.service import BotService
from riax_bot.telegram import TelegramClient, TelegramError


logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("riax-birthday")

SERVICE_UNAVAILABLE_MESSAGE = (
    "⚠️ Xizmat vaqtincha mavjud emas. "
    "Iltimos, birozdan so‘ng /start buyrug‘ini qayta yuboring."
)


def _update_chat_id(update: dict[str, Any]) -> int | None:
    message = update.get("message")
    if not isinstance(message, dict):
        callback = update.get("callback_query")
        message = callback.get("message") if isinstance(callback, dict) else None
    chat = message.get("chat") if isinstance(message, dict) else None
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    return chat_id if isinstance(chat_id, int) and not isinstance(chat_id, bool) else None


def create_app(
    settings: Settings | None = None,
    repository: Any | None = None,
    telegram: Any | None = None,
) -> FastAPI:
    application = FastAPI(
        title="RIAX Birthday Bot",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    application.state.settings = settings
    application.state.repository = repository
    application.state.telegram = telegram
    application.state.service = None

    def runtime(request: Request) -> tuple[Settings, BotService]:
        current_settings = request.app.state.settings
        if current_settings is None:
            current_settings = Settings.from_env()
            request.app.state.settings = current_settings
        service = request.app.state.service
        if service is None:
            current_repository = request.app.state.repository or SupabaseRepository(
                current_settings.supabase_url, current_settings.supabase_key
            )
            current_telegram = request.app.state.telegram or TelegramClient(
                current_settings.bot_token
            )
            if hasattr(current_telegram, "set_commands"):
                try:
                    if current_repository.get_setting("telegram_commands_version", 0) != 2:
                        current_telegram.set_commands(
                            [
                                {"command": "start", "description": "🌸 Botni ishga tushirish"},
                                {"command": "birthdays", "description": "🎂 Tug‘ilgan kunlar"},
                                {"command": "payment", "description": "💳 To‘lovlar"},
                                {"command": "status", "description": "📊 Mening to‘lov holatim"},
                                {"command": "history", "description": "📋 To‘lovlar tarixi"},
                                {"command": "calendar", "description": "📅 Tug‘ilgan kunlar ro‘yxati"},
                                {"command": "profile", "description": "👤 Mening ma’lumotlarim"},
                            ]
                        )
                        current_repository.set_setting("telegram_commands_version", 2)
                except (DatabaseError, TelegramError):
                    logger.warning("Telegram command menyusini avtomatik yangilab bo‘lmadi")
            service = BotService(current_settings, current_repository, current_telegram)
            request.app.state.repository = current_repository
            request.app.state.telegram = current_telegram
            request.app.state.service = service
        return current_settings, service

    @application.get("/", response_class=PlainTextResponse)
    def health() -> str:
        return "RIAX Birthday Bot is healthy"

    @application.get("/api/webhook", response_class=PlainTextResponse)
    def webhook_health() -> str:
        return "RIAX Birthday Bot is running"

    @application.post("/api/webhook")
    async def webhook(
        request: Request,
        x_telegram_bot_api_secret_token: str = Header(default=""),
    ) -> JSONResponse:
        try:
            current_settings, service = runtime(request)
        except ConfigurationError:
            logger.error("Runtime configuration is incomplete")
            raise HTTPException(status_code=503, detail="Service is not configured")
        if not secrets.compare_digest(
            x_telegram_bot_api_secret_token, current_settings.webhook_secret
        ):
            raise HTTPException(status_code=403, detail="Forbidden")
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid JSON")
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Invalid update")
        try:
            service.process_update(body)
        except DatabaseError as exc:
            logger.error("Supabase unavailable while processing update: %s", exc)
            chat_id = _update_chat_id(body)
            if chat_id is not None:
                try:
                    service.telegram.send_message(chat_id, SERVICE_UNAVAILABLE_MESSAGE)
                except TelegramError as telegram_exc:
                    logger.error(
                        "Could not send service-unavailable notice: %s", telegram_exc
                    )
                    raise HTTPException(
                        status_code=502, detail="Telegram delivery failed"
                    )
            return JSONResponse({"ok": True, "degraded": True})
        except TelegramError as exc:
            logger.error("Telegram delivery failed while processing update: %s", exc)
            raise HTTPException(status_code=502, detail="Telegram delivery failed")
        except Exception:
            logger.exception("Telegram update processing failed")
            raise HTTPException(status_code=500, detail="Update processing failed")
        return JSONResponse({"ok": True})

    @application.get("/api/reminder")
    def reminder(request: Request, authorization: str = Header(default="")) -> JSONResponse:
        try:
            current_settings, service = runtime(request)
        except ConfigurationError:
            logger.error("Runtime configuration is incomplete")
            raise HTTPException(status_code=503, detail="Service is not configured")
        expected = f"Bearer {current_settings.cron_secret}"
        if not secrets.compare_digest(authorization, expected):
            raise HTTPException(status_code=401, detail="Unauthorized")
        try:
            result = service.reminders.run()
        except Exception:
            logger.exception("Scheduled reminder run failed")
            raise HTTPException(status_code=500, detail="Reminder execution failed")
        return JSONResponse({"ok": True, **result})

    return application


app = create_app()
