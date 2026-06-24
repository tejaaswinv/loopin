from __future__ import annotations

import asyncio
import time
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from .adapters.openai_assistant import openai_assistant
from .adapters.telegram import telegram_adapter
from .adapters.whatsapp import whatsapp_adapter
from .config import get_settings
from .connection_manager import manager
from .media_utils import MEDIA_DIR, cache_remote_media, is_twilio_whatsapp_supported
from .schemas import (
    AuthorizeHandleRequest,
    ConnectGroupRequest,
    CreateBridgeRequest,
    CreateRoomRequest,
    CreateUserRequest,
    IncomingMessage,
    Message,
    Platform,
    RelayEnvelope,
)
from .storage import store

settings = get_settings()
app = FastAPI(title=settings.app_name, version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

MEDIA_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory="backend/static"), name="static")
app.mount("/media", StaticFiles(directory=str(MEDIA_DIR)), name="media")

# Tiny in-memory diagnostics for hackathon debugging.
# Stores only sanitized routing metadata, not secrets.
telegram_debug_events: list[dict] = []
relay_debug_events: list[dict] = []

def remember_telegram_event(event: dict) -> None:
    telegram_debug_events.append(event)
    del telegram_debug_events[:-20]

def remember_relay_event(event: dict) -> None:
    relay_debug_events.append({"at": round(time.time(), 3), **event})
    del relay_debug_events[:-40]


def platform_value(platform: Platform | str) -> str:
    return platform.value if isinstance(platform, Platform) else str(platform).replace("Platform.", "")


def source_label_for(room_code: str, payload: IncomingMessage) -> str:
    metadata = payload.metadata or {}
    explicit = metadata.get("source_group_label") or metadata.get("telegram_chat_title") or metadata.get("whatsapp_label")
    if explicit:
        return str(explicit)
    group_id = metadata.get("source_group_id") or metadata.get("telegram_chat_id")
    label = store.get_group_label(room_code, payload.source_platform, str(group_id) if group_id else None)
    if label:
        return label
    value = platform_value(payload.source_platform)
    return {
        "telegram": "Telegram",
        "whatsapp": "WhatsApp",
        "web": "LoopIn Console",
        "loopin": "LoopIn",
        "openai": "LoopIn AI",
    }.get(value, value.title())


def telegram_chat_label(chat: dict) -> str:
    return str(chat.get("title") or chat.get("username") or "Telegram Chat")


def twiml_message(text: str | None = None) -> Response:
    if text:
        escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return Response(f"<Response><Message>{escaped}</Message></Response>", media_type="application/xml")
    return Response("<Response></Response>", media_type="application/xml")


def media_content_label(message_type: str, content_type: str | None = None) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    if message_type == "sticker":
        return "[Sticker]"
    if ct.startswith("image/"):
        return "[Photo]"
    if ct.startswith("video/"):
        return "[Video]"
    if ct.startswith("audio/"):
        return "[Audio]"
    if ct == "application/pdf":
        return "[PDF document]"
    return f"[Media{f': {ct}' if ct else ''}]"


def classify_message_type(content_type: str | None, fallback: str = "media") -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct.startswith("image/"):
        return "photo"
    if ct.startswith("video/"):
        return "video"
    if ct.startswith("audio/"):
        return "audio"
    return fallback


async def telegram_media_payload(message: dict) -> dict | None:
    """Normalize Telegram media into LoopIn metadata.

    Telegram gives bots short-lived file IDs, not a directly reusable permanent
    URL. We call getFile, download the object once, and expose a temporary
    public /media URL through the user's ngrok/Cloudflare tunnel.
    """
    file_id = None
    content_type = None
    filename_hint = None
    message_type = "media"
    display = None

    if message.get("photo"):
        photo = message["photo"][-1]
        file_id = photo.get("file_id")
        content_type = "image/jpeg"
        filename_hint = "telegram-photo.jpg"
        message_type = "photo"
        display = "[Photo]"
    elif message.get("video"):
        video = message["video"]
        file_id = video.get("file_id")
        content_type = video.get("mime_type") or "video/mp4"
        filename_hint = video.get("file_name") or "telegram-video.mp4"
        message_type = "video"
        display = "[Video]"
    elif message.get("animation"):
        animation = message["animation"]
        file_id = animation.get("file_id")
        content_type = animation.get("mime_type") or "video/mp4"
        filename_hint = animation.get("file_name") or "telegram-animation.mp4"
        message_type = "video"
        display = "[Animation]"
    elif message.get("document"):
        document = message["document"]
        file_id = document.get("file_id")
        content_type = document.get("mime_type") or "application/octet-stream"
        filename_hint = document.get("file_name") or "telegram-document"
        message_type = classify_message_type(content_type, fallback="document")
        display = media_content_label(message_type, content_type)
    elif message.get("audio"):
        audio = message["audio"]
        file_id = audio.get("file_id")
        content_type = audio.get("mime_type") or "audio/mpeg"
        filename_hint = audio.get("file_name") or "telegram-audio"
        message_type = "audio"
        display = "[Audio]"
    elif message.get("voice"):
        voice = message["voice"]
        file_id = voice.get("file_id")
        content_type = voice.get("mime_type") or "audio/ogg"
        filename_hint = "telegram-voice.ogg"
        message_type = "audio"
        display = "[Voice note]"
    elif message.get("sticker"):
        sticker = message["sticker"]
        file_id = sticker.get("file_id")
        emoji = sticker.get("emoji") or ""
        if sticker.get("is_animated"):
            content_type = "application/x-tgsticker"
            filename_hint = "telegram-sticker.tgs"
        elif sticker.get("is_video"):
            content_type = "video/webm"
            filename_hint = "telegram-sticker.webm"
        else:
            content_type = "image/webp"
            filename_hint = "telegram-sticker.webp"
        message_type = "sticker"
        display = f"[Sticker {emoji}]".strip()

    if not file_id:
        return None

    file_info = await telegram_adapter.get_file_download_url(file_id)
    if not file_info.get("ok"):
        return {
            "message_type": message_type,
            "content_type": content_type,
            "display": display or media_content_label(message_type, content_type),
            "media_error": "telegram_get_file_failed",
            "telegram_file_id": file_id,
        }

    cached = await cache_remote_media(
        file_info["file_url"],
        content_type=content_type,
        filename_hint=filename_hint or file_info.get("file_path"),
    )
    return {
        **cached,
        "message_type": message_type,
        "content_type": cached.get("content_type") or content_type,
        "display": display or media_content_label(message_type, content_type),
        "telegram_file_id": file_id,
        "telegram_file_path": file_info.get("file_path"),
        "twilio_whatsapp_supported": is_twilio_whatsapp_supported(cached.get("content_type") or content_type),
    }


