"""Tests for library-level git sync endpoints."""
from __future__ import annotations

import subprocess

import pytest

pytest.importorskip("fastapi")

from kicad_parts.cockpit.routers import library  # noqa: E402


def _repo(path):
    def git(*args):
        return subprocess.run(["git", *args], cwd=path, capture_output=True, text=True)

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "Test")
    return git


def test_library_git_endpoints_use_parts_root(tmp_path, monkeypatch):
    git = _repo(tmp_path)
    (tmp_path / "catalog.csv").write_text("id,stage\n", encoding="utf-8")
    (tmp_path / "house-lib").mkdir()
    (tmp_path / "house-lib" / "House.kicad_sym").write_text("(kicad_symbol_lib)\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "init")
    monkeypatch.setenv("KICAD_PARTS_ROOT", str(tmp_path))

    (tmp_path / "catalog.csv").write_text("id,stage\npart-1,wishlist\n", encoding="utf-8")

    status = library.git_status()
    assert status["is_repo"] is True
    assert status["dirty_count"] == 1
    assert status["changed"] == [{"code": "M", "path": "catalog.csv"}]

    result = library.git_commit({"message": "library: update catalog"})
    assert result["committed"] is True
    assert result["dirty_count"] == 0
    assert result["subject"] == "library: update catalog"


def test_library_git_status_non_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_PARTS_ROOT", str(tmp_path))

    assert library.git_status() == {"is_repo": False}
