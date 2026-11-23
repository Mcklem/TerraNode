import asyncio
import json
from typing import AsyncGenerator
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from api.dependencies import get_system
from core.event_bus import Event

router = APIRouter(prefix="/api/v1/events", tags=["Events Stream"])

# [TN-BE-04] Concurrency Limiting against Resource Exhaustion & Denial of Service (DoS)
# Enforces a maximum cap on simultaneous active SSE streams to avoid event loop exhaustion.
MAX_CONCURRENT_SSE_CONNECTIONS = 10
_active_sse_connections = 0
_sse_lock = asyncio.Lock()


@router.get(
    "/stream",
    summary="Server-Sent Events (SSE) en tiempo real",
    description="Canal de transmisión unidireccional de eventos en vivo para telemetría, estados de salud, overrides y schedules.",
)
async def event_stream(request: Request, system=Depends(get_system)):
    """Yield real-time system events over an active HTTP text/event-stream connection."""
    # [TN-BE-04] Resource exhaustion prevention: enforce concurrent connection ceiling
    global _active_sse_connections
    async with _sse_lock:
        if _active_sse_connections >= MAX_CONCURRENT_SSE_CONNECTIONS:
            raise HTTPException(
                status_code=429,
                detail=f"Too many concurrent SSE connections. Maximum limit is {MAX_CONCURRENT_SSE_CONNECTIONS}.",
            )
        _active_sse_connections += 1

    if system is None or not hasattr(system, "event_bus"):
        async def empty_stream():
            try:
                yield "event: connected\ndata: {}\n\n"
            finally:
                global _active_sse_connections
                async with _sse_lock:
                    _active_sse_connections = max(0, _active_sse_connections - 1)
        return StreamingResponse(empty_stream(), media_type="text/event-stream")

    event_bus = system.event_bus
    queue: asyncio.Queue = asyncio.Queue(maxsize=200)

    def _listener(event: Event):
        try:
            queue.put_nowait({
                "topic": event.topic,
                "sender": event.sender,
                "payload": event.payload,
                "timestamp": event.timestamp,
            })
        except asyncio.QueueFull:
            pass

    event_bus.subscribe("*", _listener)

    async def event_generator() -> AsyncGenerator[str, None]:
        try:
            yield f"event: connected\ndata: {json.dumps({'message': 'Connected to TerraNode SSE stream'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    evt_data = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"event: {evt_data['topic']}\ndata: {json.dumps(evt_data)}\n\n"
                except asyncio.TimeoutError:
                    # Keepalive comment frame to maintain HTTP connection across proxies
                    yield ": keep-alive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            event_bus.unsubscribe("*", _listener)
            # [TN-BE-04] Decrement active connection counter upon disconnect or cancellation
            global _active_sse_connections
            async with _sse_lock:
                _active_sse_connections = max(0, _active_sse_connections - 1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
