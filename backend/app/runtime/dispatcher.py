"""Event dispatcher (TASK-03) — lightweight, in-process, no broker.

Every event is recorded in the SQLite event log and fanned out to
in-process subscribers (the SSE stream). Events:

market.data.received, market.bar.closed, market.session.closed,
feature.updated, strategy.evaluated, ranking.updated,
job.started, job.progress, job.completed, job.failed
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

EVENTS = (
    "market.data.received",
    "market.bar.closed",
    "market.session.closed",
    "feature.updated",
    "strategy.evaluated",
    "ranking.updated",
    "job.started",
    "job.progress",
    "job.completed",
    "job.failed",
)


class Dispatcher:
    def __init__(self, store) -> None:
        self.store = store
        self._subscribers: list[Callable[[str, dict], None]] = []
        self._lock = threading.Lock()

    def subscribe(self, handler: Callable[[str, dict], None]) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(handler)

        def unsubscribe() -> None:
            with self._lock:
                self._subscribers.remove(handler)

        return unsubscribe

    def emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if event_type not in EVENTS:
            raise ValueError(f"unknown event: {event_type}")
        self.store.log_event(event_type, payload)
        with self._lock:
            handlers = list(self._subscribers)
        for handler in handlers:
            try:
                handler(event_type, payload)
            except Exception:  # one bad subscriber must not break dispatch
                # A failing subscriber must never break the dispatcher.
                logger.exception("event subscriber failed for %s", event_type)
                continue


class AsyncEventBridge:
    """Bridges dispatcher events into asyncio queues (for SSE)."""

    def __init__(self, dispatcher: Dispatcher, loop: asyncio.AbstractEventLoop) -> None:
        self.queues: set[asyncio.Queue] = set()
        self._loop = loop
        dispatcher.subscribe(self._on_event)

    def _on_event(self, event_type: str, payload: dict) -> None:
        for q in list(self.queues):
            self._loop.call_soon_threadsafe(q.put_nowait, (event_type, payload))

    def subscribe_queue(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.queues.add(q)
        return q

    def unsubscribe_queue(self, q: asyncio.Queue) -> None:
        self.queues.discard(q)
