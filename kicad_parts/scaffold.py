"""scaffold.py — generate an electrically/pinout-correct .kicad_sym symbol from a pin table.

The ONE new algorithm in kicad-parts. Given metadata + a pin list, it emits a single-unit
rectangular symbol on the 50 mil (1.27 mm) grid, with pins correctly numbered/named/typed
and placed on the requested (or heuristically chosen) sides. The geometry is deliberately
plain — the user beautifies it in KiCad — but it is valid, on-grid, and passes the house
`kb symbol-style` gate (Reference 50mil regular, Value 40mil italic, pins 50mil).

Pin angle convention (verified against Regulator_Linear:ADP3336ARMZ): the `(at x y rot)` is
the pin's connection endpoint; the body sits hw from origin; a right pin is at (hw+len, y, 180),
a left pin at (-(hw+len), y, 0), top (x, hh+len, 270), bottom (x, -(hh+len), 90).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from . import houselib
from .core import paths

GRID = 1.27          # 50 mil
PITCH = 2.54         # 100 mil pin spacing
PIN_LEN = 2.54
REF_SIZE = 1.27      # 50 mil regular
VAL_SIZE = 1.016     # 40 mil italic (house style)

ETYPES = {
    "input", "output", "bidirectional", "tri_state", "passive", "free",
    "unspecified", "power_in", "power_out", "open_collector", "open_emitter",
    "no_connect",
}


# ── small formatting helpers ───────────────────────────────────────────────────
def _fmt(v: float) -> str:
    v = round(v, 4)
    if v == int(v):
        return str(int(v))
    return ("%.4f" % v).rstrip("0").rstrip(".")


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _L(level: int, s: str) -> str:
    return "\t" * level + s


def _round_up_grid(v: float) -> float:
    return math.ceil(v / GRID - 1e-9) * GRID


# ── pin normalization + side assignment ────────────────────────────────────────
def _normalize_pins(pins: list[dict]) -> list[dict]:
    seen, out = set(), []
    for i, p in enumerate(pins):
        num = str(p.get("number", "")).strip()
        if not num:
            raise ValueError(f"pin #{i + 1} is missing a 'number'")
        if num in seen:
            raise ValueError(f"duplicate pin number '{num}'")
        seen.add(num)
        et = (p.get("etype") or "passive").strip()
        if et not in ETYPES:
            raise ValueError(f"pin {num}: invalid electrical type '{et}' "
                             f"(one of {', '.join(sorted(ETYPES))})")
        name = (p.get("name") or "~").strip() or "~"
        out.append({"number": num, "name": name, "etype": et,
                    "side": (p.get("side") or "").upper()})
    if not out:
        raise ValueError("a scaffold needs at least one pin")
    return out


def _assign_sides(pins):
    left, right, top, bot, rest = [], [], [], [], []
    for p in pins:
        s = p["side"]
        {"L": left, "R": right, "T": top, "B": bot}.get(s, rest).append(p)
    for p in rest:
        et = p["etype"]
        if et in ("output", "power_out", "open_collector", "open_emitter"):
            right.append(p)
        elif et in ("input", "power_in"):
            left.append(p)
        else:
            (left if len(left) <= len(right) else right).append(p)
    return left, right, top, bot


def _side_ys(k: int) -> list[float]:
    """Vertical positions (top→bottom) for k pins centered on the origin."""
    return [round((k - 1) * GRID - i * PITCH, 4) for i in range(k)]


def _edge_xs(k: int) -> list[float]:
    """Horizontal positions (left→right) for k top/bottom pins centered on origin."""
    return [round(-(k - 1) * GRID + i * PITCH, 4) for i in range(k)]


def _geometry(left, right, top, bot) -> tuple[float, float]:
    maxv = max(len(left), len(right))
    maxh = max(len(top), len(bot))
    hh = _round_up_grid(max(PITCH, ((maxv - 1) * GRID + PITCH) if maxv else PITCH))
    ln = max((len(p["name"]) for p in left), default=0)
    rn = max((len(p["name"]) for p in right), default=0)
    hw_name = (ln + rn) * 0.6 + PITCH
    hw_pins = (((maxh - 1) * GRID) if maxh else 0) + PITCH
    hw = _round_up_grid(max(5.08, hw_name, hw_pins))
    return hw, hh


# ── emitters ────────────────────────────────────────────────────────────────
def _emit_prop(name, value, x, y, lvl, *, hide=False, italic=False, size=REF_SIZE) -> str:
    lines = [
        _L(lvl, f'(property "{name}" "{_esc(value)}"'),
        _L(lvl + 1, f"(at {_fmt(x)} {_fmt(y)} 0)"),
        _L(lvl + 1, "(show_name no)"),
        _L(lvl + 1, "(do_not_autoplace no)"),
    ]
    if hide:
        lines.append(_L(lvl + 1, "(hide yes)"))
    lines += [_L(lvl + 1, "(effects"), _L(lvl + 2, "(font"),
              _L(lvl + 3, f"(size {_fmt(size)} {_fmt(size)})")]
    if italic:
        lines.append(_L(lvl + 3, "(italic yes)"))
    lines += [_L(lvl + 2, ")"), _L(lvl + 1, ")"), _L(lvl, ")")]
    return "\n".join(lines)


def _emit_rect(hw, hh, lvl) -> str:
    return "\n".join([
        _L(lvl, "(rectangle"),
        _L(lvl + 1, f"(start {_fmt(-hw)} {_fmt(hh)})"),
        _L(lvl + 1, f"(end {_fmt(hw)} {_fmt(-hh)})"),
        _L(lvl + 1, "(stroke"),
        _L(lvl + 2, "(width 0.254)"),
        _L(lvl + 2, "(type default)"),
        _L(lvl + 1, ")"),
        _L(lvl + 1, "(fill"),
        _L(lvl + 2, "(type background)"),
        _L(lvl + 1, ")"),
        _L(lvl, ")"),
    ])


def _emit_pin(p, x, y, rot, lvl) -> str:
    return "\n".join([
        _L(lvl, f"(pin {p['etype']} line"),
        _L(lvl + 1, f"(at {_fmt(x)} {_fmt(y)} {rot})"),
        _L(lvl + 1, f"(length {_fmt(PIN_LEN)})"),
        _L(lvl + 1, f'(name "{_esc(p["name"])}"'),
        _L(lvl + 2, "(effects"),
        _L(lvl + 3, "(font"),
        _L(lvl + 4, "(size 1.27 1.27)"),
        _L(lvl + 3, ")"),
        _L(lvl + 2, ")"),
        _L(lvl + 1, ")"),
        _L(lvl + 1, f'(number "{_esc(p["number"])}"'),
        _L(lvl + 2, "(effects"),
        _L(lvl + 3, "(font"),
        _L(lvl + 4, "(size 1.27 1.27)"),
        _L(lvl + 3, ")"),
        _L(lvl + 2, ")"),
        _L(lvl + 1, ")"),
        _L(lvl, ")"),
    ])


def build_symbol(meta: dict, pins: list[dict]) -> str:
    """Return the full `(symbol ...)` block text (one-tab indented) for House.kicad_sym."""
    name = (meta.get("name") or "").strip()
    if not name:
        raise ValueError("meta.name is required")
    ref = (meta.get("ref_prefix") or "U").strip()
    val = (meta.get("value") or name).strip()

    pins = _normalize_pins(pins)
    left, right, top, bot = _assign_sides(pins)
    hw, hh = _geometry(left, right, top, bot)

    out = [_L(1, f'(symbol "{_esc(name)}"')]
    for t in ("(exclude_from_sim no)", "(in_bom yes)", "(on_board yes)", "(in_pos_files yes)"):
        out.append(_L(2, t))
    out += [_L(2, "(pin_names"), _L(3, "(offset 0.254)"), _L(2, ")")]

    out.append(_emit_prop("Reference", ref, 0, hh + PITCH, 2, size=REF_SIZE))
    out.append(_emit_prop("Value", val, 0, -(hh + PITCH), 2, italic=True, size=VAL_SIZE))
    out.append(_emit_prop("Footprint", meta.get("footprint", ""), 0, 0, 2, hide=True))
    out.append(_emit_prop("Datasheet", meta.get("datasheet", ""), 0, 0, 2, hide=True))
    out.append(_emit_prop("Description", meta.get("description", ""), 0, 0, 2, hide=True))
    if meta.get("keywords"):
        out.append(_emit_prop("ki_keywords", meta["keywords"], 0, 0, 2, hide=True))
    if meta.get("fp_filters"):
        out.append(_emit_prop("ki_fp_filters", meta["fp_filters"], 0, 0, 2, hide=True))

    out.append(_L(2, f'(symbol "{_esc(name)}_1_1"'))
    out.append(_emit_rect(hw, hh, 3))
    for p, y in zip(left, _side_ys(len(left))):
        out.append(_emit_pin(p, -(hw + PIN_LEN), y, 0, 3))
    for p, y in zip(right, _side_ys(len(right))):
        out.append(_emit_pin(p, hw + PIN_LEN, y, 180, 3))
    for p, x in zip(top, _edge_xs(len(top))):
        out.append(_emit_pin(p, x, hh + PIN_LEN, 270, 3))
    for p, x in zip(bot, _edge_xs(len(bot))):
        out.append(_emit_pin(p, x, -(hh + PIN_LEN), 90, 3))
    out.append(_L(2, ")"))   # close body unit
    out.append(_L(1, ")"))   # close symbol
    return "\n".join(out)


def scaffold(meta: dict, pins: list[dict]) -> dict:
    """Build + file a scaffolded symbol into the House library; self-audit it.

    Returns {name, lib_id, pin_count, style_issues[]}.
    """
    block = build_symbol(meta, pins)
    name = houselib.add_symbol(block)
    issues = _self_audit(name)
    return {
        "name": name,
        "lib_id": f"{houselib.HOUSE_NICK}:{name}",
        "pin_count": len(pins),
        "style_issues": issues,
        "block": block,
    }


def _self_audit(name: str) -> list[str]:
    """Run the house symbol-style gate (strict) and return issues for this symbol only."""
    try:
        from kicad_bench.quality import symbol_style as ss
        res = ss.audit([paths.house_sym()], strict=True)
        return [f.message for f in res.findings
                if f.severity == "error" and f.message.startswith(f"{name}:")]
    except Exception as e:  # noqa: BLE001
        return [f"self-audit skipped: {e}"]


# ── datasheet → draft pin table (reuses the kicad-bench extractor) ──────────────
def draft_from_datasheet(query: str, package: str | None) -> tuple[dict | None, str]:
    """Extract a DRAFT pin table from a local datasheet PDF (Datasheets/ in the parts
    repo). Returns (result, error). result adds 'pdf'. Live-parses (poppler) since the
    parts repo isn't ingested; falls back to a committed index if one exists."""
    from kicad_bench import datasheet as dsmod
    root = paths.parts_root()
    pdfs = dsmod._resolve_pdfs(query, root)
    if not pdfs:
        return None, f"no datasheet PDF matches '{query}' under {root}/Datasheets/"
    pdf = pdfs[0]
    try:
        pages = dsmod._cached_or_live_pages(root, pdf)
    except SystemExit as e:                      # _need() exits when poppler is absent
        return None, str(e)
    loc = dsmod._locate_pages(pages)
    _toc = dsmod._toc_pages(loc) | dsmod._leader_toc_pages(pages)
    pinout = [p for p in loc.get("pinout", []) if p not in _toc]
    r = dsmod.extract_pin_table(pages, pinout, package)
    r["pdf"] = str(dsmod._rel(pdf, root))
    return r, ""


