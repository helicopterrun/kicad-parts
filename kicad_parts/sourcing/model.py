"""model — the vendor-neutral part record the distributor clients normalise into.

DigiKey and Mouser return very different JSON; each client maps its response into these
dataclasses so the rest of the system sees one shape. `to_bom_fields()` then projects a
`PartInfo` onto the Master-BOM field keys in `..bom`, so enrichment fills a BOM line.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


# Vendor lifecycle strings → the BOM's `lifecycle_status` vocabulary (bom.VALIDATION_LISTS).
# Ordered most-specific / negative first: "Not Recommended for New Designs" must resolve to
# NRND, not match a bare "new"/"active" alias (hence no bare "new" rule, and negatives lead).
_LIFECYCLE_RULES = [
    ("obsolete", "Obsolete"), ("discontinued", "Obsolete"),
    ("not recommended", "NRND"), ("nrnd", "NRND"),
    ("end of life", "EOL"), ("last time buy", "EOL"), ("eol", "EOL"),
    ("active", "Active"), ("production", "Active"), ("new product", "Active"),
]


def normalize_lifecycle(raw: str) -> str:
    s = (raw or "").strip().lower()
    if not s:
        return "Unknown"
    for needle, out in _LIFECYCLE_RULES:
        if needle in s:
            return out
    return "Unknown"


def normalize_compliance(raw: str) -> str:
    """A RoHS/REACH status string → the BOM's yes_no_unknown vocab (Y/N/Unknown)."""
    s = (raw or "").strip().lower()
    if not s:
        return "Unknown"
    if s.startswith("non") or "not " in s or "non-" in s:
        return "N"
    if any(w in s for w in ("compliant", "unaffected", "exempt")):
        return "Y"
    return "Unknown"


def normalize_msl(raw: str) -> str:
    """A moisture-sensitivity string ('3  (168 Hours)') → the leading MSL level ('3')."""
    import re
    m = re.match(r"\s*(\d[A-Za-z]?)", str(raw or ""))
    return m.group(1).upper() if m else ""


@dataclass
class PriceBreak:
    qty: int
    price: float
    currency: str = "USD"


@dataclass
class Offer:
    """One distributor's offer for a part."""
    distributor: str                    # "DigiKey" | "Mouser" | "LCSC"
    dpn: str = ""                       # distributor part number
    url: str = ""
    stock: int | None = None
    moq: int | None = None
    order_multiple: int | None = None
    packaging: str = ""
    lead_time: str = ""
    price_breaks: list[PriceBreak] = field(default_factory=list)

    def unit_price_at(self, qty: int) -> float | None:
        """Unit price for a purchase of `qty` — the highest break ≤ qty (price breaks are
        ascending by quantity)."""
        chosen = None
        for pb in sorted(self.price_breaks, key=lambda b: b.qty):
            if pb.qty <= qty:
                chosen = pb.price
            else:
                break
        return chosen if chosen is not None else (
            self.price_breaks[0].price if self.price_breaks else None)


@dataclass
class PartInfo:
    """A normalised part record assembled from one or more distributor responses."""
    mpn: str
    manufacturer: str = ""
    description: str = ""
    datasheet_url: str = ""
    product_url: str = ""
    image_url: str = ""                 # distributor product photo (DigiKey PhotoUrl / Mouser ImagePath)
    package: str = ""                   # physical package (e.g. SOT-25), not the reel format
    lifecycle: str = "Unknown"
    # compliance / logistics (the BOM model has columns for all of these)
    rohs: str = "Unknown"               # Y | N | Unknown
    reach: str = "Unknown"
    msl: str = ""                       # moisture sensitivity level (1..6)
    eccn: str = ""
    hts_code: str = ""
    country_of_origin: str = ""
    parameters: dict[str, str] = field(default_factory=dict)
    offers: list[Offer] = field(default_factory=list)
    source: str = ""                    # which vendor answered first
    fetched_at: str = ""                # iso timestamp (set by enrich())

    def offer(self, distributor: str) -> Offer | None:
        return next((o for o in self.offers if o.distributor == distributor), None)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "PartInfo":
        offers = [Offer(**{**o, "price_breaks": [PriceBreak(**b) for b in o.get("price_breaks", [])]})
                  for o in d.get("offers", [])]
        return cls(**{**d, "offers": offers})

    # -- projection onto the Master-BOM field model (bom.BY_KEY keys) --------------
    def to_bom_fields(self, prefer: tuple[str, ...] = ("DigiKey", "Mouser", "LCSC")) -> dict:
        """A dict of Master-BOM field keys → values, ready to merge onto a BOM line. The
        preferred distributor is the first of `prefer` that has an offer; a second offer
        fills Distributor 2. Price breaks fill Unit Cost @ 1/10/100/1k."""
        ordered = [o for name in prefer for o in self.offers if o.distributor == name]
        ordered += [o for o in self.offers if o not in ordered]
        out: dict = {
            "manufacturer": self.manufacturer,
            "mpn": self.mpn,
            "description": self.description,
            "datasheet_url": self.datasheet_url,
            "manufacturer_part_url": self.product_url,
            "image_url": self.image_url,
            "package_size": self.package,
            "lifecycle_status": self.lifecycle,
            "rohs": self.rohs,
            "reach": self.reach,
            "msl": self.msl,
            "eccn": self.eccn,
            "hts_code": self.hts_code,
            "country_of_origin": self.country_of_origin,
            "last_verified_date": self.fetched_at,
            "source": self.source,
        }
        # Only emit fields we actually resolved — never overwrite a BOM value with "" /
        # "Unknown". (mpn is always present.)
        out = {k: v for k, v in out.items() if v not in ("", "Unknown")}
        if ordered:
            p = ordered[0]
            out.update(preferred_distributor=p.distributor, preferred_dpn=p.dpn,
                       distributor_url=p.url, packaging=p.packaging, lead_time=p.lead_time)
            if p.stock is not None:
                out["stock"] = str(p.stock)
            if p.moq is not None:
                out["moq"] = p.moq
            if p.order_multiple is not None:
                out["order_multiple"] = p.order_multiple
            for qty, key in ((1, "unit_cost_1"), (10, "unit_cost_10"),
                             (100, "unit_cost_100"), (1000, "unit_cost_1k")):
                up = p.unit_price_at(qty)
                if up is not None:
                    out[key] = up
            up1 = p.unit_price_at(1)
            if up1 is not None:
                out["unit_cost"] = up1
        if len(ordered) > 1:
            s = ordered[1]
            out.update(distributor_2=s.distributor, dpn_2=s.dpn, distributor_2_url=s.url)
        return out
