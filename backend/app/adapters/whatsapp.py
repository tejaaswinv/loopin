from __future__ import annotations

import asyncio

import httpx

from ..config import get_settings
from ..schemas import Platform


class WhatsAppAdapter:
    """Compliant WhatsApp adapter for the hackathon demo.

    This implementation uses Twilio's WhatsApp Sandbox / WhatsApp Business
    Platform routing. It does not automate WhatsApp Web and it does not join
    private WhatsApp groups through unofficial scraping.

    v13 adds a hackathon-safe WhatsApp relay group: every WhatsApp sender who
    sends `/loopin connect CODE` is stored as a participant of that bridge.
    Telegram messages are then fanned out to all participants individually.
    This behaves like a group for the demo, but it is transparent that the
    transport is still Twilio one-to-one WhatsApp messages.
    """

    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def enabled(self) -> bool:
        # Inbound webhooks only require the account sender to be configured.
        # Recipients can be discovered dynamically when users join from WhatsApp.
        return bool(
            self.settings.twilio_account_sid
            and self.settings.twilio_auth_token
            and self.settings.twilio_whatsapp_from
        )

    def configured_recipients(self) -> list[str]:
        recipients: list[str] = []
        if self.settings.whatsapp_to:
            recipients.append(self.settings.whatsapp_to.strip())
        if self.settings.whatsapp_to_list:
            recipients.extend(
                item.strip()
                for item in self.settings.whatsapp_to_list.split(",")
                if item.strip()
            )
        # Deduplicate while preserving order.
        seen = set()
        clean: list[str] = []
        for recipient in recipients:
            if recipient not in seen:
                seen.add(recipient)
                clean.append(recipient)
        return clean

    def room_recipients(self, room_code: str, exclude_from: str | None = None) -> list[str]:
        # Lazy import avoids importing the store while the app is still loading.
        from ..storage import store

        recipients = self.configured_recipients()
        recipients.extend(store.get_whatsapp_participants(room_code).keys())

        seen = set()
        clean: list[str] = []
        exclude = str(exclude_from).strip() if exclude_from else None
        for recipient in recipients:
            recipient = str(recipient).strip()
            if not recipient or recipient == exclude or recipient in seen:
                continue
            seen.add(recipient)
            clean.append(recipient)
        return clean

    async def _send(self, to: str, data: dict) -> dict:
        if not self.enabled:
            return {"ok": False, "description": "Twilio WhatsApp adapter is not configured"}

        sid = self.settings.twilio_account_sid
        token = self.settings.twilio_auth_token
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        payload = {"From": self.settings.twilio_whatsapp_from, "To": to, **data}
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(url, data=payload, auth=(sid, token))
            try:
                twilio_payload = response.json()
            except Exception:
                twilio_payload = {"raw": response.text}
            return {"ok": response.status_code < 400, "to": to, "status_code": response.status_code, "twilio": twilio_payload}

    async def send_text(self, to: str, text: str) -> dict:
        return await self._send(to, {"Body": text})

    async def send_media(self, to: str, text: str, media_url: str) -> dict:
        data = {"MediaUrl": media_url}
        if text:
            data["Body"] = text[:1600]
        return await self._send(to, data)

    async def send_room_message(self, room_code: str, text: str, exclude_from: str | None = None) -> dict:
        recipients = self.room_recipients(room_code, exclude_from=exclude_from)
        if not recipients:
            return {
                "ok": False,
                "description": "No WhatsApp participants for this bridge yet. Send /loopin connect BRIDGECODE from WhatsApp, or set WHATSAPP_TO/WHATSAPP_TO_LIST.",
            }
        results = await asyncio.gather(*(self.send_text(recipient, text) for recipient in recipients), return_exceptions=True)
        normalized = [r if isinstance(r, dict) else {"ok": False, "error": str(r)} for r in results]
        return {"ok": any(item.get("ok") for item in normalized), "count": len(normalized), "results": normalized}

    async def send_room_media(self, room_code: str, text: str, media_url: str, exclude_from: str | None = None) -> dict:
        recipients = self.room_recipients(room_code, exclude_from=exclude_from)
        if not recipients:
            return {
                "ok": False,
                "description": "No WhatsApp participants for this bridge yet. Send /loopin connect BRIDGECODE from WhatsApp, or set WHATSAPP_TO/WHATSAPP_TO_LIST.",
            }
        results = await asyncio.gather(*(self.send_media(recipient, text, media_url) for recipient in recipients), return_exceptions=True)
        normalized = [r if isinstance(r, dict) else {"ok": False, "error": str(r)} for r in results]
        return {"ok": any(item.get("ok") for item in normalized), "count": len(normalized), "results": normalized}

    @staticmethod
    def format_for_whatsapp(sender_name: str, source_label: Platform | str, content: str) -> str:
        label = source_label.value if isinstance(source_label, Platform) else str(source_label).replace("Platform.", "")
        return f"[{label}] {sender_name}: {content}"


whatsapp_adapter = WhatsAppAdapter()
