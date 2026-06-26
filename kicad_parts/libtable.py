"""libtable.py — idempotently register libraries in KiCad's global lib-tables.

The machine's global `sym-lib-table` / `fp-lib-table` are empty, so headless KiCad /
kicad-cli resolve no library at all — which is exactly why parts can't be placed by
`lib_id` today. `kp init-libs --stock` registers all 222 stock symbol libs + 155
footprint libs; `kp register-house` adds the House lib. Both are idempotent (skip
nicknames already present) and back up the table before the first append.
"""
from __future__ import annotations

from pathlib import Path

from kicad_bench.core.schparse import _LIB_ENTRY

from . import houselib
from .core import paths, fsutil


def _present_nicks(text: str) -> set[str]:
    return {m.group(1) for m in _LIB_ENTRY.finditer(text)}


def _merge(table: Path, kind: str, entries: list[tuple[str, str]]) -> list[str]:
    """Add (nick, uri) entries to a lib-table. kind: 'sym' or 'fp'. Returns added nicks."""
    head = "sym_lib_table" if kind == "sym" else "fp_lib_table"
    existing = ""
    if table.exists() and table.stat().st_size:
        existing = table.read_text()
    present = _present_nicks(existing) if existing.strip() else set()
    if not existing.strip():
        existing = f"({head}\n  (version 7)\n)\n"

    new_lines, added = [], []
    for nick, uri in entries:
        if nick in present:
            continue
        present.add(nick)
        new_lines.append(
            f'  (lib (name "{nick}")(type "KiCad")(uri "{uri}")(options "")(descr ""))'
        )
        added.append(nick)

    if not new_lines:
        return added

    trimmed = existing.rstrip()
    idx = trimmed.rfind(")")  # closing paren of the whole table
    merged = trimmed[:idx].rstrip() + "\n" + "\n".join(new_lines) + "\n)\n"

    if table.exists() and table.stat().st_size:
        bak = table.with_name(table.name + ".bak")
        if not bak.exists():
            bak.write_text(existing)
    fsutil.atomic_write_text(table, merged)
    return added


def init_stock() -> dict:
    """Register every stock .kicad_sym and .pretty into the global tables."""
    sym_dir = paths.stock_symbols_dir()
    fp_dir = paths.stock_footprints_dir()
    st, ft = paths.global_sym_lib_table(), paths.global_fp_lib_table()
    out = {"symbols": [], "footprints": []}
    if sym_dir and st:
        entries = [(p.stem, str(p.resolve())) for p in sorted(sym_dir.glob("*.kicad_sym"))]
        out["symbols"] = _merge(st, "sym", entries)
    if fp_dir and ft:
        entries = [(p.stem, str(p.resolve())) for p in sorted(fp_dir.glob("*.pretty"))]
        out["footprints"] = _merge(ft, "fp", entries)
    return out


def register_house() -> dict:
    """Register the House symbol + footprint libs (creating the skeleton if needed)."""
    houselib.ensure_skeleton()
    st, ft = paths.global_sym_lib_table(), paths.global_fp_lib_table()
    out = {"symbols": [], "footprints": []}
    if st:
        out["symbols"] = _merge(st, "sym",
                                [(houselib.HOUSE_NICK, str(paths.house_sym().resolve()))])
    if ft:
        out["footprints"] = _merge(ft, "fp",
                                   [(houselib.HOUSE_NICK, str(paths.house_pretty().resolve()))])
    return out


# ── CLI ────────────────────────────────────────────────────────────────────────
def _run_init(args) -> int:
    if not paths.kicad_config_dir():
        print("✗ no KiCad config dir found (cannot locate the global lib-tables)")
        return 2
    res = init_stock()
    print(f"✓ symbols:   +{len(res['symbols'])} registered")
    print(f"✓ footprints: +{len(res['footprints'])} registered")
    if not res["symbols"] and not res["footprints"]:
        print("· nothing to do (already registered)")
    return 0


def _run_register_house(args) -> int:
    if not paths.kicad_config_dir():
        print("✗ no KiCad config dir found")
        return 2
    res = register_house()
    n = len(res["symbols"]) + len(res["footprints"])
    print(f"✓ House registered ({n} new lib-table entr{'y' if n == 1 else 'ies'})")
    print(f"  sym: {paths.house_sym()}")
    print(f"  fp:  {paths.house_pretty()}")
    return 0


def add_parser(sub):
    pi = sub.add_parser("init-libs", help="register stock KiCad libs into the global lib-tables")
    pi.add_argument("--stock", action="store_true",
                    help="register all stock symbol + footprint libraries")
    pi.set_defaults(func=_run_init)

    ph = sub.add_parser("register-house", help="register the House library in the global lib-tables")
    ph.set_defaults(func=_run_register_house)
