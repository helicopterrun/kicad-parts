"""index.py — a fast searchable index over the stock + house symbol libraries.

Scans the 222 stock .kicad_sym (+ House.kicad_sym), one record per top-level symbol
(nested NAME_u_b body units are inherently skipped — they are not direct children of
the lib root), resolving `extends` so derived parts inherit the base's keywords /
description / footprint filters. Cached to .index/symbols.json keyed by per-file mtime.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, asdict, field
from pathlib import Path

from .core import paths, sexpr

_WS = re.compile(r"\s+")


@dataclass
class SymRecord:
    lib: str
    name: str
    lib_id: str
    reference: str = ""
    value: str = ""
    description: str = ""
    keywords: str = ""
    fp_filters: str = ""
    fp_id: str = ""
    datasheet: str = ""
    extends: str = ""
    source: str = "stock"   # "stock" | "house" | "import"


_NAME_RE = re.compile(r'\(symbol\s+"([^"]+)"')
_EXT_RE = re.compile(r'\(extends\s+"([^"]+)"\)')
_PROP_KEYS = ("Reference", "Value", "Description", "ki_keywords",
              "ki_fp_filters", "Footprint", "Datasheet")
_PROP_RE = {
    k: re.compile(r'\(property\s+"%s"\s+"((?:[^"\\]|\\.)*)"' % re.escape(k))
    for k in _PROP_KEYS
}


_TOP_SYM = re.compile(r'\n\t\(symbol "')


def _fast_blocks(text: str) -> list[str]:
    """Slice top-level symbols by their single-tab indent (KiCad's generator output).

    ~6x faster than the general paren scanner; falls back to it for any oddly-formatted
    library. Nested unit sub-symbols are double-tab-indented, so they never match.
    """
    starts = [m.start() + 1 for m in _TOP_SYM.finditer(text)]  # +1 drops the leading \n
    if not starts:
        return sexpr.top_level_symbol_blocks(text)
    starts.append(len(text))
    return [text[starts[i]:starts[i + 1]] for i in range(len(starts) - 1)]


def _unescape(s: str) -> str:
    return s.replace('\\"', '"').replace("\\\\", "\\")


def _record(block: str, lib: str, source: str) -> SymRecord:
    """Build a record from one top-level symbol block via regex (no full s-expr parse).

    Properties precede the nested unit sub-symbols, so the first match per key is the
    top-level symbol's own property.
    """
    name = _NAME_RE.search(block).group(1)

    def g(key: str) -> str:
        m = _PROP_RE[key].search(block)
        return _unescape(m.group(1)) if m else ""

    ext = _EXT_RE.search(block)
    return SymRecord(
        lib=lib, name=name, lib_id=f"{lib}:{name}",
        reference=g("Reference"), value=g("Value"), description=g("Description"),
        keywords=g("ki_keywords"), fp_filters=g("ki_fp_filters"),
        fp_id=g("Footprint"), datasheet=g("Datasheet"),
        extends=ext.group(1) if ext else "",
        source=source,
    )


def _parse_lib(path: Path, source: str) -> list[SymRecord]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    if "(kicad_symbol_lib" not in text[:200]:
        return []
    lib = path.stem
    recs = [_record(b, lib, source) for b in _fast_blocks(text)]
    by_name = {r.name: r for r in recs}
    for r in recs:                       # resolve extends within the lib
        if not r.extends:
            continue
        base, seen = by_name.get(r.extends), set()
        while base and base.name not in seen:
            seen.add(base.name)
            r.description = r.description or base.description
            r.keywords = r.keywords or base.keywords
            r.fp_filters = r.fp_filters or base.fp_filters
            r.reference = r.reference or base.reference
            base = by_name.get(base.extends) if base.extends else None
    return recs


def _lib_paths() -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    sym = paths.stock_symbols_dir()
    if sym:
        out += [(p, "stock") for p in sorted(sym.glob("*.kicad_sym"))]
    house = paths.house_sym()
    if house.exists():
        out.append((house, "house"))
    imports = paths.imported_libraries_dir()
    if imports.exists():
        out += [(p, "import") for p in sorted(imports.rglob("*.kicad_sym"))]
    return out


def _signature(libs) -> dict[str, float]:
    return {str(p): round(p.stat().st_mtime, 3) for p, _ in libs}


def build(force: bool = False) -> list[SymRecord]:
    libs = _lib_paths()
    sig = _signature(libs)
    cache = paths.index_cache()
    if not force and cache.exists():
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("sig") == sig:
                return [SymRecord(**r) for r in data["records"]]
        except Exception:
            pass
    records: list[SymRecord] = []
    for p, source in libs:
        records += _parse_lib(p, source)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps({"sig": sig, "records": [asdict(r) for r in records]}), encoding="utf-8")
    return records


# ── search ──────────────────────────────────────────────────────────────────
def _score(r: SymRecord, q: str, tokens: list[str], approved: set[str]) -> float:
    name = r.name.lower()
    kw = r.keywords.lower()
    desc = r.description.lower()
    s = 0.0
    if q:
        if name == q:
            s += 100
        elif q in name:
            s += 50
    for t in tokens:
        if t == name:
            s += 60
        elif t in name:
            s += 25
        if t in kw:
            s += 30
        if t in desc:
            s += 12
        if r.reference.lower() == t:
            s += 8
    if s == 0 and tokens:        # no field hit — soft fuzzy on the name
        import difflib
        if difflib.get_close_matches(q, [name], n=1, cutoff=0.7):
            s += 6
    if r.source == "house":
        s += 5
    if r.lib_id in approved:
        s += 10
    return s


def search(query: str, records=None, limit: int = 20, approved: set[str] | None = None):
    if records is None:
        records = build()
    approved = approved or set()
    q = query.lower().strip()
    tokens = [t for t in _WS.split(q) if t]
    scored = [(s, r) for r in records
              if (s := _score(r, q, tokens, approved)) > 0]
    scored.sort(key=lambda x: (-x[0], x[1].lib_id.lower()))
    return scored[:limit]


# ── CLI ───────────────────────────────────────────────────────────────────────
def _run_index(args) -> int:
    t0 = time.monotonic()
    records = build(force=args.rebuild)
    dt = time.monotonic() - t0
    n_house = sum(1 for r in records if r.source == "house")
    n_import = sum(1 for r in records if r.source == "import")
    print(f"✓ index: {len(records)} symbols "
          f"({len(records) - n_house - n_import} stock + {n_house} house + {n_import} import) "
          f"in {dt:.2f}s  -> {paths.index_cache()}")
    return 0


def _run_search(args) -> int:
    try:
        from . import catalog
        approved = {r["lib_id"] for r in catalog.load()
                    if r.get("lib_id") and r.get("stage") == "library"}
    except Exception:
        approved = set()
    hits = search(" ".join(args.query), limit=args.limit, approved=approved)
    if not hits:
        print("· no matches")
        return 1
    for score, r in hits:
        tag = " ⚑" if r.source == "house" else ("  ✓" if r.lib_id in approved else "   ")
        desc = (r.description[:60] + "…") if len(r.description) > 61 else r.description
        print(f"{tag} {r.lib_id:<44} {desc}")
    return 0


def add_parser(sub):
    pi = sub.add_parser("index", help="build/refresh the symbol search index")
    pi.add_argument("--rebuild", action="store_true", help="force a full rebuild")
    pi.set_defaults(func=_run_index)

    ps = sub.add_parser("search", help="search stock + house symbols")
    ps.add_argument("query", nargs="+", help="search terms")
    ps.add_argument("--limit", type=int, default=20)
    ps.set_defaults(func=_run_search)
