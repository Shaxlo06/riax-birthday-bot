from __future__ import annotations

import contextlib
import io
import logging
import os
import secrets
import sys
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from riax_bot.config import ConfigurationError, Settings
from riax_bot.database import SupabaseRepository
from riax_bot.service import BotService
from riax_bot.telegram import TelegramClient


logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("riax-birthday")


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

    @application.post("/api/setup-webhook")
    def setup_webhook() -> JSONResponse:
        """One-deployment bootstrap; removed immediately after successful setup."""
        if os.getenv("VERCEL_ENV") != "production":
            raise HTTPException(status_code=404, detail="Not found")
        from scripts.configure_webhook import main as configure_webhook

        output = io.StringIO()
        previous_argv = sys.argv
        try:
            sys.argv = [
                "configure_webhook.py",
                "https://riax-birthday-bot.vercel.app/api/webhook",
            ]
            with contextlib.redirect_stdout(output):
                result = configure_webhook()
        finally:
            sys.argv = previous_argv
        if result != 0:
            logger.error("One-time webhook bootstrap failed")
            raise HTTPException(status_code=502, detail="Webhook setup failed")
        safe_lines = [line for line in output.getvalue().splitlines() if line.strip()]
        return JSONResponse({"ok": True, "details": safe_lines})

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
