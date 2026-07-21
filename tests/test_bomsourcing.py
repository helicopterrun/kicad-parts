"""Tests for the cockpit BOM sourcing overlay (kicad_parts.cockpit.bomsourcing).

Offline: enrich_line's distributor call is monkeypatched to a fixture PartInfo, so the
overlay/persistence/CSV logic is exercised without the network.
"""
from __future__ import annotations

import pytest

from kicad_parts.cockpit import bomsourcing
from kicad_parts.sourcing.model import Offer, PartInfo, PriceBreak

GROUP = "AP2112K-3.3|SOT-25-5"


def _cad_rows():
    """A CAD-derived BOM row shaped like bom_assembly.build output."""
    return [{"group": GROUP, "value": "AP2112K-3.3", "footprint": "SOT-25-5",
             "lcsc": "C51118", "section": "Power", "status": "Confirmed", "qty": 1,
             "value_check": "match", "mpn": "", "alternates": [],
             "designators": [{"ref": "U8"}]}]


def test_set_line_drops_volatile_and_persists(tmp_path):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AP2112K-3.3TRG1", "package_size": "SOT-25",
                                           "stock": "54414", "unit_cost_1": 0.25})
    line = bomsourcing.read(tmp_path)[GROUP]
    assert line["mpn"] == "AP2112K-3.3TRG1" and line["package_size"] == "SOT-25"
    assert "stock" not in line and "unit_cost_1" not in line       # volatile → not committed
    assert (tmp_path / ".cockpit" / "bom_sourcing.json").is_file()


def test_alternates_roundtrip_and_clear(tmp_path):
    bomsourcing.set_alternates(tmp_path, GROUP, [{"mpn": "PRTR5V0U2X", "lcsc": "C86027", "reason": "alt"}])
    assert bomsourcing.read(tmp_path)[GROUP]["alternates"][0]["mpn"] == "PRTR5V0U2X"
    bomsourcing.set_alternates(tmp_path, GROUP, [])                 # clear → line dropped
    assert GROUP not in bomsourcing.read(tmp_path)


def test_overlay_attaches_sourcing_without_mutating_input(tmp_path):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AP2112K-3.3TRG1", "manufacturer": "Diodes"})
    bomsourcing.set_alternates(tmp_path, GROUP, [{"mpn": "ALT1"}])
    rows = _cad_rows()
    out = bomsourcing.overlay(rows, tmp_path)
    assert out[0]["sourcing"]["mpn"] == "AP2112K-3.3TRG1" and out[0]["mpn"] == "AP2112K-3.3TRG1"
    assert [a["mpn"] for a in out[0]["alternates"]] == ["ALT1"]
    assert rows[0].get("sourcing") is None and rows[0]["mpn"] == ""  # input untouched (deep copy)
    assert bomsourcing.summarize(out) == {"sourced_lines": 1, "unsourced_lines": 0}


def test_filter_nonassembly_drops_board_primitives():
    rows = [
        {"group": "fid", "value": "Fiducial", "footprint": "Fiducial_1mm", "qty": 3,
         "designators": [{"ref": "FID1"}, {"ref": "FID2"}, {"ref": "FID3"}]},
        {"group": "hole", "value": "MountingHole", "footprint": "MountingHole_3.2mm", "qty": 4,
         "designators": [{"ref": "H1"}, {"ref": "H2"}, {"ref": "MH1"}, {"ref": "MH2"}]},
        {"group": "jumper", "value": "SolderJumper_2_Open", "footprint": "SolderJumper-2_P1.3mm", "qty": 2,
         "designators": [{"ref": "JP1"}, {"ref": "SJ1"}]},
        {"group": "tp", "value": "TestPoint", "footprint": "TestPoint_Pad_D1.0mm", "qty": 2,
         "designators": [{"ref": "TP1"}, {"ref": "TP2"}]},
        {"group": "real", "value": "10k", "footprint": "R_0402", "qty": 2,
         "designators": [{"ref": "R1"}, {"ref": "R2"}]},
    ]
    assert [r["group"] for r in bomsourcing.filter_nonassembly(rows)] == ["real"]


