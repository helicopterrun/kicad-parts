"""images — resolve + locally cache a distributor product photo for an MPN / LCSC#.

The photo URL rides along on the enrichment we already do (DigiKey `PhotoUrl` / Mouser
`ImagePath`), so `get_image()` reuses the enrich cache to find the URL, then downloads the
bytes ONCE into `.sourcing-cache/images/` and serves from disk forever after — offline, and
without hotlinking a distributor CDN from the browser (same spirit as the datasheet cache).

Any resolved-but-photo-less outcome — no photo, part not carried, LCSC# that maps to no MPN —
is cached as a negative marker (with a TTL) so a page reload doesn't re-run the LCSC lookup +
enrichment every time. Only genuinely transient failures (no credentials, a network error) go
uncached, so they can still succeed on a later view.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

from . import cache

_NEG = b""                      # empty file = negative marker (resolved, but no photo)
_NEG_TTL = 7 * 24 * 3600        # re-check a photo-less part at most weekly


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
    lcsc = (lcsc or "").strip()
    if not mpn and lcsc:
        try:
            data = lcscmod.resolve(lcsc)
        except Exception:          # noqa: BLE001 — transient LCSC lookup failure, retry later
            return None
        if data:
            mpn = data.get("mpn", "")
    if not mpn:
        return ""                  # cleanly unresolvable (LCSC# has no MPN) → cache negative
    try:
        info = enrich(mpn)
    except SourcingError:
        return None                # no credentials configured — retry later, don't cache
    except Exception:              # noqa: BLE001 — transient distributor error, retry later
        return None
    if info is None:
        return ""                  # not carried by any distributor → cache negative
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
        if data != _NEG:
            return data, _sniff(data)                       # cached image — kept forever
        if (time.time() - fp.stat().st_mtime) < _NEG_TTL:
            return None                                     # cached "no photo", still fresh
        # stale negative → fall through and re-resolve once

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
