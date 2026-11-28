import asyncio
import threading
from typing import Set

import stomp
from fastapi import APIRouter, WebSocket

router = APIRouter()

# Store all connected clients
connected_clients: Set[WebSocket] = set()
connected_clients_lock = threading.Lock()


class WebSocketBridge(stomp.ConnectionListener):
    def __init__(self, websocket: WebSocket):
        self.websocket = websocket

    def on_message(self, frame):
        asyncio.create_task(broadcast_message(frame.body))


async def add_client(websocket: WebSocket):
    with connected_clients_lock:
        connected_clients.add(websocket)


async def remove_client(websocket: WebSocket):
    with connected_clients_lock:
        connected_clients.discard(websocket)
    try:
        await websocket.close()
    except:
        pass


async def broadcast_message(message: str):
    with connected_clients_lock:
        clients = connected_clients.copy()
    for client in clients:
        try:
            await client.send_text(message)
        except:
            await remove_client(client)


@router.websocket("/my-websocket")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    await add_client(websocket)

    # TODO: Initialize STOMP connection and listener

    try:
        await websocket.send_text("CONNECTED\nversion:1.2\n\n\x00")

        while True:
            data = await websocket.receive_text()
            if not data:
                continue

            parts = data.split("\n\n", 1)
            command = parts[0].split("\n")[0]
            headers = dict(line.split(":", 1)
                           for line in parts[0].split("\n")[1:] if ":" in line)
            body = parts[1].rstrip('\x00') if len(parts) > 1 else None

            # TODO: Handle SEND command

    except Exception as e:
        print(f"Error: {e}")
    finally:
        await remove_client(websocket)
