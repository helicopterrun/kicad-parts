"""catalog.py — the central, growing parts catalog (the master library).

`catalog.csv` is a superset of the per-project `approved_parts.csv`: the canonical 12
columns (in order, so they project straight back out) plus catalog-only columns. Each row
has a stable `id` (so wishlist ideas without an MPN still have a key) and a **stage** in the
maturity pipeline: `wishlist` (want to build) → `workbench` (symbol bound, being beautified)
→ `library` (final). Only `library` parts may be synced into a project's approved_parts.csv.

`sync_to_project` projects a row down to the 12 approved columns and APPENDS it to a
project's approved_parts.csv (never rewriting it — its human comment block is preserved).
"""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from .core import paths, fsutil

APPROVED_COLS = [
    "mpn", "manufacturer", "datasheet", "alt_mpn_1", "alt_mpn_2",
    "lifecycle_status", "preferred_distributor", "min_qty_price",
    "package", "value", "function", "notes",
]
CATALOG_EXTRA = [
    "id", "lib_id", "fp_id", "category", "kp_keywords", "symbol_source",
    "stage", "std_id", "no_mpn", "pin_count", "pad_count", "datasheet_path",
]
CATALOG_COLS = APPROVED_COLS + CATALOG_EXTRA

STAGES = ("wishlist", "workbench", "library")
_STAGE_IDX = {s: i for i, s in enumerate(STAGES)}
_LEGACY = {"candidate": "workbench", "approved": "library", "needs-symbol": "wishlist"}

_BANNER = (
    "# catalog.csv — the kicad-parts master library (superset of approved_parts.csv).\n"
    "# Managed by `kp` / the web wizard; `id` is the row key, `stage` is the pipeline\n"
    "# (wishlist -> workbench -> library). Only library parts sync to a project's\n"
    "# approved_parts.csv; the first 12 columns project there verbatim via `kp sync`.\n"
)


def _normalize_stage(v: str | None) -> str:
    v = (v or "").strip()
    v = _LEGACY.get(v, v)
    return v if v in STAGES else "wishlist"


def _is_true(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "y")


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_") or "part"


def _strip_comments(lines):
    return [ln for ln in lines if not ln.lstrip().startswith("#")]


def load() -> list[dict]:
    p = paths.catalog_csv()
    if not p.exists():
        return []
    rows = _strip_comments(p.read_text().splitlines())
    if not rows:
        return []
    out = list(csv.DictReader(rows))
    for r in out:
        r["stage"] = _normalize_stage(r.get("stage"))
        if not r.get("id"):
            r["id"] = r.get("mpn") or r.get("std_id") or _slug(r.get("lib_id") or r.get("function"))
    return out


def mtime() -> float:
    """Modification time of catalog.csv (0.0 if absent) — a cheap change signal for polling."""
    p = paths.catalog_csv()
    return p.stat().st_mtime if p.exists() else 0.0


def find(key: str) -> dict | None:
    """Find a row by its `id` or by its `mpn`."""
    for r in load():
        if r.get("id") == key or (r.get("mpn") and r.get("mpn") == key):
            return r
    return None


def _serialize(rows: list[dict]) -> str:
    buf = io.StringIO()
    buf.write(_BANNER)
    w = csv.DictWriter(buf, fieldnames=CATALOG_COLS, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: r.get(c, "") for c in CATALOG_COLS})
    return buf.getvalue()


def _assign_id(row: dict, existing: set[str]) -> str:
    rid = row.get("id") or row.get("mpn") or row.get("std_id") \
        or _slug(row.get("function") or row.get("lib_id") or row.get("notes"))
    base, n = rid, 2
    while rid in existing and rid != row.get("id"):
        rid = f"{base}-{n}"
        n += 1
    return rid


def upsert(row: dict) -> str:
    """Add or replace (by `id`) a catalog row. Returns the row id."""
    row = dict(row)
    row["stage"] = _normalize_stage(row.get("stage") or "wishlist")
    rows = load()
    rid = _assign_id(row, {r.get("id") for r in rows if r.get("id")})
    row["id"] = rid
    rows = [r for r in rows if r.get("id") != rid]
    rows.append({c: row.get(c, "") for c in CATALOG_COLS})
    rows.sort(key=lambda r: (_STAGE_IDX.get(r.get("stage"), 0), r.get("id", "")))
    fsutil.atomic_write_text(paths.catalog_csv(), _serialize(rows))
    return rid