async def twilio_media_payload(form: dict) -> dict | None:
    try:
        count = int(form.get("NumMedia") or "0")
    except ValueError:
        count = 0
    if count <= 0:
        return None

    media_url = form.get("MediaUrl0")
    content_type = form.get("MediaContentType0") or "application/octet-stream"
    if not media_url:
        return None

    auth = None
    if settings.twilio_account_sid and settings.twilio_auth_token:
        auth = (settings.twilio_account_sid, settings.twilio_auth_token)

    cached = await cache_remote_media(media_url, content_type=content_type, auth=auth)
    message_type = classify_message_type(cached.get("content_type") or content_type)
    return {
        **cached,
        "message_type": message_type,
        "content_type": cached.get("content_type") or content_type,
        "display": media_content_label(message_type, cached.get("content_type") or content_type),
        "twilio_media_url": media_url,
        "twilio_media_count": count,
    }


@app.get("/")
async def index() -> FileResponse:
    return FileResponse("backend/static/index.html")


@app.get("/health")
async def health() -> dict[str, str | bool]:
    return {
        "status": "ok",
        "app": settings.app_name,
        "product_model": "authorized-handles-and-group-bridges",
        "telegram_enabled": telegram_adapter.enabled,
        "ai_enabled": openai_assistant.enabled,
        "ai_provider": openai_assistant.provider,
        "whatsapp_enabled": whatsapp_adapter.enabled,
    }


@app.get("/api/demo/status")
async def demo_status():
    """Small status object for the hackathon console.

    This exists because the real demo has many moving parts: backend, tunnel,
    Telegram webhook, bridge code, and connected groups. The UI uses this to
    show what is ready and what still needs action.
    """
    bridges = store.list_rooms()
    return {
        "backend": "running",
        "public_base_url": settings.public_base_url,
        "telegram_token_loaded": telegram_adapter.enabled,
        "ai_enabled": openai_assistant.enabled,
        "ai_provider": openai_assistant.provider,
        "whatsapp_enabled": whatsapp_adapter.enabled,
        "whatsapp_to_loaded": bool(settings.whatsapp_to),
        "whatsapp_to_list_loaded": bool(settings.whatsapp_to_list),
        "default_whatsapp_bridge_code": store.default_whatsapp_bridge_code,
        "whatsapp_participants": {
            bridge.room_code: store.get_whatsapp_participants(bridge.room_code)
            for bridge in bridges
        },
        "stable_whatsapp_webhook_url": f"{settings.public_base_url.rstrip('/')}/whatsapp/twilio-webhook" if settings.public_base_url else "/whatsapp/twilio-webhook",
        "stable_whatsapp_status_callback_url": f"{settings.public_base_url.rstrip('/')}/whatsapp/status-callback" if settings.public_base_url else "/whatsapp/status-callback",
        "recent_relay_events": relay_debug_events[-12:],
        "smooth_mode": "webhooks_ack_fast_outbound_delivery_runs_in_background",
        "bridge_count": len(bridges),
        "bridges": [bridge.model_dump(mode="json") for bridge in bridges],
    }


@app.get("/api/demo/relay-events")
async def demo_relay_events():
    return {"events": relay_debug_events[-40:]}


@app.post("/api/demo/setup")
async def demo_setup(payload: dict | None = None):
    """One-click setup for the live demo.

    It creates everything beginners kept doing manually: a user, authorized
    Telegram/WhatsApp handles, one LoopIn Bridge, and a demo WhatsApp group
    connection. Telegram still needs the bot to be invited to the native group
    and connected using /loopin connect CODE.
    """
    payload = payload or {}
    display_name = str(payload.get("display_name") or "Teja")
    bridge_name = str(payload.get("bridge_name") or "PyCon Hackathon Bridge")

    user = store.create_user(display_name)
    telegram_handle = store.add_handle(user.user_id, Platform.telegram, f"Telegram handle for {display_name}")
    whatsapp_handle = store.add_handle(user.user_id, Platform.whatsapp, f"WhatsApp handle for {display_name}")
    bridge = store.create_room(bridge_name, owner_user_id=user.user_id)
    whatsapp_connection = store.connect_group(
        bridge.room_code,
        Platform.whatsapp,
        "LoopIn WhatsApp Relay Group",
        external_group_id="twilio-whatsapp-relay",
        invite_link="https://chat.whatsapp.com/demo-invite-link",
        via_handle_id=whatsapp_handle.handle_id,
    )
    store.set_default_whatsapp_bridge(bridge.room_code)
    if settings.whatsapp_to:
        store.bind_whatsapp_sender(settings.whatsapp_to, bridge.room_code, "Configured WhatsApp demo user")
    if settings.whatsapp_to_list:
        for number in settings.whatsapp_to_list.split(","):
            if number.strip():
                store.bind_whatsapp_sender(number.strip(), bridge.room_code, f"WhatsApp participant {number.strip()}")

    await route_message(
        bridge.room_code,
        IncomingMessage(
            sender_name="LoopIn",
            source_platform=Platform.loopin,
            content=(
                "Demo bridge is ready. Add your Telegram bot to a Telegram group, "
                f"then send: /loopin connect {bridge.room_code}"
            ),
            metadata={"demo_setup": True},
        ),
        enrich_links=False,
    )

    return {
        "user": user.model_dump(mode="json"),
        "telegram_handle": telegram_handle.model_dump(mode="json"),
        "whatsapp_handle": whatsapp_handle.model_dump(mode="json"),
        "bridge": bridge.model_dump(mode="json"),
        "whatsapp_connection": whatsapp_connection.model_dump(mode="json"),
        "telegram_command": f"/loopin connect {bridge.room_code}",
        "next_steps": [
            "Click Set Telegram webhook in this console.",
            "Add your bot to a Telegram group.",
            f"Send /loopin connect {bridge.room_code} inside that Telegram group.",
            "Send a normal Telegram message and watch it appear in the LoopIn console.",
            "Click Simulate WhatsApp message to show the reverse adapter flow.",
        ],
    }


