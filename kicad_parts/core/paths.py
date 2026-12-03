"""paths.py — canonical locations for the kicad-parts data + the KiCad libraries.

Unlike kicad-bench (which is per-board and config-driven), kicad-parts has a single
home directory holding the house library + catalog + search-index cache, plus the
machine's stock KiCad libraries. All locations are derivable (with env overrides), so
no per-project config file is needed.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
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


def _version_key(d: Path) -> tuple:
    """Sort key so "10.0" > "9.0" (a plain string sort gets that wrong)."""
    return tuple(int(n) for n in re.findall(r"\d+", d.name)) or (-1,)


def _kicad_share_dirs() -> list[Path]:
    """Candidate <kicad>/share/kicad dirs for this OS, best guess first."""
    out: list[Path] = []
    cli = shutil.which("kicad-cli")
    if cli:  # <install>/bin/kicad-cli(.exe) -> <install>/share/kicad
        out.append(Path(cli).resolve().parent.parent / "share" / "kicad")
    sysname = platform.system()
    if sysname == "Windows":
        root = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "KiCad"
        if root.exists():
            vers = sorted((d for d in root.iterdir() if d.is_dir()), key=_version_key, reverse=True)
            out += [v / "share" / "kicad" for v in vers]
    elif sysname == "Darwin":
        out.append(Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport"))
    else:
        out.append(Path("/usr/share/kicad"))
    return out


def stock_symbols_dir() -> Path | None:
    """The bundled KiCad symbol libraries (222 .kicad_sym)."""
    env = os.environ.get("KICAD_SYMBOL_DIR") or os.environ.get("KICAD9_SYMBOL_DIR")
    if env:
        p = Path(env)
        return p if p.exists() else None
    fp = stock_footprints_dir()
    cands = ([fp.parent / "symbols"] if fp else []) + [d / "symbols" for d in _kicad_share_dirs()]
    for p in cands:
        if p.is_dir():
            return p
    return None


def stock_footprints_dir() -> Path | None:
    """The bundled KiCad footprint libraries (155 .pretty). Reuses kicad_bench."""
    return _fp.system_footprint_dir()


def _kicad_config_base() -> Path:
    """<config>/kicad for this OS.

    KiCad's own KICAD_CONFIG_HOME wins, then an explicitly set XDG_CONFIG_HOME (on any
    OS — `kp verify` and the tests use it to sandbox the lib-tables), then the OS
    default: %APPDATA%/kicad, ~/Library/Preferences/kicad, or ~/.config/kicad.
    """
    env = os.environ.get("KICAD_CONFIG_HOME")
    if env:
        return Path(env).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "kicad"
    sysname = platform.system()
    if sysname == "Windows":
        return Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "kicad"
    if sysname == "Darwin":
        return Path.home() / "Library" / "Preferences" / "kicad"
    return Path.home() / ".config" / "kicad"


def kicad_config_dir() -> Path | None:
    """The active KiCad config dir holding the global sym-lib-table / fp-lib-table.

    Picks the highest version subdir under <config>/kicad (e.g. .../kicad/10.99).
    """
    base = _kicad_config_base()
    if not base.exists():
        return None
    subs = sorted((d for d in base.iterdir() if d.is_dir() and _version_key(d) != (-1,)),
                  key=_version_key)
    return subs[-1] if subs else None


def global_sym_lib_table() -> Path | None:
    d = kicad_config_dir()
    return (d / "sym-lib-table") if d else None


def global_fp_lib_table() -> Path | None:
    d = kicad_config_dir()
    return (d / "fp-lib-table") if d else None
