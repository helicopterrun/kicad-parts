"""preview.py — render a single symbol or footprint to SVG via kicad-cli.

`kicad-cli sym export svg` writes one SVG *per symbol into an output directory* (there is
no single-file flag and no PNG for symbols), so we export into a temp dir and read the
produced file back. SVG embeds directly into the web UI — no rasterization needed.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from kicad_bench.core import cli
from kicad_bench.core import footprints

from .core import paths, sexpr


class PreviewError(RuntimeError):
    pass


# The flatpak kicad-cli sandbox only grants /tmp — the stock libraries live under
# /var/lib/flatpak/... (via the /usr/share/kicad symlink) and are NOT readable. So we
# stage any input lib into a /tmp cache before exporting. Big stock files are cached by
# mtime+size; tiny footprints are just (re)copied.
def _stage_dir() -> Path:
    d = Path(tempfile.gettempdir()) / "kicad-parts-stage"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _stage_sym(src: Path) -> Path:
    st = src.stat()
    dst = _stage_dir() / f"{src.stem}.{int(st.st_mtime)}.{st.st_size}.kicad_sym"
    if not dst.exists():
        shutil.copyfile(src, dst)
    return dst


def _stage_fp(pretty: Path, name: str) -> Path:
    """Copy one .kicad_mod into a /tmp .pretty dir and return that dir."""
    mod = pretty / f"{name}.kicad_mod"
    if not mod.exists():
        raise PreviewError(f"footprint file not found: {mod}")
    d = _stage_dir() / f"{pretty.stem}.pretty"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(mod, d / f"{name}.kicad_mod")
    return d


def resolve_symbol(lib_id: str) -> tuple[Path, str]:
    """'Lib:Name' -> (.kicad_sym path, symbol name). House, imported, and stock supported."""
    if ":" not in lib_id:
        raise PreviewError(f"not a lib_id: {lib_id!r} (expected 'Lib:Name')")
    lib, name = lib_id.split(":", 1)
    if lib == "House":
        return paths.house_sym(), name
    imports = paths.imported_libraries_dir()
    if imports.exists():
        matches = sorted(imports.rglob(f"{lib}.kicad_sym"))
        if matches:
            return matches[0], name
    sym_dir = paths.stock_symbols_dir()
    if not sym_dir:
        raise PreviewError("no stock symbol dir")
    f = sym_dir / f"{lib}.kicad_sym"
    if not f.exists():
        raise PreviewError(f"library not found: {lib}")
    return f, name


_PIN_RE = re.compile(r'\(pin\s+[A-Za-z_]+\s')
_TOPSYM_RE = re.compile(r'\n\t\(symbol "')
_NAME_RE = re.compile(r'\(symbol\s+"([^"]+)"')
_EXTENDS_RE = re.compile(r'\(extends\s+"([^"]+)"')


def _block_map(text: str) -> dict[str, str]:
    """name -> raw top-level symbol block (sliced by single-tab indent; paren-scan fallback)."""
    starts = [m.start() + 1 for m in _TOPSYM_RE.finditer(text)]
    if starts:
        starts.append(len(text))
        chunks = [text[starts[i]:starts[i + 1]] for i in range(len(starts) - 1)]
    else:
        chunks = sexpr.top_level_symbol_blocks(text)
    blocks = {}
    for b in chunks:
        m = _NAME_RE.match(b.lstrip())
        if m:
            blocks[m.group(1)] = b
    return blocks


def _pins_from_block(block: str) -> list[dict]:
    try:
        node = sexpr.parse_sexpr(block)
    except Exception:
        return []
    out = []
    for pin in sexpr.walk_pins(node):
        num = sexpr.first(pin, "number")
        nm = sexpr.first(pin, "name")
        out.append({
            "number": num[1] if num and len(num) > 1 else "",
            "name": nm[1] if nm and len(nm) > 1 else "",
            "etype": pin[1] if len(pin) > 1 else "",
        })
    return out


def symbol_pins(lib_id: str) -> list[dict] | None:
    """Pins of a symbol [{number,name,etype}], resolving `extends` (derived inherit base
    pins). Returns None if the symbol can't be resolved, [] if it genuinely has no pins."""
    try:
        sym_file, name = resolve_symbol(lib_id)
    except PreviewError:
        return None
    if not sym_file.exists():
        return None
    blocks = _block_map(sym_file.read_text(encoding="utf-8", errors="ignore"))
    cur, seen = name, set()
    while cur and cur not in seen:
        seen.add(cur)
        b = blocks.get(cur)
        if b is None:
            return None
        pins = _pins_from_block(b)
        if pins:
            return pins
        ext = _EXTENDS_RE.search(b)
        cur = ext.group(1) if ext else None
    return []


def symbol_pin_count(lib_id: str) -> int | None:
    pins = symbol_pins(lib_id)
    return None if pins is None else len(pins)


_REF_RE = re.compile(r'\(property\s+"Reference"\s+"([^"]*)"')


def symbol_reference(lib_id: str) -> str | None:
    """The symbol's reference prefix ("R", "C", "U", "J" ...), following `extends`.
    None if the symbol can't be resolved."""
    try:
        sym_file, name = resolve_symbol(lib_id)
    except PreviewError:
        return None
    if not sym_file.exists():
        return None
    blocks = _block_map(sym_file.read_text(encoding="utf-8", errors="ignore"))
    cur, seen = name, set()
    while cur and cur not in seen:
        seen.add(cur)
        b = blocks.get(cur)
        if b is None:
            return None
        m = _REF_RE.search(b)
        if m and m.group(1):
            return m.group(1).rstrip("?")
        ext = _EXTENDS_RE.search(b)
        cur = ext.group(1) if ext else None
    return None