@app.post("/api/demo/{bridge_code}/simulate-whatsapp")
async def simulate_whatsapp_message(bridge_code: str):
    if not store.get_room(bridge_code):
        raise HTTPException(status_code=404, detail="Bridge not found")
    return await whatsapp_demo_webhook(
        {
            "bridge_code": bridge_code.upper(),
            "group_id": "demo-whatsapp-group",
            "sender_name": "WhatsApp Demo User",
            "content": "Hello from simulated WhatsApp. LoopIn would relay this to Telegram through the bridge.",
        }
    )



@app.post("/api/rooms")
async def create_room(payload: CreateRoomRequest):
    return store.create_room(payload.name)


@app.get("/api/rooms")
async def list_rooms():
    return store.list_rooms()


@app.post("/api/bridges")
async def create_bridge(payload: CreateBridgeRequest):
    """Create a LoopIn Bridge.

    A Bridge is the protocol-level shared conversation that connects native
    platform groups. It is not meant to replace WhatsApp/Telegram with a web
    chat room; the web UI is only a developer console for the demo.
    """
    if payload.owner_user_id and not store.get_user(payload.owner_user_id):
        raise HTTPException(status_code=404, detail="Owner user not found")
    bridge = store.create_room(payload.name, owner_user_id=payload.owner_user_id)
    store.set_default_whatsapp_bridge(bridge.room_code)
    return bridge


@app.post("/api/users")
async def create_user(payload: CreateUserRequest):
    return store.create_user(payload.display_name)


@app.post("/api/users/{user_id}/handles")
async def authorize_handle(user_id: str, payload: AuthorizeHandleRequest):
    """Register an authorized social/communication handle for a user.

    In production, this endpoint is where OAuth, QR pairing, or platform-specific
    authorization would finish. The hackathon MVP stores a demo authorization
    record so we can show the protocol cleanly.
    """
    if not store.get_user(user_id):
        raise HTTPException(status_code=404, detail="User not found")
    return store.add_handle(user_id, payload.platform, payload.handle_label, payload.external_user_id)


@app.get("/api/users/{user_id}/handles")
async def list_user_handles(user_id: str):
    if not store.get_user(user_id):
        raise HTTPException(status_code=404, detail="User not found")
    return store.get_handles_for_user(user_id)


@app.post("/api/bridges/{bridge_code}/connect-group")
async def connect_group_to_bridge(bridge_code: str, payload: ConnectGroupRequest):
    """Connect a native platform group to a LoopIn Bridge.

    Telegram can be made live through the bot webhook. WhatsApp/WeChat are
    registered as demo connections unless an approved official API adapter is
    supplied.
    """
    if not store.get_room(bridge_code):
        raise HTTPException(status_code=404, detail="Bridge not found")
    if payload.via_handle_id and not store.get_handle(payload.via_handle_id):
        raise HTTPException(status_code=404, detail="Authorized handle not found")
    connection = store.connect_group(
        bridge_code,
        payload.platform,
        payload.group_label,
        external_group_id=payload.external_group_id,
        invite_link=payload.invite_link,
        via_handle_id=payload.via_handle_id,
    )
    await route_message(
        bridge_code,
        IncomingMessage(
            sender_name="LoopIn",
            source_platform=Platform.loopin,
            content=(
                f"{payload.platform.value.title()} group registered as '{payload.group_label}'. "
                f"Status: {connection.connection_status}."
            ),
            metadata={"connection": connection.model_dump(mode="json")},
        ),
        enrich_links=False,
    )
    return connection


@app.get("/api/bridges/{bridge_code}/connections")
async def list_bridge_connections(bridge_code: str):
    if not store.get_room(bridge_code):
        raise HTTPException(status_code=404, detail="Bridge not found")
    return store.get_connections_for_bridge(bridge_code)


@app.get("/api/rooms/{room_code}")
async def get_room(room_code: str):
    room = store.get_room(room_code)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found")
    return room


@app.get("/api/rooms/{room_code}/messages")
async def get_messages(room_code: str, limit: int = 50):
    if not store.get_room(room_code):
        raise HTTPException(status_code=404, detail="Room not found")
    return store.get_messages(room_code, limit=limit)


@app.post("/api/rooms/{room_code}/messages")
async def post_message(room_code: str, payload: IncomingMessage):
    return await route_message(room_code, payload)



