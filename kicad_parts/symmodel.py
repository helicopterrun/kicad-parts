"""symmodel.py — read a `.kicad_sym` symbol into an editable model and write edits back.

This is the round-trip engine behind the graphical symbol editor (the touch UI in
`kp web`). The hard requirement is **losslessness**: editing a pin must not silently drop
a symbol's alternate pin functions, De Morgan body variant, `justify` flags, exotic
graphics, or any field the editor doesn't model.

How that is guaranteed:

  * A **quote-aware** S-expression parser/serializer. `kicad_bench`'s `parse_sexpr` strips
    quotes, so it cannot tell a quoted `"0"` from a bare `0` — re-emitting would corrupt the
    file. Here quoted atoms are wrapped in `_Q` (a `str` subclass) so the serializer requotes
    exactly what was quoted. (Value-reading code still works: `_Q` *is* a `str`.)
  * **Targeted in-place tree mutation.** `load_model` returns a typed overlay for the UI to
    render/inspect, with a deterministic `id` on each editable element. `save_model` re-parses
    the symbol fresh, rebuilds the *same* id map, and only mutates the nodes the client
    changed (move = edit `(at …)`, add/remove = splice nodes). Everything else is left byte-
    for-byte in the tree and re-serialized untouched. New symbols are built from a skeleton
    and then take the same "add" path.

Only the *one edited symbol's* block is regenerated; `houselib.add_symbol` preserves every
other symbol's bytes verbatim. Coordinates use KiCad's symbol convention: millimetres, +Y up
(the editor canvas flips Y), on the 1.27 mm (50 mil) grid.
"""
from __future__ import annotations

import copy

from . import houselib, preview
from .core import paths
from .scaffold import _esc, _fmt, GRID, PIN_LEN, REF_SIZE, VAL_SIZE

# Graphic node tags the editor models explicitly; anything else is preserved but locked.
_GFX_TAGS = {"rectangle", "circle", "arc", "polyline", "text"}
_PROP_EFFECT_KEYS = {"Reference", "Value", "Footprint", "Datasheet", "Description"}


# ── quote-aware S-expression parse / serialize ────────────────────────────────────
class _Q(str):
    """A string atom that was quoted in the source (so it is re-quoted on emit)."""
    __slots__ = ()


def parse(text: str):
    """Parse one S-expression into nested lists. Bare atoms are `str`; quoted are `_Q`."""
    pos, n = 0, len(text)

    def node():
        nonlocal pos
        while pos < n and text[pos] in " \t\r\n":
            pos += 1
        if pos >= n:
            raise ValueError("unexpected end of input")
        c = text[pos]
        if c == "(":
            pos += 1
            out = []
            while True:
                while pos < n and text[pos] in " \t\r\n":
                    pos += 1
                if pos >= n:
                    raise ValueError("unterminated list")
                if text[pos] == ")":
                    pos += 1
                    return out
                out.append(node())
        if c == '"':
            pos += 1
            buf = []
            while pos < n and text[pos] != '"':
                if text[pos] == "\\" and pos + 1 < n:
                    pos += 1
                buf.append(text[pos])
                pos += 1
            pos += 1  # closing quote
            return _Q("".join(buf))
        start = pos
        while pos < n and text[pos] not in " \t\r\n()\"":
            pos += 1
        return text[start:pos]

    return node()


def _atom(a) -> str:
    s = str(a)
    if isinstance(a, _Q) or s == "" or any(ch in s for ch in ' \t\r\n()"'):
        return '"' + _esc(s) + '"'
    return s


