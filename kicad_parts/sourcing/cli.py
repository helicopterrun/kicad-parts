"""cli — `kp source <MPN>`: enrich a part from DigiKey/Mouser and print it.

The standalone entry point for the sourcing engine — lets you validate credentials and the
vendor field-mapping (`--raw`) before it's wired into the cockpit BOM tab.
"""
from __future__ import annotations

import json

from . import config, digikey, engine, mouser


def add_parser(sub) -> None:
    p = sub.add_parser("source", help="look up live distributor data for an MPN (DigiKey/Mouser)")
    p.add_argument("mpn", help="manufacturer part number to enrich")
    p.add_argument("--raw", action="store_true", help="dump each vendor's raw JSON response")
    p.add_argument("--json", action="store_true", dest="as_json", help="print the normalized PartInfo as JSON")
    p.add_argument("--bom-fields", action="store_true", dest="bom_fields", help="print the Master-BOM field mapping")
    p.add_argument("--force", action="store_true", help="bypass the cache")
    p.add_argument("--distributor", choices=("DigiKey", "Mouser"), help="restrict to one vendor")
    p.set_defaults(func=_run)


def _run(args) -> int:
    dists = [args.distributor] if args.distributor else None

    if args.raw:
        want = dists or engine.available_distributors()
        if not want:
            print(_no_creds()); return 2
        out = {}
        if "DigiKey" in want and config.have_digikey():
            out["DigiKey"] = digikey.search_raw(args.mpn)
        if "Mouser" in want and config.have_mouser():
            out["Mouser"] = mouser.search_raw(args.mpn)
        print(json.dumps(out, indent=2))
        return 0

    try:
        info = engine.enrich(args.mpn, force=args.force, distributors=dists)
    except engine.SourcingError as e:
        print(f"error: {e}"); return 2
    if info is None:
        print(f"no distributor result for {args.mpn!r} "
              f"(searched: {', '.join(dists or engine.available_distributors()) or 'none'})")
        return 1

    if args.as_json:
        print(json.dumps(info.to_dict(), indent=2)); return 0
    if args.bom_fields:
        print(json.dumps(info.to_bom_fields(), indent=2)); return 0
    _print_human(info)
    return 0


def _no_creds() -> str:
    return (f"error: no distributor credentials configured — set digikey_* / mouser_api_key "
            f"in {config.secrets_path()} (see secrets.yaml.example)")


def _print_human(info) -> None:
    print(f"{info.mpn}  —  {info.manufacturer}")
    if info.description:
        print(f"  {info.description}")
    print(f"  lifecycle: {info.lifecycle}    package: {info.package or '—'}    (via {info.source})")
    if info.datasheet_url:
        print(f"  datasheet: {info.datasheet_url}")
    for o in info.offers:
        stock = f"{o.stock:,}" if o.stock is not None else "?"
        p1 = o.unit_price_at(1)
        p100 = o.unit_price_at(100)
        price = f"@1 ${p1:.4f}" if p1 is not None else "no price"
        if p100 is not None and p100 != p1:
            price += f"  @100 ${p100:.4f}"
        print(f"  · {o.distributor:8} {o.dpn or '—':20} stock {stock:>10}   {price}")
