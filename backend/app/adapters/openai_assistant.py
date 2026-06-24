from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import httpx

from ..config import get_settings
from ..schemas import Message, Platform

AiMode = Literal["summarize", "actionitems", "catchup", "translate"]


@dataclass
class AiResult:
    ok: bool
    text: str
    source: str


class OpenAIAssistant:
    """Provider-agnostic AI context layer for LoopIn bridges.

    Despite the historical class name, this adapter supports any OpenAI-compatible
    chat-completions provider. It also has a local mock mode so the demo works
    even when no AI key is available.
    """

    def __init__(self) -> None:
        self.settings = get_settings()

    @property
    def provider(self) -> str:
        provider = (self.settings.ai_provider or "").strip().lower()
        if provider:
            return provider
        if self.settings.openai_api_key:
            return "openai"
        return "mock"

    @property
    def api_key(self) -> str | None:
        return self.settings.ai_api_key or self.settings.openai_api_key

    @property
    def model(self) -> str:
        if self.settings.ai_model:
            return self.settings.ai_model
        if self.provider == "deepseek":
            return "deepseek-chat"
        if self.provider == "kimi":
            return "moonshot-v1-8k"
        if self.provider in {"glm", "zai", "zhipu"}:
            return "glm-4-flash"
        if self.provider == "openai":
            return self.settings.openai_model
        return "loopin-local"

    @property
    def base_url(self) -> str:
        explicit = (self.settings.ai_base_url or "").strip().rstrip("/")
        if explicit:
            return explicit
        provider = self.provider
        if provider == "deepseek":
            return "https://api.deepseek.com"
        if provider == "kimi":
            return "https://api.moonshot.ai/v1"
        if provider in {"glm", "zai", "zhipu"}:
            return "https://open.bigmodel.cn/api/paas/v4"
        return "https://api.openai.com/v1"

    @property
    def enabled(self) -> bool:
        # Mock/local mode is intentionally enabled so the hackathon demo does not
        # fail just because there is no paid API key.
        return self.provider == "mock" or bool(self.api_key)

    def _conversation_text(self, messages: list[Message]) -> str:
        usable = [m for m in messages if m.source_platform not in {Platform.loopin, Platform.openai, "loopin", "openai"}]
        lines: list[str] = []
        for message in usable[- self.settings.ai_context_messages :]:
            timestamp = message.created_at.strftime("%H:%M") if message.created_at else ""
            platform = message.source_platform.value if isinstance(message.source_platform, Platform) else str(message.source_platform)
            content = message.content.replace("\n", " ").strip()
            if len(content) > 700:
                content = content[:700] + "..."
            lines.append(f"[{timestamp}] {platform} | {message.sender_name}: {content}")
        return "\n".join(lines) or "No user conversation messages yet."

    def _prompt(self, mode: AiMode, conversation: str, language: str | None = None) -> str:
        base = (
            "You are LoopIn AI, an assistant embedded in a cross-platform bridge between Telegram and WhatsApp. "
            "Use only the conversation transcript below. Be concise, practical, and avoid inventing facts. "
            "If there is not enough information, say so.\n\n"
            f"Transcript:\n{conversation}\n\n"
        )
        if mode == "summarize":
            return base + "Create a short catch-up summary in 4 bullets max. Mention decisions and unresolved points."
        if mode == "actionitems":
            return base + "Extract action items as bullets. For each, include task, owner if known, and deadline if known."
        if mode == "catchup":
            return base + "Write a catch-up note for someone who just joined. Keep it under 120 words."
        if mode == "translate":
            target = language or "English"
            return base + f"Translate the recent conversation into {target}. Preserve names and key technical terms."
        return base + "Summarize the conversation."

    async def run(self, mode: AiMode, messages: list[Message], language: str | None = None) -> AiResult:
        conversation = self._conversation_text(messages)

        if self.provider == "mock" or not self.api_key:
            return AiResult(
                ok=True,
                source="local-mock",
                text=self._local_fallback(mode, conversation, language),
            )

        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are LoopIn AI. Answer only from the provided bridge transcript. Be concise and useful.",
                },
                {"role": "user", "content": self._prompt(mode, conversation, language)},
            ],
            "temperature": 0.2,
            "max_tokens": 420,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                response = await client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
                data = response.json()
                if response.status_code >= 400:
                    message = data.get("error", {}).get("message") if isinstance(data, dict) else response.text
                    return AiResult(ok=False, source=f"{self.provider}-error", text=f"AI provider error: {message}")
                output_text = self._extract_chat_text(data)
                return AiResult(ok=True, source=self.provider, text=(output_text or "No AI output returned.").strip())
        except Exception as exc:
            return AiResult(ok=False, source=f"{self.provider}-exception", text=f"AI request failed: {type(exc).__name__}: {exc}")

    def _extract_chat_text(self, data: dict) -> str | None:
        choices = data.get("choices") or []
        if not choices:
            return None
        message = choices[0].get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict):
                    parts.append(str(item.get("text") or item.get("content") or ""))
            return "\n".join(p for p in parts if p)
        return None

    def _local_fallback(self, mode: AiMode, conversation: str, language: str | None = None) -> str:
        lines = [line for line in conversation.splitlines() if line.strip()]
        if not lines or conversation.startswith("No user conversation"):
            return "No bridge messages yet. Send a Telegram or WhatsApp message first."
        recent = lines[-8:]
        if mode == "actionitems":
            possible = []
            keywords = ("do", "need", "must", "should", "todo", "submit", "send", "fix", "build", "connect", "test")
            for line in recent:
                content = line.split(": ", 1)[-1]
                if any(k in content.lower() for k in keywords):
                    possible.append(content)
            if not possible:
                possible = [line.split(": ", 1)[-1] for line in recent[-3:]]
            return "Local action scan:\n" + "\n".join(f"- Review: {item}" for item in possible[:5])
        if mode == "translate":
            return (
                f"Local mock cannot truly translate to {language or 'the requested language'} without an AI provider. "
                "For demo, it preserves recent messages:\n" + "\n".join(recent)
            )
        if mode == "catchup":
            return "Local catch-up: " + " / ".join(line.split(": ", 1)[-1] for line in recent[-4:])
        return "Local summary from recent bridge messages:\n" + "\n".join(f"- {line}" for line in recent[-5:])


openai_assistant = OpenAIAssistant()