def export_sym_svg(lib_id: str) -> bytes:
    cli._require()
    sym_file, name = resolve_symbol(lib_id)
    staged = _stage_sym(sym_file)
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run(
            ["kicad-cli", "sym", "export", "svg", "-o", d, "-s", name, str(staged)],
            capture_output=True, text=True,
        )
        svgs = sorted(Path(d).glob("*.svg"))
        if not svgs:
            raise PreviewError(f"symbol SVG export produced nothing for {lib_id}:\n{r.stderr.strip()}")
        chosen = next((p for p in svgs if name.lower() in p.stem.lower()), svgs[0])
        return chosen.read_bytes()


def resolve_footprint(fp_id: str) -> tuple[Path, str]:
    """'Lib:Name' -> (.pretty dir, footprint name). House, imported, and stock supported."""
    if ":" not in fp_id:
        raise PreviewError(f"not an fp_id: {fp_id!r}")
    lib, name = fp_id.split(":", 1)
    if lib == "House":
        return paths.house_pretty(), name
    imports = paths.imported_libraries_dir()
    if imports.exists():
        matches = sorted(imports.rglob(f"{lib}.pretty"))
        if matches:
            return matches[0], name
    sysdir = footprints.system_footprint_dir()
    if not sysdir:
        raise PreviewError("no stock footprint dir")
    d = sysdir / f"{lib}.pretty"
    if not d.exists():
        raise PreviewError(f"footprint library not found: {lib}")
    return d, name


def export_fp_svg(fp_id: str) -> bytes:
    cli._require()
    pretty, name = resolve_footprint(fp_id)
    staged = _stage_fp(pretty, name)
    with tempfile.TemporaryDirectory() as d:
        r = subprocess.run(
            ["kicad-cli", "fp", "export", "svg", "-o", d, "--footprint", name, str(staged)],
            capture_output=True, text=True,
        )
        svgs = sorted(Path(d).glob("*.svg"))
        if not svgs:
            raise PreviewError(f"footprint SVG export produced nothing for {fp_id}:\n{r.stderr.strip()}")
        chosen = next((p for p in svgs if name.lower() in p.stem.lower()), svgs[0])
        return chosen.read_bytes()


# ── footprint matching for the wizard's "attach footprint" step ─────────────────
def suggest_footprints(fp_filters: str, limit: int = 30) -> list[str]:
    """Stock fp_ids whose Name matches any of a symbol's ki_fp_filters globs."""
    import fnmatch
    sysdir = footprints.system_footprint_dir()
    if not sysdir or not fp_filters.strip():
        return []
    globs = fp_filters.split()
    out = []
    for pretty in sorted(sysdir.glob("*.pretty")):
        lib = pretty.stem
        for mod in pretty.glob("*.kicad_mod"):
            nm = mod.stem
            if any(fnmatch.fnmatch(nm, g) for g in globs):
                out.append(f"{lib}:{nm}")
                if len(out) >= limit:
                    return out
    return out


def search_footprints(query: str, limit: int = 40) -> list[str]:
    """Free-text substring search over imported + stock footprint names."""
    sysdir = footprints.system_footprint_dir()
    roots = []
    imports = paths.imported_libraries_dir()
    if imports.exists():
        roots.append(imports)
    if sysdir:
        roots.append(sysdir)
    if not roots:
        return []
    q = query.lower().strip()
    out = []
    for root in roots:
        for pretty in sorted(root.rglob("*.pretty")):
            lib = pretty.stem
            for mod in pretty.glob("*.kicad_mod"):
                if q in mod.stem.lower() or q in lib.lower():
                    out.append(f"{lib}:{mod.stem}")
                if len(out) >= limit:
                    return out
    return out


# ── CLI (mostly for testing/headless use) ──────────────────────────────────────
def _run_preview_sym(args) -> int:
    try:
        data = export_sym_svg(args.lib_id)
    except (PreviewError, cli.KicadCliError) as e:
        print(f"✗ {e}")
        return 2
    if args.out:
        Path(args.out).write_bytes(data)
        print(f"✓ {len(data)} bytes -> {args.out}")
    else:
        print(data.decode("utf-8", "ignore")[:200])
    return 0


def _run_preview_fp(args) -> int:
    try:
        data = export_fp_svg(args.fp_id)
    except (PreviewError, cli.KicadCliError) as e:
        print(f"✗ {e}")
        return 2
    if args.out:
        Path(args.out).write_bytes(data)
        print(f"✓ {len(data)} bytes -> {args.out}")
    else:
        print(data.decode("utf-8", "ignore")[:200])
    return 0


def add_parser(sub):
    ps = sub.add_parser("preview-sym", help="export a symbol to SVG (Lib:Name)")
    ps.add_argument("lib_id")
    ps.add_argument("--out", help="write SVG here (default: print head)")
    ps.set_defaults(func=_run_preview_sym)

    pf = sub.add_parser("preview-fp", help="export a footprint to SVG (Lib:Name)")
    pf.add_argument("fp_id")
    pf.add_argument("--out", help="write SVG here (default: print head)")
    pf.set_defaults(func=_run_preview_fp)
