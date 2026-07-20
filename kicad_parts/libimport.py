"""Import external KiCad symbol/footprint libraries into the local house library area."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import index
from .core import paths

_SLUG_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _slug(value: str) -> str:
    out = _SLUG_RE.sub("-", value.strip()).strip("-._")
    return out or "imported-library"


def _source_root(source: str, name: str) -> tuple[Path, tempfile.TemporaryDirectory | None]:
    src = source.strip()
    if not src:
        raise ValueError("source is required")
    if src.startswith("https://") or src.startswith("git@"):
        tmp = tempfile.TemporaryDirectory(prefix="kp-lib-import-")
        dest = Path(tmp.name) / (name or "repo")
        try:
            subprocess.run(["git", "clone", "--quiet", src, str(dest)], check=True,
                           capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            tmp.cleanup()
            raise ValueError("git clone timed out")
        except (OSError, subprocess.CalledProcessError) as ex:
            tmp.cleanup()
            err = getattr(ex, "stderr", "") or str(ex)
            raise ValueError(err.strip() or "git clone failed")
        return dest, tmp
    p = Path(src).expanduser().resolve()
    if not p.exists():
        raise ValueError(f"source not found: {p}")
    return p, None


def _copy_symbol_libs(src: Path, dest: Path, prefix: str) -> list[dict]:
    out = []
    for sym in sorted(src.rglob("*.kicad_sym")):
        text = sym.read_text(encoding="utf-8", errors="ignore")
        if "(kicad_symbol_lib" not in text[:300]:
            continue
        name = f"{prefix}-{_slug(sym.stem)}"
        target = dest / f"{name}.kicad_sym"
        shutil.copyfile(sym, target)
        out.append({"name": name, "path": str(target)})
    return out


def _copy_pretty_libs(src: Path, dest: Path, prefix: str) -> list[dict]:
    out = []
    for pretty in sorted(src.rglob("*.pretty")):
        mods = sorted(pretty.glob("*.kicad_mod"))
        if not mods:
            continue
        name = f"{prefix}-{_slug(pretty.stem)}"
        target = dest / f"{name}.pretty"
        shutil.copytree(pretty, target)
        out.append({"name": name, "path": str(target), "footprints": len(mods)})
    return out


def import_library(source: str, name: str = "") -> dict:
    root, tmp = _source_root(source, _slug(name))
    try:
        import_name = _slug(name or root.name.removesuffix(".git"))
        target = paths.imported_libraries_dir() / import_name
        if target.exists():
            raise FileExistsError(f"import already exists: {import_name}")
        target.mkdir(parents=True, exist_ok=False)
        symbols = _copy_symbol_libs(root, target, import_name)
        footprints = _copy_pretty_libs(root, target, import_name)
        if not symbols and not footprints:
            shutil.rmtree(target)
            raise ValueError("no .kicad_sym files or .pretty footprint libraries found")
        records = index.build(force=True)
        return {
            "name": import_name,
            "root": str(target),
            "symbols": symbols,
            "footprints": footprints,
            "indexed_symbols": sum(1 for r in records if r.source == "import"),
        }
    finally:
        if tmp:
            tmp.cleanup()