def set_stage(key: str, stage: str) -> bool:
    if stage not in STAGES:
        raise ValueError(f"stage must be one of {STAGES}")
    rows = load()
    hit = False
    for r in rows:
        if r.get("id") == key or r.get("mpn") == key:
            r["stage"] = stage
            hit = True
    if hit:
        fsutil.atomic_write_text(paths.catalog_csv(), _serialize(rows))
    return hit


# back-compat alias
set_status = set_stage


def delete(key: str) -> bool:
    """Remove a row by its `id` or `mpn`. Returns True if something was removed."""
    rows = load()
    kept = [r for r in rows if not (r.get("id") == key or r.get("mpn") == key)]
    if len(kept) == len(rows):
        return False
    fsutil.atomic_write_text(paths.catalog_csv(), _serialize(kept))
    return True


def completeness(row: dict) -> tuple[bool, list[str]]:
    """What's still missing before a part may enter the Library stage.

    A `no_mpn` primitive (test point, mounting hole, power flag) is exempt from the
    footprint + MPN requirements — a bound symbol is enough.
    """
    missing = []
    if not row.get("lib_id"):
        missing.append("symbol (lib_id)")
    if _is_true(row.get("no_mpn")):
        return (not missing, missing)
    if not row.get("fp_id"):
        missing.append("footprint (fp_id)")
    if not row.get("mpn"):
        missing.append("MPN")
    # pad==pin is enforced only for scaffolded House symbols (where we own both the pins
    # and the footprint choice). Stock symbol/footprint pairings are author-validated and
    # legitimately differ (connectors with shield pads, crystals with GND pads, etc.).
    if row.get("symbol_source") == "house":
        pc, pad = row.get("pin_count"), row.get("pad_count")
        if pc not in (None, "") and pad not in (None, ""):
            try:
                if int(pc) != int(pad):
                    missing.append(f"pad/pin mismatch ({pad} pads vs {pc} pins)")
            except (TypeError, ValueError):
                pass
    return (not missing, missing)


def promote(key: str) -> tuple[bool, list[str]]:
    """Move a part to Library if complete; else return what's missing."""
    row = find(key)
    if not row:
        return False, ["not in catalog"]
    ok, missing = completeness(row)
    if not ok:
        return False, missing
    set_stage(row["id"], "library")
    return True, []


def _approved_mpns(approved_csv: Path) -> set[str]:
    if not approved_csv.exists():
        return set()
    rows = _strip_comments(approved_csv.read_text().splitlines())
    if not rows:
        return set()
    return {r.get("mpn", "").strip() for r in csv.DictReader(rows)}


def sync_to_project(key: str, product_root: str | Path) -> tuple[bool, str]:
    """Append the 12 approved columns for a part to <product_root>/approved_parts.csv.

    Refuses unless the part is at the `library` stage. Skips if the MPN is already present.
    Never rewrites the file — only appends one CSV row, preserving its comment block.
    """
    row = find(key)
    if not row:
        return False, f"{key} not in catalog"
    if _normalize_stage(row.get("stage")) != "library":
        return False, f"{key} is '{row.get('stage')}', not Library — promote it first"
    mpn = row.get("mpn", "").strip()
    if not mpn:
        return False, f"{key} has no MPN to sync"
    root = Path(product_root)
    approved = root / "approved_parts.csv"
    if not approved.exists():
        return False, f"no approved_parts.csv under {root}"
    if mpn in _approved_mpns(approved):
        return False, f"{mpn} already in {approved.name}"

    buf = io.StringIO()
    csv.writer(buf).writerow([row.get(c, "") for c in APPROVED_COLS])
    line = buf.getvalue()
    text = approved.read_text()
    if not text.endswith("\n"):
        line = "\n" + line
    with open(approved, "a", encoding="utf-8") as f:
        f.write(line)
    return True, f"appended {mpn} to {approved}"


# ── CLI ────────────────────────────────────────────────────────────────────────
def _label(r: dict) -> str:
    return r.get("mpn") or r.get("lib_id") or r.get("function") or r.get("id") or "?"


