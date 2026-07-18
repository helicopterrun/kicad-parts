"""jobs — background runners for the Stage queue and the Release readiness gate.

Both follow the audit_state pattern: a POST only flips a running flag and spawns a daemon
thread, GET peeks and never blocks. Keyed by the board's config path (same identity the
BoardStatePool uses) so two boards never share a flag. drain_queue can take minutes (600s
per job) — that must never sit inside an HTTP request.
"""
from __future__ import annotations

import threading
from dataclasses import asdict

from kicad_bench import stage
from kicad_bench.board_state import BoardState
from kicad_bench.layout import release_prep


class StageRunner:
    def __init__(self):
        self._lock = threading.Lock()
        self._running: set[str] = set()

    def is_running(self, key: str) -> bool:
        with self._lock:
            return key in self._running

    def run(self, key: str, sp: stage.StagePaths) -> bool:
        """Start draining the queue in the background; False if already running."""
        with self._lock:
            if key in self._running:
                return False
            self._running.add(key)
        threading.Thread(target=self._drain_bg, args=(key, sp), daemon=True).start()
        return True

    def _drain_bg(self, key: str, sp: stage.StagePaths) -> None:
        try:
            stage.drain_queue(sp)  # archives jobs + writes last-run itself
        except Exception:
            pass
        finally:
            with self._lock:
                self._running.discard(key)


class ReleaseChecker:
    def __init__(self):
        self._lock = threading.Lock()
        self._running: set[str] = set()
        self._results: dict[str, dict] = {}

    def peek(self, key: str) -> dict:
        with self._lock:
            if key in self._running:
                return {"status": "running"}
            return self._results.get(key, {"status": "none"})

    def check(self, key: str, st: BoardState) -> dict:
        with self._lock:
            if key in self._running:
                return {"status": "running"}
            self._running.add(key)
        threading.Thread(target=self._check_bg, args=(key, st), daemon=True).start()
        return {"status": "running"}

    def _check_bg(self, key: str, st: BoardState) -> None:
        try:
            ready, result, laid_out = release_prep.readiness(st.cfg)
            data = {
                "status": "ready",
                "ready": ready,
                "laid_out": laid_out,
                "summary": result.summary,
                "findings": [asdict(f) for f in result.findings],
            }
        except BaseException as exc:  # readiness sys.exit()s on setup errors
            data = {"status": "error", "error": str(exc)}
        with self._lock:
            self._results[key] = data
            self._running.discard(key)
