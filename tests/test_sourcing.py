"""Tests for the distributor sourcing engine (kicad_parts.sourcing).

No network: DigiKey/Mouser normalizers run against fixture responses shaped like the
documented v4/v1 APIs. Cache + secrets tests sandbox via KICAD_PARTS_ROOT so nothing
touches the real repo.
"""
from __future__ import annotations

import json
import time

import pytest

from kicad_parts.sourcing import cache, config, digikey, engine, mouser
from kicad_parts.sourcing.model import Offer, PartInfo, PriceBreak, normalize_lifecycle


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_PARTS_ROOT", str(tmp_path))
    for var in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


# ── fixtures shaped like the real API responses ────────────────────────────────
DIGIKEY_PRODUCT = {
    "ManufacturerProductNumber": "AP2112K-3.3TRG1",
    "Manufacturer": {"Id": 123, "Name": "Diodes Incorporated"},
    "Description": {"ProductDescription": "IC REG LINEAR 3.3V 600MA SOT23-5"},
    "DatasheetUrl": "https://www.diodes.com/AP2112.pdf",
    "ProductUrl": "https://www.digikey.com/en/products/detail/x",
    "ProductStatus": {"Id": 0, "Status": "Active"},
    "QuantityAvailable": 50000,
    "Parameters": [{"ParameterText": "Voltage - Output", "ValueText": "3.3V"}],
    "ProductVariations": [
        {"DigiKeyProductNumber": "AP2112K-3.3TRG1DICT-ND",
         "PackageType": {"Name": "Cut Tape (CT)"}, "MinimumOrderQuantity": 1,
         "StandardPricing": [{"BreakQuantity": 1, "UnitPrice": 0.47},
                             {"BreakQuantity": 100, "UnitPrice": 0.25}]},
        {"DigiKeyProductNumber": "AP2112K-3.3TRG1DITR-ND",
         "PackageType": {"Name": "Tape & Reel (TR)"},
         "StandardPricing": [{"BreakQuantity": 3000, "UnitPrice": 0.10}]},
    ],
}

MOUSER_PART = {
    "ManufacturerPartNumber": "AP2112K-3.3TRG1",
    "Manufacturer": "Diodes Incorporated",
    "Description": "LDO Voltage Regulators 3.3V 600mA",
    "DataSheetUrl": "https://www.mouser.com/ap2112.pdf",
    "ProductDetailUrl": "https://www.mouser.com/ProductDetail/x",
    "LifecycleStatus": "Active",
    "Availability": "12500 In Stock",
    "Min": "1", "Mult": "1",
    "MouserPartNumber": "621-AP2112K-3.3TRG1",
    "PriceBreaks": [{"Quantity": 1, "Price": "$0.52", "Currency": "USD"},
                    {"Quantity": 100, "Price": "$0.30", "Currency": "USD"}],
    "LeadTime": "28 Days",
}


# ── normalizers ───────────────────────────────────────────────────────────────
def test_digikey_normalize_picks_cut_tape_and_prices():
    info = digikey._to_partinfo(DIGIKEY_PRODUCT, "AP2112K-3.3TRG1")
    assert info.mpn == "AP2112K-3.3TRG1" and info.manufacturer == "Diodes Incorporated"
    assert info.lifecycle == "Active" and info.source == "DigiKey"
    assert info.parameters["Voltage - Output"] == "3.3V"
    o = info.offer("DigiKey")
    assert o.dpn == "AP2112K-3.3TRG1DICT-ND"          # Cut Tape variation preferred
    assert o.stock == 50000 and o.moq == 1
    assert [(b.qty, b.price) for b in o.price_breaks] == [(1, 0.47), (100, 0.25)]
    assert info.package == "Cut Tape (CT)"


def test_mouser_normalize_parses_money_and_availability():
    info = mouser._to_partinfo(MOUSER_PART, "AP2112K-3.3TRG1")
    o = info.offer("Mouser")
    assert o.dpn == "621-AP2112K-3.3TRG1" and o.stock == 12500
    assert o.moq == 1 and o.order_multiple == 1 and o.lead_time == "28 Days"
    assert [(b.qty, b.price) for b in o.price_breaks] == [(1, 0.52), (100, 0.30)]


