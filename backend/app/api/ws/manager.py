import asyncio
import json
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from fastapi import WebSocket
from fastapi.encoders import jsonable_encoder
from starlette.websockets import WebSocketDisconnect
from redis.asyncio import Redis

from app.services.realtime_service import RealtimePublisher


@dataclass
class _Connection:
    user_id: uuid.UUID
    websocket: WebSocket
    pubsub: Any
    channels: set[str]
    listener: asyncio.Task | None = None
    seen_event_ids: set[str] = field(default_factory=set)
    event_order: deque[str] = field(default_factory=deque)


class WebSocketConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[WebSocket, _Connection] = {}
        self._by_user: dict[uuid.UUID, set[WebSocket]] = {}
        self._by_ride: dict[uuid.UUID, set[WebSocket]] = {}

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    async def connect(
        self,
        websocket: WebSocket,
        redis: Redis,
        user_id: uuid.UUID,
        *,
        active_ride_id: uuid.UUID | None,
        ready_event: dict[str, Any],
    ) -> None:
        await websocket.accept()
        pubsub = redis.pubsub()
        user_channel = RealtimePublisher.user_channel(user_id)
        channels = {user_channel}
        if active_ride_id is not None:
            channels.add(RealtimePublisher.ride_channel(active_ride_id))
        registered = False
        try:
            await pubsub.subscribe(*channels)
            await websocket.send_json(jsonable_encoder(ready_event))
            connection = _Connection(
                user_id=user_id,
                websocket=websocket,
                pubsub=pubsub,
                channels=channels,
            )
            self._connections[websocket] = connection
            self._by_user.setdefault(user_id, set()).add(websocket)
            if active_ride_id is not None:
                self._by_ride.setdefault(active_ride_id, set()).add(websocket)
            connection.listener = asyncio.create_task(self._listen(websocket))
            registered = True
        finally:
            if not registered:
                await pubsub.aclose()

    async def _subscribe_ride(self, connection: _Connection, ride_id: uuid.UUID) -> None:
        channel = RealtimePublisher.ride_channel(ride_id)
        if channel in connection.channels:
            return
        await connection.pubsub.subscribe(channel)
        connection.channels.add(channel)
        self._by_ride.setdefault(ride_id, set()).add(connection.websocket)

    async def _listen(self, websocket: WebSocket) -> None:
        connection = self._connections.get(websocket)
        if connection is None:
            return
        while True:
            message = await connection.pubsub.get_message(
                ignore_subscribe_messages=True,
                timeout=1.0,
            )
            if message is None:
                await asyncio.sleep(0)
                continue
            raw_data = message.get("data")
            if isinstance(raw_data, bytes):
                raw_data = raw_data.decode()
            try:
                event = json.loads(raw_data)
            except (TypeError, json.JSONDecodeError):
                continue
            if not isinstance(event, dict):
                continue
            event_id = event.get("event_id")
            if event_id and event_id in connection.seen_event_ids:
                continue
            if event_id:
                connection.seen_event_ids.add(event_id)
                connection.event_order.append(event_id)
                if len(connection.event_order) > 256:
                    connection.seen_event_ids.discard(connection.event_order.popleft())
            if event.get("type") == "ride.accepted":
                ride_id_value = event.get("payload", {}).get("ride_id")
                if ride_id_value:
                    try:
                        ride_id = uuid.UUID(ride_id_value)
                    except (TypeError, ValueError):
                        continue
                    await self._subscribe_ride(connection, ride_id)
            try:
                await websocket.send_json(event)
            except WebSocketDisconnect:
                return

    async def disconnect(self, websocket: WebSocket) -> None:
        connection = self._connections.pop(websocket, None)
        if connection is None:
            return
        self._by_user.get(connection.user_id, set()).discard(websocket)
        if not self._by_user.get(connection.user_id):
            self._by_user.pop(connection.user_id, None)
        for ride_id, sockets in list(self._by_ride.items()):
            sockets.discard(websocket)
            if not sockets:
                self._by_ride.pop(ride_id, None)

        if connection.listener is None:
            await connection.pubsub.aclose()
            return
        connection.listener.cancel()
        try:
            await connection.listener
        except asyncio.CancelledError:
            pass
        finally:
            try:
                await connection.pubsub.unsubscribe(*connection.channels)
            finally:
                await connection.pubsub.aclose()


websocket_manager = WebSocketConnectionManager()
