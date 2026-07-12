"""digikey — DigiKey Product Information API v4 client (enrich-by-MPN).

Two-legged OAuth2 (client-credentials): POST id+secret → a bearer token (~10 min), cached
on disk and reused until it nears expiry. Then a keyword search on the MPN, normalised into
a `PartInfo`. Response field paths follow the documented v4 shape but are read defensively
(every access guarded) — confirm/adjust against a real response via `kp source --raw`.
"""
from __future__ import annotations

import time

from . import cache, config, http
from .model import (Offer, PartInfo, PriceBreak, normalize_compliance,
                    normalize_lifecycle, normalize_msl)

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


def search(keywords: str, limit: int = 12, *, category_id=None, param_filters=None):
    """Faceted keyword search → (candidate PartInfos, facets). Sorted most-stock first.
    `param_filters` is a list of (parameter_id, value_id) applied within `category_id`
    (from a prior search's facets), so the caller can narrow to an exact spec — e.g.
    Capacitance = '10 µF' — instead of relying on fuzzy keyword matching."""
    client_id, client_secret = config.digikey_credentials()
    token = _token(client_id, client_secret)
    body = {"Keywords": keywords, "Limit": limit, "Offset": 0,
            "SortOptions": {"Field": "QuantityAvailable", "SortOrder": "Descending"}}
    if category_id and param_filters:
        by_param: dict = {}
        for pid, vid in param_filters:
            by_param.setdefault(pid, []).append({"Id": str(vid)})
        body["FilterOptionsRequest"] = {"ParameterFilterRequest": {
            "CategoryFilter": {"Id": int(category_id)},
            "ParameterFilters": [{"ParameterId": pid, "FilterValues": vals}
                                 for pid, vals in by_param.items()]}}
    try:
        resp = http.post_json(_SEARCH_URL, body, headers=_headers(client_id, token))
    except http.HttpError as e:
        if e.status == 404:
            return [], []
        raise
    products = [_to_partinfo(p, str(p.get("ManufacturerProductNumber") or ""))
                for p in (resp.get("Products") or []) if p.get("ManufacturerProductNumber")]
    return products, _facets(resp.get("FilterOptions") or {})


def _facets(fo: dict) -> list[dict]:
    """The parametric refine options from a search response: parameter + its category +
    values (with counts + the IDs needed to filter by them)."""
    out = []
    for pf in fo.get("ParametricFilters") or []:
        cat = pf.get("Category") or {}
        vals = [{"id": str(v.get("ValueId")), "name": v.get("ValueName"), "count": v.get("ProductCount")}
                for v in (pf.get("FilterValues") or []) if v.get("ValueId") is not None]
        if vals and pf.get("ParameterId") is not None and cat.get("Id") is not None:
            out.append({"parameter_id": pf["ParameterId"], "name": pf.get("ParameterName"),
                        "category_id": cat["Id"], "values": vals})
    return out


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
    cls = p.get("Classifications") or {}
    info = PartInfo(
        mpn=str(p.get("ManufacturerProductNumber") or mpn),
        manufacturer=str(manuf.get("Name") or manuf.get("Value") or ""),
        description=str(desc.get("ProductDescription") or desc.get("DetailedDescription") or ""),
        datasheet_url=str(p.get("DatasheetUrl") or ""),
        product_url=str(p.get("ProductUrl") or ""),
        image_url=str(p.get("PhotoUrl") or ""),
        lifecycle=normalize_lifecycle(str(status.get("Status") or status.get("Value") or "")),
        rohs=normalize_compliance(str(cls.get("RohsStatus") or "")),
        reach=normalize_compliance(str(cls.get("ReachStatus") or "")),
        msl=normalize_msl(str(cls.get("MoistureSensitivityLevel") or "")),
        eccn=str(cls.get("ExportControlClassNumber") or ""),
        hts_code=str(cls.get("HtsusCode") or ""),
        source="DigiKey",
    )
    for param in p.get("Parameters") or []:
        name = param.get("ParameterText") or param.get("Parameter")
        val = param.get("ValueText") or param.get("Value")
        if name and val:
            info.parameters[str(name)] = str(val)
    # physical package (SOT-25) lives in the parameters, NOT the reel format (Cut Tape)
    info.package = (info.parameters.get("Supplier Device Package")
                    or info.parameters.get("Package / Case") or "")

    var = _pick_variation(p.get("ProductVariations") or [])
    breaks = [PriceBreak(int(b.get("BreakQuantity") or 1), float(b.get("UnitPrice") or 0.0))
              for b in (var.get("StandardPricing") or []) if b.get("UnitPrice") is not None]
    lead_weeks = str(p.get("ManufacturerLeadWeeks") or "").strip()
    info.offers.append(Offer(
        distributor="DigiKey",
        dpn=str(var.get("DigiKeyProductNumber") or "") if var else "",
        url=info.product_url,
        stock=_int(p.get("QuantityAvailable")),
        moq=_int(var.get("MinimumOrderQuantity")) if var else None,
        packaging=str((var.get("PackageType") or {}).get("Name", "")) if var else "",
        lead_time=f"{lead_weeks} weeks" if lead_weeks else "",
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
