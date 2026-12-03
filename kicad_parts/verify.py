"""verify.py — `kp verify`, a headless end-to-end self-test.

Runs every subsystem against an isolated temp data root (and a temp KiCad config only for
the lib-table check) so it never mutates real catalogs, the House library, or the global
lib-tables. Exit 0 if all checks pass, 1 otherwise.
"""
from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from pathlib import Path

# The real workspace (kicad-stack), captured before the sandbox redirects the parts
# root: <workspace>/kicad-parts/kicad_parts/verify.py. Optional checks against sibling
# repos look here first, then in /root (the original author's layout).
_WORKSPACE = Path(os.environ.get("KICAD_COCKPIT_WORKSPACE")
                  or Path(__file__).resolve().parents[2])


def _sibling(rel: str) -> Path | None:
    for base in (_WORKSPACE, Path("/root")):
        p = base / rel
        if p.exists():
            return p
    return None


@contextlib.contextmanager
def _temp_xdg():
    """Point XDG_CONFIG_HOME at a temp dir with empty global lib-tables, then restore."""
    old = os.environ.get("XDG_CONFIG_HOME")
    old_kc = os.environ.pop("KICAD_CONFIG_HOME", None)  # would bypass the sandbox
    d = tempfile.mkdtemp(prefix="kpverify-xdg-")
    cfg = Path(d) / "kicad" / "10.99"
    cfg.mkdir(parents=True)
    (cfg / "sym-lib-table").write_text("", encoding="utf-8")
    (cfg / "fp-lib-table").write_text("", encoding="utf-8")
    os.environ["XDG_CONFIG_HOME"] = d
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = old
        if old_kc is not None:
            os.environ["KICAD_CONFIG_HOME"] = old_kc
        shutil.rmtree(d, ignore_errors=True)


