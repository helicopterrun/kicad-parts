"""sourcing — live distributor part data (DigiKey, Mouser) for the BOM builder.

Enrich-by-MPN: given a manufacturer part number, query DigiKey first (then Mouser as a
fallback), normalise both vendors' responses into one `PartInfo`, and file-cache it. The
result maps onto the Master-BOM field model in `..bom`, so the cockpit BOM tab can fill a
line's manufacturer / datasheet / package / lifecycle / distributor DPN / stock / price
breaks from a single click instead of by hand.

Stdlib-only HTTP (urllib, like kicad-bench's datasheet fetcher); credentials load from a
gitignored `secrets.yaml` (or env vars). Everything here is an optional feature — install
with `pip install kicad-parts[sourcing]` (adds PyYAML for the secrets file).
"""
from __future__ import annotations

from .model import Offer, PartInfo, PriceBreak
from .engine import SourcingError, enrich

__all__ = ["enrich", "PartInfo", "Offer", "PriceBreak", "SourcingError"]
