from datetime import datetime, timezone
from enum import Enum
from typing import Any
from pydantic import BaseModel, Field, HttpUrl


class Platform(str, Enum):
    """Platforms LoopIn can normalize into the bridge protocol."""

    web = "web"  # Developer console only, not the product's main chat surface.
    telegram = "telegram"
    whatsapp = "whatsapp"
    wechat = "wechat"
    instagram = "instagram"
    discord = "discord"
    slack = "slack"
    loopin = "loopin"
    openai = "openai"


class CreateRoomRequest(BaseModel):
    """Backward-compatible alias used by older tests/UI."""

    name: str = Field(min_length=1, max_length=80)


class CreateBridgeRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    owner_user_id: str | None = None


class Room(BaseModel):
    """Backward-compatible shape. In product language this is a Bridge."""

    room_id: str
    room_code: str
    name: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class LoopInUser(BaseModel):
    user_id: str
    display_name: str = Field(min_length=1, max_length=80)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class CreateUserRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)


class AuthorizedHandle(BaseModel):
    handle_id: str
    user_id: str
    platform: Platform
    handle_label: str = Field(min_length=1, max_length=120)
    external_user_id: str | None = None
    auth_status: str = "authorized-demo"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuthorizeHandleRequest(BaseModel):
    platform: Platform
    handle_label: str = Field(min_length=1, max_length=120)
    external_user_id: str | None = None
    access_token: str | None = Field(default=None, exclude=True)


class GroupConnection(BaseModel):
    connection_id: str
    bridge_code: str
    platform: Platform
    group_label: str = Field(min_length=1, max_length=120)
    external_group_id: str | None = None
    invite_link: str | None = None
    via_handle_id: str | None = None
    bot_identity: str | None = None
    connection_status: str = "active-demo"
    compliance_note: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ConnectGroupRequest(BaseModel):
    platform: Platform
    group_label: str = Field(min_length=1, max_length=120)
    external_group_id: str | None = None
    invite_link: str | None = None
    via_handle_id: str | None = None


class IncomingMessage(BaseModel):
    sender_name: str = Field(min_length=1, max_length=80)
    source_platform: Platform = Platform.web
    content: str = Field(min_length=1, max_length=4000)
    message_type: str = "text"
    metadata: dict[str, Any] = Field(default_factory=dict)


class Message(BaseModel):
    message_id: str
    room_code: str
    sender_name: str
    source_platform: Platform | str
    content: str
    message_type: str = "text"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    metadata: dict[str, Any] = Field(default_factory=dict)


class RelayEnvelope(BaseModel):
    """The LoopIn protocol object passed between adapters.

    Adapters should convert native platform messages into this normalized shape,
    then the core relays it to every other authorized group connection.
    """

    bridge_code: str
    source_platform: Platform
    source_group_id: str | None = None
    source_user_handle: str | None = None
    sender_name: str
    content: str
    message_type: str = "text"
    metadata: dict[str, Any] = Field(default_factory=dict)


class LinkPreview(BaseModel):
    url: str
    title: str | None = None
    description: str | None = None
    h1: str | None = None
    text_preview: str | None = None
    source: str = "local"

    # Legacy link-preview fields kept for old saved demo state; not used in the OpenAI build.
    page_type: str | None = None
    symbol: str | None = None
    exchange: str | None = None
    price: str | None = None
    currency: str | None = None
    change: str | None = None
    percent_change: str | None = None
    key_lines: list[str] = Field(default_factory=list)


class WatchRequest(BaseModel):
    url: HttpUrl
    label: str | None = None


class Watch(BaseModel):
    watch_id: str
    room_code: str
    url: str
    label: str | None = None
    last_hash: str | None = None
    last_preview: LinkPreview | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
