"""mouser — Mouser Search API v1 client (enrich-by-MPN).

Simple API-key auth (query param). POST a part-number search, normalise the first matching
part into a `PartInfo`. Mouser quirks handled here: prices come as currency strings
("$0.10"), and availability as free text ("1234 In Stock"). Read defensively — confirm
against a real response via `kp source --raw`.
"""
from __future__ import annotations

import re

from . import config, http
from .model import Offer, PartInfo, PriceBreak, normalize_compliance, normalize_lifecycle

_SEARCH_URL = "https://api.mouser.com/api/v1/search/partnumber"
_KEYWORD_URL = "https://api.mouser.com/api/v1/search/keyword"


def search_raw(mpn: str) -> dict:
    """The raw Mouser part-number-search response (for `kp source --raw` field debugging)."""
    key = config.mouser_api_key()
    url = f"{_SEARCH_URL}?apiKey={key}"
    resp = http.post_json(url, {"SearchByPartRequest": {"mouserPartNumber": mpn}})
    if resp.get("Errors"):
        # Mouser reports auth/quota problems in Errors[], not HTTP status.
        raise config.SecretsError(f"Mouser API error: {resp['Errors']}")
    return resp


def lookup(mpn: str) -> PartInfo | None:
    """Enrich `mpn` from Mouser, or None if not found / no API key configured."""
    parts = ((search_raw(mpn).get("SearchResults") or {}).get("Parts")) or []
    if not parts:
        return None
    return _to_partinfo(_best_match(parts, mpn), mpn)


def search(keywords: str, limit: int = 12) -> list[PartInfo]:
    """Keyword search → candidate PartInfos (supplements DigiKey when finding alternates).
    Mouser's search is keyword-only — no parametric facets — so results are approximate."""
    key = config.mouser_api_key()
    try:
        resp = http.post_json(f"{_KEYWORD_URL}?apiKey={key}",
                              {"SearchByKeywordRequest": {"keyword": keywords, "records": limit,
                                                          "startingRecord": 0}})
    except http.HttpError:
        return []
    if resp.get("Errors"):
        return []
    parts = ((resp.get("SearchResults") or {}).get("Parts")) or []
    out = []
    for p in parts:
        mpn = str(p.get("ManufacturerPartNumber") or "")
        if mpn:
            out.append(_to_partinfo(p, mpn))
    return out


def _best_match(parts: list[dict], mpn: str) -> dict:
    want = mpn.strip().lower()
    for p in parts:
        if str(p.get("ManufacturerPartNumber", "")).strip().lower() == want:
            return p
    return parts[0]


def _to_partinfo(p: dict, mpn: str) -> PartInfo:
    info = PartInfo(
        mpn=str(p.get("ManufacturerPartNumber") or mpn),
        manufacturer=str(p.get("Manufacturer") or ""),
        description=str(p.get("Description") or ""),
        datasheet_url=str(p.get("DataSheetUrl") or ""),
        product_url=str(p.get("ProductDetailUrl") or ""),
        image_url=str(p.get("ImagePath") or ""),
        lifecycle=normalize_lifecycle(str(p.get("LifecycleStatus") or "")),
        rohs=normalize_compliance(str(p.get("ROHSStatus") or "")),
        source="Mouser",
    )
    for attr in p.get("ProductAttributes") or []:
        name, val = attr.get("AttributeName"), attr.get("AttributeValue")
        if name and val:
            info.parameters.setdefault(str(name), str(val))   # first value wins (Packaging repeats)
    # HTS / ECCN / country of origin from the compliance blocks
    for c in p.get("ProductCompliance") or []:
        name, val = str(c.get("ComplianceName") or ""), str(c.get("ComplianceValue") or "")
        if name == "USHTS" and val:
            info.hts_code = val
        elif name == "ECCN" and val:
            info.eccn = val
    for c in p.get("TradeCompliance") or []:
        if str(c.get("ComplianceName")) == "Country of Origin":
            val = str(c.get("ComplianceValue") or "")
            if val and val.lower() != "not available":
                info.country_of_origin = val

    breaks = []
    for b in p.get("PriceBreaks") or []:
        price = _money(b.get("Price"))
        if price is not None:
            breaks.append(PriceBreak(_int(b.get("Quantity")) or 1, price,
                                     str(b.get("Currency") or "USD")))
    info.offers.append(Offer(
        distributor="Mouser",
        dpn=str(p.get("MouserPartNumber") or ""),
        url=info.product_url,
        stock=_avail(p.get("AvailabilityInStock") or p.get("Availability")),
        moq=_int(p.get("Min")),
        order_multiple=_int(p.get("Mult")),
        lead_time=str(p.get("LeadTime") or ""),
        price_breaks=breaks,
    ))
    return info


def _money(v) -> float | None:
    """'$0.10' / '0,10 €' / '1.234' → float."""
    if v is None:
        return None
    s = re.sub(r"[^\d.,]", "", str(v)).replace(",", ".")
    try:
        return float(s) if s else None
    except ValueError:
        return None


def _avail(v) -> int | None:
    """'1234 In Stock' / '1234' → 1234."""
    m = re.search(r"\d[\d,]*", str(v or ""))
    return int(m.group(0).replace(",", "")) if m else None


def _int(v) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None
