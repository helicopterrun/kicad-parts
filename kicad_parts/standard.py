"""standard.py — a shipped checklist of bog-standard parts that seeds the Wishlist.

Every entry is verified to resolve to a real stock symbol + footprint on this machine.
`add_to_wishlist` creates a pre-filled `wishlist`-stage catalog row (stamping pin/pad counts
so the promote gate can check pad==pin later).
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_bench.core import footprints as _fp

from . import catalog, preview

_DATA = Path(__file__).parent / "data" / "standard_parts.json"


def load() -> list[dict]:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def _coverage_index():
    by_std, by_libfp = {}, {}
    for r in catalog.load():
        if r.get("std_id"):
            by_std[r["std_id"]] = r
        by_libfp.setdefault((r.get("lib_id"), r.get("fp_id")), r)
    return by_std, by_libfp


def with_coverage() -> list[dict]:
    """Each shipped entry + whether/where it already lives in the catalog."""
    by_std, by_libfp = _coverage_index()
    out = []
    for e in load():
        row = by_std.get(e["id"]) or by_libfp.get((e.get("lib_id"), e.get("fp_id", "")))
        out.append({**e,
                    "stage": (row or {}).get("stage"),
                    "in_catalog": bool(row),
                    "row_id": (row or {}).get("id")})
    return out


def resolves(entry: dict) -> tuple[bool, bool]:
    """(symbol_resolves, footprint_resolves) for an entry — used by `kp verify`."""
    from . import index
    sym = entry["lib_id"] in {r.lib_id for r in index.build()}
    fp_id = entry.get("fp_id", "")
    fp_ok = (not fp_id) or (_fp.resolve_path(fp_id, {}, _fp.system_footprint_dir()) is not None)
    return sym, fp_ok


def add_to_wishlist(std_id: str) -> tuple[bool, str]:
    entry = next((e for e in load() if e["id"] == std_id), None)
    if not entry:
        return False, f"unknown standard part {std_id}"
    for r in catalog.load():
        if r.get("std_id") == std_id:
            return False, f"{std_id} already in catalog ({r.get('stage')})"
    pin_count = preview.symbol_pin_count(entry["lib_id"])
    pad_count = None
    if entry.get("fp_id"):
        src = _fp.resolve_path(entry["fp_id"], {}, _fp.system_footprint_dir())
        if src:
            pad_count = _fp.pad_count(src)
    row = {
        "id": std_id, "std_id": std_id,
        "lib_id": entry["lib_id"], "fp_id": entry.get("fp_id", ""),
        "category": entry.get("category", ""), "function": entry.get("name", ""),
        "value": entry.get("value", ""), "notes": entry.get("description", ""),
        "symbol_source": "house" if entry["lib_id"].startswith("House:") else "stock",
        "no_mpn": "true" if entry.get("no_mpn") else "",
        "stage": "wishlist",
        "pin_count": "" if pin_count is None else str(pin_count),
        "pad_count": "" if pad_count is None else str(pad_count),
    }
    return True, catalog.upsert(row)


def seed() -> list[str]:
    added = []
    for e in load():
        ok, rid = add_to_wishlist(e["id"])
        if ok:
            added.append(rid)
    return added


# ── CLI ────────────────────────────────────────────────────────────────────────
def _run_standard(args) -> int:
    action = getattr(args, "std_action", None)
    if action == "add":
        ok, msg = add_to_wishlist(args.id)
        print(("✓ added " + msg + " to wishlist") if ok else ("· " + msg))
        return 0 if ok else 1
    if action == "seed":
        added = seed()
        print(f"✓ added {len(added)} part(s) to wishlist")
        return 0
    cov = with_coverage()
    for e in cov:
        if e["stage"] == "library":
            mark = "✓ library"
        elif e["stage"]:
            mark = "◐ " + e["stage"]
        else:
            mark = "○ not added"
        print(f"  {mark:<14} {e['id']:<14} {e['name']:<30} {e['lib_id']}")
    n_cov = sum(1 for e in cov if e["in_catalog"])
    print(f"  -- {len(cov)} standard parts, {n_cov} in catalog")
    return 0


def add_parser(sub):
    p = sub.add_parser("standard", help="the bog-standard parts checklist (seed the Wishlist)")
    acts = p.add_subparsers(dest="std_action")
    acts.add_parser("list", help="list standard parts + coverage").set_defaults(func=_run_standard)
    pa = acts.add_parser("add", help="add a standard part to the Wishlist")
    pa.add_argument("id")
    pa.set_defaults(func=_run_standard)
    acts.add_parser("seed", help="add every not-yet-present standard part to the Wishlist").set_defaults(func=_run_standard)
    p.set_defaults(func=_run_standard)
