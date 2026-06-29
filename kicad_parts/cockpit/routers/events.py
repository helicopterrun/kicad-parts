"""routers/events — SSE stream of per-board live changes (replaces client polling)."""
from __future__ import annotations

import json

from fastapi import APIRouter, Request
from sse_starlette.sse import EventSourceResponse

router = APIRouter(tags=["events"])


@router.get("/api/board/{bid}/events")
async def board_events(bid: str, request: Request):
    broker = request.app.state.broker
    q = await broker.subscribe(bid)

    async def gen():
        try:
            yield {"event": "hello", "data": json.dumps({"bid": bid})}
            while True:
                if await request.is_disconnected():
                    break
                ev = await q.get()
                yield {"event": ev["type"], "data": json.dumps(ev)}
        finally:
            await broker.unsubscribe(bid, q)

    return EventSourceResponse(gen())


@router.get("/api/lib/events")
async def lib_events(request: Request):
    broker = request.app.state.libbroker
    q = await broker.subscribe()

    async def gen():
        try:
            yield {"event": "hello", "data": "{}"}
            while True:
                if await request.is_disconnected():
                    break
                ev = await q.get()
                yield {"event": ev["type"], "data": json.dumps(ev)}
        finally:
            await broker.unsubscribe(q)

    return EventSourceResponse(gen())
