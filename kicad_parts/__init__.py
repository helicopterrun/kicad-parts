"""kicad-parts — a local parts-library manager for KiCad.

Search the stock KiCad symbol libraries, preview them, scaffold pinout-correct
symbols when nothing matches, attach footprints + datasheets, and grow a house
library + searchable catalog that syncs into a project's approved_parts.csv.

Builds on `kicad_bench` (sibling package): reuses its S-expr parser, footprint
resolver, kicad-cli wrapper, KiCad-10 format helpers, and datasheet subsystem.
"""
__version__ = "0.1.0"