def test_filter_nonassembly_keeps_ambiguous_refs_without_nonassembly_text():
    rows = [
        {"group": "header", "value": "Conn_01x02", "footprint": "PinHeader_1x02", "qty": 1,
         "designators": [{"ref": "JP1"}]},
        {"group": "hardware", "value": "Screw terminal", "footprint": "TerminalBlock", "qty": 1,
         "designators": [{"ref": "H1"}]},
    ]
    assert bomsourcing.filter_nonassembly(rows) == rows


def test_assembly_summary_recounts_filtered_rows():
    rows = [
        {"qty": 2, "value_check": "match", "sch_pcb_mismatch": False,
         "orientation_sensitive": False, "alternates": [{"mpn": "ALT"}],
         "designators": [{"ref": "R1"}, {"ref": "R2"}]},
        {"qty": 1, "value_check": "mismatch", "sch_pcb_mismatch": True,
         "orientation_sensitive": True, "alternates": [],
         "designators": [{"ref": "U1"}]},
    ]
    assert bomsourcing.assembly_summary(rows, {"has_sch": True, "has_pcb": False, "has_bom": True}) == {
        "has_sch": True, "has_pcb": False, "has_bom": True,
        "parts": 3, "lines": 2, "value_mismatches": 1, "sch_pcb_mismatches": 1,
        "orientation_sensitive": 1, "lines_missing_alternates": 1,
    }


def test_export_csv_merges_cad_and_sourcing(tmp_path):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AP2112K-3.3TRG1", "manufacturer": "Diodes",
                                           "preferred_distributor": "DigiKey",
                                           "preferred_dpn": "AP2112K-3.3TRG1DICT-ND",
                                           "package_size": "SOT-25", "lifecycle_status": "Active",
                                           "rohs": "Y"})
    bomsourcing.set_alternates(tmp_path, GROUP, [{"mpn": "ALT1"}, {"mpn": "ALT2"}])
    csv_text = bomsourcing.export_csv(bomsourcing.overlay(_cad_rows(), tmp_path))
    header, row = csv_text.splitlines()
    assert "Preferred Distributor" in header and "Approved Alternates" in header
    # designator + MPN + fab LCSC + prototype DPN + alternates all present on one line
    for token in ("U8", "AP2112K-3.3TRG1", "C51118", "DigiKey", "SOT-25", "ALT1; ALT2"):
        assert token in row


# ── sourcing risk (lifecycle · single-source · no alternate) ──────────────────
def test_attach_risk_flags_lifecycle_and_single_source():
    rows = [
        {"group": "a", "alternates": [{"mpn": "X"}],
         "sourcing": {"mpn": "EOLPART", "lifecycle_status": "EOL",
                      "preferred_distributor": "DigiKey"}},                     # EOL → high
        {"group": "b", "alternates": [], "lcsc": "C1",
         "sourcing": {"mpn": "P2", "lifecycle_status": "Active",
                      "preferred_distributor": "DigiKey", "distributor_2": "Mouser"}},  # multi-source
        {"group": "c", "alternates": [],
         "sourcing": {"mpn": "P3", "lifecycle_status": "Active",
                      "preferred_distributor": "DigiKey"}},                     # single-source → med
        {"group": "d", "alternates": [], "sourcing": {}},                       # unsourced → no risk
    ]
    counts = bomsourcing.attach_risk(rows)
    assert rows[0]["risk"]["level"] == "high" and rows[0]["risk"]["lifecycle"] == "EOL"
    assert rows[1]["risk"]["single_source"] is False       # DigiKey+Mouser+LCSC
    assert rows[2]["risk"]["single_source"] is True and rows[2]["risk"]["level"] == "med"
    assert rows[3]["risk"]["level"] is None                 # nothing sourced → not "single source"
    # row a is EOL AND single-source (DigiKey only); row c is single-source; b is multi; d unsourced
    assert counts == {"lifecycle": 1, "single_source": 2, "no_alternate": 3, "at_risk": 2}


