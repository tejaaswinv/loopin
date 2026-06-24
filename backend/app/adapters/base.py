from __future__ import annotations

from abc import ABC, abstractmethod
from . import __name__ as adapters_package_name


class ChatAdapter(ABC):
    """Base shape for future WhatsApp, WeChat, Slack, Discord adapters."""

    platform_name: str

    @abstractmethod
    async def send_room_message(self, room_code: str, text: str, **kwargs) -> None:
        raise NotImplementedError


__all__ = ["ChatAdapter", "adapters_package_name"]
