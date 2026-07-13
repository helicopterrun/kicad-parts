"""search — keyword search for candidate parts, to *find* alternates instead of typing an MPN.

DigiKey's keyword search handles free text like "10uF 0402 X7R 16V" well, so we don't need a
parametric category taxonomy: pass a keyword (usually auto-filled from a part's value +
package) and get back candidate MPNs with the specs needed to judge them — package,
lifecycle, stock, unit price, datasheet. The chosen candidate is added as an alternate and
then enriched/compared through the normal multi-distributor path.
"""
from __future__ import annotations

from . import cache, config, digikey, jlcbasic, mouser, valuespec
from .engine import SourcingError, enrich
from .model import PartInfo

# In-stock + active parts should float to the top of the candidate list.
_LIFE_RANK = {"Active": 0, "NRND": 1, "Unknown": 2, "EOL": 3, "Obsolete": 4}

# Parameters that define an equivalent part — auto-applied from the part's own specs so the
# first result set is on-spec (Capacitance = "10 µF", etc.) rather than a fuzzy keyword match.
_DEFINING = {"Capacitance", "Resistance", "Inductance", "Voltage - Rated", "Tolerance",
             "Temperature Coefficient", "Power (Watts)", "Current Rating (Amps)",
             "Current - Rated (Max)"}


def _norm(s) -> str:
    return "".join(str(s).lower().split())


def _auto_filters(params: dict, facets: list) -> list[dict]:
    """Match a part's own parameter values to the search's facet values, so we can pre-apply
    the defining specs (value, voltage, tolerance, dielectric…)."""
    out = []
    for f in facets:
        if f["name"] not in _DEFINING:
            continue
        pv = params.get(f["name"])
        if not pv or pv == "-":
            continue
        target = _norm(pv)
        for v in f["values"]:
            if _norm(v["name"]) == target or _norm(v["id"]) == target:
                out.append({"parameter_id": f["parameter_id"], "value_id": v["id"],
                            "category_id": f["category_id"], "label": f'{f["name"]}: {v["name"]}'})
                break
    return out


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
        "basic": jlcbasic.is_basic(info.mpn),      # JLCPCB Basic part → cheap JLC assembly
    }


def search(keywords: str, limit: int = 15, *, category_id=None, param_filters=None,
           match_mpn=None, value=None, kind=None) -> dict:
    """{candidates, facets, applied} for `keywords`. `param_filters` (list of (parameter_id,
    value_id) within `category_id`, from a prior result's facets) narrows to an exact spec.
    Auto-refine (when no explicit filters): from `match_mpn`'s enriched specs if given, else
    from a parsed R/C/L `value` + `kind` (for a schematic line with no part number). Applied
    filters are returned in `applied`; candidates are active + in-stock first, JLC-Basic
    parts flagged. Cached ~1h. Raises SourcingError without DigiKey credentials."""
    keywords = (keywords or "").strip()
    if not keywords:
        return {"candidates": [], "facets": [], "applied": []}
    if not config.have_digikey():
        raise SourcingError(
            "part search needs DigiKey credentials — set digikey_* in "
            f"{config.secrets_path()} (see secrets.yaml.example)")

    auto_key = "" if param_filters else f"{match_mpn or ''}|{value or ''}|{kind or ''}"
    key = f"search:dk2:{keywords.lower()}:{limit}:{category_id}:{sorted(param_filters or [])}:{auto_key}"
    hit = cache.get(key, ttl=3600)          # searches are stable enough to cache for an hour
    if hit is not None:
        return hit

    infos, facets = digikey.search(keywords, limit=limit, category_id=category_id,
                                   param_filters=param_filters)
    applied = []
    if match_mpn and not param_filters:     # auto-refine to the part's own defining specs
        try:
            part = enrich(match_mpn)
        except SourcingError:
            part = None
        auto = _auto_filters(part.parameters, facets) if part and part.parameters else []
        if auto:
            infos2, facets2 = digikey.search(
                keywords, limit=limit, category_id=auto[0]["category_id"],
                param_filters=[(a["parameter_id"], a["value_id"]) for a in auto])
            if infos2:                       # only apply if it didn't nuke the result set
                infos, facets, applied = infos2, facets2, auto
    if value and kind and not param_filters and not applied:   # value-only line: refine from the value
        vf = valuespec.value_filters(value, kind, facets)
        for i in range(len(vf), 0, -1):     # apply progressively; drop the least-important if it empties
            sub = vf[:i]
            infos2, facets2 = digikey.search(
                keywords, limit=limit, category_id=sub[0]["category_id"],
                param_filters=[(a["parameter_id"], a["value_id"]) for a in sub])
            if infos2:
                infos, facets, applied = infos2, facets2, sub
                break

    cand, seen = [], set()
    for info in infos:
        k = info.mpn.strip().lower()
        if k and k not in seen:
            seen.add(k)
            cand.append(_candidate(info))
    # Mouser supplements a plain keyword search (it can't honour DigiKey's parametric
    # facets, so skip it once we're filtering on-spec). DigiKey wins on a duplicate MPN.
    if not param_filters and not applied and config.have_mouser():
        try:
            for info in mouser.search(keywords, limit=limit):
                k = info.mpn.strip().lower()
                if k and k not in seen:
                    seen.add(k)
                    cand.append(_candidate(info))
        except Exception:               # noqa: BLE001 — a Mouser hiccup shouldn't fail the search
            pass
    cand.sort(key=lambda c: (_LIFE_RANK.get(c["lifecycle"], 2), -(c["stock"] or 0)))
    out = {"candidates": cand, "facets": facets, "applied": applied}
    cache.put(key, out)
    return out
