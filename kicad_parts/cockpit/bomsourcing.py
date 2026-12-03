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
import re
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
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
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


# Line-level policy that survives a change of the chosen part (unlike part-specific fields).
_POLICY_KEYS = ("do_not_substitute", "preferred_supplier")


def commit_primary(root: Path, group: str, fields: dict) -> dict:
    """REPLACE a line's committed sourcing with `fields` (volatile dropped), preserving only
    its alternates + line policy. Used when the *chosen part changes* (promote), so stale
    part-specific fields from the previous part — old LCSC#, compliance, datasheet — don't
    linger. (Contrast with set_line, which merges, for same-part refresh / manual edits.)"""
    data = read(root)
    old = data.get(group, {})
    line = {k: v for k, v in fields.items() if k not in VOLATILE and v not in ("", None)}
    if old.get("alternates"):
        line["alternates"] = old["alternates"]
    for k in _POLICY_KEYS:
        if old.get(k) is not None:
            line[k] = old[k]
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


_REF_ALWAYS_NONASSEMBLY = re.compile(r"^(?:FID|TP)\d", re.IGNORECASE)
_REF_TEXT_NONASSEMBLY = re.compile(r"^(?:H|MH|JP|SJ)\d", re.IGNORECASE)
_TEXT_NONASSEMBLY = re.compile(
    r"(?:fiducial|mounting[-_ ]?hole|test[-_ ]?point|solder[-_ ]?(?:jumper|bridge))",
    re.IGNORECASE,
)


def _row_text(row: dict) -> str:
    return " ".join(str(row.get(k) or "") for k in ("value", "footprint", "group", "type"))


def _designator_refs(row: dict) -> list[str]:
    refs = []
    for d in row.get("designators") or []:
        if isinstance(d, dict) and d.get("ref"):
            refs.append(str(d["ref"]).strip())
        elif d:
            refs.append(str(d).strip())
    return [r for r in refs if r]


def is_nonassembly_row(row: dict) -> bool:
    """True when a CAD BOM row is only board hardware/fab aids, not an assembled part."""
    text = _row_text(row)
    refs = _designator_refs(row)
    text_match = bool(_TEXT_NONASSEMBLY.search(text))

    if not refs:
        return text_match

    def nonassembly_ref(ref: str) -> bool:
        return bool(_REF_ALWAYS_NONASSEMBLY.match(ref) or
                    (text_match and _REF_TEXT_NONASSEMBLY.match(ref)))

    return all(nonassembly_ref(ref) for ref in refs)


def filter_nonassembly(rows: list[dict]) -> list[dict]:
    """Drop fiducials, mounting holes, solder jumpers, and test points from BOM output."""
    return [r for r in rows if not is_nonassembly_row(r)]


def assembly_summary(rows: list[dict], base: dict | None = None) -> dict:
    """Assembly counts after cockpit-level row filtering, preserving source availability flags."""
    base = base or {}
    summary = {k: base[k] for k in ("has_sch", "has_pcb", "has_bom") if k in base}
    summary.update({
        "parts": sum(int(r.get("qty") or len(_designator_refs(r)) or 0) for r in rows),
        "lines": len(rows),
        "value_mismatches": sum(1 for r in rows if r.get("value_check") == "mismatch"),
        "sch_pcb_mismatches": sum(1 for r in rows if r.get("sch_pcb_mismatch")),
        "orientation_sensitive": sum(1 for r in rows if r.get("orientation_sensitive")),
        "lines_missing_alternates": sum(1 for r in rows if not r.get("alternates")),
    })
    return summary


# ── sourcing risk (lifecycle · single-source), from committed data only ───────
# Lifecycle strings the fab should be warned about, and how loud the warning is.
_LIFE_RISK = {"NRND": "med", "EOL": "high", "Obsolete": "high", "Discontinued": "high"}


def _sources(r: dict, s: dict) -> set:
    """Distinct purchasable sources a line has, from the committed overlay: the two enriched
    distributor slots + LCSC (the JLC fab source) when an LCSC# is on the line."""
    src = set()
    for k in ("preferred_distributor", "distributor_2"):
        if s.get(k):
            src.add(s[k])
    if s.get("lcsc") or r.get("lcsc"):
        src.add("LCSC")
    return src


