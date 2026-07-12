"""Tests for keyword part search (kicad_parts.sourcing.search) — finding alternates.

Offline: digikey.search + config.have_digikey are monkeypatched; the cache is sandboxed.
"""
from __future__ import annotations

import pytest

from kicad_parts.sourcing import cache, search as searchmod
from kicad_parts.sourcing.engine import SourcingError
from kicad_parts.sourcing.model import Offer, PartInfo, PriceBreak


def _pi(mpn, life="Active", stock=100, price=0.1, pkg="0402 (1005 Metric)"):
    return PartInfo(mpn=mpn, manufacturer="Acme", package=pkg, lifecycle=life,
                    offers=[Offer("DigiKey", dpn=mpn + "-ND", stock=stock,
                                  price_breaks=[PriceBreak(1, price)])])


_FACETS = [{"parameter_id": 2049, "name": "Capacitance", "category_id": 60,
            "values": [{"id": "10 µF", "name": "10 µF", "count": 511}]}]


def test_search_ranks_dedupes_and_returns_facets(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr("kicad_parts.sourcing.config.have_digikey", lambda: True)
    monkeypatch.setattr("kicad_parts.sourcing.config.have_mouser", lambda: False)
    monkeypatch.setattr("kicad_parts.sourcing.digikey.search", lambda q, limit=12, **kw: ([
        _pi("OBS1", life="Obsolete", stock=0),
        _pi("ACT-HI", life="Active", stock=5000),
        _pi("ACT-LO", life="Active", stock=10),
        _pi("ACT-HI", life="Active", stock=5000),        # duplicate MPN
    ], _FACETS))
    res = searchmod.search("10uF 0402")
    # active + most-stock first, obsolete last, duplicate dropped
    assert [c["mpn"] for c in res["candidates"]] == ["ACT-HI", "ACT-LO", "OBS1"]
    assert res["candidates"][0]["stock"] == 5000 and res["candidates"][0]["price_1"] == 0.1
    assert res["facets"] == _FACETS          # parametric refine options surfaced
    assert res["applied"] == []              # nothing auto-applied without match_mpn


def test_auto_filters_matches_defining_params_only():
    facets = [
        {"parameter_id": 2049, "name": "Capacitance", "category_id": 60,
         "values": [{"id": "10 µF", "name": "10 µF", "count": 5}, {"id": "0.1 µF", "name": "0.1 µF", "count": 3}]},
        {"parameter_id": 3, "name": "Tolerance", "category_id": 60,
         "values": [{"id": "1340", "name": "±10%", "count": 9}]},
        {"parameter_id": 99, "name": "Mounting Type", "category_id": 60,   # not defining → skipped
         "values": [{"id": "smd", "name": "Surface Mount", "count": 1}]},
    ]
    params = {"Capacitance": "10 µF", "Tolerance": "±10%", "Mounting Type": "Surface Mount"}
    got = searchmod._auto_filters(params, facets)
    assert [(a["parameter_id"], a["value_id"]) for a in got] == [(2049, "10 µF"), (3, "1340")]


def test_search_auto_applies_part_specs(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr("kicad_parts.sourcing.config.have_digikey", lambda: True)
    facets = [{"parameter_id": 2049, "name": "Capacitance", "category_id": 60,
               "values": [{"id": "10 µF", "name": "10 µF", "count": 5}]}]
    calls = []
    def fake_dk(q, limit=12, *, category_id=None, param_filters=None):
        calls.append(param_filters)
        return ([_pi("NARROWED")] if param_filters else [_pi("BROAD")]), facets
    monkeypatch.setattr("kicad_parts.sourcing.digikey.search", fake_dk)
    monkeypatch.setattr("kicad_parts.sourcing.search.enrich",
                        lambda mpn: PartInfo(mpn=mpn, parameters={"Capacitance": "10 µF"}))
    res = searchmod.search("cap", match_mpn="SOMEMPN")
    assert [c["mpn"] for c in res["candidates"]] == ["NARROWED"]        # the auto-refined set
    assert [(a["parameter_id"], a["value_id"]) for a in res["applied"]] == [(2049, "10 µF")]
    assert len(calls) == 2                                              # keyword + refined search


def test_search_passes_filters_to_digikey(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr("kicad_parts.sourcing.config.have_digikey", lambda: True)
    seen = {}
    def fake(q, limit=12, *, category_id=None, param_filters=None):
        seen["cat"], seen["pf"] = category_id, param_filters
        return [_pi("X")], []
    monkeypatch.setattr("kicad_parts.sourcing.digikey.search", fake)
    searchmod.search("cap", category_id=60, param_filters=[(2049, "10 µF")])
    assert seen == {"cat": 60, "pf": [(2049, "10 µF")]}


def test_search_merges_mouser_on_keyword(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr("kicad_parts.sourcing.config.have_digikey", lambda: True)
    monkeypatch.setattr("kicad_parts.sourcing.config.have_mouser", lambda: True)
    monkeypatch.setattr("kicad_parts.sourcing.digikey.search",
                        lambda q, limit=12, **kw: ([_pi("DK1"), _pi("SHARED")], []))
    monkeypatch.setattr("kicad_parts.sourcing.mouser.search",
                        lambda q, limit=12: [_pi("SHARED"), _pi("MO1")])
    mpns = [c["mpn"] for c in searchmod.search("cap")["candidates"]]
    assert "DK1" in mpns and "MO1" in mpns and mpns.count("SHARED") == 1   # merged + deduped


def test_search_empty_query_is_empty():
    assert searchmod.search("   ") == {"candidates": [], "facets": [], "applied": []}


def test_search_requires_credentials(monkeypatch):
    monkeypatch.setattr("kicad_parts.sourcing.config.have_digikey", lambda: False)
    with pytest.raises(SourcingError):
        searchmod.search("10uF 0402")