@app.get("/ai/status")
@app.get("/openai/status")
async def openai_status():
    return {
        "enabled": openai_assistant.enabled,
        "provider": openai_assistant.provider,
        "api_key_loaded": bool(openai_assistant.api_key),
        "base_url": openai_assistant.base_url if openai_assistant.provider != "mock" else "local",
        "model": openai_assistant.model,
        "context_messages": settings.ai_context_messages,
        "commands": ["/loopin summarize", "/loopin actionitems", "/loopin catchup", "/loopin translate Tamil"],
    }


@app.post("/api/bridges/{bridge_code}/ai/{mode}")
async def bridge_ai_command(bridge_code: str, mode: str, payload: dict | None = None):
    return await run_bridge_ai(bridge_code, mode, payload or {}, source_platform=Platform.web)


@app.post("/api/protocol/relay")
async def protocol_relay(envelope: RelayEnvelope):
    """Adapter-facing LoopIn Protocol endpoint.

    Platform adapters convert native events into this envelope. The core stores
    the message once, then relays it to every other authorized platform group
    connected to the Bridge.
    """
    if not store.get_room(envelope.bridge_code):
        raise HTTPException(status_code=404, detail="Bridge not found")
    return await route_message(
        envelope.bridge_code,
        IncomingMessage(
            sender_name=envelope.sender_name,
            source_platform=envelope.source_platform,
            content=envelope.content,
            message_type=envelope.message_type,
            metadata={
                **envelope.metadata,
                "source_group_id": envelope.source_group_id,
                "source_user_handle": envelope.source_user_handle,
                "loopin_protocol": "v0.1",
            },
        ),
    )


async def run_bridge_ai(
    bridge_code: str,
    mode: str,
    payload: dict | None = None,
    *,
    source_platform: Platform = Platform.web,
) -> dict:
    """Run an OpenAI bridge command and relay the result back into all platforms."""
    payload = payload or {}
    bridge_code = bridge_code.upper()
    if not store.get_room(bridge_code):
        raise HTTPException(status_code=404, detail="Bridge not found")

    action = mode.lower().strip()
    aliases = {
        "summary": "summarize",
        "summarise": "summarize",
        "actions": "actionitems",
        "action_items": "actionitems",
        "todo": "actionitems",
        "todos": "actionitems",
        "translate": "translate",
        "catch-up": "catchup",
    }
    action = aliases.get(action, action)
    if action not in {"summarize", "actionitems", "catchup", "translate"}:
        raise HTTPException(status_code=400, detail="Supported AI modes: summarize, actionitems, catchup, translate")

    language = str(payload.get("language") or "").strip() or None
    messages = store.get_messages(bridge_code, limit=settings.ai_context_messages)
    result = await openai_assistant.run(action, messages, language=language)
    label = {
        "summarize": "Summary",
        "actionitems": "Action items",
        "catchup": "Catch-up",
        "translate": f"Translation{f' to {language}' if language else ''}",
    }[action]

    text = f"[{label} via {result.source}]\n{result.text}"
    message = await route_message(
        bridge_code,
        IncomingMessage(
            sender_name="LoopIn AI",
            source_platform=Platform.openai,
            content=text,
            metadata={"ai_mode": action, "ai_source": result.source, "ok": result.ok, "requested_from": source_platform.value},
        ),
        enrich_links=False,
    )
    return {"ok": result.ok, "source": result.source, "message": message.model_dump(mode="json")}


@app.post("/whatsapp/default-bridge/{bridge_code}")
async def set_whatsapp_default_bridge(bridge_code: str):
    bridge_code = bridge_code.upper()
    if not store.get_room(bridge_code):
        raise HTTPException(status_code=404, detail="Bridge not found")
    store.set_default_whatsapp_bridge(bridge_code)
    return {
        "ok": True,
        "bridge_code": bridge_code,
        "stable_incoming_webhook": f"{settings.public_base_url.rstrip('/')}/whatsapp/twilio-webhook",
        "status_callback_url": f"{settings.public_base_url.rstrip('/')}/whatsapp/status-callback",
    }


@app.post("/whatsapp/twilio-webhook")
async def whatsapp_twilio_webhook_default(request: Request):
    return await handle_twilio_whatsapp_request(request, bridge_code=None)


@app.post("/whatsapp/twilio-webhook/{bridge_code}")
async def whatsapp_twilio_webhook(bridge_code: str, request: Request):
    return await handle_twilio_whatsapp_request(request, bridge_code=bridge_code.upper())


@app.post("/whatsapp/status-callback")
async def whatsapp_status_callback(request: Request):
    # Twilio delivery receipts land here. LoopIn currently acknowledges them for demo clarity.
    return {"ok": True}