def emit_sexpr(node, level: int = 1) -> str:
    """Serialize a parsed node back to KiCad-canonical text (tab indent at `level`).

    A list with no child lists is emitted inline `(tag a b c)`; otherwise the tag and any
    leading atoms go on the opening line and each child list on its own indented line.
    """
    pad = "\t" * level
    if not isinstance(node, list):
        return pad + _atom(node)
    has_list = any(isinstance(c, list) for c in node)
    if not has_list:
        return pad + "(" + " ".join(_atom(c) for c in node) + ")"
    lead, seen = [], False
    rest = []
    for c in node[1:]:
        if isinstance(c, list):
            seen = True
            rest.append(c)
        elif seen:
            rest.append(c)            # atom after a list (rare); own line below
        else:
            lead.append(c)
    head = pad + "(" + " ".join([_atom(node[0])] + [_atom(a) for a in lead])
    lines = [head]
    for c in rest:
        lines.append(emit_sexpr(c, level + 1) if isinstance(c, list)
                     else ("\t" * (level + 1)) + _atom(c))
    lines.append(pad + ")")
    return "\n".join(lines)


# ── tree accessors / mutators ─────────────────────────────────────────────────────
def _tag(node) -> str:
    return node[0] if isinstance(node, list) and node and isinstance(node[0], str) else ""


def _kids(node, tag: str):
    return [c for c in node if isinstance(c, list) and _tag(c) == tag]


def _kid(node, tag: str):
    for c in node:
        if isinstance(c, list) and _tag(c) == tag:
            return c
    return None


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _xy(node, tag: str):
    a = _kid(node, tag)
    if a and len(a) >= 3:
        return [_f(a[1]), _f(a[2])]
    return None


def _at(node):
    a = _kid(node, "at")
    if a and len(a) >= 3:
        return [_f(a[1]), _f(a[2]), _f(a[3]) if len(a) > 3 else 0.0]
    return None


def _set_xy(node, tag: str, x: float, y: float, *, rot=None):
    """Set (or create) a positional child like (at x y [rot]) / (start x y) on `node`."""
    a = _kid(node, tag)
    vals = [tag, _fmt(x), _fmt(y)] + ([_fmt(rot)] if rot is not None else [])
    if a is None:
        node.append(vals)
    else:
        a[:] = vals if rot is not None else (vals + (a[3:] if len(a) > 3 else []))


def _set_scalar(node, tag: str, value: str):
    a = _kid(node, tag)
    if a is None:
        node.append([tag, value])
    else:
        a[:] = [tag, value]


def _set_hide(node, hide: bool):
    h = _kid(node, "hide")
    if hide and h is None:
        node.append(["hide", "yes"])
    elif hide:
        h[:] = ["hide", "yes"]
    elif h is not None:
        node.remove(h)


def _font_of(node):
    eff = _kid(node, "effects")
    return _kid(eff, "font") if eff else None


def _read_font(node):
    """Return {size, italic} from a node carrying (effects (font (size s s) [italic yes]))."""
    font = _font_of(node)
    if font is None:
        return {"size": REF_SIZE, "italic": False}
    size = _kid(font, "size")
    italic = any(_tag(c) == "italic" and len(c) > 1 and c[1] == "yes" for c in font)
    return {"size": _f(size[2]) if size and len(size) >= 3 else REF_SIZE, "italic": italic}


def _set_font(node, size: float, italic: bool):
    """Ensure node has (effects (font (size s s) [italic yes])), preserving other effects."""
    eff = _kid(node, "effects")
    if eff is None:
        eff = ["effects"]
        node.append(eff)
    font = _kid(eff, "font")
    if font is None:
        font = ["font"]
        eff.append(font)
    _set_xy(font, "size", size, size)
    it = _kid(font, "italic")
    if italic and it is None:
        font.append(["italic", "yes"])
    elif not italic and it is not None:
        font.remove(it)


# ── id scheme (deterministic; identical at load and save) ──────────────────────────
def _units(sym):
    """Nested (symbol "NAME_u_b" …) body sub-symbols, in document order."""
    return [c for c in sym if isinstance(c, list) and _tag(c) == "symbol"]


def _name(sym) -> str:
    return str(sym[1]) if len(sym) > 1 else ""


