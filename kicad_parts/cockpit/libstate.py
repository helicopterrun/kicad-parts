"""libstate — the global parts-library singleton (catalog + symbol index), shared by the
whole cockpit process.

Reuses the kp-web `_State` (records cache, `approved_ids`, reentrant lock) so there is ONE
owner of the house library / catalog writes — the prerequisite for retiring the separate
`kp web` process. Adds a monotonic `version` bumped on `invalidate()` so the library SSE can
notice in-process mutations (file-level changes are also caught by polling catalog.mtime()).
"""
from __future__ import annotations

from ..webapp import _State


class LibraryState(_State):
    def __init__(self):
        super().__init__()
        self.version = 0

    def invalidate(self):
        super().invalidate()
        self.version += 1