async def handle_twilio_whatsapp_request(request: Request, bridge_code: str | None = None):
    """Real inbound WhatsApp webhook for the Twilio Sandbox demo.

    Recommended Sandbox config: set WHEN A MESSAGE COMES IN once to
    https://your-public-url/whatsapp/twilio-webhook. LoopIn then routes using
    the active bridge or a WhatsApp `/loopin connect CODE` command.
    """
    raw = (await request.body()).decode("utf-8", errors="ignore")
    from urllib.parse import parse_qs

    form = {key: values[0] if values else "" for key, values in parse_qs(raw).items()}
    body = form.get("Body", "").strip()
    from_number = form.get("From") or "whatsapp:unknown"
    profile_name = form.get("ProfileName") or form.get("WaId") or "WhatsApp User"
    media = await twilio_media_payload(form)

    if body.startswith("/loopin connect") or body.startswith("/loopin join"):
        parts = body.split()
        if len(parts) >= 3:
            requested = parts[2].upper()
            if not store.get_room(requested):
                return twiml_message(f"LoopIn Bridge {requested} not found. Create/open a bridge in the console first.")
            store.bind_whatsapp_sender(from_number, requested, profile_name)
            store.upsert_group_connection_label(requested, Platform.whatsapp, "twilio-whatsapp-relay", "LoopIn WhatsApp Relay Group")
            await route_message(
                requested,
                IncomingMessage(
                    sender_name="LoopIn",
                    source_platform=Platform.loopin,
                    content=f"{profile_name} joined the LoopIn WhatsApp relay group for Bridge {requested}.",
                    metadata={"source_group_label": "LoopIn WhatsApp Relay Group", "twilio_from": from_number},
                ),
                enrich_links=False,
            )
            return twiml_message(f"Connected to LoopIn Bridge {requested}. Other WhatsApp users can join by sending /loopin join {requested}.")

    resolved_bridge = (bridge_code or store.get_room_for_whatsapp_sender(from_number) or "").upper()
    if not resolved_bridge or not store.get_room(resolved_bridge):
        return twiml_message("LoopIn is not connected yet. In this WhatsApp sandbox, send: /loopin connect BRIDGECODE")

    store.bind_whatsapp_sender(from_number, resolved_bridge, profile_name)
    store.upsert_group_connection_label(resolved_bridge, Platform.whatsapp, "twilio-whatsapp-relay", "LoopIn WhatsApp Relay Group")

    if body and body.startswith("/loopin"):
        await handle_whatsapp_command(resolved_bridge, body, profile_name, from_number)
    elif body or media:
        metadata = {
            "twilio_from": from_number,
            "source_group_id": "twilio-whatsapp-relay",
            "source_group_label": "LoopIn WhatsApp Relay Group",
        }
        message_type = "text"
        content = body
        if media:
            metadata.update({"media": media, **media})
            message_type = media.get("message_type") or "media"
            content = (body or media.get("display") or media_content_label(message_type, media.get("content_type"))).strip()
        await route_message(
            resolved_bridge,
            IncomingMessage(
                sender_name=profile_name,
                source_platform=Platform.whatsapp,
                content=content,
                message_type=message_type,
                metadata=metadata,
            ),
        )

    return twiml_message()



@app.post("/whatsapp/test-send/{bridge_code}")
async def whatsapp_test_send(bridge_code: str):
    """Send a direct test message to all WhatsApp participants for this bridge.

    Use this when Telegram appears in the web monitor but does not reach
    WhatsApp. If this fails, the problem is Twilio outbound credentials,
    sandbox membership, or participants on the wrong bridge.
    """
    bridge_code = bridge_code.upper()
    if not store.get_room(bridge_code):
        raise HTTPException(status_code=404, detail="Bridge not found")
    recipients = whatsapp_adapter.room_recipients(bridge_code)
    result = await whatsapp_adapter.send_room_message(
        bridge_code,
        f"LoopIn WhatsApp outbound test for Bridge {bridge_code}. If you see this, Telegram → WhatsApp delivery can work.",
    )
    safe = summarize_delivery_result(result)
    remember_relay_event({
        "phase": "whatsapp_test",
        "bridge_code": bridge_code,
        "whatsapp_ok": bool(result.get("ok")) if isinstance(result, dict) else False,
        "whatsapp_count": result.get("count") if isinstance(result, dict) else None,
        "whatsapp_result": safe,
    })
    return {
        "bridge_code": bridge_code,
        "participant_count": len(recipients),
        "participants_masked": [mask_phone(r) for r in recipients],
        "result": safe,
    }

@app.get("/whatsapp/status")
async def whatsapp_status():
    return {
        "enabled": whatsapp_adapter.enabled,
        "twilio_account_sid_loaded": bool(settings.twilio_account_sid),
        "twilio_auth_token_loaded": bool(settings.twilio_auth_token),
        "twilio_whatsapp_from": settings.twilio_whatsapp_from,
        "whatsapp_to_loaded": bool(settings.whatsapp_to),
        "whatsapp_to_list_loaded": bool(settings.whatsapp_to_list),
        "default_whatsapp_bridge_code": store.default_whatsapp_bridge_code,
        "participants_by_bridge": {
            bridge.room_code: store.get_whatsapp_participants(bridge.room_code)
            for bridge in store.list_rooms()
        },
        "stable_webhook_url": f"{settings.public_base_url.rstrip('/')}/whatsapp/twilio-webhook",
        "bridge_specific_webhook_pattern": f"{settings.public_base_url.rstrip('/')}/whatsapp/twilio-webhook/BRIDGECODE",
        "status_callback_url": f"{settings.public_base_url.rstrip('/')}/whatsapp/status-callback",
    }


@app.get("/whatsapp/participants/{bridge_code}")
async def whatsapp_participants(bridge_code: str):
    bridge_code = bridge_code.upper()
    if not store.get_room(bridge_code):
        raise HTTPException(status_code=404, detail="Bridge not found")
    participants = store.get_whatsapp_participants(bridge_code)
    return {
        "bridge_code": bridge_code,
        "count": len(participants),
        "participants": [
            {"number": number, "label": label}
            for number, label in participants.items()
        ],
        "join_command": f"/loopin join {bridge_code}",
    }


@app.post("/whatsapp/demo-webhook")
async def whatsapp_demo_webhook(payload: dict):
    """Simulated WhatsApp adapter webhook for the hackathon demo.

    This does not scrape WhatsApp or join a real group. It shows how an approved
    WhatsApp adapter would send a normalized event into LoopIn after it receives
    a group message through an official/compliant channel.
    """
    group_id = str(payload.get("group_id") or "")
    bridge_code = payload.get("bridge_code") or store.get_bridge_for_platform_group(Platform.whatsapp, group_id)
    if not bridge_code or not store.get_room(str(bridge_code)):
        raise HTTPException(status_code=404, detail="No Bridge connected for this WhatsApp group")
    return await route_message(
        str(bridge_code),
        IncomingMessage(
            sender_name=str(payload.get("sender_name") or "WhatsApp User"),
            source_platform=Platform.whatsapp,
            content=str(payload.get("content") or ""),
            metadata={"source_group_id": group_id, "simulated_adapter": True},
        ),
    )