def attach_risk(rows: list[dict]) -> dict:
    """Annotate each row with `row['risk']` and return header counts. Risk is derived purely
    from committed overlay data (no live/network) so it's always available on load:
      * lifecycle  — the part is NRND / EOL / Obsolete;
      * single_source — sourced, but only one distributor/LCSC can supply it;
      * no_alternate  — no approved alternate, so the fab must DNP if the part is short.
    `level` (high|med|None) drives the row badge and the 'At risk' filter."""
    counts = {"lifecycle": 0, "single_source": 0, "no_alternate": 0, "at_risk": 0}
    for r in rows:
        s = r.get("sourcing") or {}
        life = s.get("lifecycle_status") or ""
        life_risk = _LIFE_RISK.get(life)
        single = bool(s.get("mpn")) and len(_sources(r, s)) <= 1
        no_alt = not r.get("alternates")
        level = "high" if life_risk == "high" else ("med" if (life_risk or single) else None)
        r["risk"] = {"lifecycle": life if life_risk else "", "single_source": single,
                     "no_alternate": no_alt, "level": level}
        if life_risk:
            counts["lifecycle"] += 1
        if single:
            counts["single_source"] += 1
        if no_alt:
            counts["no_alternate"] += 1
        if level:
            counts["at_risk"] += 1
    return counts


# ── cost roll-up (last-known prices from the enrich cache — no network) ────────
def attach_cost(rows: list[dict]) -> dict:
    """Annotate each row with `row['cost']` (per-line unit + extended @1 / @100) from the
    enrich cache and return board totals. Cache-only via `engine.peek`, so a page load never
    hits a distributor API; a line only carries a cost once it's been enriched. Extended
    cost uses the line qty; totals are a single board's est. Returns {total_1, total_100,
    priced_lines, unpriced_lines, currency}."""
    from ..sourcing import engine   # lazy: optional [sourcing] extra
    total_1 = total_100 = 0.0
    priced = 0
    for r in rows:
        s = r.get("sourcing") or {}
        mpn = s.get("mpn") or r.get("mpn") or ""
        pref = s.get("preferred_supplier") or ""
        qty = int(r.get("qty") or 0)
        u1 = u100 = None
        dist = ""
        if pref == "LCSC":                          # price from the cached LCSC/fab offer
            off = _lcsc_offer(s.get("lcsc") or r.get("lcsc") or "")
            if off:
                u1, u100, dist = off.unit_price_at(1), (off.unit_price_at(100) or off.unit_price_at(1)), "LCSC"
        if u1 is None and mpn:                       # else the preferred (or default) distributor
            info = engine.peek(mpn)
            if info:
                order = (pref, "DigiKey", "Mouser") if pref and pref != "LCSC" else ("DigiKey", "Mouser")
                f = info.to_bom_fields(prefer=order)
                u1 = f.get("unit_cost_1")
                u100 = f.get("unit_cost_100") or f.get("unit_cost_1k") or u1
                dist = f.get("preferred_distributor", "")
        if u1 is not None:
            priced += 1
            total_1 += u1 * qty
            total_100 += (u100 if u100 is not None else u1) * qty
        r["cost"] = {"unit_1": u1, "unit_100": u100, "distributor": dist,
                     "ext_1": round(u1 * qty, 4) if u1 is not None else None,
                     "ext_100": round((u100 or u1) * qty, 4) if u1 is not None else None}
    return {"total_1": round(total_1, 2), "total_100": round(total_100, 2),
            "priced_lines": priced, "unpriced_lines": len(rows) - priced, "currency": "USD"}


# ── BOM-wide preferred supplier: reorder where possible, else promote an alt ───
_CANON = {"digikey": "DigiKey", "mouser": "Mouser", "lcsc": "LCSC"}


def _lcsc_offer(lcsc: str):
    """The cached LCSC offer for a C-number, or None (cache-only, no network)."""
    from ..sourcing import lcsc as lcscmod
    rec = lcscmod.peek(lcsc)
    return lcscmod._offer_from_dict(rec["offer"]) if rec and rec.get("offer") else None


