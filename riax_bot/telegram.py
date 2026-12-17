from __future__ import annotations

import io
import logging
from typing import Any

import requests


logger = logging.getLogger(__name__)


class TelegramError(RuntimeError):
    pass


class TelegramClient:
    def __init__(self, token: str, timeout: int = 15) -> None:
        self.base_url = f"https://api.telegram.org/bot{token}"
        self.timeout = timeout
        self.session = requests.Session()

    def _call(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            response = self.session.post(
                f"{self.base_url}/{method}", json=payload or {}, timeout=self.timeout
            )
        except requests.RequestException:
            logger.error("Telegram API request failed: method=%s", method)
            raise TelegramError(f"Telegram {method} so‘rovi bajarilmadi") from None
        try:
            body = response.json()
        except ValueError:
            logger.error(
                "Telegram API returned invalid JSON: method=%s status=%s",
                method,
                response.status_code,
            )
            raise TelegramError(f"Telegram {method} noto‘g‘ri javob qaytardi") from None
        if not isinstance(body, dict):
            logger.error(
                "Telegram API returned an invalid payload: method=%s status=%s",
                method,
                response.status_code,
            )
            raise TelegramError(f"Telegram {method} noto‘g‘ri javob qaytardi")
        if not response.ok or body.get("ok") is not True:
            description = str(body.get("description", "Telegram API xatosi"))[:300]
            logger.warning(
                "Telegram API rejected request: method=%s status=%s description=%s",
                method,
                response.status_code,
                description,
            )
            raise TelegramError(f"Telegram {method}: {description}")
        return body

    def send_message(
        self,
        chat_id: int | str,
        text: str,
        reply_markup: dict[str, Any] | None = None,
        parse_mode: str = "HTML",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self._call("sendMessage", payload)

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:200]
        self._call("answerCallbackQuery", payload)

    def copy_message(self, to_chat_id: int, from_chat_id: int, message_id: int) -> None:
        self._call(
            "copyMessage",
            {"chat_id": to_chat_id, "from_chat_id": from_chat_id, "message_id": message_id},
        )

    def send_document(
        self, chat_id: int, content: bytes, filename: str, caption: str = ""
    ) -> None:
        stream = io.BytesIO(content)
        stream.name = filename
        response = self.session.post(
            f"{self.base_url}/sendDocument",
            data={"chat_id": str(chat_id), "caption": caption},
            files={"document": (filename, stream)},
            timeout=30,
        )
        try:
            body = response.json()
        except ValueError as exc:
            raise TelegramError("Telegram sendDocument noto‘g‘ri javob qaytardi") from exc
        if not response.ok or not body.get("ok"):
            raise TelegramError(str(body.get("description", "Fayl yuborilmadi"))[:300])
