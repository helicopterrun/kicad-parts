"""Focused tests for cockpit board/product creation helpers."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from kicad_parts.cockpit.registry import BoardRegistry  # noqa: E402
from kicad_parts.cockpit.routers.boards import add_board_to_product  # noqa: E402
from kicad_parts.cockpit.boardstate import BoardStatePool  # noqa: E402


def write_product(root: Path, boards: list[str]) -> None:
    for board in boards:
        board_dir = root / "hardware" / board
        board_dir.mkdir(parents=True)
        (board_dir / f"{board}.kicad_sch").write_text("(kicad_sch (version 20250114))\n", encoding="utf-8")
    text = '[product]\nname = "demo-product"\n\n'
    for board in boards:
        text += (
            '[[boards]]\n'
            f'name = "{board}"\n'
            f'root_sch = "hardware/{board}/{board}.kicad_sch"\n\n'
        )
    (root / "kicad-bench.toml").write_text(text, encoding="utf-8")


def test_add_board_to_product_appends_config_and_tree(tmp_path, monkeypatch):
    root = tmp_path / "demo-product"
    root.mkdir()
    write_product(root, ["main-board"])
    monkeypatch.setenv("KICAD_COCKPIT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    reg = BoardRegistry()
    bid = reg.entries()[0].id
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(registry=reg)))

    result = add_board_to_product(bid, request, {"board": "aux-board", "template": None})

    assert result["board"] == "aux-board"
    assert (root / "hardware" / "aux-board" / "README.md").is_file()
    assert (root / "hardware" / "aux-board" / "lib" / ".gitkeep").is_file()
    text = (root / "kicad-bench.toml").read_text(encoding="utf-8")
    assert 'name         = "aux-board"' in text
    assert 'root_sch     = "hardware/aux-board/aux-board.kicad_sch"' in text
    assert result["active"] == "demo-product-aux-board"


def test_registry_exposes_product_boards_individually(tmp_path, monkeypatch):
    root = tmp_path / "demo-product"
    root.mkdir()
    write_product(root, ["main-board", "aux-board"])
    monkeypatch.setenv("KICAD_COCKPIT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    reg = BoardRegistry()
    entries = reg.entries()

    assert [e.id for e in entries] == ["demo-product-aux-board", "demo-product-main-board"]
    assert {e.product for e in entries} == {"demo-product"}
    assert {e.board for e in entries} == {"main-board", "aux-board"}
    assert len({e.product_key for e in entries}) == 1

    reg.set_active("demo-product-main-board")
    assert reg.active_id() == "demo-product-main-board"


def test_board_state_pool_activates_selected_board(tmp_path, monkeypatch):
    root = tmp_path / "demo-product"
    root.mkdir()
    write_product(root, ["main-board", "aux-board"])
    monkeypatch.setenv("KICAD_COCKPIT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    reg = BoardRegistry()
    entry = next(e for e in reg.entries() if e.board == "aux-board")
    state = BoardStatePool(reg).get(entry)

    assert state.cfg.root_sch == root / "hardware" / "aux-board" / "aux-board.kicad_sch"
