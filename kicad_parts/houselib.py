"""houselib.py — the on-disk house symbol + footprint libraries.

`House.kicad_sym` is a single growing symbol library; `House.pretty/` holds copied
footprints. Phase 1 provides the skeleton + format-version detection (so the lib-table
registration has something real to point at). Phase 2 adds `add_symbol` / `copy_footprint`.
"""
from __future__ import annotations

import datetime
import re
import shutil
from pathlib import Path

from .core import paths, sexpr
from .core import fsutil

HOUSE_NICK = "House"
_KEEP_SNAPSHOTS = 50


def _snapshot() -> None:
    """Copy the current House.kicad_sym into house-lib/.history/ before it is overwritten.

    Phone edits are easy to fat-finger; every write is therefore reversible from a
    timestamped snapshot. The newest `_KEEP_SNAPSHOTS` are retained.
    """
    sym = paths.house_sym()
    if not sym.exists():
        return
    hist = paths.house_lib_dir() / ".history"
    hist.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dst = hist / f"House.{ts}.kicad_sym"
    if not dst.exists():
        shutil.copy2(sym, dst)
    snaps = sorted(hist.glob("House.*.kicad_sym"))
    for old in snaps[:-_KEEP_SNAPSHOTS]:
        try:
            old.unlink()
        except OSError:
            pass


def _sym_version() -> str:
    """The .kicad_sym format version this KiCad uses (read from a stock lib)."""
    sym = paths.stock_symbols_dir()
    if sym:
        for f in sym.glob("*.kicad_sym"):
            try:
                m = re.search(r"\(version\s+(\d+)\)", f.read_text(encoding="utf-8")[:300])
                if m:
                    return m.group(1)
            except OSError:
                pass
            break
    return "20251024"


def header_text() -> str:
    return (f"(kicad_symbol_lib\n\t(version {_sym_version()})\n"
            f'\t(generator "kicad_parts")\n\t(generator_version "10.0")\n)\n')


def ensure_skeleton() -> None:
    """Create house-lib/, House.pretty/, and an empty House.kicad_sym if absent."""
    paths.house_lib_dir().mkdir(parents=True, exist_ok=True)
    paths.house_pretty().mkdir(parents=True, exist_ok=True)
    if not paths.house_sym().exists():
        fsutil.atomic_write_text(paths.house_sym(), header_text())


def symbol_names() -> list[str]:
    """Top-level symbol names currently in the house library."""
    sym = paths.house_sym()
    if not sym.exists():
        return []
    try:
        root = sexpr.parse_sexpr(sym.read_text(encoding="utf-8"))
    except Exception:
        return []
    return [s[1] for s in sexpr.children(root, "symbol")
            if len(s) > 1 and isinstance(s[1], str)]


# ── Phase 2: writers ──────────────────────────────────────────────────────────
def add_symbol(symbol_block: str) -> str:
    """Insert (or replace by name) one `(symbol "..." ...)` block into House.kicad_sym.

    `symbol_block` is the full S-expr text of a single top-level symbol. Returns the
    symbol name. Atomic rewrite that preserves every other symbol's bytes verbatim and
    the library header/version (no lossy whole-file re-serialization).
    """
    ensure_skeleton()
    _snapshot()
    name = _block_name(symbol_block)
    text = paths.house_sym().read_text(encoding="utf-8")
    header = _header_only(text)                      # preamble, no closing paren
    blocks = [b for b in _symbol_blocks(text) if _block_name(b) != name]
    blocks.append(symbol_block)
    body = "\n".join(_norm_block(b) for b in blocks)
    fsutil.atomic_write_text(paths.house_sym(), f"{header.rstrip()}\n{body}\n)\n")
    return name


def set_property(name: str, key: str, value: str) -> None:
    """Set a property (e.g. Footprint) on an existing house symbol. Atomic rewrite."""
    _snapshot()
    text = paths.house_sym().read_text(encoding="utf-8")
    header = _header_only(text)
    blocks, found = [], False
    for b in _symbol_blocks(text):
        if _block_name(b) == name:
            b, found = _set_prop_in_block(b, key, value), True
        blocks.append(_norm_block(b))
    if not found:
        raise ValueError(f"no house symbol named {name!r}")
    fsutil.atomic_write_text(paths.house_sym(),
                             f"{header.rstrip()}\n" + "\n".join(blocks) + "\n)\n")


def _set_prop_in_block(block: str, key: str, value: str) -> str:
    val = value.replace("\\", "\\\\").replace('"', '\\"')
    pat = re.compile(r'(\(property\s+"%s"\s+")(?:[^"\\]|\\.)*(")' % re.escape(key))
    if pat.search(block):
        return pat.sub(lambda m: m.group(1) + val + m.group(2), block, count=1)
    return block  # scaffolded symbols always carry a Footprint property already


def copy_footprint(fp_id: str, src_mod: Path) -> str:
    """Copy a stock `.kicad_mod` into House.pretty/, returning the new House fp_id.

    `fp_id` is the source "Lib:Name"; the footprint file keeps its Name so existing
    pads/3D refs stay valid. Returns "House:Name".
    """
    ensure_skeleton()
    name = fp_id.split(":", 1)[1] if ":" in fp_id else src_mod.stem
    dest = paths.house_pretty() / f"{name}.kicad_mod"
    shutil.copyfile(src_mod, dest)
    return f"{HOUSE_NICK}:{name}"


# ── text helpers (textual, so we never re-serialize the whole lib) ─────────────
def _block_name(block: str) -> str:
    m = re.search(r'\(symbol\s+"([^"]+)"', block)
    if not m:
        raise ValueError("symbol block has no name")
    return m.group(1)


def _header_only(text: str) -> str:
    """Everything from `(kicad_symbol_lib` up to (but not including) the first symbol
    or the closing paren — i.e. the version/generator preamble, no trailing `)`."""
    idx = text.find("(symbol ")
    if idx == -1:
        # empty lib: strip the final ')'
        return text.rstrip().rstrip(")").rstrip()
    head = text[:idx].rstrip()
    return head


def _symbol_blocks(text: str) -> list[str]:
    """Return each top-level `(symbol ...)` block as raw text (shared paren scanner)."""
    return sexpr.top_level_symbol_blocks(text)


def _norm_block(block: str) -> str:
    """Normalize a symbol block to start at one-tab indent under the lib root.

    Existing blocks come from `_symbol_blocks` starting at `(symbol` (their inner lines
    keep the file's original deeper indent); generated blocks already start with `\\t`.
    We only touch the first line's indent — inner lines are left exactly as authored.
    """
    block = block.rstrip()
    if block.startswith("\t"):
        return block
    return "\t" + block.lstrip("\n")
