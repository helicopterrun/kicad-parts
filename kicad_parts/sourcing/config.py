"""config — load distributor API credentials from secrets.yaml or the environment.

Follows the workspace convention (see network/unifi): a gitignored `secrets.yaml` at the
kicad-parts repo root, documented by a committed `secrets.yaml.example`, with environment
variables taking precedence so the tool also works in CI / a shell with no secrets file.
"""
from __future__ import annotations

import os
from pathlib import Path

from ..core import paths


class SecretsError(RuntimeError):
    pass


def secrets_path() -> Path:
    return paths.parts_root() / "secrets.yaml"


def _load_file() -> dict:
    p = secrets_path()
    if not p.exists():
        return {}
    try:
        import yaml
    except ModuleNotFoundError as e:
        raise SecretsError(
            "reading secrets.yaml needs PyYAML — install the sourcing extra: "
            "pip install 'kicad-parts[sourcing]' (or set the *_ENV vars instead)"
        ) from e
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def _get(env: str, key: str) -> str:
    """Env var (precedence) → secrets.yaml key → ''."""
    return os.environ.get(env) or str(_load_file().get(key, "") or "")


def digikey_credentials() -> tuple[str, str]:
    """(client_id, client_secret) for the DigiKey OAuth2 client-credentials flow."""
    cid = _get("DIGIKEY_CLIENT_ID", "digikey_client_id")
    secret = _get("DIGIKEY_CLIENT_SECRET", "digikey_client_secret")
    if not (cid and secret):
        raise SecretsError(
            f"DigiKey credentials missing. Set digikey_client_id / digikey_client_secret "
            f"in {secrets_path()} (or DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET)."
        )
    return cid, secret


def mouser_api_key() -> str:
    key = _get("MOUSER_API_KEY", "mouser_api_key")
    if not key:
        raise SecretsError(
            f"Mouser API key missing. Set mouser_api_key in {secrets_path()} "
            f"(or MOUSER_API_KEY)."
        )
    return key


def have_digikey() -> bool:
    try:
        digikey_credentials()
        return True
    except SecretsError:
        return False


def have_mouser() -> bool:
    try:
        mouser_api_key()
        return True
    except SecretsError:
        return False