# ── load: tree → typed model for the client ───────────────────────────────────────
def _read_pin(pin, pid: str) -> dict:
    name = _kid(pin, "name")
    num = _kid(pin, "number")
    at = _at(pin) or [0.0, 0.0, 0.0]
    ln = _kid(pin, "length")
    return {
        "id": pid, "kind": "pin",
        "etype": str(pin[1]) if len(pin) > 1 else "passive",
        "style": str(pin[2]) if len(pin) > 2 else "line",
        "x": at[0], "y": at[1], "rot": at[2],
        "length": _f(ln[1]) if ln and len(ln) > 1 else PIN_LEN,
        "name": str(name[1]) if name and len(name) > 1 else "~",
        "number": str(num[1]) if num and len(num) > 1 else "",
        "hide": any(_tag(c) == "hide" and len(c) > 1 and c[1] == "yes" for c in pin),
    }


def _read_gfx(g, gid: str) -> dict:
    t = _tag(g)
    base = {"id": gid, "kind": t}
    stroke = _kid(g, "stroke")
    if stroke is not None:
        w = _kid(stroke, "width")
        base["stroke_width"] = _f(w[1]) if w and len(w) > 1 else 0.254
    fill = _kid(g, "fill")
    if fill is not None:
        ft = _kid(fill, "type")
        base["fill"] = str(ft[1]) if ft and len(ft) > 1 else "none"
    if t == "rectangle":
        base["start"] = _xy(g, "start"); base["end"] = _xy(g, "end")
    elif t == "circle":
        base["center"] = _xy(g, "center")
        r = _kid(g, "radius")
        base["radius"] = _f(r[1]) if r and len(r) > 1 else 0.0
    elif t == "arc":
        base["start"] = _xy(g, "start"); base["mid"] = _xy(g, "mid"); base["end"] = _xy(g, "end")
    elif t == "polyline":
        pts = _kid(g, "pts")
        base["pts"] = [[_f(p[1]), _f(p[2])] for p in (pts or []) if _tag(p) == "xy"]
    elif t == "text":
        base["text"] = str(g[1]) if len(g) > 1 else ""
        at = _at(g) or [0.0, 0.0, 0.0]
        base["x"], base["y"], base["rot"] = at[0], at[1], at[2]
        base.update({"text_" + k: v for k, v in _read_font(g).items()})
    return base


def _index_symbol(sym):
    """Return (model_dict_without_ids_resolved, idmap). idmap: id -> live tree node.

    Deterministic: ids depend only on document order, so load and save agree.
    """
    idmap = {}
    props = []
    for i, p in enumerate(_kids(sym, "property")):
        pid = f"prop/{i}"
        idmap[pid] = p
        font = _read_font(p)
        at = _at(p) or [0.0, 0.0, 0.0]
        props.append({
            "id": pid, "key": str(p[1]) if len(p) > 1 else "",
            "value": str(p[2]) if len(p) > 2 else "",
            "x": at[0], "y": at[1], "rot": at[2],
            "size": font["size"], "italic": font["italic"],
            "hide": any(_tag(c) == "hide" and len(c) > 1 and c[1] == "yes" for c in p),
        })
    units = []
    for j, u in enumerate(_units(sym)):
        uid = f"unit/{j}"
        idmap[uid] = u
        gfx, pins = [], []
        gi = pi = 0
        for c in u:
            if not isinstance(c, list):
                continue
            t = _tag(c)
            if t in _GFX_TAGS:
                gid = f"{uid}/gfx/{gi}"; gi += 1
                idmap[gid] = c
                gfx.append(_read_gfx(c, gid))
            elif t == "pin":
                ppid = f"{uid}/pin/{pi}"; pi += 1
                idmap[ppid] = c
                pins.append(_read_pin(c, ppid))
        units.append({"id": uid, "name": _name(u), "graphics": gfx, "pins": pins})
    model = {"name": _name(sym), "properties": props, "units": units}
    return model, idmap


def _resolve_house(lib_id: str):
    """Return (sym_tree, mtime, name) for an editable House symbol, or raise."""
    if not lib_id.startswith("House:"):
        raise ValueError("only House symbols are editable; clone stock symbols first")
    name = lib_id.split(":", 1)[1]
    sym_file = paths.house_sym()
    text = sym_file.read_text(encoding="utf-8")
    for block in _top_blocks(text):
        tree = parse(block)
        if _name(tree) == name:
            return tree, sym_file.stat().st_mtime, name
    raise ValueError(f"no House symbol named {name!r}")