async def handle_whatsapp_command(bridge_code: str, text: str, sender_name: str, from_number: str):
    parts = text.strip().split()
    action = parts[1].lower() if len(parts) >= 2 else "help"
    if action in {"summarize", "summary", "summarise", "actionitems", "actions", "action_items", "catchup", "catch-up", "translate"}:
        language = " ".join(parts[2:]).strip() if action == "translate" else None
        return await run_bridge_ai(
            bridge_code,
            action,
            {"language": language},
            source_platform=Platform.whatsapp,
        )
    if action == "status":
        participants = store.get_whatsapp_participants(bridge_code)
        await route_message(
            bridge_code,
            IncomingMessage(
                sender_name="LoopIn",
                source_platform=Platform.loopin,
                content=f"WhatsApp is connected to LoopIn Bridge {bridge_code}. WhatsApp relay participants: {len(participants)}.",
                metadata={"twilio_from": from_number, "command": "status"},
            ),
            enrich_links=False,
        )
        return {"ok": True, "connected": True}
    if action in {"participants", "members"}:
        participants = store.get_whatsapp_participants(bridge_code)
        body = "WhatsApp relay participants:\n" + (
            "\n".join(f"- {label} ({number})" for number, label in participants.items())
            if participants else
            "No WhatsApp participants yet."
        )
        await route_message(
            bridge_code,
            IncomingMessage(
                sender_name="LoopIn",
                source_platform=Platform.loopin,
                content=body,
                metadata={"twilio_from": from_number, "command": "participants"},
            ),
            enrich_links=False,
        )
        return {"ok": True, "participants": len(participants)}
    if action in {"leave", "disconnect"}:
        store.remove_whatsapp_participant(from_number, bridge_code)
        await route_message(
            bridge_code,
            IncomingMessage(
                sender_name="LoopIn",
                source_platform=Platform.loopin,
                content=f"{sender_name} left the LoopIn WhatsApp relay group.",
                metadata={"twilio_from": from_number, "command": "leave"},
            ),
            enrich_links=False,
        )
        return {"ok": True, "left": True}
    await route_message(
        bridge_code,
        IncomingMessage(
            sender_name="LoopIn",
            source_platform=Platform.loopin,
            content=(
                "LoopIn WhatsApp commands:\n"
                "/loopin join BRIDGECODE - join a bridge relay group\n"
                "/loopin participants - list WhatsApp relay participants\n"
                "/loopin summarize\n"
                "/loopin actionitems\n"
                "/loopin catchup\n"
                "/loopin translate Tamil"
            ),
            metadata={"twilio_from": from_number, "command": "help"},
        ),
        enrich_links=False,
    )
    return {"ok": True, "help": "Usage sent"}


@app.post("/telegram/set-webhook")
async def set_telegram_webhook():
    return await telegram_adapter.set_webhook()


@app.get("/telegram/webhook-info")
async def get_telegram_webhook_info():
    return await telegram_adapter.get_webhook_info()


@app.get("/telegram/debug")
async def telegram_debug():
    """Debug why Telegram is not relaying.

    Check whether Telegram has delivered updates, which chats are bound to
    bridges, and whether the current webhook is configured with all update
    types needed for groups and channels.
    """
    return {
        "webhook_info": await telegram_adapter.get_webhook_info(),
        "connected_chats_by_bridge": {
            bridge.room_code: sorted(store.get_telegram_chats_for_room(bridge.room_code))
            for bridge in store.list_rooms()
        },
        "telegram_chat_to_bridge": dict(store.telegram_chat_to_room),
        "recent_telegram_events": telegram_debug_events,
        "hint": (
            "If /loopin status works but normal messages do not appear here, turn BotFather Group Privacy off "
            "or make the bot an admin if this is a Telegram channel."
        ),
    }


@app.post("/telegram/debug-simulate/{bridge_code}")
async def telegram_debug_simulate(bridge_code: str, payload: dict | None = None):
    """Simulate an inbound Telegram message to test LoopIn Core -> web -> WhatsApp.

    If this appears on the web monitor and WhatsApp, the relay pipeline is fine
    and the real issue is Telegram delivery/privacy/admin/webhook.
    """
    payload = payload or {}
    return await route_message(
        bridge_code.upper(),
        IncomingMessage(
            sender_name=str(payload.get("sender_name") or "Telegram Debug"),
            source_platform=Platform.telegram,
            content=str(payload.get("content") or "Debug Telegram message from LoopIn backend"),
            metadata={"telegram_chat_id": "debug-simulated-chat", "debug_simulated": True},
        ),
    )


