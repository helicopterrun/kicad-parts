"""bomsourcing — the per-line SOURCING overlay for the cockpit BOM tab.

The CAD-derived BOM (kicad_bench.bom_assembly) says WHAT is on the board — designators,
value, footprint, value-check, orientation. This module owns the SOURCING DECISIONS layered
on top of each line: the chosen MPN, its enriched snapshot (manufacturer, datasheet, package,
lifecycle, compliance, distributor DPNs), and approved alternates. They persist in
`.cockpit/bom_sourcing.json`, keyed by the line's `value|footprint` group, so they version
with the design in git and travel to whoever builds the board.

Volatile live data (stock, unit price, lead time) is deliberately NOT committed — it comes
fresh from the sourcing engine's cache and is attached on read / returned by `enrich_line`.
Reading the overlay needs no credentials; only `enrich_line` calls the distributor APIs.
"""
from __future__ import annotations

import copy
import csv
import io
import json
from datetime import datetime, timezone
from pathlib import Path

from ..core import fsutil

FILE = "bom_sourcing.json"
COCKPIT_DIR = ".cockpit"

# Fields that change constantly — kept OUT of the committed overlay, fetched live instead.
VOLATILE = frozenset({"stock", "unit_cost_1", "unit_cost_10", "unit_cost_100",
                      "unit_cost_1k", "unit_cost", "lead_time"})


def _path(root: Path) -> Path:
    return root / COCKPIT_DIR / FILE


def read(root: Path) -> dict:
    p = _path(root)
    try:
        data = json.loads(p.read_text()) if p.is_file() else {}
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def mtime(root: Path) -> float:
    p = _path(root)
    return p.stat().st_mtime if p.exists() else 0.0


def _write(root: Path, data: dict) -> None:
    fsutil.atomic_write_text(_path(root), json.dumps(data, indent=2, sort_keys=True) + "\n")


def set_line(root: Path, group: str, fields: dict) -> dict:
    """Merge persistent sourcing fields into a line (volatile fields are dropped)."""
    data = read(root)
    line = data.get(group, {})
    line.update({k: v for k, v in fields.items() if k not in VOLATILE and v not in ("", None)})
    data[group] = line
    _write(root, data)
    return line


def set_alternates(root: Path, group: str, alternates: list) -> dict:
    """Replace a line's approved alternates (each {mpn, lcsc, reason}); empty list clears
    them, and drops the line entirely if it holds nothing else."""
    data = read(root)
    line = data.get(group, {})
    clean = [{"mpn": str(a.get("mpn", "")).strip(), "lcsc": str(a.get("lcsc", "")).strip(),
              "reason": str(a.get("reason", "")).strip()}
             for a in alternates if str(a.get("mpn", "")).strip()]
    if clean:
        line["alternates"] = clean
    else:
        line.pop("alternates", None)
    if line:
        data[group] = line
    else:
        data.pop(group, None)
    _write(root, data)
    return line


def overlay(rows: list[dict], root: Path) -> list[dict]:
    """Return a copy of `rows` with each line's committed sourcing dict attached as
    `row['sourcing']`, and its alternates overridden from the overlay when present. Never
    mutates the input (the caller's rows may be a cached object)."""
    data = read(root)
    out = copy.deepcopy(rows)
    for r in out:
        s = data.get(r.get("group"))
        if not s:
            continue
        r["sourcing"] = {k: v for k, v in s.items() if k != "alternates"}
        r["mpn"] = s.get("mpn") or r.get("mpn", "")
        if "alternates" in s:
            r["alternates"] = [{"source": "user", **a} for a in s["alternates"]]
    return out


def summarize(rows: list[dict]) -> dict:
    """Sourcing-coverage counts for the header (over overlaid rows)."""
    sourced = sum(1 for r in rows if (r.get("sourcing") or {}).get("mpn"))
    return {"sourced_lines": sourced, "unsourced_lines": len(rows) - sourced}


