"""Round-trip + edit tests for kicad_parts.symmodel.

Sandboxed: KICAD_PARTS_ROOT points at a temp copy of the real House library, so nothing
here ever mutates the working library. kicad-cli SVG preview is stubbed out (the round-trip
correctness is what we assert; rendering is verified manually / in integration).
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from kicad_parts import symmodel as M
from kicad_parts.core import sexpr

REAL_HOUSE = Path(__file__).resolve().parents[1] / "house-lib" / "House.kicad_sym"


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    lib = tmp_path / "house-lib"
    lib.mkdir()
    shutil.copy2(REAL_HOUSE, lib / "House.kicad_sym")
    monkeypatch.setenv("KICAD_PARTS_ROOT", str(tmp_path))
    # keep tests hermetic + fast: don't shell out to kicad-cli for the preview
    monkeypatch.setattr(M.preview, "export_sym_svg",
                        lambda lib_id: (_ for _ in ()).throw(RuntimeError("stubbed")))
    return tmp_path


def _names():
    text = REAL_HOUSE.read_text(encoding="utf-8")
    return [M._name(M.parse(b)) for b in sexpr.top_level_symbol_blocks(text)]


# ── pure parse/emit (no sandbox needed) ────────────────────────────────────────────
def test_emit_idempotent_and_quote_preserving():
    text = REAL_HOUSE.read_text(encoding="utf-8")
    for b in sexpr.top_level_symbol_blocks(text):
        t0 = M.parse(b)
        e1 = M.emit_sexpr(t0)
        e2 = M.emit_sexpr(M.parse(e1))
        assert e1 == e2, f"{M._name(t0)} not idempotent"


def test_quoted_atom_stays_quoted():
    text = REAL_HOUSE.read_text(encoding="utf-8")
    block = next(b for b in sexpr.top_level_symbol_blocks(text)
                 if M._name(M.parse(b)) == "MMBT3904")
    t = M.parse(M.emit_sexpr(M.parse(block)))
    ref = next(p for p in M._kids(t, "property") if p[1] == "Reference")
    assert isinstance(ref[2], M._Q) and ref[2] == "Q"


# ── load / save round-trip ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", ["MMBT3904", "STM32F072C8T6", "SN75LVDS83BDGG", "TPS65150PWP"])
def test_noop_save_preserves_model(sandbox, name):
    before = M.load_model(f"House:{name}")
    assert before["editable"] is True
    res = M.save_model(before)
    after = M.load_model(f"House:{name}")
    # properties + pins + graphics identical after a no-op edit
    assert before["properties"] == after["properties"]
    for ub, ua in zip(before["units"], after["units"]):
        assert ub["pins"] == ua["pins"]
        assert ub["graphics"] == ua["graphics"]
    # a no-op introduces no NEW gate errors beyond what the symbol already had
    base = M._gate(name)  # run against the freshly-saved lib == same content
    assert set(res["warnings"]) == set(base)


def test_noop_save_keeps_symbol_count(sandbox):
    from kicad_parts.core import paths
    n0 = len(sexpr.top_level_symbol_blocks(paths.house_sym().read_text(encoding="utf-8")))
    for nm in _names():
        if M.load_model(f"House:{nm}").get("editable"):
            M.save_model(M.load_model(f"House:{nm}"))
    n1 = len(sexpr.top_level_symbol_blocks(paths.house_sym().read_text(encoding="utf-8")))
    assert n0 == n1


def test_move_pin(sandbox):
    m = M.load_model("House:MMBT3904")
    pin = m["units"][0]["pins"][0]
    pin["x"], pin["y"] = -5.08, 2.54
    M.save_model(m)
    again = M.load_model("House:MMBT3904")
    moved = next(p for p in again["units"][0]["pins"] if p["number"] == pin["number"])
    assert (moved["x"], moved["y"]) == (-5.08, 2.54)


def test_add_then_delete_pin(sandbox):
    m = M.load_model("House:MMBT3904")
    n0 = len(m["units"][0]["pins"])
    m["units"][0]["pins"].append({
        "kind": "pin", "etype": "passive", "style": "line",
        "x": 7.62, "y": 0, "rot": 180, "length": 2.54, "name": "TESTPIN", "number": "99",
    })
    M.save_model(m)
    m2 = M.load_model("House:MMBT3904")
    assert len(m2["units"][0]["pins"]) == n0 + 1
    assert any(p["number"] == "99" and p["name"] == "TESTPIN" for p in m2["units"][0]["pins"])
    # now delete it (drop from payload) and save
    m2["units"][0]["pins"] = [p for p in m2["units"][0]["pins"] if p["number"] != "99"]
    M.save_model(m2)
    m3 = M.load_model("House:MMBT3904")
    assert len(m3["units"][0]["pins"]) == n0
    assert not any(p["number"] == "99" for p in m3["units"][0]["pins"])


def test_add_rectangle(sandbox):
    m = M.load_model("House:MMBT3904")
    n0 = len(m["units"][0]["graphics"])
    m["units"][0]["graphics"].append({
        "kind": "rectangle", "start": [-2.54, 2.54], "end": [2.54, -2.54],
        "stroke_width": 0.254, "fill": "none",
    })
    M.save_model(m)
    again = M.load_model("House:MMBT3904")
    rects = [g for g in again["units"][0]["graphics"] if g["kind"] == "rectangle"]
    assert len(again["units"][0]["graphics"]) == n0 + 1
    assert any(r["start"] == [-2.54, 2.54] and r["end"] == [2.54, -2.54] for r in rects)


def test_all_graphic_kinds_roundtrip(sandbox):
    m = M.load_model("House:MMBT3904")
    m["units"][0]["graphics"] += [
        {"kind": "circle", "center": [0, 0], "radius": 2.54, "stroke_width": 0.254, "fill": "none"},
        {"kind": "arc", "start": [-2.54, 0], "mid": [0, 2.54], "end": [2.54, 0],
         "stroke_width": 0.254, "fill": "none"},
        {"kind": "polyline", "pts": [[-2.54, 0], [0, 2.54], [2.54, 0]],
         "stroke_width": 0.254, "fill": "none"},
        {"kind": "text", "text": "NOTE", "x": 0, "y": -3.81, "rot": 0,
         "text_size": 1.27, "text_italic": False},
    ]
    M.save_model(m)
    again = M.load_model("House:MMBT3904")
    kinds = {g["kind"] for g in again["units"][0]["graphics"]}
    assert {"circle", "arc", "polyline", "text"} <= kinds
    # text nodes carry no stroke/fill (KiCad rejects them) but shapes do
    text = next(g for g in again["units"][0]["graphics"] if g["kind"] == "text")
    assert "stroke_width" not in text and "fill" not in text
    circ = next(g for g in again["units"][0]["graphics"] if g["kind"] == "circle")
    assert "stroke_width" in circ and "fill" in circ


def test_edit_property_value(sandbox):
    m = M.load_model("House:MMBT3904")
    val = next(p for p in m["properties"] if p["key"] == "Value")
    val["value"] = "MMBT3904-EDITED"
    M.save_model(m)
    again = M.load_model("House:MMBT3904")
    assert next(p for p in again["properties"] if p["key"] == "Value")["value"] == "MMBT3904-EDITED"


def test_snapshot_written(sandbox):
    M.save_model(M.load_model("House:MMBT3904"))
    hist = sandbox / "house-lib" / ".history"
    assert hist.exists() and list(hist.glob("House.*.kicad_sym"))


def test_stale_mtime_rejected(sandbox):
    from kicad_parts.core import paths
    m = M.load_model("House:MMBT3904")
    m["base_mtime"] = (m["base_mtime"] or 0) - 100  # pretend the file moved on
    with pytest.raises(ValueError, match="changed on disk"):
        M.save_model(m)


def test_rename_rejected(sandbox):
    m = M.load_model("House:MMBT3904")
    m["name"] = "RENAMED"
    with pytest.raises(ValueError, match="renaming"):
        M.save_model(m)


def test_stock_symbol_read_only(sandbox):
    m = M.load_model("Device:R")
    assert m["editable"] is False
    with pytest.raises(ValueError, match="only House symbols are editable"):
        M.save_model({"name": "R", "lib_id": "Device:R", "properties": [], "units": []})
