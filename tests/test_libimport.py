"""Tests for importing external KiCad libraries into the local house library area."""
from __future__ import annotations

from kicad_parts import index, libimport, preview


def test_import_library_indexes_symbols_and_footprints(tmp_path, monkeypatch):
    src = tmp_path / "vendor-lib"
    src.mkdir()
    (src / "Widgets.kicad_sym").write_text(
        '(kicad_symbol_lib\n'
        '\t(version 20251024)\n'
        '\t(generator "test")\n'
        '\t(symbol "Widget"\n'
        '\t\t(property "Reference" "U" (at 0 0 0))\n'
        '\t\t(property "Value" "Widget" (at 0 0 0))\n'
        '\t\t(property "Description" "Imported widget" (at 0 0 0))\n'
        '\t)\n'
        ')\n', encoding="utf-8")
    pretty = src / "Widgets.pretty"
    pretty.mkdir()
    (pretty / "Widget.kicad_mod").write_text('(footprint "Widget")\n', encoding="utf-8")

    root = tmp_path / "parts-root"
    monkeypatch.setenv("KICAD_PARTS_ROOT", str(root))
    monkeypatch.setattr("kicad_parts.core.paths.stock_symbols_dir", lambda: None)
    monkeypatch.setattr("kicad_bench.core.footprints.system_footprint_dir", lambda: None)

    result = libimport.import_library(str(src), "vendor")

    assert result["name"] == "vendor"
    assert result["symbols"][0]["name"] == "vendor-Widgets"
    assert result["footprints"][0]["name"] == "vendor-Widgets"
    records = index.build()
    assert [r.lib_id for r in records] == ["vendor-Widgets:Widget"]
    sym_path, sym_name = preview.resolve_symbol("vendor-Widgets:Widget")
    fp_path, fp_name = preview.resolve_footprint("vendor-Widgets:Widget")
    assert sym_path.name == "vendor-Widgets.kicad_sym" and sym_name == "Widget"
    assert fp_path.name == "vendor-Widgets.pretty" and fp_name == "Widget"
