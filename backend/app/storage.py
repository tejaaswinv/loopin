from __future__ import annotations

import json
import os
import secrets
from datetime import datetime, timezone
import string
from pathlib import Path
from typing import Dict, List
from uuid import uuid4

from .schemas import (
    AuthorizedHandle,
    GroupConnection,
    LinkPreview,
    LoopInUser,
    Message,
    Platform,
    Room,
    Watch,
)

_ALPHABET = string.ascii_uppercase + string.digits


def make_room_code(length: int = 6) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def _stable_group_id(platform: Platform | str, raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().rstrip("/")
    if not cleaned:
        return None
    platform_value = platform.value if isinstance(platform, Platform) else str(platform)
    # Keep this demo-readable while avoiding storing a whole invite link as an id.
    return f"{platform_value}:{abs(hash(cleaned)) % 10_000_000}"


class InMemoryStore:
    """Hackathon-friendly storage with tiny JSON persistence.

    The first MVP used pure memory, which made the demo feel broken because a
    FastAPI restart erased the bridge code. This keeps the simple in-process
    architecture while surviving normal restart/reload during the hackathon.
    """

    def __init__(self) -> None:
        self.state_path = Path(os.getenv("LOOPIN_STATE_PATH", ".loopin_state.json"))
        self.rooms: Dict[str, Room] = {}
        self.messages: Dict[str, List[Message]] = {}

        self.users: Dict[str, LoopInUser] = {}
        self.handles: Dict[str, AuthorizedHandle] = {}
        self.handles_by_user: Dict[str, set[str]] = {}
        self.connections: Dict[str, GroupConnection] = {}
        self.bridge_to_connections: Dict[str, set[str]] = {}
        self.platform_group_to_bridge: Dict[tuple[str, str], str] = {}

        self.telegram_chat_to_room: Dict[str, str] = {}
        self.room_to_telegram_chats: Dict[str, set[str]] = {}
        self.watches: Dict[str, Watch] = {}
        self.default_whatsapp_bridge_code: str | None = None
        self.whatsapp_sender_to_room: Dict[str, str] = {}
        # bridge_code -> whatsapp number -> display name/profile name.
        # This powers the hackathon-safe "WhatsApp relay group" demo: many
        # WhatsApp participants can join one bridge through the Twilio sandbox,
        # even though it is not a native WhatsApp group.
        self.whatsapp_participants: Dict[str, Dict[str, str]] = {}
        self._load()

    # Persistence -----------------------------------------------------------
    def _dump_model_dict(self, mapping: dict) -> dict:
        return {key: value.model_dump(mode="json") for key, value in mapping.items()}

    def save(self) -> None:
        data = {
            "rooms": self._dump_model_dict(self.rooms),
            "messages": {
                room_code: [message.model_dump(mode="json") for message in messages]
                for room_code, messages in self.messages.items()
            },
            "users": self._dump_model_dict(self.users),
            "handles": self._dump_model_dict(self.handles),
            "handles_by_user": {user_id: sorted(ids) for user_id, ids in self.handles_by_user.items()},
            "connections": self._dump_model_dict(self.connections),
            "bridge_to_connections": {code: sorted(ids) for code, ids in self.bridge_to_connections.items()},
            "platform_group_to_bridge": [
                {"platform": platform, "group_id": group_id, "bridge_code": bridge_code}
                for (platform, group_id), bridge_code in self.platform_group_to_bridge.items()
            ],
            "telegram_chat_to_room": self.telegram_chat_to_room,
            "room_to_telegram_chats": {code: sorted(ids) for code, ids in self.room_to_telegram_chats.items()},
            "watches": self._dump_model_dict(self.watches),
            "default_whatsapp_bridge_code": self.default_whatsapp_bridge_code,
            "whatsapp_sender_to_room": self.whatsapp_sender_to_room,
            "whatsapp_participants": self.whatsapp_participants,
        }
        self.state_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _load(self) -> None:
        if not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.rooms = {key: Room(**value) for key, value in data.get("rooms", {}).items()}
            self.messages = {
                code: [Message(**message) for message in messages]
                for code, messages in data.get("messages", {}).items()
            }
            self.users = {key: LoopInUser(**value) for key, value in data.get("users", {}).items()}
            self.handles = {key: AuthorizedHandle(**value) for key, value in data.get("handles", {}).items()}
            self.handles_by_user = {
                user_id: set(ids) for user_id, ids in data.get("handles_by_user", {}).items()
            }
            self.connections = {
                key: GroupConnection(**value) for key, value in data.get("connections", {}).items()
            }
            self.bridge_to_connections = {
                code: set(ids) for code, ids in data.get("bridge_to_connections", {}).items()
            }
            self.platform_group_to_bridge = {
                (item["platform"], item["group_id"]): item["bridge_code"]
                for item in data.get("platform_group_to_bridge", [])
            }
            self.telegram_chat_to_room = {
                str(chat_id): code for chat_id, code in data.get("telegram_chat_to_room", {}).items()
            }
            self.room_to_telegram_chats = {
                code: set(map(str, ids)) for code, ids in data.get("room_to_telegram_chats", {}).items()
            }
            self.watches = {key: Watch(**value) for key, value in data.get("watches", {}).items()}
            self.default_whatsapp_bridge_code = data.get("default_whatsapp_bridge_code")
            self.whatsapp_sender_to_room = {str(k): str(v) for k, v in data.get("whatsapp_sender_to_room", {}).items()}
            self.whatsapp_participants = {
                str(code).upper(): {str(number): str(label) for number, label in participants.items()}
                for code, participants in data.get("whatsapp_participants", {}).items()
            }
        except Exception:
            # Never let a corrupt local demo file stop the app from booting.
            backup = self.state_path.with_suffix(".broken.json")
            try:
                self.state_path.replace(backup)
            except Exception:
                pass

    # Bridge / room ---------------------------------------------------------
    def create_room(self, name: str, owner_user_id: str | None = None) -> Room:
        code = make_room_code()
        while code in self.rooms:
            code = make_room_code()
        room = Room(room_id=str(uuid4()), room_code=code, name=name)
        self.rooms[code] = room
        self.messages.setdefault(code, [])
        self.room_to_telegram_chats.setdefault(code, set())
        self.bridge_to_connections.setdefault(code, set())
        self.whatsapp_participants.setdefault(code, {})
        if not self.default_whatsapp_bridge_code:
            self.default_whatsapp_bridge_code = code
        self.save()
        return room

    def get_room(self, room_code: str) -> Room | None:
        return self.rooms.get(room_code.upper())

    def list_rooms(self) -> list[Room]:
        return list(self.rooms.values())

    # Users / authorized handles ------------------------------------------
    def create_user(self, display_name: str) -> LoopInUser:
        user = LoopInUser(user_id=str(uuid4()), display_name=display_name)
        self.users[user.user_id] = user
        self.handles_by_user.setdefault(user.user_id, set())
        self.save()
        return user

    def get_user(self, user_id: str) -> LoopInUser | None:
        return self.users.get(user_id)

    def add_handle(
        self,
        user_id: str,
        platform: Platform,
        handle_label: str,
        external_user_id: str | None = None,
    ) -> AuthorizedHandle:
        handle = AuthorizedHandle(
            handle_id=str(uuid4()),
            user_id=user_id,
            platform=platform,
            handle_label=handle_label,
            external_user_id=external_user_id,
        )
        self.handles[handle.handle_id] = handle
        self.handles_by_user.setdefault(user_id, set()).add(handle.handle_id)
        self.save()
        return handle

    def get_handle(self, handle_id: str) -> AuthorizedHandle | None:
        return self.handles.get(handle_id)

    def get_handles_for_user(self, user_id: str) -> list[AuthorizedHandle]:
        return [self.handles[h] for h in self.handles_by_user.get(user_id, set()) if h in self.handles]

    # Group connections -----------------------------------------------------
    def connect_group(
        self,
        bridge_code: str,
        platform: Platform,
        group_label: str,
        external_group_id: str | None = None,
        invite_link: str | None = None,
        via_handle_id: str | None = None,
    ) -> GroupConnection:
        bridge_code = bridge_code.upper()
        derived_group_id = external_group_id or _stable_group_id(platform, invite_link) or str(uuid4())
        compliance_note = None
        status = "active-demo"
        bot_identity = f"LoopIn {platform.value.title()} Bridge Bot"

        if platform == Platform.whatsapp:
            status = "registered-demo-official-api-required"
            compliance_note = (
                "Demo registration only. A production WhatsApp group bridge must use Meta-approved "
                "WhatsApp Business/Groups APIs or another compliant official route; unofficial WhatsApp Web "
                "automation is intentionally not implemented."
            )
        elif platform == Platform.wechat:
            status = "registered-demo-enterprise-api-required"
            compliance_note = "Demo registration only. Production WeChat bridging needs an approved official/enterprise integration."

        connection = GroupConnection(
            connection_id=str(uuid4()),
            bridge_code=bridge_code,
            platform=platform,
            group_label=group_label,
            external_group_id=derived_group_id,
            invite_link=invite_link,
            via_handle_id=via_handle_id,
            bot_identity=bot_identity,
            connection_status=status,
            compliance_note=compliance_note,
        )
        self.connections[connection.connection_id] = connection
        self.bridge_to_connections.setdefault(bridge_code, set()).add(connection.connection_id)
        self.platform_group_to_bridge[(platform.value, derived_group_id)] = bridge_code

        if platform == Platform.telegram and derived_group_id:
            self.bind_telegram_chat(derived_group_id, bridge_code, persist=False)

        self.save()
        return connection

    def upsert_group_connection_label(self, bridge_code: str, platform: Platform, external_group_id: str, group_label: str) -> GroupConnection:
        """Create or update one group connection record for a native chat."""
        bridge_code = bridge_code.upper()
        platform_value = platform.value if isinstance(platform, Platform) else str(platform)
        for cid in self.bridge_to_connections.get(bridge_code, set()):
            conn = self.connections.get(cid)
            if conn and conn.platform == platform and str(conn.external_group_id) == str(external_group_id):
                conn.group_label = group_label or conn.group_label
                self.connections[cid] = conn
                self.save()
                return conn
        return self.connect_group(bridge_code, platform, group_label, external_group_id=external_group_id)

    def get_group_label(self, bridge_code: str, platform: Platform | str, external_group_id: str | None = None) -> str | None:
        bridge_code = bridge_code.upper()
        platform_value = platform.value if isinstance(platform, Platform) else str(platform)
        for cid in self.bridge_to_connections.get(bridge_code, set()):
            conn = self.connections.get(cid)
            if not conn or conn.platform.value != platform_value:
                continue
            if external_group_id is None or str(conn.external_group_id) == str(external_group_id):
                return conn.group_label
        return None

    def set_default_whatsapp_bridge(self, bridge_code: str) -> None:
        bridge_code = bridge_code.upper()
        if bridge_code in self.rooms:
            self.default_whatsapp_bridge_code = bridge_code
            self.save()

    def bind_whatsapp_sender(self, from_number: str, bridge_code: str, profile_name: str | None = None) -> None:
        """Bind one WhatsApp sender to a bridge and add them to the relay group.

        Twilio Sandbox cannot create a true native WhatsApp group, so LoopIn
        models a group by storing every WhatsApp participant who joins a bridge
        and faning relays out to them individually.
        """
        bridge_code = bridge_code.upper()
        number = str(from_number).strip()
        if bridge_code in self.rooms and number:
            self.whatsapp_sender_to_room[number] = bridge_code
            self.default_whatsapp_bridge_code = bridge_code
            self.whatsapp_participants.setdefault(bridge_code, {})[number] = (profile_name or number)
            self.save()

    def get_whatsapp_participants(self, bridge_code: str) -> dict[str, str]:
        return dict(self.whatsapp_participants.get(bridge_code.upper(), {}))

    def remove_whatsapp_participant(self, from_number: str, bridge_code: str | None = None) -> None:
        number = str(from_number).strip()
        code = (bridge_code or self.whatsapp_sender_to_room.get(number) or "").upper()
        if code and number in self.whatsapp_participants.get(code, {}):
            self.whatsapp_participants[code].pop(number, None)
        self.whatsapp_sender_to_room.pop(number, None)
        self.save()

    def get_room_for_whatsapp_sender(self, from_number: str | None = None) -> str | None:
        if from_number and str(from_number) in self.whatsapp_sender_to_room:
            return self.whatsapp_sender_to_room[str(from_number)]
        return self.default_whatsapp_bridge_code

    def get_connections_for_bridge(self, bridge_code: str) -> list[GroupConnection]:
        return [
            self.connections[cid]
            for cid in self.bridge_to_connections.get(bridge_code.upper(), set())
            if cid in self.connections
        ]

    def get_bridge_for_platform_group(self, platform: Platform | str, external_group_id: str) -> str | None:
        platform_value = platform.value if isinstance(platform, Platform) else str(platform)
        return self.platform_group_to_bridge.get((platform_value, external_group_id))

    # Messages --------------------------------------------------------------
    def add_message(self, room_code: str, message: Message) -> Message:
        room_code = room_code.upper()
        self.messages.setdefault(room_code, []).append(message)
        # Keep the local state file small for hackathon demos.
        self.messages[room_code] = self.messages[room_code][-200:]
        self.save()
        return message

    def get_messages(self, room_code: str, limit: int = 50) -> list[Message]:
        return self.messages.get(room_code.upper(), [])[-limit:]

    # Telegram live adapter bindings ---------------------------------------
    def bind_telegram_chat(self, chat_id: str, room_code: str, persist: bool = True) -> None:
        room_code = room_code.upper()
        chat_id = str(chat_id)
        self.telegram_chat_to_room[chat_id] = room_code
        self.room_to_telegram_chats.setdefault(room_code, set()).add(chat_id)
        self.platform_group_to_bridge[(Platform.telegram.value, chat_id)] = room_code
        if persist:
            self.save()

    def get_room_for_telegram_chat(self, chat_id: str) -> str | None:
        return self.telegram_chat_to_room.get(str(chat_id))

    def get_telegram_chats_for_room(self, room_code: str) -> set[str]:
        return self.room_to_telegram_chats.get(room_code.upper(), set())

    # Legacy public-page watches ------------------------------------------------
    def add_watch(self, room_code: str, url: str, label: str | None = None) -> Watch:
        watch = Watch(watch_id=str(uuid4()), room_code=room_code.upper(), url=url, label=label)
        self.watches[watch.watch_id] = watch
        self.save()
        return watch

    def get_watches_for_room(self, room_code: str) -> list[Watch]:
        return [w for w in self.watches.values() if w.room_code == room_code.upper()]

    def list_watches(self) -> list[Watch]:
        return list(self.watches.values())

    def update_watch_preview(self, watch_id: str, digest: str, preview: LinkPreview) -> Watch:
        watch = self.watches[watch_id]
        watch.last_hash = digest
        watch.last_preview = preview
        watch.updated_at = datetime.now(timezone.utc)
        self.watches[watch_id] = watch
        self.save()
        return watch


store = InMemoryStore()