def _run(root: Path) -> list[tuple[bool, str, str]]:
    from . import index, catalog, scaffold, preview, libtable
    from kicad_bench.core import footprints as fp
    results: list[tuple[bool, str, str]] = []

    def check(name, fn):
        try:
            results.append((True, name, fn()))
        except Exception as e:  # noqa: BLE001
            results.append((False, name, f"{type(e).__name__}: {e}"))

    def c_index():
        recs = index.build(force=True)
        assert len(recs) > 20000, f"only {len(recs)} symbols indexed"
        hits = index.search("ldo 3.3v sot-223", records=recs, limit=5)
        assert any("Regulator_Linear" in r.lib_id for _, r in hits), "expected a Regulator_Linear hit"
        return f"{len(recs)} symbols indexed; search ranks LDOs"

    def c_preview():
        svg = preview.export_sym_svg("Regulator_Linear:AMS1117-3.3")  # a derived (extends) symbol
        assert b"<svg" in svg or svg.lstrip().startswith(b"<?xml"), "not an SVG"
        return f"derived stock symbol renders ({len(svg)} bytes)"

    def c_scaffold():
        pins = [{"number": str(i + 1), "name": n, "etype": t} for i, (n, t) in enumerate(
            [("VIN", "power_in"), ("GND", "power_in"), ("EN", "input"),
             ("FB", "input"), ("SW", "output"), ("BST", "passive")])]
        r = scaffold.scaffold({"name": "VERIFY_PART", "value": "VERIFY",
                               "fp_filters": "*SOT*23*6*"}, pins)
        assert not r["style_issues"], f"style issues: {r['style_issues']}"
        svg = preview.export_sym_svg("House:VERIFY_PART")
        assert b"<svg" in svg or svg.lstrip().startswith(b"<?xml"), "house symbol won't render"
        mod = fp.system_footprint_dir() / "Package_TO_SOT_SMD.pretty" / "SOT-23-6.kicad_mod"
        assert fp.pad_count(mod) == 6, "SOT-23-6 pad count != 6 pins"
        return "scaffold valid, on-grid, renders; pad==pin"

    def c_libtable():
        with _temp_xdg():
            a = libtable.init_stock()
            assert len(a["symbols"]) >= 200, f"only {len(a['symbols'])} stock syms registered"
            libtable.register_house()
            b = libtable.init_stock()
            assert len(b["symbols"]) == 0, "init-libs not idempotent"
        return f"{len(a['symbols'])} stock syms + House registered, idempotent"

    def c_standard():
        from . import standard
        items = standard.load()
        bad = [e["id"] for e in items if not all(standard.resolves(e))]
        assert not bad, f"unresolved standard parts: {bad}"
        ok, rid = standard.add_to_wishlist(items[0]["id"])
        assert ok, f"add_to_wishlist failed: {rid}"
        row = catalog.find(rid)
        assert row and row["stage"] == "wishlist", "standard add did not land in wishlist"
        return f"{len(items)} standard parts resolve; add → wishlist works"

    def c_stage_sync():
        # a scaffolded House part bound to a matching footprint (pad==pin)
        catalog.upsert({"mpn": "VERIFY-001", "lib_id": "House:VERIFY_PART",
                        "fp_id": "House:SOT-23-6", "value": "VERIFY",
                        "symbol_source": "house", "pin_count": "6", "pad_count": "6",
                        "stage": "workbench"})
        proj = root / "proj"
        proj.mkdir(exist_ok=True)
        src = _sibling("usb-uart-bridge-v1/approved_parts.csv")
        if src:
            shutil.copyfile(src, proj / "approved_parts.csv")
        else:
            (proj / "approved_parts.csv").write_text(",".join(catalog.APPROVED_COLS) + "\n", encoding="utf-8")
        refused, _ = catalog.sync_to_project("VERIFY-001", proj)
        assert not refused, "sync must be refused before the Library stage"
        ok, missing = catalog.promote("VERIFY-001")
        assert ok, f"promote failed: {missing}"
        changed, msg = catalog.sync_to_project("VERIFY-001", proj)
        assert changed, msg
        vbs = _sibling("design-block-generator/validate_block_spec.py")
        if vbs:
            import importlib.util
            spec = importlib.util.spec_from_file_location("vbs", vbs)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            approved = set(m._load_one_csv(proj / "approved_parts.csv"))
            assert "VERIFY-001" in approved, "synced row not loadable by the design-block gate"
            return "sync gated to Library; promote→sync loads in design-block-generator gate"
        return "sync gated to Library; promote→sync OK (validate_block_spec.py absent)"

    def c_ui_backend():
        # catalog.delete round-trip
        catalog.upsert({"mpn": "DEL-1", "lib_id": "Device:R", "stage": "wishlist"})
        assert catalog.find("DEL-1"), "upsert failed"
        assert catalog.delete("DEL-1"), "delete returned False"
        assert not catalog.find("DEL-1"), "row still present after delete"
        # symbol pins (with name/number/type), resolving extends
        pins = preview.symbol_pins("Device:R")
        assert pins is not None and len(pins) == 2, f"Device:R pins={pins}"
        # datasheet discovery + render (guarded on poppler)
        if shutil.which("pdftoppm") and shutil.which("pdftotext"):
            from kicad_bench import datasheet as dsmod
            src = None
            for rel in ("lvds-driver-v1", "usb-uart-bridge-v1"):
                d = _sibling(rel)
                src = src or (next(iter(d.rglob("*.pdf")), None) if d else None)
            if src:
                dd = root / "Datasheets"
                dd.mkdir(exist_ok=True)
                shutil.copyfile(src, dd / "v.pdf")
                pdfs = dsmod._datasheet_pdfs(root)
                assert any(p.name == "v.pdf" for p in pdfs), "datasheet not discovered"
                png = dsmod._render(dd / "v.pdf", 1, 100, root / dsmod.CACHE_DIRNAME)
                assert png.exists() and png.stat().st_size > 0, "datasheet render failed"
                return "delete + symbol_pins + datasheet render OK"
        return "delete + symbol_pins OK (poppler/datasheet skipped)"

    check("index/search", c_index)
    check("symbol preview", c_preview)
    check("scaffold", c_scaffold)
    check("lib-table register", c_libtable)
    check("standard parts", c_standard)
    check("stage gate + sync", c_stage_sync)
    check("ui backend (delete/pins/datasheet)", c_ui_backend)
    return results


def run(args) -> int:
    old_root = os.environ.get("KICAD_PARTS_ROOT")
    root = Path(tempfile.mkdtemp(prefix="kpverify-root-"))
    os.environ["KICAD_PARTS_ROOT"] = str(root)
    try:
        results = _run(root)
    finally:
        if old_root is None:
            os.environ.pop("KICAD_PARTS_ROOT", None)
        else:
            os.environ["KICAD_PARTS_ROOT"] = old_root
        shutil.rmtree(root, ignore_errors=True)

    print("== kp verify ==")
    for ok, name, msg in results:
        print(f"  {'✓' if ok else '✗'} {name}: {msg}")
    npass = sum(1 for ok, _, _ in results if ok)
    verdict = "PASS" if npass == len(results) else "FAIL"
    print(f"  -> {verdict}  {npass}/{len(results)} checks")
    return 0 if npass == len(results) else 1


def add_parser(sub):
    p = sub.add_parser("verify", help="run the headless end-to-end self-test (isolated)")
    p.set_defaults(func=run)
