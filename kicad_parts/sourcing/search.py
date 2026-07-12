"""search — keyword search for candidate parts, to *find* alternates instead of typing an MPN.

DigiKey's keyword search handles free text like "10uF 0402 X7R 16V" well, so we don't need a
parametric category taxonomy: pass a keyword (usually auto-filled from a part's value +
package) and get back candidate MPNs with the specs needed to judge them — package,
lifecycle, stock, unit price, datasheet. The chosen candidate is added as an alternate and
then enriched/compared through the normal multi-distributor path.
"""
from __future__ import annotations

from . import cache, config, digikey
from .engine import SourcingError
from .model import PartInfo

# In-stock + active parts should float to the top of the candidate list.
_LIFE_RANK = {"Active": 0, "NRND": 1, "Unknown": 2, "EOL": 3, "Obsolete": 4}


def _candidate(info: PartInfo) -> dict:
    o = info.offers[0] if info.offers else None
    return {
        "mpn": info.mpn,
        "manufacturer": info.manufacturer,
        "description": info.description,
        "package": info.package,
        "lifecycle": info.lifecycle,
        "datasheet_url": info.datasheet_url,
        "image_url": info.image_url,
        "distributor": o.distributor if o else "",
        "dpn": o.dpn if o else "",
        "stock": o.stock if o else None,
        "price_1": o.unit_price_at(1) if o else None,
        "url": (o.url if o else "") or info.product_url,
    }


def search(keywords: str, limit: int = 15, *, category_id=None, param_filters=None) -> dict:
    """{candidates, facets} for `keywords`. `param_filters` (list of (parameter_id, value_id)
    within `category_id`, from a prior result's facets) narrows to an exact spec. Candidates
    are active + in-stock first; facets are DigiKey's parametric refine options. Cached ~1h.
    Raises SourcingError without DigiKey credentials."""
    keywords = (keywords or "").strip()
    if not keywords:
        return {"candidates": [], "facets": []}
    if not config.have_digikey():
        raise SourcingError(
            "part search needs DigiKey credentials — set digikey_* in "
            f"{config.secrets_path()} (see secrets.yaml.example)")

    key = f"search:dk:{keywords.lower()}:{limit}:{category_id}:{sorted(param_filters or [])}"
    hit = cache.get(key, ttl=3600)          # searches are stable enough to cache for an hour
    if hit is not None:
        return hit

    infos, facets = digikey.search(keywords, limit=limit, category_id=category_id,
                                   param_filters=param_filters)
    cand, seen = [], set()
    for info in infos:
        k = info.mpn.strip().lower()
        if k and k not in seen:
            seen.add(k)
            cand.append(_candidate(info))
    cand.sort(key=lambda c: (_LIFE_RANK.get(c["lifecycle"], 2), -(c["stock"] or 0)))
    out = {"candidates": cand, "facets": facets}
    cache.put(key, out)
    return out
