"""Tests for the cockpit git helper (kicad_parts.cockpit.gitinfo).

Each test builds a throwaway repo in tmp_path, so no network and no real board repo is
touched. Covers status/commit and guards the porcelain leading-space parse (the first
changed line must keep its leading '.').
"""
from __future__ import annotations

import subprocess

import pytest

from kicad_parts.cockpit import gitinfo


def _repo(path):
    def git(*a):
        return subprocess.run(["git", *a], cwd=path, capture_output=True, text=True)
    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "Test")
    return git


def _dirty_cockpit(path, git):
    """A committed repo with two tracked .cockpit files, then modified (working-tree dirty)."""
    (path / ".cockpit").mkdir()
    (path / ".cockpit" / "bom_sourcing.json").write_text("{}", encoding="utf-8")
    (path / ".cockpit" / "bom_alternates.json").write_text("{}", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "init")
    (path / ".cockpit" / "bom_sourcing.json").write_text('{"x": 1}', encoding="utf-8")
    (path / ".cockpit" / "bom_alternates.json").write_text('{"y": 2}', encoding="utf-8")


def test_status_reports_changed_paths_with_leading_dot(tmp_path):
    git = _repo(tmp_path)
    _dirty_cockpit(tmp_path, git)
    s = gitinfo.status(tmp_path)
    assert s["is_repo"] and s["dirty"] and s["dirty_count"] == 2
    paths = sorted(c["path"] for c in s["changed"])
    # both must keep the leading '.' — the first porcelain line's leading space is easy to eat
    assert paths == [".cockpit/bom_alternates.json", ".cockpit/bom_sourcing.json"]


def test_commit_stages_all_and_clears_dirty(tmp_path):
    git = _repo(tmp_path)
    _dirty_cockpit(tmp_path, git)
    r = gitinfo.commit(tmp_path, "cockpit: update sourcing, alternates")
    assert r["committed"] is True
    assert r["dirty_count"] == 0 and r["subject"] == "cockpit: update sourcing, alternates"


def test_commit_untracked_files_are_included(tmp_path):
    git = _repo(tmp_path)
    (tmp_path / "seed.txt").write_text("x", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "init")
    (tmp_path / ".cockpit").mkdir()
    (tmp_path / ".cockpit" / "new.json").write_text("{}", encoding="utf-8")   # brand-new untracked file
    assert gitinfo.status(tmp_path)["dirty_count"] == 1
    assert gitinfo.commit(tmp_path, "add new")["committed"] is True
    assert gitinfo.status(tmp_path)["dirty_count"] == 0


def test_commit_rejects_empty_message(tmp_path):
    git = _repo(tmp_path)
    _dirty_cockpit(tmp_path, git)
    r = gitinfo.commit(tmp_path, "   ")
    assert r["committed"] is False and r["error"] == "empty commit message"
    assert gitinfo.status(tmp_path)["dirty_count"] == 2      # nothing committed


def test_commit_nothing_to_commit_on_clean_tree(tmp_path):
    git = _repo(tmp_path)
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "init")
    r = gitinfo.commit(tmp_path, "noop")
    assert r["committed"] is False and r["error"] == "nothing to commit"


def test_commit_on_non_repo(tmp_path):
    r = gitinfo.commit(tmp_path, "msg")
    assert r == {"is_repo": False, "committed": False, "error": "not a git repo"}


def test_push_sends_ahead_commits_to_upstream(tmp_path):
    # bare "remote" + a working clone that tracks it
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(bare), str(work)], check=True)
    git = _repo(work)                      # (re)sets user; clone already has origin
    (work / "a.txt").write_text("x", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "init")
    git("push", "-q", "-u", "origin", "HEAD")
    # a new local commit → ahead by 1
    (work / "a.txt").write_text("y", encoding="utf-8")
    git("commit", "-qam", "change")
    assert gitinfo.status(work)["ahead"] == 1
    r = gitinfo.push(work)
    assert r["pushed"] is True and r["ahead"] == 0


def test_push_on_non_repo(tmp_path):
    r = gitinfo.push(tmp_path)
    assert r == {"is_repo": False, "pushed": False, "error": "not a git repo"}