def export_csv(rows: list[dict]) -> str:
    """A fab-ready assembly BOM over the overlaid rows: CAD identity + the sourcing decision
    (MPN / manufacturer / distributor / package / lifecycle / compliance) + approved
    alternates. `rows` must be the output of `overlay()`."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Designator", "Value", "Footprint", "MPN", "Manufacturer", "LCSC",
                "Preferred Distributor", "Preferred DPN", "Package", "Lifecycle", "RoHS",
                "Approved Alternates", "Section", "Qty", "Status", "Value Check"])
    for r in rows:
        s = r.get("sourcing") or {}
        desigs = ",".join(d["ref"] for d in r.get("designators", []))
        alts = "; ".join(a["mpn"] for a in r.get("alternates", []))
        w.writerow([desigs, r.get("value", ""), r.get("footprint", ""),
                    s.get("mpn") or r.get("mpn", ""), s.get("manufacturer", ""),
                    s.get("lcsc") or r.get("lcsc", ""), s.get("preferred_distributor", ""),
                    s.get("preferred_dpn", ""), s.get("package_size", ""),
                    s.get("lifecycle_status", ""), s.get("rohs", ""),
                    alts, r.get("section", ""), r.get("qty", ""), r.get("status", ""),
                    r.get("value_check", "")])
    return buf.getvalue()


def _enrich_part(mpn: str, lcsc: str):
    """The shared enrich core: resolve LCSC→MPN if `mpn` is blank, run DigiKey→Mouser, and
    append the LCSC fab offer. Returns (PartInfo|None, resolved_mpn). A part DigiKey/Mouser
    don't carry still yields an LCSC-only PartInfo; nothing resolvable yields (None, "")."""
    from ..sourcing import enrich as _enrich, lcsc as lcscmod   # lazy: optional [sourcing] extra
    from ..sourcing.model import PartInfo

    mpn, lcsc = (mpn or "").strip(), (lcsc or "").strip()
    lcsc_data = lcscmod.resolve(lcsc) if lcsc else None
    if not mpn and lcsc_data:
        mpn = lcsc_data["mpn"]
    if not mpn:
        return None, ""

    info = _enrich(mpn)                                # DigiKey + Mouser (may be None)
    if info is None:
        if not lcsc_data:                             # no distributor hit and no LCSC fallback
            return None, mpn
        info = PartInfo(mpn=mpn, source="LCSC",        # fab-only part: a minimal LCSC record
                        manufacturer=lcsc_data.get("manufacturer", ""),
                        package=lcsc_data.get("package", ""))
    if lcsc_data and lcsc_data.get("offer") and not info.offer("LCSC"):
        info.offers.append(lcscmod._offer_from_dict(lcsc_data["offer"]))
    return info, mpn


def enrich_line(root: Path, group: str, mpn: str = "", lcsc: str = "") -> dict:
    """Enrich a line and COMMIT its snapshot to the overlay. Accepts an MPN or an LCSC#
    (resolved to an MPN). Returns {found, line, live, offers, resolved_mpn}."""
    info, resolved = _enrich_part(mpn, lcsc)
    if info is None:
        return {"found": False, "mpn": resolved,
                "reason": "no MPN given/resolved, or no distributor carries it"}
    fields = info.to_bom_fields(prefer=("DigiKey", "Mouser"))   # LCSC has its own field, not a slot
    persistent = {k: v for k, v in fields.items() if k not in VOLATILE}
    persistent["mpn"] = resolved
    if (lcsc or "").strip():
        persistent["lcsc"] = lcsc.strip()
    lcsc_offer = info.offer("LCSC")                    # deep-link the fab source when we have it
    if lcsc_offer and lcsc_offer.url:
        persistent["lcsc_url"] = lcsc_offer.url
    persistent["enriched_at"] = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    line = set_line(root, group, persistent)
    live = {k: fields.get(k) for k in VOLATILE if fields.get(k) is not None}
    return {"found": True, "line": line, "live": live, "resolved_mpn": resolved,
            "offers": [_offer_dict(o) for o in info.offers]}


def preview(mpn: str = "", lcsc: str = "") -> dict:
    """Enrich a CANDIDATE part for side-by-side comparison — no persistence (an alternate
    is a candidate; only the chosen part commits). Returns {found, resolved_mpn, part,
    offers} where offers carry live stock/price per distributor."""
    info, resolved = _enrich_part(mpn, lcsc)
    if info is None:
        return {"found": False, "mpn": (mpn or lcsc or "").strip()}
    return {"found": True, "resolved_mpn": resolved,
            "part": {"mpn": info.mpn, "manufacturer": info.manufacturer,
                     "lifecycle": info.lifecycle, "package": info.package,
                     "datasheet_url": info.datasheet_url},
            "offers": [_offer_dict(o) for o in info.offers]}


def _offer_dict(o) -> dict:
    return {"distributor": o.distributor, "dpn": o.dpn, "url": o.url, "stock": o.stock,
            "moq": o.moq, "packaging": o.packaging, "lead_time": o.lead_time,
            "price_1": o.unit_price_at(1), "price_100": o.unit_price_at(100)}
