"""registry — discover KiCad-bench boards, track + persist the active one, add new ones.

A "board" is any repo with a resolvable `kicad-bench.toml`. There is no central registry in
kicad-bench (it's single-board, cwd/--config driven), so the cockpit introduces one: it globs
the workspace for in-repo configs, includes the kicad-bench `configs/` dir and any explicitly
added paths, loads each via `cfgmod.load`, and remembers the active selection + user-added
boards in `~/.config/kicad-bench/cockpit.json` so a switch survives a restart.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, asdict
from pathlib import Path

import kicad_bench
from kicad_bench.core import config as cfgmod
from kicad_bench import init as kbinit

from ..core import fsutil, paths


def _configs_dir() -> Path:
    """The kicad-bench repo's `configs/` dir (the out-of-repo `kb init` default location)."""
    return Path(kicad_bench.__file__).resolve().parent.parent / "configs"


def _state_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kicad-bench"
    return base / "cockpit.json"


def _workspace() -> Path:
    """Directory holding the board repos. Default = parent of the kicad-parts repo (e.g.
    /root), matching kp web's sibling-scan; override with $KICAD_COCKPIT_WORKSPACE."""
    env = os.environ.get("KICAD_COCKPIT_WORKSPACE")
    return Path(env).expanduser().resolve() if env else paths.parts_root().parent


@dataclass
class BoardEntry:
    id: str
    title: str
    config_path: str
    root: str
    product: str
    board: str
    product_key: str
    has_pcb: bool
    has_sch: bool
    has_bom: bool

    def to_dict(self) -> dict:
        return asdict(self)


class BoardRegistry:
    def __init__(self):
        self._lock = threading.RLock()
        self._active: str | None = None        # active entry key; legacy states stored config_path
        self._added: list[str] = []            # explicitly-added config_paths
        self._entries: dict[str, BoardEntry] = {}   # id -> entry (rebuilt by discover)
        self._load_state()

    # ---- persistence ----
    def _load_state(self):
        p = _state_path()
        if p.is_file():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                self._active = d.get("active")
                self._added = list(d.get("added", []))
            except (OSError, json.JSONDecodeError):
                pass

    def _save_state(self):
        _state_path().parent.mkdir(parents=True, exist_ok=True)
        fsutil.atomic_write_text(_state_path(), json.dumps(
            {"active": self._active, "added": self._added}, indent=2) + "\n")

    # ---- discovery ----
    def discover(self) -> list[BoardEntry]:
        """(Re)scan all sources, load each config, return entries sorted by title. Dedupes by
        resolved config_path; disambiguates colliding ids with a numeric suffix."""
        seen: set[str] = set()
        entries: list[BoardEntry] = []
        candidates: list[Path] = []
        ws = _workspace()
        if ws.is_dir():
            candidates += sorted(ws.glob("*/" + cfgmod.CONFIG_NAME))
        cd = _configs_dir()
        if cd.is_dir():
            candidates += sorted(cd.glob("*.toml"))
        candidates += [Path(a) for a in self._added]
        used_ids: set[str] = set()
        for path in candidates:
            try:
                cp = str(path.resolve())
            except OSError:
                continue
            if cp in seen or not Path(cp).is_file():
                continue
            seen.add(cp)
            try:
                cfg = cfgmod.load(Path(cp))
            except (SystemExit, Exception):     # noqa: BLE001 — a bad toml shouldn't 500 the list
                continue
            product = cfg.product.name if cfg.product else cfg.root.name
            product_key = kbinit._slug(product) or "product"
            multi = len(cfg.boards) > 1
            for b in cfg.boards:
                base = product_key if not multi else f"{product_key}-{kbinit._slug(b.name) or 'board'}"
                bid, n = base, 2
                while bid in used_ids:
                    bid, n = f"{base}-{n}", n + 1
                used_ids.add(bid)
                title = b.name if multi else cfg.root.name
                entries.append(BoardEntry(
                    id=bid, title=title, config_path=cp, root=str(cfg.root),
                    product=product, board=b.name, product_key=f"{cp}::{product_key}",
                    has_pcb=bool(b.pcb and b.pcb.exists()),
                    has_sch=bool(b.root_sch and b.root_sch.exists()),
                    has_bom=bool(b.bom and b.bom.exists())))
        entries.sort(key=lambda e: (e.product.lower(), e.board.lower()))
        with self._lock:
            self._entries = {e.id: e for e in entries}
        return entries

    def entries(self) -> list[BoardEntry]:
        return self.discover()

    def get(self, bid: str) -> BoardEntry | None:
        with self._lock:
            if bid in self._entries:
                return self._entries[bid]
        for e in self.discover():           # refresh once if not found (newly added board)
            if e.id == bid:
                return e
        return None

    # ---- active selection ----
    def active_id(self) -> str | None:
        entries = self.discover()
        if not entries:
            return None
        by_id = {e.id: e for e in entries}
        by_cp = {e.config_path: e for e in entries}
        with self._lock:
            active = self._active
        if active and active in by_id:
            return active
        if active and active in by_cp:              # legacy cockpit.json from pre-board selector
            return by_cp[active].id
        # fall back to the cwd-resolved board (the systemd WorkingDirectory), else the first
        try:
            resolved = cfgmod.resolve_config_path(None)
            if resolved:
                rp = str(Path(resolved).resolve())
                if rp in by_cp:
                    self.set_active(by_cp[rp].id)
                    return by_cp[rp].id
        except Exception:                   # noqa: BLE001
            pass
        self.set_active(entries[0].id)
        return entries[0].id

    def set_active(self, bid: str) -> BoardEntry | None:
        e = self.get(bid)
        if not e:
            return None
        with self._lock:
            self._active = e.id
        self._save_state()
        return e

    # ---- add a board (adopt an existing KiCad repo via kb init) ----
    def add(self, repo: str) -> BoardEntry:
        """Run kb init's `init_board` on an existing KiCad repo, register the resulting
        config, set it active, and return its entry. Raises ValueError on a bad repo."""
        res = kbinit.init_board(repo, in_repo=True)
        cp = str(Path(res["config_path"]).resolve())
        with self._lock:
            if cp not in self._added:
                self._added.append(cp)
        self.discover()
        for e in self._entries.values():
            if e.config_path == cp:
                self.set_active(e.id)
                return e
        # config written outside the workspace glob — still discoverable via _added next scan
        self.discover()
        for e in self._entries.values():
            if e.config_path == cp:
                self.set_active(e.id)
                return e
        raise ValueError(f"added board but could not resolve its entry: {cp}")