# ── cost roll-up (last-known cached prices, no network) ───────────────────────
def test_attach_cost_sums_extended_price_from_cache(monkeypatch):
    def fake_peek(mpn, **kw):
        if mpn == "PRICED":
            return PartInfo(mpn=mpn, source="DigiKey",
                            offers=[Offer("DigiKey", price_breaks=[PriceBreak(1, 0.50),
                                                                   PriceBreak(100, 0.20)])])
        return None
    monkeypatch.setattr("kicad_parts.sourcing.engine.peek", fake_peek)
    rows = [{"group": "a", "qty": 4, "sourcing": {"mpn": "PRICED"}},
            {"group": "b", "qty": 2, "sourcing": {"mpn": "UNCACHED"}}]
    totals = bomsourcing.attach_cost(rows)
    assert rows[0]["cost"]["ext_1"] == 2.0 and rows[0]["cost"]["ext_100"] == 0.8   # 4 × .50 / .20
    assert rows[0]["cost"]["distributor"] == "DigiKey"
    assert rows[1]["cost"]["unit_1"] is None                                       # not in cache
    assert totals == {"total_1": 2.0, "total_100": 0.8, "priced_lines": 1,
                      "unpriced_lines": 1, "currency": "USD"}


# ── distributor cart / BOM-upload CSVs ────────────────────────────────────────
def _overlaid_for_cart():
    return [{"group": "g1", "value": "10k", "qty": 3, "lcsc": "C100",
             "designators": [{"ref": "R1"}, {"ref": "R2"}, {"ref": "R3"}],
             "sourcing": {"mpn": "RC0402-10K", "preferred_distributor": "DigiKey",
                          "preferred_dpn": "311-10KJRCT", "distributor_2": "Mouser",
                          "dpn_2": "603-RC0402", "lcsc": "C100"}},
            {"group": "g2", "value": "USBLC6", "qty": 1, "designators": [{"ref": "U1"}],
             "sourcing": {"mpn": "USBLC6-2SC6", "preferred_distributor": "DigiKey",
                          "preferred_dpn": "497-USBLC6"}}]     # no LCSC# → MPN-only in LCSC cart


def test_cart_csv_digikey_uses_dpn_and_scales_boards():
    text = bomsourcing.cart_csv(_overlaid_for_cart(), "digikey", boards=5)
    lines = text.splitlines()
    assert lines[0] == "Quantity,Part Number,Customer Reference"
    assert "15,311-10KJRCT,R1,R2,R3" in text or '15,311-10KJRCT,"R1,R2,R3"' in text  # 3×5
    assert "497-USBLC6" in text


def test_cart_csv_mouser_prefers_mouser_dpn_then_mpn():
    text = bomsourcing.cart_csv(_overlaid_for_cart(), "mouser", boards=1)
    assert text.splitlines()[0] == "Mouser Part Number,Quantity,Mfr Part Number,Customer Reference"
    assert "603-RC0402,3,RC0402-10K" in text          # has a Mouser DPN
    assert ",1,USBLC6-2SC6," in text                   # no Mouser DPN → MPN only


def test_cart_csv_lcsc_skips_lines_without_lcsc():
    text = bomsourcing.cart_csv(_overlaid_for_cart(), "lcsc", boards=1)
    assert text.splitlines()[0].startswith("LCSC Part Number,Manufacture Part Number,Quantity")
    assert "C100,RC0402-10K,3" in text
    assert ",USBLC6-2SC6,1," in text          # no LCSC# but MPN present → emitted, LCSC can match by MPN


def test_cart_csv_rejects_unknown_distributor():
    with pytest.raises(ValueError):
        bomsourcing.cart_csv([], "aliexpress")


