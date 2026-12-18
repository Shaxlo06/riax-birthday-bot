from __future__ import annotations

import io
import logging
import time
from typing import Any

import requests


logger = logging.getLogger(__name__)


class TelegramError(RuntimeError):
    """Sanitized Telegram failure.

    `uncertain` is True when the request may have reached Telegram (for example a
    read timeout), so the message must not be re-sent blindly.
    """

    def __init__(
        self,
        message: str,
        *,
        error_code: int | None = None,
        uncertain: bool = False,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.uncertain = uncertain
        self.retry_after = retry_after


class TelegramClient:
    def __init__(self, token: str, timeout: int = 15) -> None:
        self.base_url = f"https://api.telegram.org/bot{token}"
        self.timeout = timeout
        self.session = requests.Session()

    def _call(
        self, method: str, payload: dict[str, Any] | None = None, *, _retry: bool = True
    ) -> dict[str, Any]:
        try:
            response = self.session.post(
                f"{self.base_url}/{method}", json=payload or {}, timeout=self.timeout
            )
        except requests.ConnectTimeout:
            logger.error("Telegram API connect timeout: method=%s", method)
            raise TelegramError(f"Telegram {method} so‘rovi bajarilmadi") from None
        except requests.RequestException:
            # The request may have reached Telegram; the caller must not resend blindly.
            logger.error("Telegram API request failed: method=%s", method)
            raise TelegramError(
                f"Telegram {method} so‘rovi bajarilmadi", uncertain=True
            ) from None
        try:
            body = response.json()
        except ValueError:
            logger.error(
                "Telegram API returned invalid JSON: method=%s status=%s",
                method,
                response.status_code,
            )
            raise TelegramError(
                f"Telegram {method} noto‘g‘ri javob qaytardi", uncertain=True
            ) from None
        if not isinstance(body, dict):
            logger.error(
                "Telegram API returned an invalid payload: method=%s status=%s",
                method,
                response.status_code,
            )
            raise TelegramError(f"Telegram {method} noto‘g‘ri javob qaytardi", uncertain=True)
        if not response.ok or body.get("ok") is not True:
            description = str(body.get("description", "Telegram API xatosi"))[:300]
            error_code = body.get("error_code") or response.status_code
            retry_after = (body.get("parameters") or {}).get("retry_after")
            if error_code == 429 and _retry and isinstance(retry_after, int) and retry_after <= 5:
                time.sleep(retry_after)
                return self._call(method, payload, _retry=False)
            logger.warning(
                "Telegram API rejected request: method=%s status=%s description=%s",
                method,
                response.status_code,
                description,
            )
            raise TelegramError(
                f"Telegram {method}: {description}",
                error_code=error_code if isinstance(error_code, int) else None,
                retry_after=retry_after if isinstance(retry_after, int) else None,
            )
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

    def edit_message(
        self, chat_id: int | str, message_id: int, text: str, reply_markup: dict[str, Any] | None = None
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            self._call("editMessageText", payload)
        except TelegramError as exc:
            if "message is not modified" not in str(exc):
                raise

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text[:200]
        self._call("answerCallbackQuery", payload)

    def copy_message(
        self,
        to_chat_id: int,
        from_chat_id: int,
        message_id: int,
        caption: str | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": to_chat_id,
            "from_chat_id": from_chat_id,
            "message_id": message_id,
        }
        if caption is not None:
            payload["caption"] = caption[:1024]
            payload["parse_mode"] = "HTML"
        if reply_markup:
            payload["reply_markup"] = reply_markup
        self._call("copyMessage", payload)

    def send_file_by_id(self, chat_id: int, file_id: str, caption: str = "") -> None:
        """Re-send a stored receipt (photo first, then document)."""
        try:
            self._call("sendPhoto", {"chat_id": chat_id, "photo": file_id, "caption": caption[:1024]})
        except TelegramError:
            self._call(
                "sendDocument", {"chat_id": chat_id, "document": file_id, "caption": caption[:1024]}
            )

    def send_document(
        self, chat_id: int, content: bytes, filename: str, caption: str = ""
    ) -> None:
        stream = io.BytesIO(content)
        stream.name = filename
        try:
            response = self.session.post(
                f"{self.base_url}/sendDocument",
                data={"chat_id": str(chat_id), "caption": caption},
                files={"document": (filename, stream)},
                timeout=30,
            )
            body = response.json()
        except (requests.RequestException, ValueError):
            raise TelegramError("Telegram sendDocument bajarilmadi") from None
        if not response.ok or not isinstance(body, dict) or not body.get("ok"):
            description = str((body or {}).get("description", "Fayl yuborilmadi"))[:300]
            raise TelegramError(description)

    def download_file(self, file_id: str, max_bytes: int = 5 * 1024 * 1024) -> bytes:
        body = self._call("getFile", {"file_id": file_id})
        file_path = (body.get("result") or {}).get("file_path")
        if not file_path:
            raise TelegramError("Telegram fayl manzilini qaytarmadi")
        try:
            response = self.session.get(
                f"{self.base_url.replace('/bot', '/file/bot')}/{file_path}", timeout=30
            )
            response.raise_for_status()
        except requests.RequestException:
            raise TelegramError("Telegram faylini yuklab bo‘lmadi") from None
        if len(response.content) > max_bytes:
            raise TelegramError("Fayl hajmi ruxsat etilgan chegaradan katta")
        return response.content

    def set_commands(
        self,
        commands: list[dict[str, str]],
        scope: dict[str, Any] | None = None,
        language_code: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {"commands": commands}
        if scope:
            payload["scope"] = scope
        if language_code:
            payload["language_code"] = language_code
        self._call("setMyCommands", payload)

    def webhook_info(self) -> dict[str, Any]:
        return self._call("getWebhookInfo").get("result") or {}
