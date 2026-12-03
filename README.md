# kicad-parts (`kp`)

A local parts-library manager for KiCad — a faster, clearer alternative to the native
symbol chooser, with a growing **house library + searchable catalog**.

Describe a part → search the **22,730 stock symbols** + your House library → preview them
as SVG → attach a footprint (auto-suggested from the symbol's `ki_fp_filters`) → attach a
datasheet → file it into the catalog → one-click **sync into a project's
`approved_parts.csv`**. When nothing in stock matches, it **scaffolds an
electrically/pinout-correct symbol** from a pin table that you only have to beautify.

Built on top of [`kicad-bench`](../kicad-bench) — it reuses that package's S-expr parser,
footprint resolver, kicad-cli wrapper, KiCad-10 format helpers, and datasheet subsystem
rather than reinventing them.

## Install

**Windows:** don't install by hand. Run the bootstrap in
`kicad-bench/windows-onboarding/`. It clones this repo next to `kicad-bench` and installs
`kp` into the same pipx environment as `kb`, because `kp` imports `kicad_bench`
directly. Then open a new terminal and run `kp doctor`. If you clone this repo yourself
on Windows, run `git config --global core.longpaths true` first; some paths under
`.cockpit-feedback-files/` are too long for Windows' default limit.

**Linux / macOS:**

```sh
cd kicad-parts
pip install -e '.[cockpit,sourcing]' --break-system-packages   # exposes the `kp` CLI
kp doctor                                    # checks kicad-cli + libraries + data
```

`kicad_bench` must be importable from the same Python (install `kicad-bench` editable
alongside it). Requires KiCad 10 `kicad-cli` on PATH. `kp` finds KiCad's stock libraries
and settings folder on Linux, macOS and Windows. Override with `KICAD_SYMBOL_DIR` /
`KICAD_CONFIG_HOME` if KiCad is installed somewhere unusual.

## First-time setup

A normal **desktop** KiCad 10 install already includes the stock libraries through its
global `sym-lib-table` / `fp-lib-table`. There, `kp init-libs --stock` sees that and
changes nothing; you only need:

```sh
kp register-house         # register the House symbol + footprint libraries
```

On a **headless** machine (e.g. a server with only `kicad-cli`), the global lib-tables
start empty, so headless KiCad resolves no library at all. Register the stock ones too:

```sh
kp init-libs --stock      # register all 222 stock symbol libs + 155 footprint libs
```

Both are idempotent and back up the table before the first append.

## The web wizard

```sh
kp web                    # → http://127.0.0.1:8780
```

The top half walks one component (Find → Scaffold → Footprint → Datasheet → Metadata →
Save), the bottom half is the **pipeline board** + a **standard-parts checklist**.

1. **Find** — search stock + House symbols; click a hit for an inline SVG preview.
2. **Or scaffold** — *+ Scaffold* opens a pin-table editor (number / name / electrical type /
   side). **Seed pins** can pre-fill it from a datasheet in `Datasheets/` (a best-effort DRAFT
   from the kicad-bench extractor — verify against the pinout figure; multi-package parts take
   a package). Generate produces a valid, on-grid House symbol you then beautify in KiCad.
3. **Attach footprint** — *Suggest* uses the symbol's `ki_fp_filters`; the pad-count is
   checked against the pin-count and flagged on mismatch. Stock footprints are referenced in
   place; for House symbols the chosen `.kicad_mod` is copied into `House.pretty/`.
4. **Datasheet** — a URL or a repo path (drop the PDF in the project's `Datasheets/`).
5. **Metadata** — MPN (key), manufacturer, value, package, function, category, keywords,
   notes (LCSC `C####` goes here).
6. **Save to catalog** — the part lands in **Workbench** (or **Wishlist** if no symbol is
   bound). From here the **board** drives it.

## The pipeline (kanban board)

Every catalog part has a stage: **Wishlist** (want to build) → **Workbench** (symbol bound,
being beautified/finalized) → **Library** (final). The board shows three columns; cards move
with `←`/`→`.

- A **Wishlist** card's **Build** loads it into the wizard to bind/scaffold a symbol.
- A **Workbench** card's **Promote ▸ Library** is **gated**: it needs a bound symbol +
  footprint + an MPN + (for scaffolded House parts) pad-count == pin-count. On failure it
  lists exactly what's missing. No-MPN primitives (test points, mounting holes, power flags)
  only need a symbol.
- A **Library** card offers a project dropdown + **Sync**, which appends the standard
  12-column row to that project's `approved_parts.csv` (preserving its comment block) —
  **only Library parts can sync**, keeping `build_bom.py` / `validate_block_spec.py` happy.

## Standard-parts checklist

A shipped, machine-verified list of every-board essentials (0402 R/C, decoupling, polarized
cap, ferrite, LED, Schottky/Zener/TVS/1N4148W, 2N7002/BSS84/AO3400A/MMBT3904/MMBT3906,
AMS1117-3.3, USBLC6, USB-C, header, crystal, test point, mounting hole, power flags). The
**Standard parts** panel shows each with coverage (`✓` in Library / `◐` in pipeline / `○` not
added) and a one-click **→ Wishlist**. CLI: `kp standard list | add <id> | seed`.

## CLI

| command | what it does |
|---|---|
| `kp doctor` | environment + library/data status |
| `kp index [--rebuild]` | build/refresh the symbol search index (~1.9 s cold, cached after) |
| `kp search <terms>` | rank stock + House symbols (House + approved boosted) |
| `kp scaffold --spec spec.json` | generate a House symbol from `{meta, pins}` |
| `kp scaffold --from-datasheet PART [--package X]` | seed pins from a datasheet (DRAFT — verify vs the pinout figure); `--dry-run` prints the spec |
| `kp preview-sym <Lib:Name>` / `kp preview-fp <Lib:Name>` | export an SVG |
| `kp catalog list/add` | manage the master catalog (listed by stage) |
| `kp standard list/add/seed` | the bog-standard parts checklist → Wishlist |
| `kp stage <id> <stage>` / `kp promote <id>` | move a part / gated promote to Library |
| `kp lookup <id>` | print a part's `lib_id`/`fp_id` (+ a ready block-spec component) |
| `kp sync <id> <product_root>` | append a **Library** part to a project's `approved_parts.csv` |
| `kp init-libs --stock` / `kp register-house` | populate the global lib-tables |
| `kp web` | launch the wizard |
| `kp bom new/list/import/add/export` | build a Master BOM one part at a time (see below) |
| `kp bom-web` | launch the BOM builder web app (→ http://127.0.0.1:8781) |
| `kp verify` | headless end-to-end self-test (fully isolated) |

## BOM builder

Where the catalog curates reusable *parts*, the BOM builder assembles a per-board
**Bill of Materials** — the "find a part, fill it in" workflow of a spreadsheet Master
BOM, one line at a time.

```
kp bom-web                # → http://127.0.0.1:8781  (create a project, enrich lines in the browser)
kp bom new "LED Driver"   # or drive it from the CLI
kp bom import led-driver kicad-bom.csv   # seed lines from a KiCad grouped-BOM CSV
kp bom export led-driver --format approved --out approved_parts.csv
```

- One **project per board** (the spreadsheet's Build_Config), stored as `boms/<slug>.json`
  under the parts root (atomic writes, no database — same convention as the catalog).
- Seed lines **manually** or by importing a **KiCad grouped-BOM CSV** (`Id, Designator,
  Footprint, Quantity, Designation, Supplier and ref`); Part Category is inferred from the
  designator prefix.
- ~15 everyday fields up front, all remaining **94 Master-BOM columns** in an advanced
  section. Quantities, costs, and buy-quantity are **computed on read** (the sheet's formulas).
- Hand off three ways: a **94-column Master-BOM CSV** (drop-in for the spreadsheet), a
  **12-column `approved_parts.csv`** (identical projection to `kp sync`, ready to drop into a
  product repo), or **JSON**.

## Data model

- **`catalog.csv`** — the master library. The canonical 12 approved-parts columns
  (`mpn,manufacturer,datasheet,alt_mpn_1,alt_mpn_2,lifecycle_status,preferred_distributor,
  min_qty_price,package,value,function,notes`) **plus** `id, lib_id, fp_id, category,
  kp_keywords, symbol_source, stage, std_id, no_mpn, pin_count, pad_count, datasheet_path`.
  `id` is the row key (so wishlist ideas without an MPN still have one); `stage` is the
  pipeline position. `kp sync` projects the first 12 columns straight into a project's
  `approved_parts.csv`.
- **`house-lib/House.kicad_sym`** + **`house-lib/House.pretty/`** — the growing on-disk house
  libraries, registered as nickname `House`.

## "Ask Claude"

The read-only **`parts-advisor`** subagent (`~/.claude/agents/parts-advisor.md`) recommends
MPN candidates with the matching `lib_id`/`fp_id`, grounded in the local catalog, stock libs,
the JLCPCB basic list, and local datasheet PDFs — or flags that a scaffold is needed. Invoke
it from Claude Code; it never edits files or touches the network.

## Notes / gotchas baked in

- **Scaffold format** is hand-emitted S-expr (kicad-sch-api can only *read* `.kicad_sym`),
  with the KiCad-10 version marker the local `kicad-cli` uses, and self-audited against
  `kb symbol-style` (50 mil grid, Reference 50 mil regular, Value 40 mil italic).
- **Previews stage libs into `/tmp`** before calling `kicad-cli`, because the flatpak
  kicad-cli sandbox can't read the stock libs at their `/var/lib/flatpak/...` location.
  Derived (`extends`) symbols render correctly because the whole lib is staged.
- The search index skips nested `NAME_u_b` body units and **resolves `extends`** so the 169/222
  derived-symbol libraries are searchable.
