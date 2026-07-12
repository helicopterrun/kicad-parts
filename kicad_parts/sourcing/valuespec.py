"""valuespec — turn an R/C/L value string into DigiKey parametric filters.

A schematic passive arrives as just a value ("10uF/50V", "4.7k 1%", "22uH") with no part
number, so the normal MPN-driven auto-refine (which enriches an existing MPN to learn its
specs) can't fire. This parses the value — magnitude + rated voltage + tolerance — and
matches it *numerically* against a DigiKey search's facet values (robust to "µF" vs "uF",
spacing, "kOhms" vs "kΩ"), so a bare value still yields on-spec candidates.
"""
from __future__ import annotations

import re

# SI / RKM multipliers. Case matters: 'M' is mega (1M = 1 MΩ), 'm' is milli.
_MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "U": 1e-6, "m": 1e-3,
         "r": 1.0, "R": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "g": 1e9, "G": 1e9}

_PRIMARY = {"resistor": "Resistance", "capacitor": "Capacitance", "inductor": "Inductance"}

_UNIT_TAIL = re.compile(r"(farads?|f|henr(?:y|ies)|h|ohms?|Ω)$", re.I)   # F / H / Ω unit letters
_RKM = re.compile(r"^(\d+)([pnuµUmrRkKMgG])(\d+)$")          # 4k7, 1r0, 1m5
_NUM = re.compile(r"^(\d+(?:\.\d+)?)([pnuµUmrRkKMgG]?)$")    # 10k, 100n, 0.1u, 1.0, 1M


def _mag(tok: str) -> float | None:
    """A magnitude token → float in base units (Ω / F / H). None if unparseable."""
    core = _UNIT_TAIL.sub("", (tok or "").strip())
    m = _RKM.fullmatch(core)
    if m:
        return float(f"{m.group(1)}.{m.group(3)}") * _MULT[m.group(2)]
    m = _NUM.fullmatch(core)
    if m:
        return float(m.group(1)) * (_MULT[m.group(2)] if m.group(2) else 1.0)
    return None


def parse_value(value: str, kind: str) -> dict | None:
    """{primary, primary_param, voltage, tolerance} for an R/C/L value, or None if the
    leading magnitude can't be parsed. `kind` ∈ {resistor, capacitor, inductor}."""
    if kind not in _PRIMARY:
        return None
    toks = re.split(r"[\s,/]+", (value or "").strip())   # '/' too: "10uF/50V", "1/4W"
    if not toks:
        return None
    mag = _mag(toks[0])
    if mag is None:
        return None
    mv = re.search(r"(\d+(?:\.\d+)?)\s*v\b", value, re.I)        # rated voltage: "/50V", "50 V"
    mt = re.search(r"(\d+(?:\.\d+)?)\s*%", value)                # tolerance: "1%", "±5 %"
    return {"primary": mag, "primary_param": _PRIMARY[kind],
            "voltage": float(mv.group(1)) if mv else None,
            "tolerance": float(mt.group(1)) if mt else None}


def _facet_number(name: str) -> float | None:
    """A DigiKey facet value string ("10 µF", "4.7 kOhms", "50V", "±1%", "220 µH") → float."""
    s = (name or "").strip().replace("±", "")
    m = re.match(r"(\d+(?:\.\d+)?)\s*([pnuµUmkKMG])?", s)
    if not m:
        return None
    return float(m.group(1)) * (_MULT.get(m.group(2), 1.0) if m.group(2) else 1.0)


def _match_facet(facet: dict, target: float, rel: float = 0.02) -> dict | None:
    """The facet value whose number is within `rel` of `target` (facet values are discrete
    standard values, so this cleanly picks the intended one)."""
    if not target:
        return None
    for v in facet.get("values", []):
        n = _facet_number(v.get("name", ""))
        if n is not None and abs(n - target) <= rel * target:
            return v
    return None


def value_filters(value: str, kind: str, facets: list) -> list[dict]:
    """Match a parsed value against a search's facets → [{parameter_id, value_id, category_id,
    label}], primary spec first (most specific), then rated voltage, then tolerance. The
    caller applies them progressively (dropping the last if a filter set returns nothing)."""
    spec = parse_value(value, kind)
    if not spec:
        return []
    by_name = {f["name"]: f for f in facets}
    out = []
    for name, target in ((spec["primary_param"], spec["primary"]),
                         ("Voltage - Rated", spec["voltage"]),
                         ("Tolerance", spec["tolerance"])):
        f = by_name.get(name)
        if not (f and target):
            continue
        v = _match_facet(f, target)
        if v:
            out.append({"parameter_id": f["parameter_id"], "value_id": v["id"],
                        "category_id": f["category_id"], "label": f'{f["name"]}: {v["name"]}'})
    return out
