"""boardstate — a small LRU pool of kicad-bench `BoardState`s, keyed by board entry.

Each board's live caches (audit / previews / datasheet / parts) live in one `BoardState`
(kicad_bench.board_state). We keep up to `cap` of them so switching boards is instant and
memory stays bounded; evicting a board just drops its in-process caches (they rebuild on
the next request, mtime-keyed). The active board and any board mid-3D-render are never
evicted (dropping a board with a daemon raytrace in flight would orphan it).
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

from kicad_bench.core import config as cfgmod
from kicad_bench.board_state import BoardState

from .registry import BoardEntry, BoardRegistry


class BoardStatePool:
    def __init__(self, registry: BoardRegistry, cap: int = 4):
        self._registry = registry
        self._cap = cap
        self._lock = threading.Lock()
        self._states: "OrderedDict[str, BoardState]" = OrderedDict()   # entry id -> state

    def _rendering(self, st: BoardState) -> bool:
        with st.lock:
            return any(st._png[s]["rendering"] for s in st._png)

    def get(self, entry: BoardEntry) -> BoardState:
        key = entry.id
        with self._lock:
            st = self._states.get(key)
            if st is not None:
                self._states.move_to_end(key)
                return st
        # build outside the lock — cfgmod.load reads the toml + resolves paths
        cfg = cfgmod.load(Path(entry.config_path))
        cfg.activate(entry.board)
        st = BoardState(cfg)
        with self._lock:
            self._states[key] = st
            self._states.move_to_end(key)
            self._evict()
            return self._states[key]

    def _evict(self):
        """Trim to cap, skipping the active board and any with a 3D render in flight."""
        if len(self._states) <= self._cap:
            return
        active_key = None
        active_id = self._registry.active_id()
        if active_id:
            e = self._registry.get(active_id)
            active_key = e.id if e else None
        for key in list(self._states.keys()):       # oldest first
            if len(self._states) <= self._cap:
                break
            if key == active_key:
                continue
            if self._rendering(self._states[key]):
                continue
            del self._states[key]
