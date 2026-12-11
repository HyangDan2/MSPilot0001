"""SSE stream (TASK-03) — job progress, collection status, new results.

``GET /api/v1/stream``: clients receive dispatcher events as
``event: <type>`` / ``data: <json>`` frames, plus a ``: heartbeat``
comment every 15 s to keep the connection alive.
"""

from __future__ import annotations

import asyncio
import json

from fastapi.responses import StreamingResponse

from ..runtime.dispatcher import AsyncEventBridge


def sse_stream(services) -> StreamingResponse:
    bridge: AsyncEventBridge = services._sse_bridge
    queue = bridge.subscribe_queue()

    async def gen():
        try:
            yield ": connected\n\n"
            while True:
                try:
                    event_type, payload = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"
                except TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            bridge.unsubscribe_queue(queue)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