@pytest.mark.parametrize("raw,expected", [
    ("Active", "Active"), ("New Product", "Active"),
    ("Not Recommended for New Designs", "NRND"), ("Obsolete", "Obsolete"),
    ("End of Life", "EOL"), ("", "Unknown"), ("weird", "Unknown"),
])
def test_normalize_lifecycle(raw, expected):
    assert normalize_lifecycle(raw) == expected


# ── price-break selection + BOM projection ────────────────────────────────────
def test_offer_unit_price_at_uses_highest_break_at_or_below_qty():
    o = Offer("DigiKey", price_breaks=[PriceBreak(1, 0.47), PriceBreak(100, 0.25), PriceBreak(1000, 0.10)])
    assert o.unit_price_at(1) == 0.47
    assert o.unit_price_at(50) == 0.47      # below the 100 break
    assert o.unit_price_at(100) == 0.25
    assert o.unit_price_at(5000) == 0.10


def test_to_bom_fields_maps_preferred_and_second_distributor():
    info = digikey._to_partinfo(DIGIKEY_PRODUCT, "AP2112K-3.3TRG1")
    info.offers.append(mouser._to_partinfo(MOUSER_PART, "AP2112K-3.3TRG1").offer("Mouser"))
    f = info.to_bom_fields()
    assert f["mpn"] == "AP2112K-3.3TRG1" and f["manufacturer"] == "Diodes Incorporated"
    assert f["lifecycle_status"] == "Active" and f["package_size"] == "Cut Tape (CT)"
    assert f["preferred_distributor"] == "DigiKey" and f["preferred_dpn"] == "AP2112K-3.3TRG1DICT-ND"
    assert f["distributor_2"] == "Mouser" and f["dpn_2"] == "621-AP2112K-3.3TRG1"
    assert f["unit_cost_1"] == 0.47 and f["unit_cost_100"] == 0.25 and f["unit_cost"] == 0.47
    assert f["stock"] == "50000"


# ── merge ─────────────────────────────────────────────────────────────────────
def test_merge_combines_offers_and_backfills():
    dk = PartInfo(mpn="X", manufacturer="Acme", source="DigiKey",
                  offers=[Offer("DigiKey", dpn="DK1")])
    mo = PartInfo(mpn="X", manufacturer="Acme", datasheet_url="http://ds", package="SOT-23",
                  source="Mouser", offers=[Offer("Mouser", dpn="MO1")])
    merged = engine._merge([dk, mo])
    assert merged.source == "DigiKey"                       # primary = first
    assert {o.distributor for o in merged.offers} == {"DigiKey", "Mouser"}
    assert merged.datasheet_url == "http://ds" and merged.package == "SOT-23"   # backfilled


# ── cache ─────────────────────────────────────────────────────────────────────
def test_cache_roundtrip_and_ttl(sandbox):
    cache.put("k", {"a": 1})
    assert cache.get("k") == {"a": 1}
    assert cache.get("missing") is None
    assert (sandbox / ".sourcing-cache" / ".gitignore").read_text() == "*\n"
    # age the entry past its TTL by rewriting the timestamp
    p = cache._path("k")
    rec = json.loads(p.read_text()); rec["_ts"] = time.time() - 10_000; p.write_text(json.dumps(rec))
    assert cache.get("k", ttl=3600) is None                 # expired
    assert cache.get("k", ttl=-1) == {"a": 1}               # ttl<0 disables expiry


# ── secrets / config ──────────────────────────────────────────────────────────
def test_config_env_precedence_and_missing(sandbox, monkeypatch):
    with pytest.raises(config.SecretsError):
        config.digikey_credentials()
    assert not config.have_digikey() and not config.have_mouser()
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "id123")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "sec456")
    monkeypatch.setenv("MOUSER_API_KEY", "mkey")
    assert config.digikey_credentials() == ("id123", "sec456")
    assert config.mouser_api_key() == "mkey"
    assert config.have_digikey() and config.have_mouser()


def test_config_reads_secrets_yaml(sandbox):
    (sandbox / "secrets.yaml").write_text(
        "digikey_client_id: fileid\ndigikey_client_secret: filesecret\nmouser_api_key: filekey\n")
    assert config.digikey_credentials() == ("fileid", "filesecret")
    assert config.mouser_api_key() == "filekey"


def test_enrich_requires_credentials(sandbox):
    with pytest.raises(engine.SourcingError):
        engine.enrich("SOME-MPN")
