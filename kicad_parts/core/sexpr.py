"""sexpr.py — thin re-export of kicad_bench's proven S-expression helpers.

We deliberately do NOT re-implement the parser: `kicad_bench.quality.symbol_style`
already ships a battle-tested `.kicad_sym` parser + accessors, and reusing it keeps
our reading/writing byte-compatible with the `kb symbol-style` gate we self-audit against.
"""
from __future__ import annotations

from kicad_bench.quality.symbol_style import (  # noqa: F401
    parse_sexpr,
    _tag as tag,
    _children as children,
    _first as first,
    _at as at,
    _font as font,
    _hidden as hidden,
    _walk_pins as walk_pins,
)


def prop(symbol, key: str) -> str | None:
    """Return the value of a (property "key" "value" ...) on a symbol node, or None."""
    for p in children(symbol, "property"):
        if len(p) > 2 and p[1] == key:
            return p[2]
    return None


def top_level_symbol_blocks(text: str) -> list[str]:
    """Return each top-level `(symbol ...)` block as raw text via paren matching.

    Nested unit sub-symbols (NAME_u_b) live INSIDE a top-level block, so after a full
    block is consumed the scan resumes past it — they are never returned separately.
    This is far cheaper than a full parse when only the symbol's properties are needed.
    """
    blocks: list[str] = []
    i, n = 0, len(text)
    while True:
        start = text.find("(symbol ", i)
        if start == -1:
            break
        depth, j, in_str = 0, start, False
        while j < n:
            c = text[j]
            if in_str:
                if c == "\\":
                    j += 1
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    j += 1
                    break
            j += 1
        blocks.append(text[start:j])
        i = j
    return blocks
