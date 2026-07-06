"""Tests for the BOM builder (kicad_parts.bom + kicad_parts.bomweb).

Sandboxed: KICAD_PARTS_ROOT points at a temp dir, so nothing here touches the real
catalog or writes outside the tmp tree.
"""
from __future__ import annotations

import csv
import http.server
import io
import json
import threading
import urllib.error
import urllib.request

import pytest

from kicad_parts import bom, bomweb, catalog


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_PARTS_ROOT", str(tmp_path))
    return tmp_path


def _project(**cfg):
    base = {"project_name": "Generic LED Driver", "build_quantity": 10, "attrition_pct": 0.05}
    base.update(cfg)
    return bom.new_project(base)


# ── projects ────────────────────────────────────────────────────────────────────


def test_new_project_and_list(sandbox):
    p = _project(project_name="Tri-wavelength Emitter")
    assert p["slug"] == "tri-wavelength-emitter"
    assert (sandbox / "boms" / "tri-wavelength-emitter.json").exists()
    listed = bom.list_projects()
    assert [x["slug"] for x in listed] == ["tri-wavelength-emitter"]
    assert listed[0]["item_count"] == 0


def test_slug_uniqueness(sandbox):
    assert _project(project_name="Board X")["slug"] == "board-x"
    assert _project(project_name="Board X")["slug"] == "board-x-2"


def test_new_project_requires_name(sandbox):
    with pytest.raises(ValueError):
        bom.new_project({"project_name": ""})


def test_update_config_and_delete(sandbox):
    slug = _project()["slug"]
    bom.add_item(slug, {"designator": "R1", "mpn": "X"})
    bom.update_config(slug, {"project_name": "Renamed", "build_quantity": 3})
    assert bom.load_project(slug)["config"]["project_name"] == "Renamed"
    assert bom.load_project(slug)["config"]["build_quantity"] == 3
    assert bom.delete_project(slug) is True
    assert bom.list_projects() == []


# ── items ────────────────────────────────────────────────────────────────────────


def test_add_item_computes_quantities(sandbox):
    slug = _project(build_quantity=10, attrition_pct=0.05)["slug"]
    it = bom.add_item(slug, {
        "designator": "C37, C51, C52", "qty_per_assembly": 3,
        "part_category": "Capacitor", "unit_cost": 0.10, "moq": 10,
    })
    pub = bom.item_public(bom.load_project(slug)["config"], it)
    assert pub["total_required"] == 30
    assert pub["attrition_qty"] == 2
    assert pub["buy_quantity"] == 32
    assert pub["cost_per_assembly"] == pytest.approx(0.30)
    assert pub["extended_line_cost"] == pytest.approx(3.20)
    assert it["item_no"] == 1


def test_update_item_roundtrips_advanced(sandbox):
    slug = _project()["slug"]
    it = bom.add_item(slug, {"designator": "U1"})
    upd = bom.update_item(slug, it["id"], {
        "designator": "U1", "mpn": "TPS54302", "voltage_rating": "28V",
    })
    assert upd["mpn"] == "TPS54302"
    assert upd["voltage_rating"] == "28V"
    assert upd["id"] == it["id"]


def test_delete_item(sandbox):
    slug = _project()["slug"]
    it = bom.add_item(slug, {"designator": "R1"})
    assert bom.delete_item(slug, it["id"]) is True
    assert bom.delete_item(slug, it["id"]) is False
    assert bom.load_project(slug)["items"] == []


def test_item_validation(sandbox):
    slug = _project()["slug"]
    with pytest.raises(ValueError):
        bom.add_item(slug, {"populate": "MAYBE"})
    with pytest.raises(ValueError):
        bom.add_item(slug, {"qty_per_assembly": -1})
    # Unknown keys are silently dropped, not stored.
    it = bom.add_item(slug, {"designator": "R1", "bogus": "x"})
    assert "bogus" not in it


# ── KiCad import ─────────────────────────────────────────────────────────────────

KICAD_CSV = (
    "Id,Designator,Footprint,Quantity,Designation,Supplier and ref\n"
    "1,C33,C_0402_1005Metric,1,22pF NP0,\n"
    '5,"C37, C51, C52",C_1206_3216Metric,3,22uF/25V,\n'
    "9,R5,R_0402_1005Metric,1,10k,\n"
    "12,U1,SOT-23-6,1,TPS54302,\n"
)


def test_import_kicad_maps_and_infers(sandbox):
    slug = _project()["slug"]
    assert bom.import_kicad(slug, KICAD_CSV) == 4
    items = {it["designator"]: it for it in bom.load_project(slug)["items"]}
    assert items["C33"]["value"] == "22pF NP0"
    assert items["C33"]["footprint"] == "C_0402_1005Metric"
    assert items["C33"]["part_category"] == "Capacitor"
    assert items["C33"]["source"] == "Imported from KiCad CSV"
    assert items["C37, C51, C52"]["qty_per_assembly"] == "3"
    assert items["R5"]["part_category"] == "Resistor"
    assert items["U1"]["part_category"] == "IC"


def test_import_kicad_rejects_unrecognized(sandbox):
    slug = _project()["slug"]
    with pytest.raises(ValueError):
        bom.import_kicad(slug, "foo,bar\n1,2\n")


