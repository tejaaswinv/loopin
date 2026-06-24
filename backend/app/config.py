from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "LoopIn"
    public_base_url: str = "http://localhost:8000"

    telegram_bot_token: str | None = None
    loopin_webhook_secret: str = "dev-secret"

    # Twilio WhatsApp Sandbox / WhatsApp Business Platform demo adapter.
    # Use whatsapp:+<number> format for TWILIO_WHATSAPP_FROM and WHATSAPP_TO.
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_whatsapp_from: str | None = None
    # Optional single default recipient from older builds.
    whatsapp_to: str | None = None
    # Optional comma-separated list of default WhatsApp recipients for the relay group demo.
    whatsapp_to_list: str | None = None

    # Provider-agnostic AI relay assistant.
    # AI_PROVIDER can be: mock, openai, deepseek, kimi, glm/zai/zhipu, or custom.
    # For custom/OpenAI-compatible providers, set AI_BASE_URL to the provider base URL.
    ai_provider: str = "mock"
    ai_api_key: str | None = None
    ai_base_url: str | None = None
    ai_model: str | None = None
    ai_context_messages: int = 40

    # Backward-compatible OpenAI names from v8.
    openai_api_key: str | None = None
    openai_model: str = "gpt-4.1-mini"
    openai_context_messages: int = 40

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