def test_enrich_line_persists_snapshot_and_returns_live(tmp_path, monkeypatch):
    info = PartInfo(
        mpn="AP2112K-3.3TRG1", manufacturer="Diodes Incorporated", package="SOT-25",
        lifecycle="Active", rohs="Y", source="DigiKey",
        offers=[Offer("DigiKey", dpn="AP2112K-3.3TRG1DICT-ND", stock=54414,
                      price_breaks=[PriceBreak(1, 0.25), PriceBreak(100, 0.1296)])])
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: info)

    result = bomsourcing.enrich_line(tmp_path, GROUP, "AP2112K-3.3TRG1")
    assert result["found"] and result["line"]["mpn"] == "AP2112K-3.3TRG1"
    assert result["line"]["package_size"] == "SOT-25" and result["line"]["lifecycle_status"] == "Active"
    assert "enriched_at" in result["line"]
    # volatile data comes back live but is NOT written to the committed overlay
    assert result["live"]["stock"] == "54414" and "stock" not in bomsourcing.read(tmp_path)[GROUP]
    assert result["offers"][0]["distributor"] == "DigiKey" and result["offers"][0]["price_1"] == 0.25


def test_enrich_line_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: None)
    assert bomsourcing.enrich_line(tmp_path, GROUP, "NOPE")["found"] is False
    assert GROUP not in bomsourcing.read(tmp_path)                  # nothing persisted


# ── promote an alternate to primary (swap, not overwrite) ─────────────────────
def test_promote_swaps_primary_and_demotes_old(tmp_path, monkeypatch):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AAA", "manufacturer": "Acme", "lcsc": "C1"})
    bomsourcing.set_alternates(tmp_path, GROUP, [{"mpn": "BBB", "lcsc": "C2", "reason": "cheaper"}])
    info = PartInfo(mpn="BBB", manufacturer="Beta", package="SOT-23", source="DigiKey",
                    offers=[Offer("DigiKey", dpn="D2", stock=10, price_breaks=[PriceBreak(1, 0.2)])])
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: info)

    res = bomsourcing.promote(tmp_path, GROUP, "BBB", "C2")
    assert res["promoted"] and res["resolved_mpn"] == "BBB"
    line = bomsourcing.read(tmp_path)[GROUP]
    assert line["mpn"] == "BBB" and line["lcsc"] == "C2"          # new primary
    assert line["manufacturer"] == "Beta"                        # replaced, not merged (no stale Acme)
    alt = {a["mpn"]: a for a in line["alternates"]}
    assert "AAA" in alt and "BBB" not in alt                      # old primary demoted, promoted removed
    assert alt["AAA"]["lcsc"] == "C1" and alt["AAA"]["reason"] == "was primary"


def test_promote_clears_stale_part_fields(tmp_path, monkeypatch):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AAA", "lcsc": "C1", "eccn": "EAR99"})
    info = PartInfo(mpn="BBB", manufacturer="Beta", source="DigiKey", offers=[Offer("DigiKey", dpn="D2")])
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: info)
    bomsourcing.promote(tmp_path, GROUP, "BBB")                   # new part has no LCSC
    line = bomsourcing.read(tmp_path)[GROUP]
    assert line["mpn"] == "BBB"
    assert "lcsc" not in line and "eccn" not in line             # old part's LCSC#/ECCN don't linger


def test_promote_preserves_policy_and_other_alternates(tmp_path, monkeypatch):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AAA", "do_not_substitute": True})
    bomsourcing.set_alternates(tmp_path, GROUP, [{"mpn": "BBB"}, {"mpn": "CCC"}])
    info = PartInfo(mpn="BBB", source="DigiKey", offers=[Offer("DigiKey", dpn="D2")])
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: info)
    bomsourcing.promote(tmp_path, GROUP, "BBB")
    line = bomsourcing.read(tmp_path)[GROUP]
    assert line.get("do_not_substitute") is True                 # line policy survives a part change
    assert [a["mpn"] for a in line["alternates"]] == ["AAA", "CCC"]   # AAA demoted-in front, CCC kept, BBB out


