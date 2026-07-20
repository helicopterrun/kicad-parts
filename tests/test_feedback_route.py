"""Tests for cockpit feedback report routes."""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from kicad_parts.cockpit.routers import feedback  # noqa: E402


def test_feedback_router_registers_both_post_paths():
    paths = {
        r.path
        for r in feedback.router.routes
        if "POST" in getattr(r, "methods", set())
    }

    assert "/api/feedback" in paths
    assert "/api/feedback/" in paths


def test_create_feedback_writes_inbox(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_PARTS_ROOT", str(tmp_path))

    result = feedback.create_feedback({"kind": "bug", "title": "submit fails"})

    assert result["ok"] is True
    assert "- [ ] [bug] submit fails" in (tmp_path / ".cockpit-feedback.md").read_text()
