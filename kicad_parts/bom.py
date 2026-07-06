"""bom.py — build a KiCad-style Master BOM one part at a time.

A companion to the parts catalog: where `catalog.py` curates reusable parts, the
BOM builder assembles a per-board Bill of Materials. It ports a spreadsheet
"Master BOM Template" workflow — create a project (the sheet's Build_Config),
seed lines manually or by importing a KiCad grouped-BOM CSV, enrich each line one
part at a time, then hand off as a 94-column Master-BOM CSV, a 12-column
`approved_parts.csv` (identical projection to `kp sync`), or JSON.

Storage follows the repo's no-database, derivable-path convention: one JSON file
per project under `paths.boms_dir()` (`boms/<slug>.json`), written atomically.
Computed columns (quantities, costs, buy qty) are derived on read, never stored —
exactly as the spreadsheet treats them as formulas.

The web UI (`kp bom-web`) lives in `bomweb.py`; the field model, exports, and
storage here are shared by both the CLI and the web app.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from typing import Any

from . import catalog
from .core import fsutil, paths

# ── controlled vocabularies (spreadsheet "Validation_Lists") ────────────────────

VALIDATION_LISTS: dict[str, list[str]] = {
    "populate": ["YES", "DNP", "OPT", "VAR", "TBD"],
    "variant": ["Base", "Prototype", "Production", "Debug", "Alternate"],
    "pcb_side": ["Top", "Bottom", "Both", "N/A", "TBD"],
    "part_category": [
        "Capacitor", "Resistor", "IC", "Connector", "Diode", "Inductor",
        "Crystal / Oscillator", "Transistor", "Fuse", "Switch", "Relay", "LED",
        "Test Point", "Module", "Mechanical", "Hardware", "Cable", "Label", "Other",
    ],
    "distributor": [
        "DigiKey", "Mouser", "LCSC", "JLCPCB", "Arrow", "Avnet", "Newark", "TME",
        "Amazon", "AliExpress", "Manufacturer Direct", "Other", "TBD",
    ],
    "lifecycle_status": ["Active", "NRND", "EOL", "Obsolete", "Unknown", "TBD"],
    "packaging": [
        "Cut Tape", "Reel", "Mini Reel", "Tray", "Tube", "Bag", "Bulk", "Kit", "TBD",
    ],
    "assembly_method": [
        "SMT", "THT", "Hand Install", "Mechanical", "Cable", "Not Assembled", "TBD",
    ],
    "placement_type": ["Machine", "Hand", "Do Not Place", "N/A", "TBD"],
    "msl": ["1", "2", "2A", "3", "4", "5", "5A", "6", "Unknown", "N/A"],
    "test_coverage": [
        "Visual", "ICT", "Flying Probe", "Functional", "Boundary Scan",
        "Programming Only", "Not Tested", "TBD",
    ],
    "risk_level": ["Low", "Medium", "High", "Critical", "Unknown"],
    "currency": ["USD", "CNY", "EUR", "GBP", "JPY", "CAD"],
    "review_status": ["Unchecked", "Needs Review", "Approved", "Rejected", "Blocked"],
    "yes_no_unknown": ["Y", "N", "Unknown", "N/A"],
}


# ── field registry (spreadsheet "BOM_Master" header row, in order) ──────────────


@dataclass(frozen=True)
class Field:
    """One Master-BOM column. ``kind`` is 'core' (shown up front), 'adv'
    (advanced section), or 'calc' (computed on read, never stored)."""

    header: str
    key: str
    kind: str
    input: str = "text"
    options: str | None = None

    @property
    def computed(self) -> bool:
        return self.kind == "calc"


# (header, key, kind, input, options) — verbatim order from the workbook so the
# exported Master-BOM CSV is a drop-in for the spreadsheet.
_SPEC: list[tuple[str, str, str, str, str | None]] = [
    ("Item #", "item_no", "adv", "number", None),
    ("Designator / RefDes", "designator", "core", "text", None),
    ("RefDes Count", "refdes_count", "calc", "", None),
    ("Populate", "populate", "core", "select", "populate"),
    ("Variant", "variant", "core", "select", "variant"),
    ("Quantity Per Assembly", "qty_per_assembly", "core", "number", None),
    ("Quantity Check", "quantity_check", "calc", "", None),
    ("Symbol", "symbol", "adv", "text", None),
    ("Footprint", "footprint", "core", "text", None),
    ("PCB Side", "pcb_side", "adv", "select", "pcb_side"),
    ("Circuit Block", "circuit_block", "adv", "text", None),
    ("Schematic Sheet", "schematic_sheet", "adv", "text", None),
    ("Part Category", "part_category", "core", "select", "part_category"),
    ("Value", "value", "core", "text", None),
    ("Description", "description", "core", "text", None),
    ("Tolerance", "tolerance", "adv", "text", None),
    ("Voltage Rating", "voltage_rating", "adv", "text", None),
    ("Power Rating", "power_rating", "adv", "text", None),
    ("Current Rating", "current_rating", "adv", "text", None),
    ("Dielectric / Material", "dielectric_material", "adv", "text", None),
    ("Package Size", "package_size", "core", "text", None),
    ("Operating Temp Range", "operating_temp_range", "adv", "text", None),
    ("Height", "height", "adv", "text", None),
    ("Manufacturer", "manufacturer", "core", "text", None),
    ("MPN", "mpn", "core", "text", None),
    ("Manufacturer Part URL", "manufacturer_part_url", "adv", "text", None),
    ("Datasheet URL", "datasheet_url", "core", "text", None),
    ("Preferred Distributor", "preferred_distributor", "core", "select", "distributor"),
    ("Preferred DPN", "preferred_dpn", "core", "text", None),
    ("Distributor URL", "distributor_url", "adv", "text", None),
    ("Distributor 2", "distributor_2", "adv", "select", "distributor"),
    ("DPN 2", "dpn_2", "adv", "text", None),
    ("Distributor 2 URL", "distributor_2_url", "adv", "text", None),
    ("Approved Alternate MPNs", "approved_alternate_mpns", "adv", "text", None),
    ("Do Not Substitute", "do_not_substitute", "adv", "select", "yes_no_unknown"),
    ("Substitution Notes", "substitution_notes", "adv", "text", None),
    ("Lifecycle Status", "lifecycle_status", "core", "select", "lifecycle_status"),
    ("Stock", "stock", "adv", "text", None),
    ("Lead Time", "lead_time", "adv", "text", None),
    ("MOQ", "moq", "adv", "number", None),
    ("Order Multiple", "order_multiple", "adv", "number", None),
    ("Packaging", "packaging", "adv", "select", "packaging"),
    ("Last Verified Date", "last_verified_date", "adv", "text", None),
    ("Build Quantity", "build_quantity", "calc", "", None),
    ("Total Required", "total_required", "calc", "", None),
    ("Attrition %", "attrition_pct", "calc", "", None),
    ("Attrition Qty", "attrition_qty", "calc", "", None),
    ("Buy Quantity", "buy_quantity", "calc", "", None),
    ("Unit Cost @ 1", "unit_cost_1", "adv", "number", None),
    ("Unit Cost @ 10", "unit_cost_10", "adv", "number", None),
    ("Unit Cost @ 100", "unit_cost_100", "adv", "number", None),
    ("Unit Cost @ 1k", "unit_cost_1k", "adv", "number", None),
    ("Selected Unit Cost", "unit_cost", "core", "number", None),
    ("Cost Per Assembly", "cost_per_assembly", "calc", "", None),
    ("Extended Line Cost", "extended_line_cost", "calc", "", None),
    ("Currency", "currency", "calc", "", None),
    ("Quote Date", "quote_date", "adv", "text", None),
    ("Assembly Method", "assembly_method", "adv", "select", "assembly_method"),
    ("Placement Type", "placement_type", "adv", "select", "placement_type"),
    ("Polarized", "polarized", "adv", "select", "yes_no_unknown"),
    ("Orientation Critical", "orientation_critical", "adv", "select", "yes_no_unknown"),
    ("Polarity / Orientation Notes", "polarity_orientation_notes", "adv", "text", None),
    ("MSL", "msl", "adv", "select", "msl"),
    ("Reflow Compatible", "reflow_compatible", "adv", "select", "yes_no_unknown"),
    ("Wash Compatible", "wash_compatible", "adv", "select", "yes_no_unknown"),
    ("Requires Programming", "requires_programming", "adv", "select", "yes_no_unknown"),
    ("Requires Calibration", "requires_calibration", "adv", "select", "yes_no_unknown"),
    ("Assembly Notes", "assembly_notes", "adv", "text", None),
    ("CM Notes", "cm_notes", "adv", "text", None),
    ("RoHS", "rohs", "adv", "select", "yes_no_unknown"),
    ("REACH", "reach", "adv", "select", "yes_no_unknown"),
    ("Country of Origin", "country_of_origin", "adv", "text", None),
    ("HTS Code", "hts_code", "adv", "text", None),
    ("ECCN", "eccn", "adv", "text", None),
    ("Critical Part", "critical_part", "adv", "select", "yes_no_unknown"),
    ("Safety Critical", "safety_critical", "adv", "select", "yes_no_unknown"),
    ("Test Coverage", "test_coverage", "adv", "select", "test_coverage"),
    ("Inspection Requirement", "inspection_requirement", "adv", "text", None),
    ("Known Risk", "known_risk", "adv", "text", None),
    ("Risk Level", "risk_level", "core", "select", "risk_level"),
    ("Owner", "owner", "adv", "text", None),
    ("Review Status", "review_status", "core", "select", "review_status"),
    ("Verified By", "verified_by", "adv", "text", None),
    ("Verified Date", "verified_date", "adv", "text", None),
    ("Issue / ECO Link", "issue_eco_link", "adv", "text", None),
    ("Introduced In Rev", "introduced_in_rev", "adv", "text", None),
    ("Removed In Rev", "removed_in_rev", "adv", "text", None),
    ("BOM Revision", "bom_revision", "adv", "text", None),
    ("PCB Revision", "pcb_revision", "adv", "text", None),
    ("Schematic Revision", "schematic_revision", "adv", "text", None),
    ("ECO / Change Reason", "eco_change_reason", "adv", "text", None),
    ("Change Notes", "change_notes", "adv", "text", None),
    ("Source", "source", "adv", "text", None),
    ("Comment", "comment", "core", "text", None),
]

FIELDS: list[Field] = [Field(h, k, kind, inp, opt) for (h, k, kind, inp, opt) in _SPEC]
BY_KEY: dict[str, Field] = {f.key: f for f in FIELDS}
MASTER_BOM_COLUMNS: list[str] = [f.header for f in FIELDS]
CORE_FIELDS: list[Field] = [f for f in FIELDS if f.kind == "core"]
ADVANCED_FIELDS: list[Field] = [f for f in FIELDS if f.kind == "adv"]
COMPUTED_KEYS: list[str] = [f.key for f in FIELDS if f.computed]
#: Keys a stored item may carry (everything except computed columns).
STORED_KEYS: list[str] = [f.key for f in FIELDS if not f.computed]

# Per-line defaults for a freshly-created item.
ITEM_DEFAULTS: dict[str, Any] = {
    "populate": "YES", "variant": "Base", "qty_per_assembly": 1, "mpn": "TBD",
    "preferred_dpn": "TBD", "do_not_substitute": "N", "lifecycle_status": "TBD",
    "risk_level": "Unknown", "review_status": "Needs Review", "source": "Manual",
}

CONFIG_DEFAULTS: dict[str, Any] = {
    "project_name": "", "board_name": "", "pcb_revision": "", "bom_revision": "",
    "build_quantity": 1, "attrition_pct": 0.05, "currency": "USD",
    "assembly_vendor": "", "assembly_method_default": "SMT", "owner": "",
    "source_cad_tool": "KiCad", "notes": "",
}


# ── KiCad CSV import (spreadsheet "Import_Mapping") ─────────────────────────────

KICAD_IMPORT_MAP: dict[str, str] = {
    "id": "item_no",
    "designator": "designator",
    "footprint": "footprint",
    "quantity": "qty_per_assembly",
    "designation": "value",
    "supplier and ref": "comment",
}

_CATEGORY_BY_PREFIX: list[tuple[str, str]] = [
    ("LED", "LED"), ("SW", "Switch"), ("TP", "Test Point"), ("FB", "Inductor"),
    ("MH", "Hardware"), ("XT", "Crystal / Oscillator"),
    ("C", "Capacitor"), ("R", "Resistor"), ("U", "IC"), ("J", "Connector"),
    ("P", "Connector"), ("D", "Diode"), ("L", "Inductor"),
    ("Y", "Crystal / Oscillator"), ("X", "Crystal / Oscillator"),
    ("Q", "Transistor"), ("F", "Fuse"), ("S", "Switch"), ("K", "Relay"),
    ("H", "Hardware"), ("M", "Module"),
]


def category_from_designator(designator: str | None) -> str:
    """Infer Part Category from a designator's letter prefix (Import_Mapping rule)."""
    first = (designator or "").split(",")[0].strip().upper()
    letters = "".join(ch for ch in first if ch.isalpha())
    for prefix, category in _CATEGORY_BY_PREFIX:
        if letters.startswith(prefix):
            return category
    return ""


