"""Focused tests for cockpit board/product creation helpers."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from kicad_parts.cockpit.registry import BoardRegistry  # noqa: E402
from kicad_parts.cockpit.routers.boards import add_board_to_product  # noqa: E402


def test_add_board_to_product_appends_config_and_tree(tmp_path, monkeypatch):
    root = tmp_path / "demo-product"
    root.mkdir()
    (root / "hardware" / "main-board").mkdir(parents=True)
    (root / "kicad-bench.toml").write_text(
        '[product]\nname = "demo-product"\n\n'
        '[[boards]]\n'
        'name = "main-board"\n'
        'root_sch = "hardware/main-board/main-board.kicad_sch"\n'
    )
    monkeypatch.setenv("KICAD_COCKPIT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    reg = BoardRegistry()
    bid = reg.entries()[0].id
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(registry=reg)))

    result = add_board_to_product(bid, request, {"board": "aux-board", "template": None})

    assert result["board"] == "aux-board"
    assert (root / "hardware" / "aux-board" / "README.md").is_file()
    assert (root / "hardware" / "aux-board" / "lib" / ".gitkeep").is_file()
    text = (root / "kicad-bench.toml").read_text()
    assert 'name         = "aux-board"' in text
    assert 'root_sch     = "hardware/aux-board/aux-board.kicad_sch"' in text
