"""images — resolve + locally cache a distributor product photo for an MPN / LCSC#.

The photo URL rides along on the enrichment we already do (DigiKey `PhotoUrl` / Mouser
`ImagePath`), so `get_image()` reuses the enrich cache to find the URL, then downloads the
bytes ONCE into `.sourcing-cache/images/` and serves from disk forever after — offline, and
without hotlinking a distributor CDN from the browser (same spirit as the datasheet cache).

A genuine "this part has no photo" answer is cached as a negative marker so a repeat page
view doesn't re-hit the API; a *failed* lookup (no credentials, network error) is NOT cached,
so it can succeed later.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from . import cache

_NEG = b""                      # empty file = negative marker (resolved, but no photo)


def _dir() -> Path:
    d = cache.cache_dir() / "images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(mpn: str, lcsc: str) -> str:
    return (mpn or lcsc or "").strip().lower()


def _file(key: str) -> Path:
    return _dir() / hashlib.sha256(key.encode()).hexdigest()[:20]


def _sniff(b: bytes) -> str:
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:5] == b"<?xml" or b[:4] == b"<svg":
        return "image/svg+xml"
    return "application/octet-stream"


def _resolve_url(mpn: str, lcsc: str) -> str | None:
    """The distributor photo URL for this part, via the enrich cache. Returns "" when the
    part is resolvable but has no photo, or None when nothing could be resolved (no creds /
    no match / error) — the two are cached differently by the caller."""
    from . import enrich, lcsc as lcscmod, SourcingError    # lazy: optional [sourcing] extra

    mpn = (mpn or "").strip()
    if not mpn and lcsc:
        data = lcscmod.resolve(lcsc.strip())
        if data:
            mpn = data.get("mpn", "")
    if not mpn:
        return None
    try:
        info = enrich(mpn)
    except SourcingError:
        return None            # no credentials configured — retry later, don't cache
    if info is None:
        return None
    return info.image_url or ""    # "" = found but photo-less → cache negative


def get_image(mpn: str = "", lcsc: str = "") -> tuple[bytes, str] | None:
    """(image_bytes, media_type) for a part, or None if it has no photo / can't be resolved.
    Serves from the on-disk cache when present; otherwise resolves the URL and downloads once."""
    from . import http    # lazy

    key = _key(mpn, lcsc)
    if not key:
        return None
    fp = _file(key)
    if fp.is_file():
        data = fp.read_bytes()
        return None if data == _NEG else (data, _sniff(data))

    url = _resolve_url(mpn, lcsc)
    if url is None:
        return None                        # unresolved — do NOT cache, allow a later retry
    if url == "":
        fp.write_bytes(_NEG)               # resolved, no photo — cache the negative
        return None
    try:
        data = http.request("GET", url, timeout=20)
    except Exception:                      # noqa: BLE001 — a bad image URL shouldn't 500 the page
        return None
    media = _sniff(data) if data else ""
    if not media.startswith("image/"):     # HTML placeholder / hotlink block / redirect page
        fp.write_bytes(_NEG)               # resolved but not really an image → cache negative
        return None
    fp.write_bytes(data)
    return data, media
