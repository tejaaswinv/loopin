from __future__ import annotations

from typing import Any

import asyncio
import httpx

from ..config import get_settings
from ..schemas import Platform
from ..storage import store


class TelegramAdapter:
    def __init__(self) -> None:
        self.settings = get_settings()
        self.token = self.settings.telegram_bot_token

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    async def _post(self, method: str, payload: dict) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "description": "TELEGRAM_BOT_TOKEN is not set"}
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(url, json=payload)
            try:
                data = response.json()
            except Exception:
                data = {"raw": response.text}
            return {"ok": response.status_code < 400 and data.get("ok", True), "status_code": response.status_code, "telegram": data}

    async def send_text(self, chat_id: str, text: str) -> dict[str, Any]:
        return await self._post("sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})

    async def send_media(self, chat_id: str, text: str, media_url: str, content_type: str | None = None, message_type: str | None = None) -> dict[str, Any]:
        caption = (text or "")[:1024]
        ct = (content_type or "").lower()
        mt = (message_type or "").lower()

        if mt == "sticker" and ct == "image/webp":
            # Telegram stickers cannot carry captions, so send a small context line first.
            if caption:
                await self.send_text(chat_id, caption)
            return await self._post("sendSticker", {"chat_id": chat_id, "sticker": media_url})

        if mt in {"photo", "image"} or ct.startswith("image/") and ct != "image/webp":
            return await self._post("sendPhoto", {"chat_id": chat_id, "photo": media_url, "caption": caption})
        elif mt == "video" or ct.startswith("video/"):
            return await self._post("sendVideo", {"chat_id": chat_id, "video": media_url, "caption": caption})
        elif mt in {"audio", "voice"} or ct.startswith("audio/"):
            return await self._post("sendAudio", {"chat_id": chat_id, "audio": media_url, "caption": caption})
        else:
            return await self._post("sendDocument", {"chat_id": chat_id, "document": media_url, "caption": caption})

    async def send_room_message(self, room_code: str, text: str, exclude_chat_id: str | None = None) -> dict[str, Any]:
        chat_ids = [
            chat_id
            for chat_id in store.get_telegram_chats_for_room(room_code)
            if not (exclude_chat_id and str(chat_id) == str(exclude_chat_id))
        ]
        if not chat_ids:
            return {"ok": False, "description": "No Telegram chats connected to this bridge yet", "count": 0}
        results = await asyncio.gather(*(self.send_text(chat_id, text) for chat_id in chat_ids), return_exceptions=True)
        normalized = [r if isinstance(r, dict) else {"ok": False, "error": str(r)} for r in results]
        return {"ok": any(item.get("ok") for item in normalized), "count": len(normalized), "results": normalized}

    async def send_room_media(
        self,
        room_code: str,
        text: str,
        media_url: str,
        content_type: str | None = None,
        message_type: str | None = None,
        exclude_chat_id: str | None = None,
    ) -> dict[str, Any]:
        chat_ids = [
            chat_id
            for chat_id in store.get_telegram_chats_for_room(room_code)
            if not (exclude_chat_id and str(chat_id) == str(exclude_chat_id))
        ]
        if not chat_ids:
            return {"ok": False, "description": "No Telegram chats connected to this bridge yet", "count": 0}
        results = await asyncio.gather(
            *(self.send_media(chat_id, text, media_url, content_type, message_type) for chat_id in chat_ids),
            return_exceptions=True,
        )
        normalized = [r if isinstance(r, dict) else {"ok": False, "error": str(r)} for r in results]
        return {"ok": any(item.get("ok") for item in normalized), "count": len(normalized), "results": normalized}

    async def get_file_download_url(self, file_id: str) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "description": "TELEGRAM_BOT_TOKEN is not set"}
        url = f"https://api.telegram.org/bot{self.token}/getFile"
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, json={"file_id": file_id})
            data = response.json()
        if not data.get("ok") or not data.get("result", {}).get("file_path"):
            return {"ok": False, "telegram": data}
        file_path = data["result"]["file_path"]
        return {
            "ok": True,
            "file_path": file_path,
            "file_url": f"https://api.telegram.org/file/bot{self.token}/{file_path}",
            "telegram": data,
        }

    async def set_webhook(self) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "description": "TELEGRAM_BOT_TOKEN is not set"}
        webhook_url = f"{self.settings.public_base_url.rstrip('/')}/telegram/webhook/{self.settings.loopin_webhook_secret}"
        url = f"https://api.telegram.org/bot{self.token}/setWebhook"
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                url,
                json={
                    "url": webhook_url,
                    "allowed_updates": ["message", "edited_message", "channel_post", "edited_channel_post"],
                },
            )
            data = response.json()
            data["requested_webhook_url"] = webhook_url
            return data

    async def get_webhook_info(self) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "description": "TELEGRAM_BOT_TOKEN is not set"}
        url = f"https://api.telegram.org/bot{self.token}/getWebhookInfo"
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(url)
            return response.json()

    @staticmethod
    def format_for_telegram(sender_name: str, source_label: Platform | str, content: str) -> str:
        label = source_label.value if isinstance(source_label, Platform) else str(source_label).replace("Platform.", "")
        return f"[{label}] {sender_name}: {content}"


telegram_adapter = TelegramAdapter()
