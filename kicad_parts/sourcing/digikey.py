"""digikey — DigiKey Product Information API v4 client (enrich-by-MPN).

Two-legged OAuth2 (client-credentials): POST id+secret → a bearer token (~10 min), cached
on disk and reused until it nears expiry. Then a keyword search on the MPN, normalised into
a `PartInfo`. Response field paths follow the documented v4 shape but are read defensively
(every access guarded) — confirm/adjust against a real response via `kp source --raw`.
"""
from __future__ import annotations

import time

from . import cache, config, http
from .model import Offer, PartInfo, PriceBreak, normalize_lifecycle

_BASE = "https://api.digikey.com"
_TOKEN_URL = f"{_BASE}/v1/oauth2/token"
_SEARCH_URL = f"{_BASE}/products/v4/search/keyword"
_TOKEN_KEY = "digikey:oauth-token"


def _token(client_id: str, client_secret: str) -> str:
    cached = cache.get(_TOKEN_KEY, ttl=-1)          # honor our own expiry field, not cache TTL
    if cached and cached.get("expires_at", 0) > time.time() + 60:
        return cached["access_token"]
    resp = http.post_form(_TOKEN_URL, {
        "grant_type": "client_credentials",
        "client_id": client_id, "client_secret": client_secret,
    })
    tok = resp.get("access_token")
    if not tok:
        raise config.SecretsError(f"DigiKey token request returned no access_token: {resp}")
    cache.put(_TOKEN_KEY, {"access_token": tok,
                           "expires_at": time.time() + int(resp.get("expires_in", 600))})
    return tok


def _headers(client_id: str, token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "X-DIGIKEY-Client-Id": client_id,
        "X-DIGIKEY-Locale-Site": "US",
        "X-DIGIKEY-Locale-Language": "en",
        "X-DIGIKEY-Locale-Currency": "USD",
    }


def search_raw(mpn: str) -> dict:
    """The raw DigiKey keyword-search response (for `kp source --raw` field debugging)."""
    client_id, client_secret = config.digikey_credentials()
    token = _token(client_id, client_secret)
    try:
        return http.post_json(_SEARCH_URL, {"Keywords": mpn, "Limit": 5, "Offset": 0},
                              headers=_headers(client_id, token))
    except http.HttpError as e:
        if e.status == 404:
            return {}
        raise


def lookup(mpn: str) -> PartInfo | None:
    """Enrich `mpn` from DigiKey, or None if not found / no credentials configured."""
    products = search_raw(mpn).get("Products") or []
    if not products:
        return None
    return _to_partinfo(_best_match(products, mpn), mpn)


def _best_match(products: list[dict], mpn: str) -> dict:
    want = mpn.strip().lower()
    for p in products:
        if str(p.get("ManufacturerProductNumber", "")).strip().lower() == want:
            return p
    return products[0]


def _to_partinfo(p: dict, mpn: str) -> PartInfo:
    manuf = p.get("Manufacturer") or {}
    desc = p.get("Description") or {}
    status = p.get("ProductStatus") or {}
    info = PartInfo(
        mpn=str(p.get("ManufacturerProductNumber") or mpn),
        manufacturer=str(manuf.get("Name") or manuf.get("Value") or ""),
        description=str(desc.get("ProductDescription") or desc.get("DetailedDescription") or ""),
        datasheet_url=str(p.get("DatasheetUrl") or ""),
        product_url=str(p.get("ProductUrl") or ""),
        lifecycle=normalize_lifecycle(str(status.get("Status") or status.get("Value") or "")),
        source="DigiKey",
    )
    for param in p.get("Parameters") or []:
        name = param.get("ParameterText") or param.get("Parameter")
        val = param.get("ValueText") or param.get("Value")
        if name and val:
            info.parameters[str(name)] = str(val)

    variations = p.get("ProductVariations") or []
    var = _pick_variation(variations)
    breaks = [PriceBreak(int(b.get("BreakQuantity") or 1), float(b.get("UnitPrice") or 0.0))
              for b in (var.get("StandardPricing") or []) if b.get("UnitPrice") is not None]
    pkg = (var.get("PackageType") or {}).get("Name", "") if var else ""
    info.package = str(pkg or "")
    info.offers.append(Offer(
        distributor="DigiKey",
        dpn=str(var.get("DigiKeyProductNumber") or "") if var else "",
        url=info.product_url,
        stock=_int(p.get("QuantityAvailable")),
        moq=_int(var.get("MinimumOrderQuantity")) if var else None,
        packaging=str(pkg or ""),
        price_breaks=breaks,
    ))
    return info


def _pick_variation(variations: list[dict]) -> dict:
    """Prefer a Cut Tape variation (single-unit prototype buys); else the first with
    pricing; else the first."""
    if not variations:
        return {}
    cut = [v for v in variations if "cut tape" in str((v.get("PackageType") or {}).get("Name", "")).lower()]
    priced = [v for v in variations if v.get("StandardPricing")]
    return (cut or priced or variations)[0]


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