def _run_catalog(args) -> int:
    action = getattr(args, "cat_action", None)
    if action == "add":
        row = {k: getattr(args, k) or "" for k in
               ("mpn", "manufacturer", "value", "package", "function",
                "lib_id", "fp_id", "category", "datasheet", "notes")}
        row["kp_keywords"] = args.keywords or ""
        row["symbol_source"] = args.symbol_source
        row["stage"] = args.stage
        row["no_mpn"] = "true" if args.no_mpn else ""
        row["lifecycle_status"] = args.lifecycle or "active"
        row["preferred_distributor"] = args.distributor or "lcsc"
        rid = upsert(row)
        print(f"✓ {rid} ({row['stage']}) saved to {paths.catalog_csv()}")
        return 0
    # default: list, grouped by stage
    rows = load()
    if not rows:
        print("· catalog is empty")
        return 0
    for st in STAGES:
        group = [r for r in rows if r.get("stage") == st]
        if not group:
            continue
        print(f"== {st} ({len(group)}) ==")
        for r in group:
            print(f"  {r.get('id',''):<24} {_label(r):<24} "
                  f"{r.get('lib_id',''):<38} {r.get('fp_id','')}")
    return 0


def _run_stage(args) -> int:
    if set_stage(args.id, args.stage):
        print(f"✓ {args.id} -> {args.stage}")
        return 0
    print(f"✗ {args.id} not in catalog")
    return 1


def _run_promote(args) -> int:
    ok, missing = promote(args.id)
    if ok:
        print(f"✓ {args.id} -> library")
        return 0
    print(f"✗ cannot promote {args.id} — missing: {', '.join(missing)}")
    return 1


def _run_lookup(args) -> int:
    r = find(args.mpn)
    if not r:
        print(f"✗ {args.mpn} not in catalog")
        return 1
    for k in ("id", "mpn", "stage", "lib_id", "fp_id", "value", "package", "datasheet"):
        print(f"{k+':':<10}{r.get(k,'')}")
    if r.get("lib_id") and r.get("fp_id"):
        print("\nblock-spec component:")
        print(f'  {{"ref": "U?", "lib_id": "{r["lib_id"]}", '
              f'"value": "{r.get("value","")}", "mpn": "{r.get("mpn","")}", '
              f'"footprint": "{r["fp_id"]}"}}')
    return 0


def _run_sync(args) -> int:
    changed, msg = sync_to_project(args.id, args.product_root)
    print(("✓ " if changed else "· ") + msg)
    return 0 if changed else 1


def add_parser(sub):
    pc = sub.add_parser("catalog", help="manage the master parts catalog")
    acts = pc.add_subparsers(dest="cat_action")
    acts.add_parser("list", help="list catalog parts by stage").set_defaults(func=_run_catalog)
    pa = acts.add_parser("add", help="add/replace a catalog part")
    pa.add_argument("--mpn", default="")
    pa.add_argument("--lib-id", dest="lib_id", default="")
    pa.add_argument("--fp-id", dest="fp_id", default="")
    pa.add_argument("--manufacturer", default="")
    pa.add_argument("--value", default="")
    pa.add_argument("--package", default="")
    pa.add_argument("--function", default="")
    pa.add_argument("--category", default="")
    pa.add_argument("--keywords", default="")
    pa.add_argument("--datasheet", default="")
    pa.add_argument("--notes", default="")
    pa.add_argument("--lifecycle", default="active")
    pa.add_argument("--distributor", default="lcsc")
    pa.add_argument("--symbol-source", dest="symbol_source",
                    choices=("stock", "house"), default="stock")
    pa.add_argument("--stage", choices=STAGES, default="wishlist")
    pa.add_argument("--no-mpn", dest="no_mpn", action="store_true",
                    help="primitive with no MPN (test point, mounting hole, power flag)")
    pa.set_defaults(func=_run_catalog)
    pc.set_defaults(func=_run_catalog)

    ps = sub.add_parser("stage", help="move a part to a pipeline stage")
    ps.add_argument("id")
    ps.add_argument("stage", choices=STAGES)
    ps.set_defaults(func=_run_stage)

    pp = sub.add_parser("promote", help="promote a part to Library (gated on completeness)")
    pp.add_argument("id")
    pp.set_defaults(func=_run_promote)

    pl = sub.add_parser("lookup", help="print a part's lib_id/fp_id (for a block spec)")
    pl.add_argument("mpn")
    pl.set_defaults(func=_run_lookup)

    psy = sub.add_parser("sync", help="append a Library part to a project's approved_parts.csv")
    psy.add_argument("id")
    psy.add_argument("product_root", help="path to the product repo (holds approved_parts.csv)")
    psy.set_defaults(func=_run_sync)
