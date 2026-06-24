from __future__ import annotations

from collections import defaultdict
from fastapi import WebSocket

from .schemas import Message


class ConnectionManager:
    def __init__(self) -> None:
        self.active_connections: dict[str, list[WebSocket]] = defaultdict(list)

    async def connect(self, room_code: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active_connections[room_code.upper()].append(websocket)

    def disconnect(self, room_code: str, websocket: WebSocket) -> None:
        connections = self.active_connections.get(room_code.upper(), [])
        if websocket in connections:
            connections.remove(websocket)

    async def broadcast(self, room_code: str, message: Message) -> None:
        stale: list[WebSocket] = []
        for connection in self.active_connections.get(room_code.upper(), []):
            try:
                await connection.send_json(message.model_dump(mode="json"))
            except Exception:
                stale.append(connection)

        for connection in stale:
            self.disconnect(room_code, connection)


manager = ConnectionManager()
