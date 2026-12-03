"""kicad-parts `kp` CLI entry point.

Mirrors the `kb` dispatcher: each tool module exposes `add_parser(subparsers)` to
register its subcommand and `run(args) -> int` returning a process exit code.
Exit codes follow kicad-bench: 0 pass / 1 fail / 2 setup error.
"""
from __future__ import annotations

import argparse
import sys

from . import __version__
from .core import paths

# Tool modules are appended here as each phase lands. Phase 1 adds index/catalog/libtable.
_TOOLS: list = []

try:  # Phase 1
    from . import index as _index_cmd, catalog as _catalog_cmd, libtable as _libtable_cmd
    _TOOLS += [_index_cmd, _catalog_cmd, _libtable_cmd]
except ImportError:
    pass

try:  # standard-parts checklist
    from . import standard as _standard_cmd
    _TOOLS += [_standard_cmd]
except ImportError:
    pass

try:  # board importer
    from . import importer as _importer_cmd
    _TOOLS += [_importer_cmd]
except ImportError:
    pass

try:  # Phase 2
    from . import scaffold as _scaffold_cmd, preview as _preview_cmd
    _TOOLS += [_scaffold_cmd, _preview_cmd]
except ImportError:
    pass

try:  # Phase 3
    from . import webapp as _webapp_cmd
    _TOOLS += [_webapp_cmd]
except ImportError:
    pass

try:  # Phase 4
    from . import verify as _verify_cmd
    _TOOLS += [_verify_cmd]
except ImportError:
    pass

try:  # BOM builder model + `kp bom` CLI (the UI is the cockpit BOM tab)
    from . import bom as _bom_cmd
    _TOOLS += [_bom_cmd]
except ImportError:
    pass

try:  # live distributor sourcing (`kp source`) — stdlib HTTP; PyYAML only for secrets.yaml
    from .sourcing import cli as _sourcing_cmd
    _TOOLS += [_sourcing_cmd]
except ImportError:
    pass

try:  # cockpit (FastAPI + Vue dashboard) — optional, needs `fastapi`
    from .cockpit import app as _cockpit_cmd
    _TOOLS += [_cockpit_cmd]
except ImportError:
    pass


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kp",
        description="kicad-parts — search/scaffold KiCad symbols and grow a parts library.",
    )
    p.add_argument("--version", action="version", version=f"kicad-parts {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>")
    for tool in _TOOLS:
        tool.add_parser(sub)
    d = sub.add_parser("doctor", help="check the environment (kicad-cli, libraries, data)")
    d.set_defaults(func=_doctor)
    return p


def _doctor(args) -> int:
    from kicad_bench.core import cli
    ok = True

    if cli.have_kicad_cli():
        print(f"✓ kicad-cli: {cli.version().splitlines()[0]}")
    else:
        print("✗ kicad-cli not found on PATH")
        ok = False

    root = paths.parts_root()
    print(f"· parts root: {root}")
    print(f"  {'✓' if paths.house_sym().exists() else '·'} house lib:  {paths.house_sym()}"
          f"{'' if paths.house_sym().exists() else '  (not created yet)'}")
    print(f"  {'✓' if paths.catalog_csv().exists() else '·'} catalog:    {paths.catalog_csv()}"
          f"{'' if paths.catalog_csv().exists() else '  (not created yet)'}")

    sym = paths.stock_symbols_dir()
    if sym:
        n = sum(1 for _ in sym.glob("*.kicad_sym"))
        print(f"✓ stock symbols: {sym}  ({n} libs)")
    else:
        print("✗ stock symbol dir not found (set $KICAD_SYMBOL_DIR)")
        ok = False

    fp = paths.stock_footprints_dir()
    if fp:
        n = sum(1 for _ in fp.glob("*.pretty"))
        print(f"✓ stock footprints: {fp}  ({n} .pretty)")
    else:
        print("✗ stock footprint dir not found")
        ok = False

    cfg = paths.kicad_config_dir()
    if cfg:
        st = paths.global_sym_lib_table()
        ft = paths.global_fp_lib_table()
        s_n = _count_lib_entries(st)
        f_n = _count_lib_entries(ft)
        print(f"· kicad config: {cfg}")
        print(f"  global sym-lib-table: {s_n} entries"
              f"{'  (empty — run `kp init-libs --stock`)' if s_n == 0 else ''}")
        print(f"  global fp-lib-table:  {f_n} entries"
              f"{'  (empty — run `kp init-libs --stock`)' if f_n == 0 else ''}")
    else:
        print("· no KiCad config dir found")

    return 0 if ok else 2


def _count_lib_entries(table) -> int:
    from kicad_bench.core import schparse
    if not table or not table.exists():
        return 0
    return len(schparse.lib_nicknames(table.read_text(encoding="utf-8")))


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    from kicad_bench.core import cli as _kcli
    # Find KiCad's kicad-cli even when it isn't on PATH. getattr: an older kicad-bench
    # (updated separately) doesn't have it yet, and kp must still start.
    getattr(_kcli, "ensure_on_path", lambda: None)()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
