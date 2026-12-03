"""auth — the operator shared secret gating every mutating /api/ call.

The cockpit is served on the LAN *and* publicly (kicad.pondhouse.cloud) through a tunnel,
so the origin IP and X-Forwarded-For are meaningless — no loopback exemption, no header
trust. Reads stay open (the public dashboard is a viewer); writes require X-Cockpit-Token
matching the secret resolved here. The token is never exposed over any GET.
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

TOKEN_ENV = "KICAD_COCKPIT_TOKEN"
TOKEN_FILE_ENV = "KICAD_COCKPIT_TOKEN_FILE"
DEFAULT_TOKEN_FILE = Path.home() / ".config" / "kicad-cockpit" / "token"


def load_token() -> tuple[str, bool]:
    """Resolve the mutation secret: env → token file → fresh per-process random.

    Returns (token, generated). `generated` means nothing durable was configured —
    the caller should print the token once so a LAN operator can still use the UI.
    """
    tok = os.environ.get(TOKEN_ENV, "").strip()
    if tok:
        return tok, False
    path = Path(os.environ.get(TOKEN_FILE_ENV) or DEFAULT_TOKEN_FILE)
    try:
        tok = path.read_text(encoding="utf-8").strip()
    except OSError:
        tok = ""
    if tok:
        return tok, False
    return secrets.token_urlsafe(32), True