def test_promote_not_found_leaves_line_unchanged(tmp_path, monkeypatch):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AAA"})
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: None)
    monkeypatch.setattr("kicad_parts.sourcing.lcsc.resolve", lambda pn, **kw: None)
    res = bomsourcing.promote(tmp_path, GROUP, "NOPE")
    assert res["promoted"] is False
    assert bomsourcing.read(tmp_path)[GROUP]["mpn"] == "AAA"      # unchanged


# ── BOM-wide preferred supplier (reorder where possible, else swap) ───────────
def test_apply_supplier_reorders_when_primary_carried(tmp_path, monkeypatch):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AAA"})
    info = PartInfo(mpn="AAA", source="DigiKey",
                    offers=[Offer("DigiKey", dpn="D1"), Offer("Mouser", dpn="M1")])
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: info)
    res = bomsourcing.apply_supplier(tmp_path, GROUP, "mouser")
    assert res["action"] == "reorder" and res["supplier"] == "Mouser"
    line = bomsourcing.read(tmp_path)[GROUP]
    assert line["preferred_supplier"] == "Mouser" and line["mpn"] == "AAA"    # part unchanged


def test_apply_supplier_swaps_to_alt_when_primary_not_carried(tmp_path, monkeypatch):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AAA"})
    bomsourcing.set_alternates(tmp_path, GROUP, [{"mpn": "BBB"}])
    catalog = {"AAA": PartInfo(mpn="AAA", source="DigiKey", offers=[Offer("DigiKey", dpn="D1")]),
               "BBB": PartInfo(mpn="BBB", source="Mouser", offers=[Offer("Mouser", dpn="M2")])}
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: catalog.get(mpn))
    res = bomsourcing.apply_supplier(tmp_path, GROUP, "mouser")
    assert res["action"] == "promote" and res["mpn"] == "BBB"
    line = bomsourcing.read(tmp_path)[GROUP]
    assert line["mpn"] == "BBB" and line["preferred_supplier"] == "Mouser"
    assert "AAA" in [a["mpn"] for a in line["alternates"]]        # old primary demoted


def test_apply_supplier_none_when_unavailable(tmp_path, monkeypatch):
    bomsourcing.set_line(tmp_path, GROUP, {"mpn": "AAA"})
    monkeypatch.setattr("kicad_parts.sourcing.enrich",
                        lambda mpn: PartInfo(mpn=mpn, source="DigiKey", offers=[Offer("DigiKey")]))
    res = bomsourcing.apply_supplier(tmp_path, GROUP, "lcsc")     # no LCSC# anywhere
    assert res["action"] == "none"
    assert "preferred_supplier" not in bomsourcing.read(tmp_path)[GROUP]


def test_attach_cost_uses_preferred_supplier_price(monkeypatch):
    info = PartInfo(mpn="P", source="DigiKey", offers=[
        Offer("DigiKey", price_breaks=[PriceBreak(1, 0.50)]),
        Offer("Mouser", price_breaks=[PriceBreak(1, 0.30)])])
    monkeypatch.setattr("kicad_parts.sourcing.engine.peek", lambda mpn, **kw: info)
    rows = [{"group": "a", "qty": 2, "sourcing": {"mpn": "P", "preferred_supplier": "Mouser"}}]
    totals = bomsourcing.attach_cost(rows)
    assert rows[0]["cost"]["unit_1"] == 0.30 and rows[0]["cost"]["distributor"] == "Mouser"
    assert totals["total_1"] == 0.60                             # 2 × Mouser's 0.30, not DigiKey's 0.50


def test_attach_cost_lcsc_preferred_uses_lcsc_price(monkeypatch):
    monkeypatch.setattr("kicad_parts.cockpit.bomsourcing._lcsc_offer",
                        lambda c: Offer("LCSC", price_breaks=[PriceBreak(1, 0.09), PriceBreak(100, 0.04)]))
    rows = [{"group": "a", "qty": 10, "lcsc": "C1",
             "sourcing": {"mpn": "P", "lcsc": "C1", "preferred_supplier": "LCSC"}}]
    totals = bomsourcing.attach_cost(rows)
    assert rows[0]["cost"]["distributor"] == "LCSC" and rows[0]["cost"]["unit_1"] == 0.09
    assert totals["total_1"] == 0.9 and totals["total_100"] == 0.4