# ── exports ──────────────────────────────────────────────────────────────────────


def test_master_csv_has_all_94_columns(sandbox):
    slug = _project()["slug"]
    bom.add_item(slug, {"designator": "C1", "value": "100nF", "mpn": "ABC", "rohs": "Y"})
    text = bom.master_csv(bom.load_project(slug))
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == bom.MASTER_BOM_COLUMNS
    assert len(rows[0]) == 94
    rec = dict(zip(rows[0], rows[1]))
    assert rec["Value"] == "100nF"
    assert rec["RoHS"] == "Y"          # advanced field survives
    assert rec["Currency"] == "USD"    # computed from config


def test_approved_parts_csv_matches_catalog_cols(sandbox):
    slug = _project()["slug"]
    bom.add_item(slug, {
        "designator": "U1", "mpn": "TPS54302", "manufacturer": "TI",
        "value": "buck", "package_size": "SOT-23-6", "populate": "YES",
    })
    bom.add_item(slug, {"designator": "C1", "populate": "YES"})            # no MPN -> excluded
    bom.add_item(slug, {"designator": "R1", "mpn": "R", "populate": "DNP"})  # DNP -> excluded
    rows = list(csv.DictReader(io.StringIO(bom.approved_parts_csv(bom.load_project(slug)))))
    assert list(rows[0].keys()) == catalog.APPROVED_COLS
    assert len(rows) == 1
    assert rows[0]["mpn"] == "TPS54302"
    assert rows[0]["package"] == "SOT-23-6"


def test_export_json_shape(sandbox):
    slug = _project()["slug"]
    bom.add_item(slug, {"designator": "R1", "mpn": "X"})
    j = bom.export_json(bom.load_project(slug))
    assert j["columns"] == bom.MASTER_BOM_COLUMNS
    assert len(j["items"]) == 1
    assert "rollup" in j and j["slug"] == slug


# ── rollup + pure helpers ────────────────────────────────────────────────────────


def test_rollup_counts(sandbox):
    slug = _project()["slug"]
    bom.add_item(slug, {"designator": "U1", "mpn": "X", "unit_cost": 1.0,
                        "populate": "YES", "review_status": "Approved"})
    bom.add_item(slug, {"designator": "C1", "populate": "YES"})            # missing MPN
    bom.add_item(slug, {"designator": "R1", "mpn": "Y", "populate": "DNP"})
    r = bom.rollup(bom.load_project(slug)["config"], bom.load_project(slug)["items"])
    assert r["total_lines"] == 3
    assert r["populated_lines"] == 2
    assert r["dnp_lines"] == 1
    assert r["missing_mpn_lines"] == 1
    assert r["needs_review_lines"] == 2


def test_category_from_designator():
    assert bom.category_from_designator("C33") == "Capacitor"
    assert bom.category_from_designator("LED2") == "LED"
    assert bom.category_from_designator("SW1") == "Switch"
    assert bom.category_from_designator("C37, C51") == "Capacitor"
    assert bom.category_from_designator("") == ""


def test_compute_quantity_check():
    cfg = {"build_quantity": 1, "attrition_pct": 0.0, "currency": "USD"}
    assert bom.compute_fields(cfg, {"designator": "C1, C2", "qty_per_assembly": 2})["quantity_check"] == "OK"
    assert bom.compute_fields(cfg, {"designator": "C1, C2", "qty_per_assembly": 5})["quantity_check"] == "CHECK"


# ── web app (threaded server + urllib) ───────────────────────────────────────────


@pytest.fixture()
def server(sandbox):
    lock = threading.RLock()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), bomweb._make_handler(lock))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base
    srv.shutdown()


def _get(base, path):
    with urllib.request.urlopen(base + path) as r:
        return r.status, r.read()


def _post(base, path, body):
    req = urllib.request.Request(
        base + path, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(req) as r:
        return r.status, json.loads(r.read())


def test_web_end_to_end(server):
    status, page = _get(server, "/")
    assert status == 200 and b"BOM builder" in page

    status, schema = _get(server, "/api/schema")
    assert json.loads(schema)["master_columns"] == bom.MASTER_BOM_COLUMNS

    status, r = _post(server, "/api/projects", {"config": {"project_name": "Web Board", "build_quantity": 5}})
    slug = r["slug"]
    assert slug == "web-board"

    _post(server, "/api/item", {"slug": slug, "designator": "C1", "qty_per_assembly": 2,
                                "mpn": "ABC", "unit_cost": 0.5, "populate": "YES"})
    status, proj = _get(server, f"/api/project?slug={slug}")
    proj = json.loads(proj)
    assert len(proj["items"]) == 1
    # 2/assembly * 5 builds = 10 required; +5% default attrition -> ceil(0.5)=1 -> 11 buy.
    assert proj["items"][0]["buy_quantity"] == 11

    status, master = _get(server, f"/export/master.csv?slug={slug}")
    assert status == 200
    assert next(csv.reader(io.StringIO(master.decode()))) == bom.MASTER_BOM_COLUMNS


def test_web_bad_populate_returns_400(server):
    _post(server, "/api/projects", {"config": {"project_name": "B"}})
    req = urllib.request.Request(
        server + "/api/item", data=json.dumps({"slug": "b", "populate": "NOPE"}).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 400