def _top_blocks(text: str):
    from .core import sexpr
    return sexpr.top_level_symbol_blocks(text)


def load_model(lib_id: str) -> dict:
    """Full editable model of a symbol for the UI. House → editable; else read-only clone."""
    if lib_id.startswith("House:"):
        tree, mtime, name = _resolve_house(lib_id)
        model, _ = _index_symbol(tree)
        model.update({"lib_id": lib_id, "editable": True, "base_mtime": mtime})
        if any(_tag(c) == "extends" for c in tree):
            model["editable"] = False
            model["note"] = "derived (extends) symbol — clone to edit independently"
        return model
    # stock / read-only: render a minimal model from pins (for view + clone)
    pins = preview.symbol_pins(lib_id) or []
    name = lib_id.split(":", 1)[1] if ":" in lib_id else lib_id
    return {
        "lib_id": lib_id, "name": name, "editable": False, "base_mtime": None,
        "properties": [], "note": "stock symbol — read-only; use Clone to House to edit",
        "units": [{"id": "unit/0", "name": f"{name}_1_1", "graphics": [],
                   "pins": [{"id": f"unit/0/pin/{i}", "kind": "pin", "etype": p.get("etype", "passive"),
                             "style": "line", "x": 0, "y": 0, "rot": 0, "length": PIN_LEN,
                             "name": p.get("name", "~"), "number": p.get("number", ""), "hide": False}
                            for i, p in enumerate(pins)]}],
    }


# ── save: apply the client model onto a fresh parse, in place ──────────────────────
def _apply_prop(node, m: dict):
    node[1] = _Q(str(m.get("key", "")))
    if len(node) > 2:
        node[2] = _Q(str(m.get("value", "")))
    else:
        node.append(_Q(str(m.get("value", ""))))
    _set_xy(node, "at", _f(m.get("x")), _f(m.get("y")), rot=_f(m.get("rot")))
    _set_hide(node, bool(m.get("hide")))
    _set_font(node, _f(m.get("size") or REF_SIZE), bool(m.get("italic")))


def _apply_pin(node, m: dict):
    node[1] = str(m.get("etype", "passive"))
    if len(node) > 2:
        node[2] = str(m.get("style", "line"))
    else:
        node.append(str(m.get("style", "line")))
    _set_xy(node, "at", _f(m.get("x")), _f(m.get("y")), rot=_f(m.get("rot")))
    _set_scalar(node, "length", _fmt(_f(m.get("length") or PIN_LEN)))
    nm = _kid(node, "name")
    if nm is None:
        nm = ["name", _Q(str(m.get("name", "~")))]
        node.append(nm)
    else:
        nm[1] = _Q(str(m.get("name", "~")))
    _set_font(nm, REF_SIZE, False)
    num = _kid(node, "number")
    if num is None:
        num = ["number", _Q(str(m.get("number", "")))]
        node.append(num)
    else:
        num[1] = _Q(str(m.get("number", "")))
    _set_font(num, REF_SIZE, False)
    _set_hide(node, bool(m.get("hide")))