@app.post("/telegram/webhook/{secret}")
async def telegram_webhook(secret: str, request: Request):
    if secret != settings.loopin_webhook_secret:
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    update = await request.json()

    raw_message = (
        update.get("message")
        or update.get("edited_message")
        or update.get("channel_post")
        or update.get("edited_channel_post")
        or {}
    )
    raw_chat = raw_message.get("chat", {}) if isinstance(raw_message, dict) else {}
    remember_telegram_event(
        {
            "update_id": update.get("update_id"),
            "has_message": bool(update.get("message")),
            "has_channel_post": bool(update.get("channel_post")),
            "chat_id": str(raw_chat.get("id")) if raw_chat.get("id") is not None else None,
            "chat_type": raw_chat.get("type"),
            "chat_title": raw_chat.get("title") or raw_chat.get("username"),
            "text_preview": str(raw_message.get("text") or raw_message.get("caption") or "")[:80] if isinstance(raw_message, dict) else "",
        }
    )

    # Telegram sends normal group/private messages under `message`, but channel
    # posts use `channel_post`. Supporting both makes the demo work whether the
    # bot is added to a Telegram group or a Telegram channel.
    message = (
        update.get("message")
        or update.get("edited_message")
        or update.get("channel_post")
        or update.get("edited_channel_post")
    )
    if not message:
        return {"ok": True, "ignored": "No message/channel_post payload"}

    chat = message.get("chat", {})
    chat_id = str(chat.get("id"))
    sender_obj = message.get("from", {}) or {}
    sender_chat = message.get("sender_chat", {}) or {}
    sender_name = (
        sender_obj.get("first_name")
        or sender_obj.get("username")
        or sender_chat.get("title")
        or chat.get("title")
        or "Telegram User"
    )
    text = message.get("text") or message.get("caption")

    if message.get("new_chat_members"):
        await telegram_adapter.send_text(
            chat_id,
            "LoopIn bot added ✅ Open the LoopIn console, click Start clean demo, then send /loopin connect BRIDGECODE here.",
        )
        return {"ok": True, "handled": "bot_invited"}

    media = await telegram_media_payload(message)

    if not text and not media:
        return {"ok": True, "ignored": "Unsupported Telegram update type"}

    if text and text.startswith("/loopin"):
        return await handle_telegram_command(chat_id, text, chat)

    room_code = store.get_room_for_telegram_chat(chat_id)
    if not room_code:
        await telegram_adapter.send_text(chat_id, "This chat is not connected. Use /loopin connect ROOMCODE")
        return {"ok": True, "ignored": "Unbound Telegram chat"}

    metadata = {
        "telegram_chat_id": chat_id,
        "source_group_id": chat_id,
        "source_group_label": telegram_chat_label(chat),
        "telegram_chat_title": telegram_chat_label(chat),
    }
    message_type = "text"
    content = text or ""
    if media:
        metadata.update({"media": media, **media})
        message_type = media.get("message_type") or "media"
        content = (text or media.get("display") or media_content_label(message_type, media.get("content_type"))).strip()

    await route_message(
        room_code,
        IncomingMessage(
            sender_name=sender_name,
            source_platform=Platform.telegram,
            content=content,
            message_type=message_type,
            metadata=metadata,
        ),
    )
    return {"ok": True}


async def handle_telegram_command(chat_id: str, text: str, chat: dict | None = None):
    parts = text.strip().split()
    action = parts[1].lower() if len(parts) >= 2 else "help"
    chat_label = telegram_chat_label(chat or {})

    if action == "create":
        room = store.create_room("Telegram-created LoopIn Bridge")
        store.bind_telegram_chat(chat_id, room.room_code)
        store.upsert_group_connection_label(room.room_code, Platform.telegram, chat_id, chat_label)
        await telegram_adapter.send_text(
            chat_id,
            f"✅ Created and connected a new LoopIn Bridge. Code: {room.room_code}\nOpen the console and enter this code to watch the relay.",
        )
        return {"ok": True, "room_code": room.room_code, "created_from_telegram": True}

    if action == "status":
        room_code = store.get_room_for_telegram_chat(chat_id)
        if not room_code:
            await telegram_adapter.send_text(chat_id, "This Telegram group is not connected yet. Use /loopin connect BRIDGECODE or /loopin create")
            return {"ok": True, "connected": False}
        room = store.get_room(room_code)
        await telegram_adapter.send_text(chat_id, f"Connected to LoopIn Bridge: {room.name} ({room_code})")
        return {"ok": True, "connected": True, "room_code": room_code}

    if action in {"summarize", "summary", "summarise", "actionitems", "actions", "action_items", "catchup", "catch-up", "translate"}:
        room_code = store.get_room_for_telegram_chat(chat_id)
        if not room_code:
            await telegram_adapter.send_text(chat_id, "This Telegram group is not connected yet. Use /loopin connect BRIDGECODE first.")
            return {"ok": True, "connected": False}
        language = " ".join(parts[2:]).strip() if action == "translate" else None
        return await run_bridge_ai(room_code, action, {"language": language}, source_platform=Platform.telegram)

    if action == "connect":
        if len(parts) >= 3:
            room_code = parts[2].upper()
        else:
            bridges = store.list_rooms()
            if len(bridges) == 1:
                room_code = bridges[0].room_code
            else:
                existing = ", ".join(b.room_code for b in bridges) or "none"
                await telegram_adapter.send_text(
                    chat_id,
                    f"Usage: /loopin connect BRIDGECODE\nExisting bridge codes: {existing}\nOr use /loopin create to make one from Telegram.",
                )
                return {"ok": True, "help": "Bridge code required"}

        room = store.get_room(room_code)
        if not room:
            existing = ", ".join(b.room_code for b in store.list_rooms()) or "none"
            await telegram_adapter.send_text(
                chat_id,
                f"Bridge {room_code} not found. Existing bridge codes: {existing}\nOpen the console and click Start clean demo, or send /loopin create here.",
            )
            return {"ok": False, "detail": "Room not found"}
        store.bind_telegram_chat(chat_id, room_code)
        store.upsert_group_connection_label(room_code, Platform.telegram, chat_id, chat_label)
        await telegram_adapter.send_text(chat_id, f"✅ Connected this Telegram group to LoopIn Bridge: {room.name} ({room_code})")
        await route_message(
            room_code,
            IncomingMessage(
                sender_name="LoopIn",
                source_platform=Platform.loopin,
                content=f"Telegram group '{chat_label}' connected to this LoopIn Bridge.",
                metadata={"telegram_chat_id": chat_id, "source_group_label": chat_label, "source_group_id": chat_id},
            ),
            enrich_links=False,
            exclude_telegram_chat_id=chat_id,
        )
        return {"ok": True, "room_code": room_code}

    await telegram_adapter.send_text(
        chat_id,
        "LoopIn commands:\n/loopin connect BRIDGECODE - connect this Telegram group\n/loopin status - show current bridge\n/loopin create - create a bridge from Telegram",
    )
    return {"ok": True, "help": "Usage sent"}


