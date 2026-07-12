"""Tests for the product-image resolve + local cache (kicad_parts.sourcing.images).

Offline: enrich / lcsc.resolve / http.request are monkeypatched, so the resolve→download→
cache→negative-marker logic is exercised without the network.
"""
from __future__ import annotations

import pytest

from kicad_parts.sourcing import cache, images
from kicad_parts.sourcing.model import PartInfo

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8    # a byte string that sniffs as image/png


@pytest.fixture(autouse=True)
def _tmp_cache(tmp_path, monkeypatch):
    """Point the sourcing cache at a temp dir so image files don't touch the repo."""
    monkeypatch.setattr(cache, "cache_dir", lambda: tmp_path)
    yield


def test_get_image_downloads_and_caches(monkeypatch):
    calls = {"http": 0, "enrich": 0}
    def fake_enrich(mpn):
        calls["enrich"] += 1
        return PartInfo(mpn=mpn, image_url="https://cdn/x.png")
    def fake_http(method, url, **kw):
        calls["http"] += 1
        return _PNG
    monkeypatch.setattr("kicad_parts.sourcing.enrich", fake_enrich)
    monkeypatch.setattr("kicad_parts.sourcing.http.request", fake_http)

    data, media = images.get_image("AP2112K-3.3TRG1")
    assert data == _PNG and media == "image/png"
    # second call is served from disk — no repeat enrich / download
    again = images.get_image("AP2112K-3.3TRG1")
    assert again == (_PNG, "image/png")
    assert calls == {"http": 1, "enrich": 1}


def test_get_image_resolves_from_lcsc(monkeypatch):
    monkeypatch.setattr("kicad_parts.sourcing.lcsc.resolve", lambda pn, **kw: {"mpn": "REALMPN"})
    monkeypatch.setattr("kicad_parts.sourcing.enrich",
                        lambda mpn: PartInfo(mpn=mpn, image_url="https://cdn/y.png") if mpn == "REALMPN" else None)
    monkeypatch.setattr("kicad_parts.sourcing.http.request", lambda *a, **k: _PNG)
    assert images.get_image("", "C51118") == (_PNG, "image/png")


def test_photoless_part_caches_negative(monkeypatch):
    calls = {"enrich": 0}
    def fake_enrich(mpn):
        calls["enrich"] += 1
        return PartInfo(mpn=mpn, image_url="")     # found, but no photo
    monkeypatch.setattr("kicad_parts.sourcing.enrich", fake_enrich)
    assert images.get_image("NOPHOTO") is None
    assert images.get_image("NOPHOTO") is None     # served from the negative marker
    assert calls["enrich"] == 1                     # not re-resolved


def test_unresolvable_lcsc_caches_negative(monkeypatch):
    """An LCSC# that maps to no MPN must be cached so a reload doesn't re-hit EasyEDA."""
    calls = {"resolve": 0}
    def fake_resolve(pn, **kw):
        calls["resolve"] += 1
        return None
    monkeypatch.setattr("kicad_parts.sourcing.lcsc.resolve", fake_resolve)
    assert images.get_image("", "C999") is None
    assert images.get_image("", "C999") is None    # served from the negative marker
    assert calls["resolve"] == 1                     # not re-resolved on the second view


def test_not_carried_caches_negative(monkeypatch):
    """A part no distributor carries is cached, so reloads don't re-enrich it."""
    calls = {"enrich": 0}
    def fake_enrich(mpn):
        calls["enrich"] += 1
        return None
    monkeypatch.setattr("kicad_parts.sourcing.enrich", fake_enrich)
    assert images.get_image("UNCARRIED-MPN") is None
    assert images.get_image("UNCARRIED-MPN") is None
    assert calls["enrich"] == 1


def test_unresolved_is_not_cached(monkeypatch):
    """No credentials / no match must NOT be cached — a later retry can still succeed."""
    from kicad_parts.sourcing import SourcingError
    def boom(mpn):
        raise SourcingError("no creds")
    monkeypatch.setattr("kicad_parts.sourcing.enrich", boom)
    assert images.get_image("MPN1") is None
    # now creds "arrive": same key resolves + downloads (proves nothing was cached)
    monkeypatch.setattr("kicad_parts.sourcing.enrich", lambda mpn: PartInfo(mpn=mpn, image_url="https://cdn/z.png"))
    monkeypatch.setattr("kicad_parts.sourcing.http.request", lambda *a, **k: _PNG)
    assert images.get_image("MPN1") == (_PNG, "image/png")