def _apply_gfx(node, m: dict):
    t = _tag(node)
    if t == "rectangle":
        if m.get("start"):
            _set_xy(node, "start", _f(m["start"][0]), _f(m["start"][1]))
        if m.get("end"):
            _set_xy(node, "end", _f(m["end"][0]), _f(m["end"][1]))
    elif t == "circle":
        if m.get("center"):
            _set_xy(node, "center", _f(m["center"][0]), _f(m["center"][1]))
        _set_scalar(node, "radius", _fmt(_f(m.get("radius"))))
    elif t == "arc":
        for k in ("start", "mid", "end"):
            if m.get(k):
                _set_xy(node, k, _f(m[k][0]), _f(m[k][1]))
    elif t == "polyline":
        pts = _kid(node, "pts")
        if pts is None:
            pts = ["pts"]
            node.append(pts)
        pts[:] = ["pts"] + [["xy", _fmt(_f(x)), _fmt(_f(y))] for x, y in m.get("pts", [])]
    elif t == "text":
        if len(node) > 1:
            node[1] = _Q(str(m.get("text", "")))
        _set_xy(node, "at", _f(m.get("x")), _f(m.get("y")), rot=_f(m.get("rot")))
        _set_font(node, _f(m.get("text_size") or REF_SIZE), bool(m.get("text_italic")))
    if "stroke_width" in m:
        st = _kid(node, "stroke")
        if st is None:
            st = ["stroke", ["type", "default"]]
            node.append(st)
        _set_scalar(st, "width", _fmt(_f(m["stroke_width"])))
    if "fill" in m:
        fl = _kid(node, "fill")
        if fl is None:
            fl = ["fill"]
            node.append(fl)
        _set_scalar(fl, "type", str(m["fill"]))


def _new_pin(m: dict):
    node = ["pin", str(m.get("etype", "passive")), str(m.get("style", "line"))]
    _apply_pin(node, m)
    return node


def _new_gfx(m: dict):
    t = m.get("kind", "rectangle")
    if t == "text":  # text has no stroke/fill in .kicad_sym
        node = ["text", _Q(str(m.get("text", "")))]
        _apply_gfx(node, m)
        return node
    node = [t]
    if t == "circle":
        node += [["center", "0", "0"], ["radius", "1.27"]]
    node.append(["stroke", ["width", "0.254"], ["type", "default"]])
    node.append(["fill", ["type", "none"]])
    _apply_gfx(node, m)
    return node


def _new_property(m: dict):
    node = ["property", _Q(""), _Q("")]
    node += [["show_name", "no"], ["do_not_autoplace", "no"]]
    _apply_prop(node, m)
    return node


def _skeleton(name: str):
    """A fresh top-level symbol node with one empty body unit (for new / clone)."""
    sym = ["symbol", _Q(name),
           ["exclude_from_sim", "no"], ["in_bom", "yes"], ["on_board", "yes"],
           ["pin_names", ["offset", "0.254"]]]
    sym.append(["symbol", _Q(f"{name}_1_1")])
    return sym


def save_model(payload: dict) -> dict:
    """Apply the client model to the named House symbol; return {block, name, warnings, svg}.

    Optimistic concurrency: if the file changed since the client loaded (`base_mtime`),
    raise so the client can reload rather than clobber a concurrent edit.
    """
    name = str(payload.get("name", "")).strip()
    if not name:
        raise ValueError("symbol name is required")
    lib_id = payload.get("lib_id") or f"House:{name}"
    if not lib_id.startswith("House:"):
        raise ValueError("only House symbols are editable; clone to House first")

    sym = None
    if lib_id.startswith("House:"):
        try:
            sym, mtime, cur_name = _resolve_house(lib_id)
            if payload.get("base_mtime") and abs(mtime - payload["base_mtime"]) > 1e-6:
                raise ValueError("symbol changed on disk since you opened it — reload and retry")
            if name != cur_name:
                raise ValueError("renaming via the editor is not supported in v1")
        except ValueError as e:
            if "no House symbol named" not in str(e):
                raise
            sym = None  # new symbol with this name → create
    if sym is None:
        sym = _skeleton(name)

    _, idmap = _index_symbol(sym)

    # properties: update existing, delete missing, add new (append after last property)
    keep_props = {p["id"] for p in payload.get("properties", []) if p.get("id")}
    for p in payload.get("properties", []):
        if p.get("id") and p["id"] in idmap:
            _apply_prop(idmap[p["id"]], p)
    for pid, node in list(idmap.items()):
        if pid.startswith("prop/") and pid not in keep_props:
            sym.remove(node)
    for p in payload.get("properties", []):
        if not p.get("id"):
            last = _kids(sym, "property")
            new = _new_property(p)
            if last:
                sym.insert(sym.index(last[-1]) + 1, new)
            else:
                sym.append(new)

    units = _units(sym)
    for um in payload.get("units", []):
        ui = um.get("id", "")
        idx = int(ui.split("/")[1]) if ui.startswith("unit/") and ui.split("/")[1].isdigit() else 0
        u = units[idx] if idx < len(units) else (units[0] if units else None)
        if u is None:
            continue
        keep = {e["id"] for e in (um.get("pins", []) + um.get("graphics", [])) if e.get("id")}
        for e in um.get("pins", []):
            if e.get("id") and e["id"] in idmap:
                _apply_pin(idmap[e["id"]], e)
        for e in um.get("graphics", []):
            if e.get("id") and e["id"] in idmap and _tag(idmap[e["id"]]) in _GFX_TAGS:
                _apply_gfx(idmap[e["id"]], e)
        for eid, node in list(idmap.items()):
            if (eid.startswith(f"{ui}/pin/") or eid.startswith(f"{ui}/gfx/")) and eid not in keep:
                if node in u:
                    u.remove(node)
        for e in um.get("pins", []):
            if not e.get("id"):
                u.append(_new_pin(e))
        for e in um.get("graphics", []):
            if not e.get("id"):
                u.append(_new_gfx(e))

    block = emit_sexpr(sym, level=1)
    saved = houselib.add_symbol(block)
    warnings = _gate(saved)
    svg = None
    try:
        svg = preview.export_sym_svg(f"House:{saved}").decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001 — preview is best-effort confirmation
        pass
    return {"name": saved, "lib_id": f"House:{saved}", "block": block,
            "warnings": warnings, "svg": svg}