@app.websocket("/ws/{room_code}")
async def websocket_endpoint(websocket: WebSocket, room_code: str, name: str = "Web User"):
    room_code = room_code.upper()
    if not store.get_room(room_code):
        await websocket.close(code=1008)
        return

    await manager.connect(room_code, websocket)
    try:
        await websocket.send_json({"type": "history", "messages": [m.model_dump(mode="json") for m in store.get_messages(room_code)]})
        while True:
            content = await websocket.receive_text()
            await route_message(
                room_code,
                IncomingMessage(sender_name=name, source_platform=Platform.web, content=content),
            )
    except WebSocketDisconnect:
        manager.disconnect(room_code, websocket)


async def route_message(
    room_code: str,
    payload: IncomingMessage,
    *,
    enrich_links: bool = True,
    exclude_telegram_chat_id: str | None = None,
) -> Message:
    """Store/broadcast immediately, then relay outward in the background.

    This makes Telegram and Twilio webhooks feel smoother: the platform gets an
    acknowledgement quickly while LoopIn delivers to the other transports
    concurrently.
    """
    room_code = room_code.upper()
    if not store.get_room(room_code):
        raise HTTPException(status_code=404, detail="Room not found")

    source_chat_id = payload.metadata.get("telegram_chat_id") if payload.metadata else None
    if source_chat_id:
        exclude_telegram_chat_id = str(source_chat_id)

    message = Message(
        message_id=str(uuid4()),
        room_code=room_code,
        sender_name=payload.sender_name,
        source_platform=payload.source_platform,
        content=payload.content,
        message_type=payload.message_type,
        metadata=payload.metadata,
    )
    store.add_message(room_code, message)
    await manager.broadcast(room_code, message)

    remember_relay_event({
        "phase": "queued",
        "message_id": message.message_id,
        "bridge_code": room_code,
        "source": platform_value(payload.source_platform),
        "preview": payload.content[:80],
    })
    asyncio.create_task(deliver_message(room_code, payload, message.message_id, exclude_telegram_chat_id=exclude_telegram_chat_id))
    return message


async def deliver_message(
    room_code: str,
    payload: IncomingMessage,
    message_id: str,
    *,
    exclude_telegram_chat_id: str | None = None,
) -> None:
    started = time.perf_counter()
    display_label = source_label_for(room_code, payload)
    metadata = payload.metadata or {}
    media = metadata.get("media") if isinstance(metadata.get("media"), dict) else metadata
    media_url = media.get("media_public_url") if isinstance(media, dict) else None
    content_type = media.get("content_type") if isinstance(media, dict) else None
    message_type = media.get("message_type") if isinstance(media, dict) else payload.message_type
    formatted_for_telegram = telegram_adapter.format_for_telegram(payload.sender_name, display_label, payload.content)
    formatted_for_whatsapp = whatsapp_adapter.format_for_whatsapp(payload.sender_name, display_label, payload.content)

    async def send_to_telegram():
        if payload.source_platform == Platform.telegram and not exclude_telegram_chat_id:
            return {"ok": True, "skipped": "source was telegram"}
        if media_url:
            return await telegram_adapter.send_room_media(
                room_code,
                formatted_for_telegram,
                media_url,
                content_type=content_type,
                message_type=message_type,
                exclude_chat_id=exclude_telegram_chat_id,
            )
        return await telegram_adapter.send_room_message(
            room_code,
            formatted_for_telegram,
            exclude_chat_id=exclude_telegram_chat_id,
        )

    async def send_to_whatsapp():
        exclude_whatsapp_from = metadata.get("twilio_from") if metadata else None
        should_send_to_whatsapp = payload.source_platform != Platform.whatsapp or bool(exclude_whatsapp_from)
        if not should_send_to_whatsapp:
            return {"ok": True, "skipped": "source was whatsapp"}
        if media_url and is_twilio_whatsapp_supported(content_type):
            return await whatsapp_adapter.send_room_media(
                room_code,
                formatted_for_whatsapp,
                media_url,
                exclude_from=exclude_whatsapp_from,
            )
        if media_url:
            return await whatsapp_adapter.send_room_message(
                room_code,
                f"{formatted_for_whatsapp}\n(Media type {content_type or 'unknown'} cannot be relayed to WhatsApp by this demo adapter.)",
                exclude_from=exclude_whatsapp_from,
            )
        return await whatsapp_adapter.send_room_message(
            room_code,
            formatted_for_whatsapp,
            exclude_from=exclude_whatsapp_from,
        )

    try:
        telegram_result, whatsapp_result = await asyncio.gather(send_to_telegram(), send_to_whatsapp(), return_exceptions=True)
        if not isinstance(telegram_result, dict):
            telegram_result = {"ok": False, "error": str(telegram_result)}
        if not isinstance(whatsapp_result, dict):
            whatsapp_result = {"ok": False, "error": str(whatsapp_result)}
        remember_relay_event({
            "phase": "delivered",
            "message_id": message_id,
            "bridge_code": room_code,
            "telegram_ok": bool(telegram_result.get("ok")),
            "whatsapp_ok": bool(whatsapp_result.get("ok")),
            "telegram_count": telegram_result.get("count"),
            "whatsapp_count": whatsapp_result.get("count"),
            "telegram_result": summarize_delivery_result(telegram_result),
            "whatsapp_result": summarize_delivery_result(whatsapp_result),
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        })
    except Exception as exc:
        remember_relay_event({
            "phase": "failed",
            "message_id": message_id,
            "bridge_code": room_code,
            "error": str(exc),
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
        })
