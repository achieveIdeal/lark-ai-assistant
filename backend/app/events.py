"""SSE 事件总线：把新消息、状态变化实时推给前端。"""
import asyncio
import json
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers.discard(queue)

    def publish(self, event: str, payload: Any) -> None:
        """线程/协程内安全地广播事件。"""
        message = {"event": event, "data": payload}
        for queue in list(self._subscribers):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                pass

    @staticmethod
    def encode(message: dict) -> str:
        return f"data: {json.dumps(message, ensure_ascii=False)}\n\n"


bus = EventBus()
