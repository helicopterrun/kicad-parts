"""boardstate — a small LRU pool of kicad-bench `BoardState`s, keyed by config path.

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
        self._states: "OrderedDict[str, BoardState]" = OrderedDict()   # config_path -> state

    def _rendering(self, st: BoardState) -> bool:
        with st.lock:
            return any(st._png[s]["rendering"] for s in st._png)

    def get(self, entry: BoardEntry) -> BoardState:
        cp = entry.config_path
        with self._lock:
            st = self._states.get(cp)
            if st is not None:
                self._states.move_to_end(cp)
                return st
        # build outside the lock — cfgmod.load reads the toml + resolves paths
        cfg = cfgmod.load(Path(cp))
        st = BoardState(cfg)
        with self._lock:
            self._states[cp] = st
            self._states.move_to_end(cp)
            self._evict()
            return self._states[cp]

    def _evict(self):
        """Trim to cap, skipping the active board and any with a 3D render in flight."""
        if len(self._states) <= self._cap:
            return
        active_cp = None
        active_id = self._registry.active_id()
        if active_id:
            e = self._registry.get(active_id)
            active_cp = e.config_path if e else None
        for cp in list(self._states.keys()):       # oldest first
            if len(self._states) <= self._cap:
                break
            if cp == active_cp:
                continue
            if self._rendering(self._states[cp]):
                continue
            del self._states[cp]
