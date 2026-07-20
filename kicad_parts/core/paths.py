"""paths.py — canonical locations for the kicad-parts data + the KiCad libraries.

Unlike kicad-bench (which is per-board and config-driven), kicad-parts has a single
home directory holding the house library + catalog + search-index cache, plus the
machine's stock KiCad libraries. All locations are derivable (with env overrides), so
no per-project config file is needed.
"""
from __future__ import annotations

import os
from pathlib import Path

from kicad_bench.core import footprints as _fp


def parts_root() -> Path:
    """The kicad-parts home dir (holds house-lib/, catalog.csv, .index/)."""
    env = os.environ.get("KICAD_PARTS_ROOT")
    if env:
        return Path(env).expanduser()
    # default: the repo root = parent of the package directory
    return Path(__file__).resolve().parents[2]


def house_lib_dir() -> Path:
    return parts_root() / "house-lib"


def house_sym() -> Path:
    return house_lib_dir() / "House.kicad_sym"


def house_pretty() -> Path:
    return house_lib_dir() / "House.pretty"


def imported_libraries_dir() -> Path:
    return house_lib_dir() / "Library" / "imports"


def catalog_csv() -> Path:
    return parts_root() / "catalog.csv"


def datasheets_dir() -> Path:
    return parts_root() / "Datasheets"


def boms_dir() -> Path:
    """Where BOM-builder projects live, one JSON file per project (boms/<slug>.json)."""
    return parts_root() / "boms"


def index_dir() -> Path:
    return parts_root() / ".index"


def index_cache() -> Path:
    return index_dir() / "symbols.json"


def stock_symbols_dir() -> Path | None:
    """The bundled KiCad symbol libraries (222 .kicad_sym)."""
    env = os.environ.get("KICAD_SYMBOL_DIR") or os.environ.get("KICAD9_SYMBOL_DIR")
    if env:
        p = Path(env)
        return p if p.exists() else None
    p = Path("/usr/share/kicad/symbols")
    return p if p.exists() else None


def stock_footprints_dir() -> Path | None:
    """The bundled KiCad footprint libraries (155 .pretty). Reuses kicad_bench."""
    return _fp.system_footprint_dir()


def kicad_config_dir() -> Path | None:
    """The active KiCad config dir holding the global sym-lib-table / fp-lib-table.

    Picks the highest version subdir under <config>/kicad (e.g. .../kicad/10.99).
    """
    base = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "kicad"
    if not base.exists():
        return None
    subs = sorted((d for d in base.iterdir() if d.is_dir()), key=lambda d: d.name)
    return subs[-1] if subs else None


def global_sym_lib_table() -> Path | None:
    d = kicad_config_dir()
    return (d / "sym-lib-table") if d else None


def global_fp_lib_table() -> Path | None:
    d = kicad_config_dir()
    return (d / "fp-lib-table") if d else None