# ── CLI ────────────────────────────────────────────────────────────────────────
def _run_scaffold(args) -> int:
    if bool(args.spec) == bool(args.from_datasheet):
        print("✗ pass exactly one of --spec or --from-datasheet")
        return 2
    if args.from_datasheet:
        r, err = draft_from_datasheet(args.from_datasheet, args.package)
        if err:
            print(f"✗ {err}")
            return 2
        pins = r["pins"]
        stem = Path(r["pdf"]).stem
        print(f"datasheet pin draft [{r['confidence']}] · {r['pdf']}"
              + (f" · {r['package']}" if r['package'] else "") + f" — {len(pins)} pin(s)")
        for p in pins:
            print(f"  {p['number']:>4}  {p['name']:<16} {p['etype']}")
        for w in r["warnings"]:
            print(f"  ! {w}")
        if not pins:
            print(f"  → view the pinout figure and build a --spec by hand:\n"
                  f"    kb datasheet figures {args.from_datasheet} --section pinout")
            return 1
        meta = {"name": args.name or stem,
                "value": args.value or args.name or stem,
                "ref_prefix": args.ref or "U",
                "datasheet": r["pdf"]}
        if args.dry_run:
            print(json.dumps({"meta": meta, "pins": pins}, indent=2, ensure_ascii=False))
            print("  (dry-run — re-run without --dry-run to file it into the House library)")
            return 0
    else:
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
        meta = spec.get("meta") or spec
        pins = spec.get("pins") or []
    try:
        r2 = scaffold(meta, pins)
    except ValueError as e:
        print(f"✗ {e}")
        return 2
    print(f"✓ scaffolded {r2['lib_id']} ({r2['pin_count']} pins) -> {paths.house_sym()}")
    if r2["style_issues"]:
        for m in r2["style_issues"]:
            print(f"  ! {m}")
        return 1
    print("  ✓ passes kb symbol-style (grid + typography)")
    if args.from_datasheet:
        print("  ⚠ pins are a DRAFT from the datasheet — verify every number/name/type against "
              "the pinout figure in KiCad before using.")
    print("  → open in KiCad to beautify; the pinout/electrical type are already correct.")
    return 0


def add_parser(sub):
    p = sub.add_parser("scaffold",
                       help="generate a House symbol from a pin-table JSON spec or a datasheet")
    p.add_argument("--spec", help="JSON: {meta:{name,ref_prefix,value,...}, pins:[...]}")
    p.add_argument("--from-datasheet", metavar="PART",
                   help="seed pins from a local datasheet PDF (DRAFT — verify vs the pinout figure)")
    p.add_argument("--package", help="pick a package column for a multi-package pin table, e.g. SO-8")
    p.add_argument("--name", help="symbol name (default: datasheet file stem)")
    p.add_argument("--value", help="symbol Value (default: name)")
    p.add_argument("--ref", help="reference prefix (default: U)")
    p.add_argument("--dry-run", action="store_true",
                   help="with --from-datasheet: print the spec JSON; don't write the symbol")
    p.set_defaults(func=_run_scaffold)
