"""lcsc — resolve an LCSC part number to its MPN (and an LCSC/fab offer).

A JLCPCB BOM carries LCSC part numbers (C51118, …) but the DigiKey/Mouser enrichment needs
the manufacturer part number. This bridges the gap via the free EasyEDA component API (no
auth — the same source `easyeda2kicad` uses): LCSC# → MPN + manufacturer + package, plus
LCSC's own price/stock as a third distributor offer (the fab source next to the prototype
sources). Not every LCSC# has an EasyEDA entry — a miss returns None so callers fall back to
a manually-entered MPN.
"""
from __future__ import annotations

import re

from . import cache, http
from .model import Offer, PriceBreak

_API = "https://easyeda.com/api/products/{}/components?version=6.4.19.5"
# EasyEDA rejects a bare UA; it wants a browser-like one.
_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko)"}
_LCSC_RE = re.compile(r"^C\d+$", re.I)
_CJK = re.compile(r"\s*\([^)]*[一-鿿][^)]*\)\s*$")   # trailing "(美台)"-style suffix
_TITLE_LCSC = re.compile(r"_C\d+$")


def clean_manufacturer(name: str) -> str:
    return _CJK.sub("", name or "").strip()


def resolve(lcsc: str, *, force: bool = False) -> dict | None:
    """{mpn, manufacturer, package, lcsc, offer} for an LCSC part number, or None if the
    number is malformed / not in EasyEDA. Cached (part identity is stable)."""
    lcsc = (lcsc or "").strip().upper()
    if not _LCSC_RE.match(lcsc):
        return None
    key = f"lcsc2:{lcsc}"      # v2: also carries parametric Value + JLCPCB Part Class
    if not force:
        hit = cache.get(key, ttl=30 * 24 * 3600)      # very stable — cache a month
        if hit is not None:
            return hit or None                         # cached {} means "known miss"
    try:
        resp = http.get_json(_API.format(lcsc), headers=_HEADERS)
    except http.HttpError:
        return None
    if not resp.get("success"):
        cache.put(key, {})                             # remember the miss
        return None
    r = resp.get("result") or {}
    para = ((r.get("dataStr") or {}).get("head") or {}).get("c_para") or {}
    mpn = (para.get("Manufacturer Part") or _TITLE_LCSC.sub("", str(r.get("title") or "")) or "").strip()
    if not mpn:
        cache.put(key, {})
        return None
    lc = r.get("lcsc") or {}
    price, stock = lc.get("price"), lc.get("stock")
    offer = Offer(
        distributor="LCSC", dpn=lcsc, url=str(lc.get("url") or ""),
        stock=int(stock) if isinstance(stock, (int, float)) else None,
        moq=int(lc.get("min")) if isinstance(lc.get("min"), (int, float)) else None,
        price_breaks=[PriceBreak(int(lc.get("min") or 1), float(price))] if price else [],
    )
    out = {
        "mpn": mpn,
        "manufacturer": clean_manufacturer(str(para.get("Manufacturer") or "")),
        "package": str(para.get("package") or ""),
        "lcsc": lcsc,
        "value": str(para.get("Value") or "").strip(),                 # e.g. "10µF", "4.7kΩ", "1nF"
        "jlc_class": str(para.get("JLCPCB Part Class") or "").strip(),  # "Basic Part" | "Extended Part"
        "offer": _offer_to_dict(offer),
    }
    cache.put(key, out)
    return out


def peek(lcsc: str) -> dict | None:
    """Cached-only resolve — the last-known record for `lcsc` without any network call
    (ignores TTL). For cost roll-ups that must not hit the network on a page load. None if
    it was never resolved."""
    lcsc = (lcsc or "").strip().upper()
    if not _LCSC_RE.match(lcsc):
        return None
    hit = cache.get(f"lcsc2:{lcsc}", ttl=-1)          # ttl<0 → ignore expiry; must match resolve()'s key
    return hit or None


def resolve_offer(lcsc: str, *, force: bool = False) -> Offer | None:
    """Just the LCSC distributor Offer (price/stock), or None."""
    r = resolve(lcsc, force=force)
    return _offer_from_dict(r["offer"]) if r and r.get("offer") else None


def _offer_to_dict(o: Offer) -> dict:
    return {"distributor": o.distributor, "dpn": o.dpn, "url": o.url, "stock": o.stock,
            "moq": o.moq, "price_breaks": [{"qty": b.qty, "price": b.price} for b in o.price_breaks]}


def _offer_from_dict(d: dict) -> Offer:
    return Offer(distributor=d["distributor"], dpn=d.get("dpn", ""), url=d.get("url", ""),
                 stock=d.get("stock"), moq=d.get("moq"),
                 price_breaks=[PriceBreak(b["qty"], b["price"]) for b in d.get("price_breaks", [])])
