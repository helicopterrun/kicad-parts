"""Tests for value→parametric search (valuespec), the JLC-Basic oracle (jlcbasic), and the
value-refine path in search(). All offline — digikey.search is monkeypatched."""
from __future__ import annotations

import pytest

from kicad_parts.sourcing import jlcbasic, valuespec
from kicad_parts.sourcing.model import Offer, PartInfo, PriceBreak


# ── value parsing ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("value,kind,prim,volt,tol", [
    ("10uF/50V", "capacitor", 10e-6, 50.0, None),
    ("100nF", "capacitor", 100e-9, None, None),
    ("4.7uF 25V X5R", "capacitor", 4.7e-6, 25.0, None),
    ("4.7k 1%", "resistor", 4700.0, None, 1.0),
    ("1.0R", "resistor", 1.0, None, None),
    ("10k", "resistor", 10000.0, None, None),
    ("1M", "resistor", 1e6, None, None),       # mega, not milli
    ("4k7", "resistor", 4700.0, None, None),   # RKM
    ("22uH", "inductor", 22e-6, None, None),
])
def test_parse_value(value, kind, prim, volt, tol):
    spec = valuespec.parse_value(value, kind)
    assert spec["primary"] == pytest.approx(prim)
    assert spec["voltage"] == volt and spec["tolerance"] == tol


def test_parse_value_rejects_non_rcl():
    assert valuespec.parse_value("USBLC6-2SC6", "ic") is None      # unknown kind
    assert valuespec.parse_value("DNP", "resistor") is None        # unparseable magnitude


def test_facet_number_parses_digikey_strings():
    assert valuespec._facet_number("10 µF") == pytest.approx(10e-6)
    assert valuespec._facet_number("4.7 kOhms") == pytest.approx(4700)
    assert valuespec._facet_number("50V") == pytest.approx(50)
    assert valuespec._facet_number("±1%") == pytest.approx(1)


def test_value_filters_matches_capacitance_and_voltage_numerically():
    facets = [
        {"parameter_id": 2049, "name": "Capacitance", "category_id": 3,
         "values": [{"id": "u10", "name": "10 µF"}, {"id": "u1", "name": "1 µF"}]},
        {"parameter_id": 2079, "name": "Voltage - Rated", "category_id": 3,
         "values": [{"id": "v50", "name": "50V"}, {"id": "v16", "name": "16V"}]},
        {"parameter_id": 3, "name": "Tolerance", "category_id": 3,
         "values": [{"id": "t10", "name": "±10%"}]},
    ]
    got = valuespec.value_filters("10uF/50V", "capacitor", facets)
    assert [(f["parameter_id"], f["value_id"]) for f in got] == [(2049, "u10"), (2079, "v50")]
    # no tolerance in the value → no tolerance filter emitted


# ── JLC-Basic oracle ──────────────────────────────────────────────────────────
def test_jlcbasic_lookup_by_mpn_and_lcsc(tmp_path, monkeypatch):
    csv = tmp_path / "basic.csv"
    csv.write_text("# generated\nmpn,manufacturer,package,value,function,min_qty_price,notes\n"
                   "0402B102K500NT,FH,0402,,Capacitors / MLCC,0.0006,LCSC:C1523\n", encoding="utf-8")
    monkeypatch.setenv("JLCPCB_BASIC_CSV", str(csv))
    monkeypatch.setattr(jlcbasic, "_cache", None)
    try:
        assert jlcbasic.is_basic("0402B102K500NT")
        assert jlcbasic.is_basic(lcsc="C1523") and jlcbasic.is_basic(lcsc="c1523")   # case-insensitive
        assert jlcbasic.lookup("0402B102K500NT")["lcsc"] == "C1523"
        assert not jlcbasic.is_basic("SOME-OTHER-MPN") and not jlcbasic.is_basic(lcsc="C9999")
        assert jlcbasic.available()
    finally:
        jlcbasic._cache = None      # don't leak the temp index into other tests


def test_basic_match_finds_part_by_value_and_package(tmp_path, monkeypatch):
    csv = tmp_path / "basic.csv"
    csv.write_text("mpn,manufacturer,package,value,function,min_qty_price,notes\n"
                   "0402B102K500NT,FH,0402,,Capacitors / MLCC,0.0006,LCSC:C1523\n"
                   "CL05B104KB,Samsung,0402,,Capacitors / MLCC,0.002,LCSC:C307331\n"
                   "0805W8F100KT5E,UNI,0805,,Resistors / Chip,0.003,LCSC:C25271\n", encoding="utf-8")
    monkeypatch.setenv("JLCPCB_BASIC_CSV", str(csv))
    monkeypatch.setattr(jlcbasic, "_cache", None)
    monkeypatch.setattr(jlcbasic, "_resolved", {})
    vals = {"C1523": "1nF", "C307331": "100nF", "C25271": "1Ω"}
    monkeypatch.setattr("kicad_parts.sourcing.lcsc.resolve",
                        lambda c, **k: ({"mpn": f"M-{c}", "value": vals[c.upper()], "lcsc": c.upper()}
                                        if c.upper() in vals else None))
    try:
        assert jlcbasic.basic_match("capacitor", "1nF", "0402")["lcsc"] == "C1523"
        assert jlcbasic.basic_match("capacitor", "100nF", "0402")["lcsc"] == "C307331"
        assert jlcbasic.basic_match("resistor", "1.0R", "0805")["lcsc"] == "C25271"   # 1.0R ≈ 1Ω
        assert jlcbasic.basic_match("capacitor", "47uF", "0402") is None     # value not stocked Basic
        assert jlcbasic.basic_match("capacitor", "1nF", "0805") is None      # right value, wrong package
        assert jlcbasic.basic_match("ic", "whatever", "SOT-23") is None      # non-passive
    finally:
        jlcbasic._cache = None
        jlcbasic._resolved = {}