# ── enrich from an LCSC part number (resolve MPN first) ───────────────────────
LCSC_DATA = {"mpn": "AP2112K-3.3TRG1", "manufacturer": "DIODES", "package": "SOT-25-5",
             "lcsc": "C51118",
             "offer": {"distributor": "LCSC", "dpn": "C51118", "url": "http://lcsc/x",
                       "stock": 2978, "moq": 1, "price_breaks": [{"qty": 1, "price": 0.2377}]}}


def test_enrich_line_resolves_mpn_from_lcsc(tmp_path, monkeypatch):
    info = PartInfo(mpn="AP2112K-3.3TRG1", manufacturer="Diodes Incorporated", package="SOT-25",
                    source="DigiKey",
                    offers=[Offer("DigiKey", dpn="DK1", stock=54414, price_breaks=[PriceBreak(1, 0.25)])])
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: info)
    monkeypatch.setattr("kicad_parts.sourcing.lcsc.resolve", lambda pn, **kw: LCSC_DATA)

    res = bomsourcing.enrich_line(tmp_path, GROUP, "", "C51118")    # no MPN — resolve from LCSC
    assert res["found"] and res["resolved_mpn"] == "AP2112K-3.3TRG1"
    assert res["line"]["mpn"] == "AP2112K-3.3TRG1" and res["line"]["lcsc"] == "C51118"
    assert res["line"]["lcsc_url"] == "http://lcsc/x"               # fab deep-link persisted
    assert [o["distributor"] for o in res["offers"]] == ["DigiKey", "LCSC"]   # prototype + fab


def test_enrich_line_fab_only_when_distributors_miss(tmp_path, monkeypatch):
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: None)      # DigiKey/Mouser miss
    monkeypatch.setattr("kicad_parts.sourcing.lcsc.resolve", lambda pn, **kw: LCSC_DATA)
    res = bomsourcing.enrich_line(tmp_path, GROUP, "", "C51118")
    assert res["found"] and res["line"]["mpn"] == "AP2112K-3.3TRG1"
    assert res["line"]["manufacturer"] == "DIODES"                  # fallback from LCSC
    assert [o["distributor"] for o in res["offers"]] == ["LCSC"]


def test_enrich_line_lcsc_miss_is_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr("kicad_parts.sourcing.lcsc.resolve", lambda pn, **kw: None)
    res = bomsourcing.enrich_line(tmp_path, GROUP, "", "C999")
    assert res["found"] is False and "reason" in res
    assert GROUP not in bomsourcing.read(tmp_path)


# ── preview (alternate comparison) — live, never persisted ────────────────────
def test_preview_returns_offers_without_persisting(tmp_path, monkeypatch):
    info = PartInfo(mpn="ALT1", manufacturer="Acme", lifecycle="Active", package="SOT-23",
                    source="DigiKey",
                    offers=[Offer("DigiKey", dpn="D1", stock=1000, price_breaks=[PriceBreak(1, 0.10)])])
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: info)
    res = bomsourcing.preview("ALT1")
    assert res["found"] and res["part"]["lifecycle"] == "Active" and res["part"]["package"] == "SOT-23"
    assert res["offers"][0]["distributor"] == "DigiKey" and res["offers"][0]["stock"] == 1000
    assert bomsourcing.read(tmp_path) == {}                 # comparison never writes the overlay


def test_preview_resolves_lcsc_and_reports_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: None)
    monkeypatch.setattr("kicad_parts.sourcing.lcsc.resolve", lambda pn, **kw: None)
    assert bomsourcing.preview("", "C999")["found"] is False
    assert bomsourcing.preview("DEAD-MPN")["found"] is False
