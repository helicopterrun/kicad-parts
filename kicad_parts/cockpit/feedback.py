"""feedback - local cockpit bug/feature inbox.

Reports are intentionally stored as markdown in the kicad-parts root so the cockpit stays
offline-friendly and the operator can triage them into GitHub issues later.
"""
from __future__ import annotations

import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from ..core import fsutil, paths

_LOCK = threading.RLock()
_VALID_KINDS = {"bug", "feature"}
_WS_RE = re.compile(r"\s+")


def inbox_path() -> Path:
    return paths.parts_root() / ".cockpit-feedback.md"


def _clean(value: object, *, limit: int) -> str:
    text = _WS_RE.sub(" ", str(value or "").replace("\x00", "")).strip()
    return text[:limit].rstrip()


def _block(value: object, *, limit: int) -> str:
    text = str(value or "").replace("\x00", "").strip()
    text = text[:limit].rstrip()
    if not text:
        return "_No details provided._"
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines())


def create_report(body: dict | None) -> dict:
    data = body or {}
    kind = _clean(data.get("kind"), limit=24).lower()
    if kind not in _VALID_KINDS:
        raise ValueError("kind must be 'bug' or 'feature'")

    title = _clean(data.get("title"), limit=160)
    if not title:
        raise ValueError("title is required")

    details = _block(data.get("details"), limit=4000)
    context = _clean(data.get("context"), limit=240)
    board = _clean(data.get("board"), limit=120)
    tab = _clean(data.get("tab"), limit=80)
    url = _clean(data.get("url"), limit=240)
    user_agent = _clean(data.get("user_agent"), limit=240)

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    lines = [
        f"- [ ] [{kind}] {title}",
        f"  - reported: {stamp}",
    ]
    if board:
        lines.append(f"  - board: {board}")
    if tab:
        lines.append(f"  - view: {tab}")
    if context:
        lines.append(f"  - context: {context}")
    if url:
        lines.append(f"  - url: {url}")
    if user_agent:
        lines.append(f"  - user-agent: {user_agent}")
    lines.extend(["  - details:", *[f"    {line}" for line in details.splitlines()]])

    p = inbox_path()
    with _LOCK:
        if p.is_file():
            existing = p.read_text(encoding="utf-8")
        else:
            existing = "# Cockpit feedback\n\n"
        if existing and not existing.endswith("\n"):
            existing += "\n"
        fsutil.atomic_write_text(p, existing + "\n".join(lines) + "\n")
    return {"ok": True, "path": str(p), "report": {"kind": kind, "title": title}}
