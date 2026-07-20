"""Cockpit API contracts: the mutation-token gate and the stage/release routes.

Pattern ported from kicad-bench PR #17. Each test builds a throwaway board repo in
tmp_path and points the registry at it via $KICAD_COCKPIT_WORKSPACE (plus a scratch
$XDG_CONFIG_HOME so the real ~/.config/kicad-bench/cockpit.json is never touched).
FastAPI/httpx stay optional dependencies.
"""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

TOKEN = "test-secret-token"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    repo = tmp_path / "fixture-board"
    repo.mkdir()
    (repo / "fixture-board.kicad_sch").write_text("(kicad_sch (version 20231120))")
    (repo / "kicad-bench.toml").write_text(
        '[project]\nroot = "."\n\n'
        '[[boards]]\nname = "fixture-board"\nroot_sch = "fixture-board.kicad_sch"\n'
    )
    monkeypatch.setenv("KICAD_COCKPIT_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("KICAD_PARTS_ROOT", str(tmp_path / "parts-root"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("KICAD_COCKPIT_TOKEN", TOKEN)
    from kicad_parts.cockpit.app import create_app
    return TestClient(create_app())


def _bid(client):
    items = client.get("/api/boards").json()["boards"]
    return next(e["id"] for e in items if e["title"] == "fixture-board")


def test_mutation_guard_blocks_writes_not_reads(client):
    bid = _bid(client)
    assert client.get(f"/api/board/{bid}/stage").status_code == 200      # reads open
    assert client.get("/api/auth/check").json() == {"required": True}
    body = {"label": "j", "command": ["true"]}
    assert client.post(f"/api/board/{bid}/stage/jobs", json=body).status_code == 403
    bad = {"X-Cockpit-Token": "wrong"}
    assert client.post(f"/api/board/{bid}/stage/jobs", json=body, headers=bad).status_code == 403
    assert client.delete(f"/api/board/{bid}/stage/jobs", headers=bad).status_code == 403
    assert client.post("/api/auth/check", headers={"X-Cockpit-Token": TOKEN}).json() == {"ok": True}


def test_stage_queue_lifecycle(client):
    bid = _bid(client)
    headers = {"X-Cockpit-Token": TOKEN}
    empty = client.get(f"/api/board/{bid}/stage").json()
    assert empty["jobs"] == [] and empty["running"] is False

    created = client.post(f"/api/board/{bid}/stage/jobs",
                          json={"label": "fixture job", "command": ["true"]}, headers=headers)
    assert created.status_code == 200
    assert created.json()["jobs"][0]["label"] == "fixture job"

    cleared = client.delete(f"/api/board/{bid}/stage/jobs", headers=headers).json()
    assert cleared["cleared"] == 1 and cleared["jobs"] == []


def test_feedback_report_appends_markdown(client):
    # feedback is exempt from the mutation guard — no token required
    created = client.post("/api/feedback", json={
        "kind": "feature",
        "title": "add issue inbox",
        "details": "Capture reports from the header.",
        "board": "fixture-board",
        "tab": "overview",
    })
    assert created.status_code == 200
    body = created.json()
    assert body["ok"] is True
    assert body["report"] == {"kind": "feature", "title": "add issue inbox"}

    from pathlib import Path
    text = Path(body["path"]).read_text()
    assert "# Cockpit feedback" in text
    assert "- [ ] [feature] add issue inbox" in text
    assert "  - board: fixture-board" in text
    assert "Capture reports from the header." in text

    # also works with a token (token is ignored for exempt paths)
    bug = client.post("/api/feedback", headers={"X-Cockpit-Token": TOKEN},
                      json={"kind": "bug", "title": "bad thing"})
    assert bug.status_code == 200
    assert bug.json()["report"]["kind"] == "bug"


def test_release_peek_none_then_running(client):
    bid = _bid(client)
    assert client.get(f"/api/board/{bid}/release").json() == {"status": "none"}
    assert client.post(f"/api/board/{bid}/release/check").status_code == 403  # gated
    started = client.post(f"/api/board/{bid}/release/check",
                          headers={"X-Cockpit-Token": TOKEN}).json()
    assert started == {"status": "running"}
    # the background check lands as ready or error (fixture board has no PCB) — poll briefly
    import time
    for _ in range(50):
        peek = client.get(f"/api/board/{bid}/release").json()
        if peek["status"] != "running":
            break
        time.sleep(0.1)
    assert peek["status"] in ("ready", "error")
