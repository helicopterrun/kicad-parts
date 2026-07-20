"""feedback - local cockpit bug/feature inbox.

Reports are intentionally stored as markdown in the kicad-parts root so the cockpit stays
offline-friendly and the operator can triage them into GitHub issues later.
"""
from __future__ import annotations

import re
import threading
from base64 import b64decode
from binascii import Error as B64Error
from datetime import datetime, timezone
from pathlib import Path

from ..core import fsutil, paths

_LOCK = threading.RLock()
_VALID_KINDS = {"bug", "feature"}
_WS_RE = re.compile(r"\s+")
_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_ATTACHMENTS = 5
_MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024
_MAX_TOTAL_ATTACHMENT_BYTES = 24 * 1024 * 1024


def inbox_path() -> Path:
    return paths.parts_root() / ".cockpit-feedback.md"


def attachments_dir() -> Path:
    return paths.parts_root() / ".cockpit-feedback-files"


def _clean(value: object, *, limit: int) -> str:
    text = _WS_RE.sub(" ", str(value or "").replace("\x00", "")).strip()
    return text[:limit].rstrip()


def _block(value: object, *, limit: int) -> str:
    text = str(value or "").replace("\x00", "").strip()
    text = text[:limit].rstrip()
    if not text:
        return "_No details provided._"
    return "\n".join(f"> {line}" if line else ">" for line in text.splitlines())


def _safe_filename(value: object, fallback: str) -> str:
    name = Path(str(value or "")).name.replace("\x00", "").strip()
    name = _FILENAME_RE.sub("-", name).strip(".-")
    return (name or fallback)[:120]


def _decode_attachment_data(value: object) -> bytes:
    text = str(value or "")
    if "," in text and text.split(",", 1)[0].startswith("data:"):
        text = text.split(",", 1)[1]
    if not text:
        raise ValueError("attachment data is required")
    try:
        return b64decode(text, validate=True)
    except (B64Error, ValueError) as ex:
        raise ValueError("attachment data must be base64") from ex


def _save_attachments(items: object, report_id: str) -> list[dict]:
    if not items:
        return []
    if not isinstance(items, list):
        raise ValueError("attachments must be a list")
    if len(items) > _MAX_ATTACHMENTS:
        raise ValueError(f"at most {_MAX_ATTACHMENTS} attachments are allowed")

    out: list[dict] = []
    total = 0
    dest = attachments_dir() / report_id
    used: set[str] = set()
    for i, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ValueError("attachments must be objects")
        data = _decode_attachment_data(item.get("data") or item.get("data_url"))
        size = len(data)
        if size > _MAX_ATTACHMENT_BYTES:
            raise ValueError("each attachment must be 8 MiB or smaller")
        total += size
        if total > _MAX_TOTAL_ATTACHMENT_BYTES:
            raise ValueError("attachments must be 24 MiB total or smaller")
        base = _safe_filename(item.get("name"), f"attachment-{i}")
        name, n = base, 2
        while name in used:
            stem = Path(base).stem or "attachment"
            suffix = Path(base).suffix
            name, n = f"{stem}-{n}{suffix}", n + 1
        used.add(name)
        dest.mkdir(parents=True, exist_ok=True)
        path = dest / name
        path.write_bytes(data)
        out.append({
            "name": name,
            "path": str(path),
            "relative_path": f".cockpit-feedback-files/{report_id}/{name}",
            "size": size,
            "type": _clean(item.get("type"), limit=120),
        })
    return out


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

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%d %H:%M:%SZ")
    report_id = f"{now.strftime('%Y%m%d-%H%M%S-%f')}-{_safe_filename(title.lower(), 'report')}"

    attachments = _save_attachments(data.get("attachments"), report_id)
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
    if attachments:
        lines.append("  - attachments:")
        for a in attachments:
            suffix = f" ({a['type']}, {a['size']} bytes)" if a["type"] else f" ({a['size']} bytes)"
            lines.append(f"    - [{a['name']}]({a['relative_path']}){suffix}")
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
    return {
        "ok": True,
        "path": str(p),
        "attachments": attachments,
        "report": {"kind": kind, "title": title},
    }
