"""cache — a small file cache for enrichment results + the DigiKey OAuth token.

Distributor APIs are rate-limited (Mouser ~1000/day, DigiKey has daily caps), so repeated
enrichment of the same MPN must hit disk, not the network. Entries are JSON files keyed by
a hash, self-gitignored under `.sourcing-cache/` at the kicad-parts root (same idea as
kicad-bench's `.datasheet-cache/`). Part metadata is stable; stock/price drift, so a TTL
bounds staleness and callers can force-refresh.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from ..core import paths

CACHE_DIRNAME = ".sourcing-cache"
DEFAULT_TTL = 24 * 3600         # 24h — refetch stock/price at least daily


def cache_dir() -> Path:
    d = paths.parts_root() / CACHE_DIRNAME
    if not d.exists():
        d.mkdir(parents=True, exist_ok=True)
        (d / ".gitignore").write_text("*\n", encoding="utf-8")     # regenerable — never committed
    return d


def _path(key: str) -> Path:
    h = hashlib.sha256(key.encode()).hexdigest()[:20]
    return cache_dir() / f"{h}.json"


def get(key: str, ttl: int = DEFAULT_TTL) -> dict | None:
    """Cached payload for `key` if present and younger than `ttl` seconds, else None."""
    p = _path(key)
    if not p.is_file():
        return None
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if ttl >= 0 and (time.time() - rec.get("_ts", 0)) > ttl:
        return None
    return rec.get("payload")


def put(key: str, payload: dict) -> None:
    """Atomically write `payload` under `key` with the current timestamp."""
    p = _path(key)
    rec = json.dumps({"_ts": time.time(), "key": key, "payload": payload})
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(rec)
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
