"""importer.py — pull a board's saved custom symbols + footprints into House + catalog.

A KiCad project accumulates custom/imported parts in project-local symbol libs (e.g.
`Library/0_External.kicad_sym`, `Library/0_Texas_Instruments.kicad_sym`) with matching
`.pretty` footprint dirs. This copies each such symbol into the House library, copies its
footprint into `House.pretty/`, copies the referenced datasheet PDF into `Datasheets/`,
and records a catalog row (default stage: `workbench`). Generic stock-equivalent default
libs (Project_Defaults: R/C/L) and graphics/logos/fiducials are skipped.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from . import houselib, catalog, preview
from .core import sexpr, paths
from kicad_bench.core import footprints as _fp

# Project libs that are generic/stock-equivalent or non-part — don't import.
_SKIP_LIB = re.compile(r"project_defaults|graphics|logos|fiducial", re.I)
_FP_RE = re.compile(r'(\(property\s+"Footprint"\s+")(?:[^"\\]|\\.)*(")')


def _prop(block: str, key: str) -> str:
    m = re.search(r'\(property\s+"%s"\s+"((?:[^"\\]|\\.)*)"' % re.escape(key), block)
    return m.group(1).replace('\\"', '"').replace("\\\\", "\\") if m else ""


def project_sym_libs(root: Path) -> list[Path]:
    """Custom symbol libs in the project that actually contain symbols."""
    cands: list[Path] = []
    if (root / "Library").is_dir():
        cands += sorted((root / "Library").glob("*.kicad_sym"))
    cands += sorted((root / "Imported CAD").glob("*/*.kicad_sym"))
    out = []
    for f in cands:
        if _SKIP_LIB.search(f.name):
            continue
        try:
            if "\t(symbol " in f.read_text(errors="ignore", encoding="utf-8"):
                out.append(f)
        except OSError:
            pass
    return out


def _find_fp(root: Path, fp_id: str) -> Path | None:
    name = fp_id.split(":", 1)[1] if ":" in fp_id else fp_id
    if not name:
        return None
    for d in list((root / "Library").glob("*.pretty")) + list((root / "Imported CAD").glob("*/*.pretty")):
        cand = d / f"{name}.kicad_mod"
        if cand.exists():
            return cand
    return None


def _resolve_ds(root: Path, ds: str) -> Path | None:
    if not ds or ds.lower().startswith("http"):
        return None
    name = ds.replace("\\", "/").split("/")[-1]
    cand = root / "Datasheets" / name
    return cand if cand.exists() else None


def import_board(root: str | Path, stage: str = "workbench",
                 copy_datasheets: bool = True) -> dict:
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"not a directory: {root}")
    houselib.ensure_skeleton()
    paths.house_pretty().mkdir(parents=True, exist_ok=True)
    summary = {"imported": [], "no_footprint": [], "libs": []}

    for lib in project_sym_libs(root):
        summary["libs"].append(lib.name)
        text = lib.read_text(errors="ignore", encoding="utf-8")
        for block in sexpr.top_level_symbol_blocks(text):
            m = re.match(r'\s*\(symbol\s+"([^"]+)"', block)
            if not m:
                continue
            name = m.group(1)
            fp_prop = _prop(block, "Footprint")
            fp_name = fp_prop.split(":", 1)[1] if ":" in fp_prop else fp_prop

            # copy the footprint into House.pretty, rewrite the symbol's Footprint prop
            house_fp = ""
            block_out = block
            if fp_name:
                src = _find_fp(root, fp_prop)
                if src:
                    shutil.copyfile(src, paths.house_pretty() / f"{fp_name}.kicad_mod")
                    house_fp = f"House:{fp_name}"
                    block_out = _FP_RE.sub(lambda mm: mm.group(1) + house_fp + mm.group(2),
                                           block, count=1)
                else:
                    summary["no_footprint"].append(name)

            houselib.add_symbol(block_out)
            lib_id = f"House:{name}"

            # datasheet PDF → Datasheets/
            ds = _prop(block, "Datasheet")
            ds_file = ds if ds.lower().startswith("http") else ""
            cand = _resolve_ds(root, ds)
            if cand and copy_datasheets:
                paths.datasheets_dir().mkdir(parents=True, exist_ok=True)
                shutil.copyfile(cand, paths.datasheets_dir() / cand.name)
                ds_file = cand.name

            pc = preview.symbol_pin_count(lib_id)
            pad = None
            if house_fp:
                mod = paths.house_pretty() / f"{fp_name}.kicad_mod"
                pad = _fp.pad_count(mod) if mod.exists() else None
            # custom/imported symbols vary: 0_External carries an MPN property, the TI lib
            # leaves it on the symbol name (Value == part number). Fall back to the name.
            mpn = _prop(block, "MPN") or name
            lcsc = _prop(block, "LCSC Part") or _prop(block, "LCSC")
            row = {
                "id": mpn,
                "mpn": mpn,
                "manufacturer": _prop(block, "Manufacturer"),
                "value": _prop(block, "Value"),
                "function": _prop(block, "Description") or name,
                "lib_id": lib_id,
                "fp_id": house_fp,
                "category": f"Imported ({root.name})",
                "kp_keywords": _prop(block, "ki_keywords"),
                "symbol_source": "house",
                "stage": stage,
                "lifecycle_status": "active",
                "preferred_distributor": "lcsc",
                "notes": (f"LCSC {lcsc}; " if lcsc else "") + f"imported from {root.name}",
                "datasheet": ds_file,
                "datasheet_path": ds_file,
                "pin_count": "" if pc is None else str(pc),
                "pad_count": "" if pad is None else str(pad),
            }
            catalog.upsert(row)
            summary["imported"].append(row["id"])
    return summary


# ── CLI ────────────────────────────────────────────────────────────────────────
def _run(args) -> int:
    try:
        s = import_board(args.root, stage=args.stage, copy_datasheets=not args.no_datasheets)
    except ValueError as e:
        print(f"✗ {e}")
        return 2
    print(f"✓ imported {len(s['imported'])} part(s) from {len(s['libs'])} lib(s) "
          f"({', '.join(s['libs'])}) → stage '{args.stage}'")
    if s["no_footprint"]:
        print(f"  ! {len(s['no_footprint'])} without a resolvable footprint: "
              f"{', '.join(s['no_footprint'])}")
    for pid in s["imported"]:
        print(f"  · {pid}")
    return 0


def add_parser(sub):
    p = sub.add_parser("import-board",
                       help="import a board's saved custom symbols + footprints into House + catalog")
    p.add_argument("root", help="path to the board repo (holds Library/*.kicad_sym etc.)")
    p.add_argument("--stage", choices=("wishlist", "workbench", "library"), default="workbench")
    p.add_argument("--no-datasheets", action="store_true", help="don't copy datasheet PDFs")
    p.set_defaults(func=_run)