def _suppliers_for(mpn: str, lcsc: str, *, allow_network: bool) -> set:
    """The set of suppliers ({DigiKey, Mouser, LCSC}) that carry a part. DigiKey/Mouser come
    from the enrich record (cache-only via engine.peek unless `allow_network`); LCSC from a
    non-blank LCSC#."""
    sup = set()
    if (lcsc or "").strip():
        sup.add("LCSC")
    mpn = (mpn or "").strip()
    if mpn:
        try:
            if allow_network:
                from ..sourcing import enrich as _enrich   # DigiKey + Mouser (cached)
                info = _enrich(mpn)
            else:
                from ..sourcing import engine
                info = engine.peek(mpn)
        except Exception:       # noqa: BLE001 — a lookup failure just means "unknown here"
            info = None
        if info:
            sup.update(o.distributor for o in info.offers)
    return sup


def apply_supplier(root: Path, group: str, supplier: str) -> dict:
    """Make `supplier` the preferred source for a line: if the current primary is carried by
    it, record the preference (reorder — cost/cart follow); else promote the first alternate
    that IS carried by it (swap); else leave the line unchanged. Returns {action:
    'reorder'|'promote'|'none', supplier, mpn?, resolved_mpn?, reason?}."""
    supplier = _CANON.get((supplier or "").lower(), supplier)
    if supplier not in ("DigiKey", "Mouser", "LCSC"):
        raise ValueError(f"unknown supplier: {supplier!r}")
    line = read(root).get(group, {})
    mpn, lcsc = line.get("mpn", ""), line.get("lcsc", "")
    if not (mpn or lcsc):
        return {"action": "none", "supplier": supplier, "reason": "unsourced"}
    if supplier in _suppliers_for(mpn, lcsc, allow_network=True):
        set_line(root, group, {"preferred_supplier": supplier})
        return {"action": "reorder", "supplier": supplier}
    for a in line.get("alternates", []):
        if supplier in _suppliers_for(a.get("mpn", ""), a.get("lcsc", ""), allow_network=True):
            res = promote(root, group, a.get("mpn", ""), a.get("lcsc", ""))
            if res.get("promoted"):
                set_line(root, group, {"preferred_supplier": supplier})
                return {"action": "promote", "supplier": supplier, "mpn": a.get("mpn", ""),
                        "resolved_mpn": res.get("resolved_mpn", "")}
    return {"action": "none", "supplier": supplier,
            "reason": f"neither the primary nor an alternate is carried by {supplier}"}


# ── distributor cart / BOM-upload exports ─────────────────────────────────────
def _desigs(r: dict) -> str:
    return ",".join(d["ref"] for d in r.get("designators", []))


def _dpn_for(s: dict, dist: str) -> str:
    """The committed distributor part number for `dist`, if that distributor is one of the
    line's two enriched slots."""
    if s.get("preferred_distributor") == dist:
        return s.get("preferred_dpn", "")
    if s.get("distributor_2") == dist:
        return s.get("dpn_2", "")
    return ""


def cart_csv(rows: list[dict], dist: str, boards: int = 1) -> str:
    """A distributor's own BOM/cart-upload CSV over the overlaid rows, quantities scaled by
    `boards`. Each site's uploader maps our columns by header. Lines without a usable part
    number for that distributor are skipped (a comment row notes how many)."""
    dist = (dist or "").lower()
    boards = max(int(boards or 1), 1)
    buf = io.StringIO()
    w = csv.writer(buf)
    skipped = 0

    def qty(r):
        return int(r.get("qty") or 0) * boards

    if dist == "digikey":
        w.writerow(["Quantity", "Part Number", "Customer Reference"])
        for r in rows:
            s = r.get("sourcing") or {}
            pn = _dpn_for(s, "DigiKey") or s.get("mpn") or r.get("mpn") or ""
            if not pn:
                skipped += 1
                continue
            w.writerow([qty(r), pn, _desigs(r)])
    elif dist == "mouser":
        w.writerow(["Mouser Part Number", "Quantity", "Mfr Part Number", "Customer Reference"])
        for r in rows:
            s = r.get("sourcing") or {}
            mpn = s.get("mpn") or r.get("mpn") or ""
            if not (mpn or _dpn_for(s, "Mouser")):
                skipped += 1
                continue
            w.writerow([_dpn_for(s, "Mouser"), qty(r), mpn, _desigs(r)])
    elif dist == "lcsc":
        w.writerow(["LCSC Part Number", "Manufacture Part Number", "Quantity", "Comment", "Designator"])
        for r in rows:
            s = r.get("sourcing") or {}
            lcsc = s.get("lcsc") or r.get("lcsc") or ""
            mpn = s.get("mpn") or r.get("mpn") or ""
            if not (lcsc or mpn):
                skipped += 1
                continue
            w.writerow([lcsc, mpn, qty(r), r.get("value", ""), _desigs(r)])
    else:
        raise ValueError(f"unknown distributor: {dist!r}")

    if skipped:
        w.writerow([f"# {skipped} line(s) skipped — no {dist} part number"])
    return buf.getvalue()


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


