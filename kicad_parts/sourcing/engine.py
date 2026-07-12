"""enrich — the public entry point: MPN → normalised, cached PartInfo.

Queries the configured distributors in priority order (DigiKey first, then Mouser). The
first to return a hit supplies the primary metadata; offers from the others are merged in
too, so a part carries every vendor's price/stock for later prototype-vs-fab comparison.
Results are cached (see cache.py) so re-enriching a 60-line BOM doesn't re-hit the APIs.
"""
from __future__ import annotations

from datetime import datetime, timezone

from . import cache, config, digikey, mouser
from .model import PartInfo

# Priority order: DigiKey first (best for prototypes / part data), Mouser next.
_PROVIDERS = [
    ("DigiKey", config.have_digikey, digikey.lookup),
    ("Mouser", config.have_mouser, mouser.lookup),
]


class SourcingError(RuntimeError):
    pass


def available_distributors() -> list[str]:
    """Distributors with credentials configured, in priority order."""
    return [name for name, have, _ in _PROVIDERS if have()]


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def enrich(mpn: str, *, force: bool = False, ttl: int = cache.DEFAULT_TTL,
           distributors: list[str] | None = None) -> PartInfo | None:
    """Return a merged PartInfo for `mpn`, or None if no distributor has it. `force`
    bypasses the cache; `distributors` restricts which vendors to query (default: all with
    credentials)."""
    mpn = (mpn or "").strip()
    if not mpn:
        return None
    want = distributors or available_distributors()
    if not want:
        raise SourcingError(
            "no distributor credentials configured — set digikey_* / mouser_api_key in "
            f"{config.secrets_path()} (see secrets.yaml.example)")

    # Bump the version when the cached PartInfo shape changes so stale entries are ignored
    # (v2: added image_url — pre-v2 entries carried no product photo).
    key = f"enrich:v2:{mpn.lower()}:{','.join(sorted(want))}"
    if not force:
        hit = cache.get(key, ttl=ttl)
        if hit is not None:
            return PartInfo.from_dict(hit)

    results: list[PartInfo] = []
    for name, have, lookup in _PROVIDERS:
        if name not in want or not have():
            continue
        try:
            info = lookup(mpn)
        except Exception as e:  # noqa: BLE001 — one vendor failing shouldn't abort the other
            raise SourcingError(f"{name} lookup for {mpn!r} failed: {e}") from e
        if info:
            results.append(info)

    if not results:
        return None
    merged = _merge(results)
    merged.fetched_at = _now()
    cache.put(key, merged.to_dict())
    return merged


def peek(mpn: str, *, distributors: list[str] | None = None) -> PartInfo | None:
    """Last-known cached PartInfo for `mpn` WITHOUT any network call (ignores the TTL).

    For cost roll-ups: prices live only in the enrich cache (they're never committed), so a
    board-total is assembled from whatever the last enrich stored — a page load must never
    trigger 60 live API calls. Returns None if `mpn` was never enriched (or no credentials,
    since the cache key is keyed on the available distributor set)."""
    mpn = (mpn or "").strip()
    if not mpn:
        return None
    want = distributors or available_distributors()
    if not want:
        return None
    key = f"enrich:v2:{mpn.lower()}:{','.join(sorted(want))}"
    hit = cache.get(key, ttl=-1)          # ttl<0 → ignore expiry, best-effort last-known
    return PartInfo.from_dict(hit) if hit is not None else None


def _merge(results: list[PartInfo]) -> PartInfo:
    """First result is primary; later results contribute their offers and backfill any
    empty metadata fields."""
    primary = results[0]
    seen = {o.distributor for o in primary.offers}
    for other in results[1:]:
        for o in other.offers:
            if o.distributor not in seen:
                primary.offers.append(o)
                seen.add(o.distributor)
        # backfill any metadata the primary lacks (each vendor returns a different subset —
        # DigiKey has REACH/MSL, Mouser has country-of-origin, etc.)
        for field_name in ("manufacturer", "description", "datasheet_url", "product_url",
                           "package", "eccn", "hts_code", "country_of_origin"):
            if not getattr(primary, field_name) and getattr(other, field_name):
                setattr(primary, field_name, getattr(other, field_name))
        for field_name in ("lifecycle", "rohs", "reach"):
            if getattr(primary, field_name) == "Unknown" and getattr(other, field_name) != "Unknown":
                setattr(primary, field_name, getattr(other, field_name))
        if not primary.msl and other.msl:
            primary.msl = other.msl
        for k, v in other.parameters.items():
            primary.parameters.setdefault(k, v)
    return primary
