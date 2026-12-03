"""Tests for the distributor sourcing engine (kicad_parts.sourcing).

No network: DigiKey/Mouser normalizers run against fixture responses shaped like the
documented v4/v1 APIs. Cache + secrets tests sandbox via KICAD_PARTS_ROOT so nothing
touches the real repo.
"""
from __future__ import annotations

import json
import time

import pytest

from kicad_parts.sourcing import cache, config, digikey, engine, lcsc, mouser
from kicad_parts.sourcing.model import Offer, PartInfo, PriceBreak, normalize_lifecycle


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("KICAD_PARTS_ROOT", str(tmp_path))
    for var in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


# ── fixtures trimmed from real `kp source --raw AP2112K-3.3TRG1` responses ─────
DIGIKEY_PRODUCT = {
    "ManufacturerProductNumber": "AP2112K-3.3TRG1",
    "Manufacturer": {"Id": 31, "Name": "Diodes Incorporated"},
    "Description": {"ProductDescription": "IC REG LINEAR 3.3V 600MA SOT-25"},
    "DatasheetUrl": "https://www.diodes.com/assets/Datasheets/AP2112.pdf",
    "ProductUrl": "https://www.digikey.com/en/products/detail/x/4470746",
    "ProductStatus": {"Id": 0, "Status": "Active"},
    "QuantityAvailable": 54414,
    "ManufacturerLeadWeeks": "24",
    "Parameters": [
        {"ParameterText": "Voltage - Output (Min/Fixed)", "ValueText": "3.3V"},
        {"ParameterText": "Package / Case", "ValueText": "SC-74A, SOT-753"},
        {"ParameterText": "Supplier Device Package", "ValueText": "SOT-25"},
    ],
    "Classifications": {
        "ReachStatus": "REACH Unaffected", "RohsStatus": "ROHS3 Compliant",
        "MoistureSensitivityLevel": "3  (168 Hours)",
        "ExportControlClassNumber": "EAR99", "HtsusCode": "8542.39.0090",
    },
    "ProductVariations": [
        {"DigiKeyProductNumber": "AP2112K-3.3TRG1DITR-ND",
         "PackageType": {"Name": "Tape & Reel (TR)"}, "MinimumOrderQuantity": 3000,
         "StandardPricing": [{"BreakQuantity": 3000, "UnitPrice": 0.10136}]},
        {"DigiKeyProductNumber": "AP2112K-3.3TRG1DICT-ND",
         "PackageType": {"Name": "Cut Tape (CT)"}, "MinimumOrderQuantity": 1,
         "StandardPricing": [{"BreakQuantity": 1, "UnitPrice": 0.25},
                             {"BreakQuantity": 10, "UnitPrice": 0.171},
                             {"BreakQuantity": 100, "UnitPrice": 0.1296}]},
    ],
}

MOUSER_PART = {
    "ManufacturerPartNumber": "AP2112K-3.3TRG1",
    "Manufacturer": "Diodes Incorporated",
    "Description": "LDO Voltage Regulators 600mA CMOS LDO 50mA 3.3V 250mV",
    "DataSheetUrl": "https://www.mouser.com/datasheet/3/175/1/AP2112.pdf",
    "ProductDetailUrl": "https://www.mouser.com/ProductDetail/x",
    "LifecycleStatus": None,                       # Mouser often returns null here
    "Availability": "36201 In Stock", "AvailabilityInStock": "36201",
    "Min": "1", "Mult": "1",
    "MouserPartNumber": "621-AP2112K-3.3TRG1",
    "ROHSStatus": "RoHS Compliant",
    "PriceBreaks": [{"Quantity": 1, "Price": "$0.26", "Currency": "USD"},
                    {"Quantity": 100, "Price": "$0.134", "Currency": "USD"}],
    "LeadTime": "168 Days",
    "ProductAttributes": [{"AttributeName": "Packaging", "AttributeValue": "Reel"},
                          {"AttributeName": "Packaging", "AttributeValue": "Cut Tape"}],
    "ProductCompliance": [{"ComplianceName": "USHTS", "ComplianceValue": "8542390090"},
                          {"ComplianceName": "ECCN", "ComplianceValue": "EAR99"}],
    "TradeCompliance": [{"ComplianceName": "Country of Origin", "ComplianceValue": "China"}],
}


