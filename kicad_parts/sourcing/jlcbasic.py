"""jlcbasic — an "is this a JLCPCB Basic part?" oracle.

JLCPCB Basic parts assemble with no per-part setup fee, so a candidate that IS Basic is the
cheap default for a JLC board. The curated list lives in the sibling design-blocks repo
(`jlcpcb_basic_approved.csv`: MPN, package, category, LCSC# embedded in `notes` as
`LCSC:Cxxxx`). We index it by MPN and LCSC# so any candidate or BOM line can be flagged in
O(1). The list has no value column, so this only *flags* Basic parts — it can't look one up
by value. Absent list → the feature simply degrades to no badges.
"""
from __future__ import annotations

import csv
import io
import os
import re
from pathlib import Path

from ..core import paths

_LCSC_IN_NOTES = re.compile(r"LCSC:(C\d+)", re.I)
_cache: dict | None = None


def _csv_path() -> Path | None:
    """Locate the Basic CSV: $JLCPCB_BASIC_CSV, then the sibling design-blocks repo, then the
    kicad-parts root. None if it isn't installed on this host."""
    env = os.environ.get("JLCPCB_BASIC_CSV")
    root = paths.parts_root()
    for p in ([Path(env)] if env else []) + [
            root.parent / "kicad-design-blocks" / "jlcpcb_basic_approved.csv",
            root / "jlcpcb_basic_approved.csv"]:
        if p and p.is_file():
            return p
    return None


def _load() -> dict:
    global _cache
    if _cache is not None:
        return _cache
    by_mpn: dict[str, dict] = {}
    by_lcsc: dict[str, dict] = {}
    p = _csv_path()
    if p:
        try:
            body = "\n".join(ln for ln in p.read_text().splitlines() if not ln.lstrip().startswith("#"))
            for row in csv.DictReader(io.StringIO(body)):
                mpn = (row.get("mpn") or "").strip()
                if not mpn:
                    continue
                m = _LCSC_IN_NOTES.search(row.get("notes") or "")
                lcsc = m.group(1).upper() if m else ""
                rec = {"mpn": mpn, "lcsc": lcsc, "package": (row.get("package") or "").strip(),
                       "price": (row.get("min_qty_price") or "").strip(),
                       "function": (row.get("function") or "").strip()}
                by_mpn[mpn.upper()] = rec
                if lcsc:
                    by_lcsc[lcsc] = rec
        except OSError:
            pass
    _cache = {"by_mpn": by_mpn, "by_lcsc": by_lcsc}
    return _cache


def lookup(mpn: str = "", lcsc: str = "") -> dict | None:
    """The JLC Basic record for an MPN or LCSC#, or None if neither is a Basic part."""
    idx = _load()
    mk = (mpn or "").strip().upper()
    if mk and mk in idx["by_mpn"]:
        return idx["by_mpn"][mk]
    lk = (lcsc or "").strip().upper()
    if lk and lk in idx["by_lcsc"]:
        return idx["by_lcsc"][lk]
    return None


def is_basic(mpn: str = "", lcsc: str = "") -> bool:
    return lookup(mpn, lcsc) is not None


def available() -> bool:
    """Whether the Basic list is installed on this host (else badges just never show)."""
    return bool(_load()["by_mpn"])