# ── helpers ─────────────────────────────────────────────────────────────────────


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _num(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def tidy_number(value: Any) -> Any:
    """Render whole floats as ints (1.0 -> 1) for clean CSV/JSON."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return slug or "bom"


# ── computed columns (mirror the spreadsheet formulas) ──────────────────────────


def compute_fields(config: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    designator = item.get("designator") or ""
    refdes_count = len([d for d in designator.split(",") if d.strip()])
    qpa = _num(item.get("qty_per_assembly"), 0.0)
    build_qty = _num(config.get("build_quantity"), 1.0)
    total_required = qpa * build_qty
    attrition_pct = _num(config.get("attrition_pct"), 0.0)
    attrition_qty = ceil(total_required * attrition_pct) if total_required > 0 else 0

    buy = total_required + attrition_qty
    moq = _num(item.get("moq"), 0.0)
    order_mult = _num(item.get("order_multiple"), 0.0)
    if moq > 0 and buy < moq:
        buy = moq
    if order_mult > 0:
        buy = ceil(buy / order_mult) * order_mult

    unit_cost = item.get("unit_cost")
    has_cost = unit_cost not in (None, "")
    cost = _num(unit_cost, 0.0)
    quantity_check = "CHECK" if refdes_count and refdes_count != qpa else "OK"

    return {
        "refdes_count": refdes_count,
        "quantity_check": quantity_check,
        "build_quantity": tidy_number(build_qty),
        "total_required": tidy_number(total_required),
        "attrition_pct": attrition_pct,
        "attrition_qty": tidy_number(attrition_qty),
        "buy_quantity": tidy_number(buy),
        "cost_per_assembly": round(cost * qpa, 4) if has_cost else None,
        "extended_line_cost": round(cost * buy, 4) if has_cost else None,
        "currency": config.get("currency") or "USD",
    }


def item_public(config: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """A stored item plus its computed columns — the shape the API/UI consume."""
    out = dict(item)
    out.update(compute_fields(config, item))
    return out


def master_row(config: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """Full 94-column row keyed by Master-BOM header, for CSV export."""
    computed = compute_fields(config, item)
    out: dict[str, Any] = {}
    for f in FIELDS:
        val = computed.get(f.key, "") if f.computed else item.get(f.key, "")
        out[f.header] = "" if val is None else tidy_number(val)
    return out


def approved_parts_row(item: dict[str, Any]) -> dict[str, Any]:
    """Project a line onto catalog.APPROVED_COLS (same 12 columns as `kp sync`)."""
    raw_alts = str(item.get("approved_alternate_mpns") or "").split(",")
    alts = [a.strip() for a in raw_alts if a.strip()]
    dpn = item.get("preferred_dpn") or ""
    notes = [str(item.get("comment") or "").strip()]
    if dpn and dpn != "TBD":
        notes.append(f"DPN {item.get('preferred_distributor') or ''} {dpn}".strip())
    values = {
        "mpn": item.get("mpn") or "",
        "manufacturer": item.get("manufacturer") or "",
        "datasheet": item.get("datasheet_url") or "",
        "alt_mpn_1": alts[0] if len(alts) > 0 else "",
        "alt_mpn_2": alts[1] if len(alts) > 1 else "",
        "lifecycle_status": item.get("lifecycle_status") or "",
        "preferred_distributor": item.get("preferred_distributor") or "",
        "min_qty_price": item.get("unit_cost") if item.get("unit_cost") not in (None, "") else "",
        "package": item.get("package_size") or "",
        "value": item.get("value") or "",
        "function": item.get("description") or "",
        "notes": "; ".join(n for n in notes if n),
    }
    return {c: values.get(c, "") for c in catalog.APPROVED_COLS}


def _installed(item: dict[str, Any]) -> bool:
    return str(item.get("populate", "")).upper() in ("YES", "OPT", "VAR")


def _missing(val: Any) -> bool:
    return not val or str(val).strip().upper() in ("", "TBD")


def rollup(config: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
    """Cost / completeness rollup — the spreadsheet's Cost_Rollup sheet."""
    pub = [item_public(config, it) for it in items]
    installed = [it for it in pub if _installed(it)]
    by_cat: dict[str, dict[str, float]] = {}
    for it in installed:
        cat = it.get("part_category") or "Uncategorized"
        b = by_cat.setdefault(cat, {"lines": 0, "cost_per_assembly": 0.0})
        b["lines"] += 1
        b["cost_per_assembly"] += it["cost_per_assembly"] or 0
    return {
        "total_lines": len(items),
        "populated_lines": len(installed),
        "dnp_lines": len(items) - len(installed),
        "missing_mpn_lines": sum(1 for it in installed if _missing(it.get("mpn"))),
        "missing_dpn_lines": sum(1 for it in installed if _missing(it.get("preferred_dpn"))),
        "needs_review_lines": sum(
            1 for it in pub
            if str(it.get("review_status", "")).strip() in ("Needs Review", "Unchecked", "")
        ),
        "high_risk_lines": sum(1 for it in pub if it.get("risk_level") in ("High", "Critical")),
        "estimated_cost_per_assembly": round(sum(it["cost_per_assembly"] or 0 for it in installed), 4),
        "estimated_extended_buy_cost": round(sum(it["extended_line_cost"] or 0 for it in installed), 4),
        "currency": config.get("currency") or "USD",
        "by_category": by_cat,
    }


# ── project storage (one JSON file per project) ─────────────────────────────────


def _project_path(slug: str) -> Path:
    return paths.boms_dir() / f"{slug}.json"


def list_projects() -> list[dict[str, Any]]:
    d = paths.boms_dir()
    if not d.exists():
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        try:
            proj = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        cfg = proj.get("config", {})
        out.append({
            "slug": proj.get("slug", p.stem),
            "config": cfg,
            "item_count": len(proj.get("items", [])),
            "updated_at": proj.get("updated_at", ""),
        })
    out.sort(key=lambda r: r.get("updated_at", ""), reverse=True)
    return out


def load_project(slug: str) -> dict[str, Any] | None:
    p = _project_path(slug)
    if not p.exists():
        return None
    return json.loads(p.read_text())


def save_project(project: dict[str, Any]) -> None:
    project["updated_at"] = _now()
    fsutil.atomic_write_text(
        _project_path(project["slug"]), json.dumps(project, indent=2, ensure_ascii=False)
    )


def _clean_config(config: dict[str, Any]) -> dict[str, Any]:
    cfg = dict(CONFIG_DEFAULTS)
    for k in CONFIG_DEFAULTS:
        if k in config and config[k] not in (None, ""):
            cfg[k] = config[k]
    cfg["build_quantity"] = int(_num(cfg["build_quantity"], 1)) or 1
    cfg["attrition_pct"] = _num(cfg["attrition_pct"], 0.05)
    return cfg


def new_project(config: dict[str, Any]) -> dict[str, Any]:
    cfg = _clean_config(config)
    if not cfg["project_name"]:
        raise ValueError("project_name is required")
    base = slugify(cfg["project_name"])
    slug, n = base, 2
    while _project_path(slug).exists():
        slug, n = f"{base}-{n}", n + 1
    project = {
        "slug": slug, "config": cfg, "items": [], "next_id": 1, "created_at": _now(),
    }
    save_project(project)
    return project


def update_config(slug: str, config: dict[str, Any]) -> dict[str, Any]:
    project = load_project(slug)
    if project is None:
        raise KeyError(slug)
    project["config"] = _clean_config({**project["config"], **config})
    save_project(project)
    return project


def delete_project(slug: str) -> bool:
    p = _project_path(slug)
    if not p.exists():
        return False
    p.unlink()
    return True


def _clean_item(raw: dict[str, Any]) -> dict[str, Any]:
    """Keep only known, non-computed keys; validate the one gated field."""
    item = {k: v for k, v in raw.items() if k in STORED_KEYS}
    pop = item.get("populate")
    if pop and pop not in VALIDATION_LISTS["populate"]:
        raise ValueError(f"populate must be one of {VALIDATION_LISTS['populate']}")
    if _num(item.get("qty_per_assembly"), 0) < 0:
        raise ValueError("qty_per_assembly must be >= 0")
    return item


def _next_item_no(project: dict[str, Any]) -> int:
    nums = [int(_num(it.get("item_no"), 0)) for it in project["items"]]
    return (max(nums) + 1) if nums else 1


def add_item(slug: str, raw: dict[str, Any]) -> dict[str, Any]:
    project = load_project(slug)
    if project is None:
        raise KeyError(slug)
    item = dict(ITEM_DEFAULTS)
    item.update(_clean_item(raw))
    item["id"] = project.get("next_id", 1)
    project["next_id"] = item["id"] + 1
    if not item.get("item_no"):
        item["item_no"] = _next_item_no(project)
    project["items"].append(item)
    save_project(project)
    return item


def update_item(slug: str, item_id: int, raw: dict[str, Any]) -> dict[str, Any]:
    project = load_project(slug)
    if project is None:
        raise KeyError(slug)
    for i, it in enumerate(project["items"]):
        if it.get("id") == item_id:
            merged = {**ITEM_DEFAULTS, **_clean_item(raw), "id": item_id}
            merged.setdefault("item_no", it.get("item_no") or _next_item_no(project))
            project["items"][i] = merged
            save_project(project)
            return merged
    raise KeyError(f"item {item_id}")


def delete_item(slug: str, item_id: int) -> bool:
    project = load_project(slug)
    if project is None:
        raise KeyError(slug)
    kept = [it for it in project["items"] if it.get("id") != item_id]
    if len(kept) == len(project["items"]):
        return False
    project["items"] = kept
    save_project(project)
    return True


def import_kicad(slug: str, csv_text: str) -> int:
    """Seed lines from a KiCad grouped-BOM CSV. Returns the number added."""
    project = load_project(slug)
    if project is None:
        raise KeyError(slug)
    reader = csv.DictReader(io.StringIO(csv_text))
    if not reader.fieldnames:
        raise ValueError("CSV has no header row")
    colmap = {}
    for h in reader.fieldnames:
        norm = re.sub(r"\s+", " ", (h or "").strip()).lower()
        if norm in KICAD_IMPORT_MAP:
            colmap[h] = KICAD_IMPORT_MAP[norm]
    if not colmap:
        raise ValueError(
            "no recognized KiCad columns (expected Id, Designator, Footprint, "
            "Quantity, Designation, Supplier and ref)"
        )
    added = 0
    for raw in reader:
        mapped: dict[str, Any] = {}
        for src, field in colmap.items():
            val = (raw.get(src) or "").strip()
            if val:
                mapped[field] = val
        if not any(mapped.get(k) for k in ("designator", "value", "footprint")):
            continue
        mapped.setdefault("qty_per_assembly", "1")
        mapped["part_category"] = category_from_designator(mapped.get("designator"))
        mapped["source"] = "Imported from KiCad CSV"
        add_item(slug, mapped)
        added += 1
    return added


# ── exports ─────────────────────────────────────────────────────────────────────


def master_csv(project: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=MASTER_BOM_COLUMNS, extrasaction="ignore")
    w.writeheader()
    for it in project["items"]:
        w.writerow(master_row(project["config"], it))
    return buf.getvalue()


def approved_parts_csv(project: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=catalog.APPROVED_COLS, extrasaction="ignore")
    w.writeheader()
    for it in project["items"]:
        if not _installed(it) or _missing(it.get("mpn")):
            continue
        w.writerow(approved_parts_row(it))
    return buf.getvalue()


def export_json(project: dict[str, Any]) -> dict[str, Any]:
    cfg = project["config"]
    items = [item_public(cfg, it) for it in project["items"]]
    return {
        "slug": project["slug"],
        "config": cfg,
        "columns": MASTER_BOM_COLUMNS,
        "items": items,
        "rollup": rollup(cfg, project["items"]),
    }


# ── CLI ─────────────────────────────────────────────────────────────────────────


def _require(slug: str) -> dict[str, Any]:
    project = load_project(slug)
    if project is None:
        raise SystemExit(f"✗ no BOM project '{slug}' (see `kp bom list`)")
    return project


def _run_new(args) -> int:
    project = new_project({
        "project_name": args.name, "board_name": args.board or "",
        "build_quantity": args.build_qty, "currency": args.currency,
        "owner": args.owner or "",
    })
    print(f"✓ created BOM project '{project['slug']}' at {_project_path(project['slug'])}")
    return 0


def _run_list(args) -> int:
    projects = list_projects()
    if not projects:
        print("· no BOM projects yet — create one with `kp bom new <name>`")
        return 0
    for p in projects:
        print(f"  {p['slug']:<28} {p['config'].get('project_name',''):<28} "
              f"{p['item_count']:>4} lines")
    return 0


def _run_import(args) -> int:
    project = _require(args.slug)
    text = Path(args.csv).read_text() if args.csv != "-" else __import__("sys").stdin.read()
    added = import_kicad(project["slug"], text)
    print(f"✓ imported {added} line(s) into '{args.slug}'")
    return 0


def _run_add(args) -> int:
    project = _require(args.slug)
    raw = {k: v for k, v in (
        ("designator", args.designator), ("value", args.value), ("mpn", args.mpn),
        ("manufacturer", args.manufacturer), ("footprint", args.footprint),
        ("part_category", args.category), ("qty_per_assembly", args.qty),
        ("preferred_distributor", args.distributor), ("preferred_dpn", args.dpn),
        ("unit_cost", args.unit_cost),
    ) if v is not None}
    if not raw.get("part_category") and raw.get("designator"):
        raw["part_category"] = category_from_designator(raw["designator"])
    item = add_item(project["slug"], raw)
    print(f"✓ added item #{item['item_no']} ({item.get('designator','')}) to '{args.slug}'")
    return 0


def _run_export(args) -> int:
    project = _require(args.slug)
    if args.format == "master":
        out = master_csv(project)
    elif args.format == "approved":
        out = approved_parts_csv(project)
    else:
        out = json.dumps(export_json(project), indent=2)
    if args.out:
        Path(args.out).write_text(out)
        print(f"✓ wrote {args.format} export → {args.out}")
    else:
        print(out, end="" if out.endswith("\n") else "\n")
    return 0


def _run_web(args) -> int:
    from . import bomweb
    return bomweb.serve(args.host, args.port)


def add_parser(sub):
    pb = sub.add_parser("bom", help="build a Master BOM one part at a time")
    acts = pb.add_subparsers(dest="bom_action")

    pn = acts.add_parser("new", help="create a BOM project")
    pn.add_argument("name")
    pn.add_argument("--board", default="")
    pn.add_argument("--build-qty", dest="build_qty", type=int, default=1)
    pn.add_argument("--currency", default="USD")
    pn.add_argument("--owner", default="")
    pn.set_defaults(func=_run_new)

    acts.add_parser("list", help="list BOM projects").set_defaults(func=_run_list)

    pi = acts.add_parser("import", help="import a KiCad grouped-BOM CSV")
    pi.add_argument("slug")
    pi.add_argument("csv", help="path to a KiCad CSV, or '-' for stdin")
    pi.set_defaults(func=_run_import)

    pa = acts.add_parser("add", help="add a line to a BOM project")
    pa.add_argument("slug")
    pa.add_argument("--designator", default=None)
    pa.add_argument("--value", default=None)
    pa.add_argument("--mpn", default=None)
    pa.add_argument("--manufacturer", default=None)
    pa.add_argument("--footprint", default=None)
    pa.add_argument("--category", default=None)
    pa.add_argument("--qty", default=None)
    pa.add_argument("--distributor", default=None)
    pa.add_argument("--dpn", default=None)
    pa.add_argument("--unit-cost", dest="unit_cost", default=None)
    pa.set_defaults(func=_run_add)

    pe = acts.add_parser("export", help="export Master-BOM CSV / approved_parts.csv / JSON")
    pe.add_argument("slug")
    pe.add_argument("--format", choices=("master", "approved", "json"), default="master")
    pe.add_argument("--out", default="", help="write to a file (default: stdout)")
    pe.set_defaults(func=_run_export)

    pb.set_defaults(func=lambda a: (_run_list(a) if not a.bom_action else 0))

    pw = sub.add_parser("bom-web", help="launch the BOM builder web app")
    pw.add_argument("--host", default="127.0.0.1")
    pw.add_argument("--port", type=int, default=8781)
    pw.set_defaults(func=_run_web)
