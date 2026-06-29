"""sse — per-board live-change broker.

Replaces the legacy dashboard's four independent 3s client polls with one server-side
watcher per board that emits events only when something actually changed. The watcher reads
the SAME mtimes the BoardState caches key on (`_mtime`, `sch_mtime`, `_parts_sig`), so every
event corresponds to a real cache invalidation — no stale serves, no redundant DRC. One
watcher task per board, fanned out to all that board's subscribers; it stops when the last
subscriber disconnects.
"""
from __future__ import annotations

import asyncio

from .boardstate import BoardStatePool
from .registry import BoardRegistry

POLL_SECONDS = 1.0


class EventBroker:
    def __init__(self, registry: BoardRegistry, pool: BoardStatePool):
        self.registry = registry
        self.pool = pool
        self._subs: dict[str, set[asyncio.Queue]] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._lock = asyncio.Lock()

    async def subscribe(self, bid: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        async with self._lock:
            self._subs.setdefault(bid, set()).add(q)
            if bid not in self._tasks:
                self._tasks[bid] = asyncio.create_task(self._watch(bid))
        return q

    async def unsubscribe(self, bid: str, q: asyncio.Queue):
        async with self._lock:
            subs = self._subs.get(bid)
            if subs and q in subs:
                subs.discard(q)
            if subs is not None and not subs:
                self._subs.pop(bid, None)
                task = self._tasks.pop(bid, None)
                if task:
                    task.cancel()

    async def _emit(self, bid: str, ev: dict):
        for q in list(self._subs.get(bid, ())):
            q.put_nowait(ev)

    async def _watch(self, bid: str):
        last: dict = {}
        try:
            while True:
                entry = self.registry.get(bid)
                if entry:
                    st = self.pool.get(entry)
                    pm, sm, ps = st._mtime(), st.sch_mtime(), st._parts_sig()
                    if last:
                        if pm != last["pcb"]:
                            await self._emit(bid, {"type": "pcb_changed", "mtime": pm})
                        if sm != last["sch"]:
                            await self._emit(bid, {"type": "sch_changed", "mtime": sm})
                        if ps != last["parts"]:
                            await self._emit(bid, {"type": "parts_changed"})
                    last = {"pcb": pm, "sch": sm, "parts": ps}
                await asyncio.sleep(POLL_SECONDS)
        except asyncio.CancelledError:
            pass


class LibraryBroker:
    """One watcher (started on first subscriber) that emits `catalog_changed` when the
    library mutates — either in-process (version bump after a POST) or via an external CLI
    edit (catalog.csv mtime). Drives the SPA's catalog/search refresh."""
    def __init__(self, library):
        self.library = library
        self._subs: set[asyncio.Queue] = set()
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    async def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        async with self._lock:
            self._subs.add(q)
            if self._task is None:
                self._task = asyncio.create_task(self._watch())
        return q

    async def unsubscribe(self, q: asyncio.Queue):
        async with self._lock:
            self._subs.discard(q)
            if not self._subs and self._task:
                self._task.cancel()
                self._task = None

    async def _watch(self):
        from .. import catalog
        last = None
        try:
            while True:
                sig = (self.library.version, catalog.mtime())
                if last is not None and sig != last:
                    for q in list(self._subs):
                        q.put_nowait({"type": "catalog_changed"})
                last = sig
                await asyncio.sleep(POLL_SECONDS)
        except asyncio.CancelledError:
            pass