def test_catalog_groups_by_category_and_sorts_by_value(tmp_path, monkeypatch):
    csv = tmp_path / "basic.csv"
    csv.write_text("mpn,manufacturer,package,value,function,min_qty_price,notes\n"
                   "R1,UR,0402,,Resistors / Chip,0.001,LCSC:C1\n"
                   "R2,UR,0402,,Resistors / Chip,0.001,LCSC:C2\n"
                   "C1,FH,0402,,Capacitors / MLCC,0.002,LCSC:C3\n"
                   "D1,X,SOD-123,,Diodes / Schottky,0.01,LCSC:C4\n", encoding="utf-8")
    monkeypatch.setenv("JLCPCB_BASIC_CSV", str(csv))
    monkeypatch.setattr(jlcbasic, "_cache", None)
    vals = {"C1": "10kΩ", "C2": "1kΩ", "C3": "100nF"}     # C4 diode has no magnitude value
    monkeypatch.setattr("kicad_parts.sourcing.lcsc.peek",
                        lambda c: {"value": vals[c.upper()]} if c.upper() in vals else None)
    try:
        cat = jlcbasic.catalog()
        assert cat["count"] == 4 and cat["valued"] == 3
        cats = [g["category"] for g in cat["groups"]]
        assert cats[0] == "Resistors" and "Capacitors" in cats and "Diodes" in cats  # curated order
        rgrp = next(g for g in cat["groups"] if g["category"] == "Resistors")
        assert [p["value"] for p in rgrp["parts"]] == ["1kΩ", "10kΩ"]                 # ascending by magnitude
        dgrp = next(g for g in cat["groups"] if g["category"] == "Diodes")
        assert dgrp["parts"][0]["value"] == "" and dgrp["parts"][0]["mpn"] == "D1"    # valueless → MPN shown
    finally:
        jlcbasic._cache = None


def test_jlcbasic_absent_degrades(tmp_path, monkeypatch):
    monkeypatch.setenv("JLCPCB_BASIC_CSV", str(tmp_path / "nope.csv"))
    monkeypatch.setattr(jlcbasic, "_cache", None)
    monkeypatch.setattr(jlcbasic, "_csv_path", lambda: None)     # pretend no list installed
    try:
        assert jlcbasic.lookup("anything") is None and not jlcbasic.available()
    finally:
        jlcbasic._cache = None


# ── search() value-refine integration (mocked DigiKey) ────────────────────────
def test_search_refines_from_value(monkeypatch):
    from kicad_parts.sourcing import search as smod
    from kicad_parts.sourcing import config, digikey
    monkeypatch.setattr(config, "have_digikey", lambda: True)
    monkeypatch.setattr(config, "have_mouser", lambda: False)
    monkeypatch.setattr(smod.jlcbasic, "is_basic", lambda *a, **k: False)
    monkeypatch.setattr(smod.cache, "get", lambda *a, **k: None)   # disable disk cache
    monkeypatch.setattr(smod.cache, "put", lambda *a, **k: None)

    facets = [{"parameter_id": 2049, "name": "Capacitance", "category_id": 3,
               "values": [{"id": "u10", "name": "10 µF"}, {"id": "u1", "name": "1 µF"}]},
              {"parameter_id": 2079, "name": "Voltage - Rated", "category_id": 3,
               "values": [{"id": "v50", "name": "50V"}, {"id": "v16", "name": "16V"}]}]
    cap = PartInfo(mpn="CL31B106KBHNNNE", manufacturer="Samsung",
                   offers=[Offer("DigiKey", dpn="1276-1", stock=50000, price_breaks=[PriceBreak(1, 0.10)])])
    calls = []

    def fake_search(keywords, limit=15, category_id=None, param_filters=None):
        calls.append(param_filters)
        return ([cap], facets)
    monkeypatch.setattr(digikey, "search", fake_search)

    res = smod.search("10uF 1210 capacitor", value="10uF/50V", kind="capacitor")
    labels = [a["label"] for a in res["applied"]]
    assert any("Capacitance" in l for l in labels) and any("Voltage" in l for l in labels)
    # the refined call carried the parsed (parameter_id, value_id) pairs
    assert (2049, "u10") in calls[-1] and (2079, "v50") in calls[-1]
    assert res["candidates"][0]["mpn"] == "CL31B106KBHNNNE"