# ── normalizers ───────────────────────────────────────────────────────────────
def test_digikey_normalize_physical_package_price_and_compliance():
    info = digikey._to_partinfo(DIGIKEY_PRODUCT, "AP2112K-3.3TRG1")
    assert info.mpn == "AP2112K-3.3TRG1" and info.manufacturer == "Diodes Incorporated"
    assert info.lifecycle == "Active" and info.source == "DigiKey"
    assert info.package == "SOT-25"                   # physical package, NOT "Cut Tape (CT)"
    assert (info.rohs, info.reach, info.msl) == ("Y", "Y", "3")
    assert info.eccn == "EAR99" and info.hts_code == "8542.39.0090"
    o = info.offer("DigiKey")
    assert o.dpn == "AP2112K-3.3TRG1DICT-ND"          # Cut Tape variation preferred
    assert o.stock == 54414 and o.moq == 1
    assert o.packaging == "Cut Tape (CT)" and o.lead_time == "24 weeks"
    assert [(b.qty, b.price) for b in o.price_breaks] == [(1, 0.25), (10, 0.171), (100, 0.1296)]


def test_mouser_normalize_money_availability_and_compliance():
    info = mouser._to_partinfo(MOUSER_PART, "AP2112K-3.3TRG1")
    assert info.lifecycle == "Unknown"                # LifecycleStatus was null
    assert info.rohs == "Y" and info.hts_code == "8542390090" and info.eccn == "EAR99"
    assert info.country_of_origin == "China"
    o = info.offer("Mouser")
    assert o.dpn == "621-AP2112K-3.3TRG1" and o.stock == 36201
    assert o.moq == 1 and o.order_multiple == 1 and o.lead_time == "168 Days"
    assert [(b.qty, b.price) for b in o.price_breaks] == [(1, 0.26), (100, 0.134)]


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
    assert f["lifecycle_status"] == "Active" and f["package_size"] == "SOT-25"
    assert f["rohs"] == "Y" and f["eccn"] == "EAR99" and f["hts_code"] == "8542.39.0090"
    assert f["preferred_distributor"] == "DigiKey" and f["preferred_dpn"] == "AP2112K-3.3TRG1DICT-ND"
    assert f["distributor_2"] == "Mouser" and f["dpn_2"] == "621-AP2112K-3.3TRG1"
    assert f["unit_cost_1"] == 0.25 and f["unit_cost_100"] == 0.1296 and f["unit_cost"] == 0.25
    assert f["stock"] == "54414"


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
    assert (sandbox / ".sourcing-cache" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    # age the entry past its TTL by rewriting the timestamp
    p = cache._path("k")
    rec = json.loads(p.read_text(encoding="utf-8")); rec["_ts"] = time.time() - 10_000; p.write_text(json.dumps(rec), encoding="utf-8")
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
        "digikey_client_id: fileid\ndigikey_client_secret: filesecret\nmouser_api_key: filekey\n", encoding="utf-8")
    assert config.digikey_credentials() == ("fileid", "filesecret")
    assert config.mouser_api_key() == "filekey"


def test_enrich_requires_credentials(sandbox):
    with pytest.raises(engine.SourcingError):
        engine.enrich("SOME-MPN")


# ── LCSC → MPN resolution (EasyEDA), http mocked ──────────────────────────────
EASYEDA_OK = {"success": True, "result": {
    "title": "AP2112K-3.3TRG1",
    "dataStr": {"head": {"c_para": {"Manufacturer Part": "AP2112K-3.3TRG1",
                                    "Manufacturer": "DIODES(美台)", "package": "SOT-25-5"}}},
    "lcsc": {"number": "C51118", "price": 0.2377, "stock": 2978, "min": 1,
             "url": "https://lcsc.com/product-detail/x.html"}}}


def test_lcsc_resolve_maps_mpn_offer_and_cleans_manufacturer(sandbox, monkeypatch):
    monkeypatch.setattr("kicad_parts.sourcing.http.get_json", lambda url, **kw: EASYEDA_OK)
    r = lcsc.resolve("c51118")                              # case-insensitive
    assert r["mpn"] == "AP2112K-3.3TRG1" and r["manufacturer"] == "DIODES"   # CJK suffix stripped
    assert r["package"] == "SOT-25-5" and r["lcsc"] == "C51118"
    o = r["offer"]
    assert o["distributor"] == "LCSC" and o["dpn"] == "C51118" and o["stock"] == 2978
    assert o["price_breaks"] == [{"qty": 1, "price": 0.2377}]


def test_lcsc_resolve_miss_and_malformed(sandbox, monkeypatch):
    monkeypatch.setattr("kicad_parts.sourcing.http.get_json",
                        lambda url, **kw: {"success": False, "code": 404})
    assert lcsc.resolve("C7437410") is None                # EasyEDA 404 → miss
    assert lcsc.resolve("not-an-lcsc") is None             # malformed → no request, None


def test_lcsc_resolve_caches_hits_and_misses(sandbox, monkeypatch):
    calls = {"n": 0}
    def fake(url, **kw):
        calls["n"] += 1
        return EASYEDA_OK
    monkeypatch.setattr("kicad_parts.sourcing.http.get_json", fake)
    lcsc.resolve("C51118"); lcsc.resolve("C51118")
    assert calls["n"] == 1                                  # second call served from cache
