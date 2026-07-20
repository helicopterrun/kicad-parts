# kicad-parts (`kp`)

## Project Shape

`kicad-parts` is a local KiCad parts-library manager. It searches stock and House
symbols, previews symbols and footprints, scaffolds House symbols, attaches
footprints and datasheets, maintains `catalog.csv`, and syncs Library-stage parts
into project `approved_parts.csv` files.

It is built on top of the sibling `kicad-bench` package. Reuse `kicad_bench`
parsers, KiCad-10 helpers, footprint resolution, `kicad-cli` wrappers, and
datasheet support instead of duplicating that substrate here.

## Boundaries

- Keep the base package offline-friendly. `kicad_bench` is expected as a sibling
  editable install and is intentionally not a hard pip dependency.
- Keep optional features behind optional dependencies. Current extras are
  `erc`, `cockpit`, and `sourcing`.
- Treat `catalog.csv` as the master catalog. Preserve the canonical approved-parts
  columns and the extra `kp` fields described in the README.
- `kp sync` projects only Library-stage parts into a product repo's
  `approved_parts.csv`.
- House library files live under `house-lib/`, with library nickname `House`.
- Scaffolded symbols must stay valid KiCad-10 S-expressions and follow the symbol
  style checked by `kb symbol-style`.
- Previews may need to stage KiCad libraries into `/tmp` because the Flatpak
  `kicad-cli` cannot read stock libraries through their `/var/lib/flatpak` paths.

## Development

- Install locally with `pip install -e . --break-system-packages`.
- Use `kp doctor` to check KiCad CLI, library, and data setup.
- Use `kp verify` for the headless end-to-end self-test.
- Run focused tests with `python3 -m pytest tests/ -q` when changing Python code.
- Requires KiCad 10 `kicad-cli` on `PATH` for commands that touch KiCad.

## Data And Secrets

- Datasheets are stored under `Datasheets/`.
- Sourcing credentials belong in environment variables or `secrets.yaml`; keep
  `secrets.yaml.example` as the documented template.
- Cache and generated data should stay in the existing cache/output locations
  rather than becoming new committed data stores.