def _persistent_fields(info, resolved: str, lcsc: str) -> tuple[dict, dict]:
    """Project an enriched PartInfo onto the committed BOM fields. Returns (persistent, all)
    where `persistent` drops the volatile stock/price (fetched live) and `all` keeps them."""
    fields = info.to_bom_fields(prefer=("DigiKey", "Mouser"))   # LCSC has its own field, not a slot
    persistent = {k: v for k, v in fields.items() if k not in VOLATILE}
    persistent["mpn"] = resolved
    if (lcsc or "").strip():
        persistent["lcsc"] = lcsc.strip()
    lcsc_offer = info.offer("LCSC")                    # deep-link the fab source when we have it
    if lcsc_offer and lcsc_offer.url:
        persistent["lcsc_url"] = lcsc_offer.url
    persistent["enriched_at"] = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    return persistent, fields


def enrich_line(root: Path, group: str, mpn: str = "", lcsc: str = "") -> dict:
    """Enrich a line and COMMIT its snapshot to the overlay (merging onto any manual edits).
    Accepts an MPN or an LCSC# (resolved to an MPN). Returns {found, line, live, offers,
    resolved_mpn}."""
    info, resolved = _enrich_part(mpn, lcsc)
    if info is None:
        return {"found": False, "mpn": resolved,
                "reason": "no MPN given/resolved, or no distributor carries it"}
    persistent, fields = _persistent_fields(info, resolved, lcsc)
    line = set_line(root, group, persistent)
    live = {k: fields.get(k) for k in VOLATILE if fields.get(k) is not None}
    return {"found": True, "line": line, "live": live, "resolved_mpn": resolved,
            "offers": [_offer_dict(o) for o in info.offers]}


def promote(root: Path, group: str, mpn: str = "", lcsc: str = "") -> dict:
    """Make `mpn` the line's PRIMARY part and demote the current primary into the alternates
    (a swap, not an overwrite). Enriches the new primary fresh — replacing stale part fields
    — and rebuilds the alternates: the promoted part is removed and the old primary prepended
    (reason 'was primary'). Returns {promoted, found, line, live, offers, resolved_mpn}."""
    old = read(root).get(group, {})
    old_mpn, old_lcsc = old.get("mpn", ""), old.get("lcsc", "")
    info, resolved = _enrich_part(mpn, lcsc)
    if info is None:
        return {"promoted": False, "found": False, "mpn": resolved or mpn,
                "reason": "no MPN given/resolved, or no distributor carries it"}
    persistent, fields = _persistent_fields(info, resolved, lcsc)
    commit_primary(root, group, persistent)            # REPLACE sourcing, keep alternates + policy
    # Rebuild the alternates: drop the promoted part, prepend the demoted old primary.
    alts = [a for a in old.get("alternates", []) if a.get("mpn", "").lower() != resolved.lower()]
    if old_mpn and old_mpn.lower() != resolved.lower() and \
            not any(a.get("mpn", "").lower() == old_mpn.lower() for a in alts):
        alts.insert(0, {"mpn": old_mpn, "lcsc": old_lcsc, "reason": "was primary"})
    line = set_alternates(root, group, alts)
    live = {k: fields.get(k) for k in VOLATILE if fields.get(k) is not None}
    return {"promoted": True, "found": True, "resolved_mpn": resolved, "line": line,
            "live": live, "offers": [_offer_dict(o) for o in info.offers]}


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