def _rename_symbol(sym, old: str, new: str):
    """Rename a top-level symbol node and its nested NAME_u_b body sub-symbols."""
    sym[1] = _Q(new)
    for u in _units(sym):
        un = _name(u)
        if un.startswith(old + "_"):
            u[1] = _Q(new + un[len(old):])


def _merge_extends(base, derived):
    """Flatten a derived (extends) symbol: base geometry + derived's property overrides."""
    out = copy.deepcopy(base)
    out = [c for c in out if _tag(c) != "extends"]
    derived_props = {str(p[1]): p for p in _kids(derived, "property") if len(p) > 1}
    out = [c for c in out if not (_tag(c) == "property"
                                  and len(c) > 1 and str(c[1]) in derived_props)]
    # insert overrides after the last surviving property (or at front)
    props_idx = [i for i, c in enumerate(out) if _tag(c) == "property"]
    at = (props_idx[-1] + 1) if props_idx else 1
    for p in derived_props.values():
        out.insert(at, copy.deepcopy(p))
        at += 1
    return out


def clone_to_house(src_lib_id: str, new_name: str | None = None) -> str:
    """Copy a stock/derived symbol into the House library (faithful: keeps all geometry).

    Returns the new "House:NAME". `extends`-derived symbols are flattened against their base.
    """
    sym_file, src_name = preview.resolve_symbol(src_lib_id)
    text = sym_file.read_text(encoding="utf-8")
    blocks = {}
    for b in _top_blocks(text):
        t = parse(b)
        blocks[_name(t)] = t
    if src_name not in blocks:
        raise ValueError(f"no symbol {src_name!r} in {src_lib_id}")
    tree = blocks[src_name]
    ext = _kid(tree, "extends")
    if ext is not None and len(ext) > 1:
        base = blocks.get(str(ext[1]))
        if base is None:
            raise ValueError(f"cannot clone derived symbol: base {ext[1]!r} not found")
        tree = _merge_extends(base, tree)
    else:
        tree = copy.deepcopy(tree)
    new = (new_name or src_name).strip()
    _rename_symbol(tree, src_name, new)
    saved = houselib.add_symbol(emit_sexpr(tree, level=1))
    return f"House:{saved}"


def _gate(name: str) -> list[str]:
    try:
        from kicad_bench.quality import symbol_style as ss
        res = ss.audit([paths.house_sym()], strict=True)
        return [f.message for f in res.findings
                if f.severity == "error" and f.message.startswith(f"{name}:")]
    except Exception as e:  # noqa: BLE001
        return [f"gate skipped: {e}"]
