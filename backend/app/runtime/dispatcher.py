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
    "collection.trigger",
    "collection.completed",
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
                if handler in self._subscribers:
                    self._subscribers.remove(handler)

        return unsubscribe

    def emit(self, event_type: str, payload: dict[str, Any], dedup_key: str | None = None) -> bool:
        """Emit an event. With ``dedup_key``, the same logical event is
        delivered at most once (persisted in SQLite, survives restart) —
        duplicate bar-closed events cannot duplicate downstream compute.
        Returns False when suppressed as a duplicate."""
        if event_type not in EVENTS:
            raise ValueError(f"unknown event: {event_type}")
        if dedup_key is not None:
            from datetime import UTC, datetime

            cur = self.store.meta_execute(
                "INSERT OR IGNORE INTO processed_events (dedup_key, event_type, created_at) "
                "VALUES (?, ?, ?)",
                (dedup_key, event_type, datetime.now(UTC).isoformat()),
            )
            if cur.rowcount == 0:
                return False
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
        return True


class AsyncEventBridge:
    """Bridges dispatcher events into asyncio queues (for SSE)."""

    def __init__(self, dispatcher: Dispatcher, loop: asyncio.AbstractEventLoop) -> None:
        self.queues: set[asyncio.Queue] = set()
        self.dropped: dict[int, int] = {}
        self._loop = loop
        self._dispatcher = dispatcher
        self._unsubscribe = dispatcher.subscribe(self._on_event)

    def _on_event(self, event_type: str, payload: dict) -> None:
        for q in list(self.queues):
            self._loop.call_soon_threadsafe(self._offer, q, (event_type, payload))

    def _offer(self, q: asyncio.Queue, item) -> None:
        """Bounded queue with drop-oldest overflow: a slow/disconnected
        SSE client can never grow memory or block the dispatcher; the
        newest state always wins and drops are counted."""
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            self.dropped[id(q)] = self.dropped.get(id(q), 0) + 1
            try:
                q.put_nowait(item)
            except asyncio.QueueFull:
                pass

    def subscribe_queue(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.queues.add(q)
        return q

    def unsubscribe_queue(self, q: asyncio.Queue) -> None:
        self.queues.discard(q)
        self.dropped.pop(id(q), None)

    def close(self) -> None:
        self._unsubscribe()
        self.queues.clear()
        self.dropped.clear()
