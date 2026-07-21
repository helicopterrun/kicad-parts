"""Board-scoped cockpit datasheet import helpers."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from kicad_parts.cockpit.routers import board


class DummyState:
    def __init__(self, root):
        self.cfg = SimpleNamespace(root=root)
        self.lock = threading.RLock()
        self._ds_meta = {"old": {}}
        self._ds_text = {"old": []}
        self._parts_cache = {"old": True}
        self._parts_sig_val = ("old",)


def test_store_datasheet_writes_pdf_ingests_and_clears_caches(tmp_path, monkeypatch):
    st = DummyState(tmp_path)
    monkeypatch.setattr(board.dsmod, "_ingest_one",
                        lambda pdf, root, source_url="", dpi=150, force=True:
                        {"manifest": {"page_count": 4, "figures": ["a", "b"]}})

    res = board._store_datasheet(st, "../bad name", b"%PDF-1.4\n%%EOF\n")

    assert res == {"ok": True, "name": "Datasheets/bad_name.pdf",
                   "path": str(tmp_path / "Datasheets" / "bad_name.pdf"),
                   "ingested": True, "pages": 4, "figures": 2}
    assert (tmp_path / "Datasheets" / "bad_name.pdf").read_bytes().startswith(b"%PDF")
    assert st._ds_meta == {} and st._ds_text == {}
    assert st._parts_cache is None and st._parts_sig_val is None


def test_store_datasheet_rejects_non_pdf(tmp_path):
    with pytest.raises(HTTPException) as got:
        board._store_datasheet(DummyState(tmp_path), "note.txt", b"not a pdf")
    assert got.value.status_code == 400
    assert got.value.detail == "datasheet must be a PDF"


def test_datasheet_import_downloads_to_board_datasheets(tmp_path, monkeypatch):
    st = DummyState(tmp_path)
    monkeypatch.setattr(board.dsmod, "_ingest_one",
                        lambda pdf, root, source_url="", dpi=150, force=True:
                        {"manifest": {"page_count": 1, "figures": []}})

    def fake_download(url, dest, root):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"%PDF-1.4\nfrom url\n%%EOF\n")
        return dest

    monkeypatch.setattr(board.dsmod, "_download", fake_download)

    res = board.datasheet_import({"url": "https://example.com/vendor.pdf", "name": "pulled"}, st)

    assert res["name"] == "Datasheets/pulled.pdf"
    assert res["ingested"] is True and res["pages"] == 1
    assert (tmp_path / "Datasheets" / "pulled.pdf").read_bytes().startswith(b"%PDF")


def test_datasheet_import_rejects_non_http_url(tmp_path):
    with pytest.raises(HTTPException) as got:
        board.datasheet_import({"url": "file:///tmp/ds.pdf"}, DummyState(tmp_path))
    assert got.value.status_code == 400
    assert got.value.detail == "url must start with http:// or https://"
