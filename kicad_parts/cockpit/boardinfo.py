"""boardinfo — the cockpit's per-board *working surface*.

Where `BoardState` (kicad-bench) owns verification + renders, this module owns the things
that make the cockpit a place you *drive a board from* rather than just inspect:

  * `overview()`   — a synthesized at-a-glance header (product line, stackup, verdict,
                     designator budget placed-vs-reserved, net/parts counts).
  * `phase()` / `set_phase()` — the Define→Capture→Audit→Layout→Fab lifecycle, derived
                     from on-disk artifacts and overridable by hand.
  * `doc_tabs()` / `render_doc_md()` — auto-discover the repo's markdown design docs
                     (BLOCK_PLAN, *_values, conventions, …) so they stop needing a
                     hand-wired sidecar tab.
  * notes / todos  — a committed scratchpad you add to as you work.

These are *cockpit* concerns, not kicad-bench's, so they live here and operate on a board's
resolved `Config`. The writable bits persist in a committed `.cockpit/` dir inside the board
repo, so notes / todos / the phase override travel with the design in git.
"""
from __future__ import annotations

import html as _html
import json
import re
from pathlib import Path

from kicad_bench.core.config import Config
from kicad_bench.core import schparse

from ..core import fsutil

# ── the committed per-board working dir ───────────────────────────────────────
COCKPIT_DIR = ".cockpit"
NOTES_NAME = "working-notes.md"
TODOS_NAME = "todos.md"
STATE_NAME = "state.json"


def _dir(cfg: Config) -> Path:
    return cfg.root / COCKPIT_DIR


def _read_text(cfg: Config, name: str) -> str:
    p = _dir(cfg) / name
    try:
        return p.read_text(errors="replace", encoding="utf-8") if p.is_file() else ""
    except OSError:
        return ""


def _write_text(cfg: Config, name: str, text: str) -> None:
    fsutil.atomic_write_text(_dir(cfg) / name, text)   # creates .cockpit/ if needed


# ── lifecycle phase ───────────────────────────────────────────────────────────
PHASES = ["define", "capture", "audit", "layout", "fab"]
_PHASE_LABELS = {"define": "Define", "capture": "Capture", "audit": "Audit",
                 "layout": "Layout", "fab": "Fab"}


def _fab_artifacts(cfg: Config) -> bool:
    """Heuristic: a fab package has been generated (gerbers/zip in output/)."""
    out = cfg.root / "output"
    if not out.is_dir():
        return False
    for pat in ("*.zip", "*.gbr", "*-job.gbrjob", "*.drl"):
        if any(out.rglob(pat)):
            return True
    return False


def _derived_done(cfg: Config, audit: dict | None) -> dict[str, bool]:
    """Per-phase 'done' flags derived purely from on-disk signals — the manual override
    only moves the *current* pointer, it never fakes these."""
    has_sch = bool(cfg.root_sch and cfg.root_sch.exists())
    has_pcb = bool(cfg.pcb and cfg.pcb.exists())
    verdict = (audit or {}).get("verdict") or {}
    audit_pass = bool(verdict) and (verdict.get("err_checks") or 0) == 0
    return {
        "define": (cfg.root / "BLOCK_PLAN.md").is_file() or has_sch,
        "capture": has_sch and bool(_placed_refs(cfg)),
        "audit": audit_pass,
        "layout": has_pcb and audit_pass,
        "fab": _fab_artifacts(cfg),
    }


def phase(cfg: Config, audit: dict | None) -> dict:
    done = _derived_done(cfg, audit)
    override = _read_state(cfg).get("phase")
    override = override if override in PHASES else None
    current = override or next((p for p in PHASES if not done[p]), PHASES[-1])
    return {
        "current": current,
        "override": override,
        "steps": [{"key": p, "label": _PHASE_LABELS[p], "done": done[p],
                   "current": p == current} for p in PHASES],
    }


def set_phase(cfg: Config, value: str | None) -> None:
    """Pin the current phase, or clear the pin (value None/""/"auto" → back to derived)."""
    state = _read_state(cfg)
    if value in (None, "", "auto"):
        state.pop("phase", None)
    elif value in PHASES:
        state["phase"] = value
    else:
        raise ValueError(f"unknown phase: {value!r}")
    _write_state(cfg, state)


def _read_state(cfg: Config) -> dict:
    raw = _read_text(cfg, STATE_NAME)
    if not raw.strip():
        return {}
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else {}
    except json.JSONDecodeError:
        return {}


def _write_state(cfg: Config, state: dict) -> None:
    _write_text(cfg, STATE_NAME, json.dumps(state, indent=2) + "\n")


# ── overview synthesis ────────────────────────────────────────────────────────
# Capture the whole 'Product:' paragraph (up to the next blank line), so a wrapped sentence
# isn't cut off mid-clause.
_PRODUCT_RE = re.compile(r"^[>#*_\-\s]*Product:?\**[ \t]*(.+?)(?:\n[ \t]*\n|\Z)",
                         re.I | re.S | re.M)


def _tidy(s: str) -> str:
    s = re.sub(r"[*_`]", " ", s)
    s = re.sub(r"\s+([,;.])", r"\1", re.sub(r"\s+", " ", s)).strip()
    cut = re.search(r"\.\s", s)               # trim to the first sentence
    return (s[:cut.start() + 1] if cut else s).strip().rstrip(" ,")[:240]


def _readme_lede(root: Path) -> str | None:
    """First plain-prose paragraph of README.md (skipping the H1 title, badges, blockquotes
    and **Field:** lines) — a good board summary when there's no explicit 'Product:' line."""
    p = root / "README.md"
    if not p.is_file():
        return None
    try:
        lines = p.read_text(errors="replace", encoding="utf-8").splitlines()
    except OSError:
        return None
    buf: list[str] = []
    for ln in lines:
        s = ln.strip()
        if not s:
            if buf:
                break
            continue
        if (s.startswith(("#", ">", "[", "!", "|", "-", "*"))
                or re.match(r"\*\*[\w /]+:\*\*", s)):    # heading / badge / list / **Field:**
            if buf:
                break
            continue
        buf.append(s)
    return _tidy(" ".join(buf)) or None if buf else None


def _product_line(root: Path) -> str | None:
    """Best-effort one-liner: an explicit 'Product: …' paragraph (BLOCK_PLAN/README) trimmed
    to its first sentence; else the README lede; else None."""
    for name in ("BLOCK_PLAN.md", "README.md"):
        p = root / name
        if not p.is_file():
            continue
        try:
            m = _PRODUCT_RE.search(p.read_text(errors="replace", encoding="utf-8"))
        except OSError:
            continue
        if m:
            s = _tidy(m.group(1))
            if s:
                return s
    return _readme_lede(root)


def _approved_parts(cfg: Config) -> int | None:
    """Row count of the per-project approved_parts.csv (the parts *plan*), or None."""
    p = cfg.root / "approved_parts.csv"
    if not p.is_file():
        return None
    try:
        rows = [ln for ln in p.read_text(errors="replace", encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return None
    return max(0, len(rows) - 1) if rows else 0     # minus header


def _sheets(cfg: Config) -> list[Path]:
    """Real schematic sheets in the repo (flat or hierarchical), minus *_base scaffolds."""
    out: list[Path] = []
    seen: set[Path] = set()
    if cfg.root_sch and cfg.root_sch.exists():
        out.append(cfg.root_sch)
        seen.add(cfg.root_sch.resolve())
    for p in sorted(cfg.root.glob("*.kicad_sch")):
        if p.name.endswith("_base.kicad_sch"):
            continue
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            out.append(p)
    return out


def _placed_refs(cfg: Config) -> set[str]:
    refs: set[str] = set()
    for sh in _sheets(cfg):
        try:
            refs.update(schparse.references(sh))
        except Exception:   # noqa: BLE001 — a malformed sheet shouldn't break the overview
            pass
    return refs


def overview(cfg: Config, audit: dict | None, parts: dict | None) -> dict:
    reserved_blocks = {b: len(r) for b, r in cfg.designators.items()}
    verdict = (audit or {}).get("verdict") or {}
    return {
        "title": cfg.root.name,
        "product": _product_line(cfg.root),
        "stackup": cfg.stackup,
        "fab_config": bool(cfg.fab_config and cfg.fab_config.exists()),
        "has_sch": bool(cfg.root_sch and cfg.root_sch.exists()),
        "has_pcb": bool(cfg.pcb and cfg.pcb.exists()),
        "has_bom": bool(cfg.bom and cfg.bom.exists()),
        "verdict": {
            "ran": bool(verdict),
            "pass": ((verdict.get("err_checks") or 0) == 0) if verdict else None,
            "err_checks": verdict.get("err_checks"),
            "warn_checks": verdict.get("warn_checks"),
        },
        "designators": {
            "reserved": sum(reserved_blocks.values()),
            "placed": len(_placed_refs(cfg)),
            "blocks": reserved_blocks,
        },
        "nets": len(cfg.nets) if cfg.nets else None,
        "parts": len((parts or {}).get("parts") or []),
        "approved_parts": _approved_parts(cfg),
        "phase": phase(cfg, audit),
    }


# ── auto-discovered design docs ───────────────────────────────────────────────
_DOC_ORDER = ["README.md", "BLOCK_PLAN.md", "PROJECT_CONVENTIONS.md",
              "SCHEMATIC_RULES.md", "CODEGEN_SPEC.md"]
_DOC_SKIP = {"CLAUDE.md"}          # agent instructions, not board design docs
_DOC_NICE = {"BLOCK_PLAN": "Block Plan", "PROJECT_CONVENTIONS": "Conventions",
             "SCHEMATIC_RULES": "Sch Rules", "CODEGEN_SPEC": "Codegen",
             "README": "Readme", "BUILD_HANDOFF": "Handoff",
             "LAYOUT_READINESS": "Layout Ready"}


def _doc_title(name: str) -> str:
    stem = name[:-3] if name.endswith(".md") else name
    if stem in _DOC_NICE:
        return _DOC_NICE[stem]
    if stem.endswith("_values"):
        return stem[:-7].replace("_", " ").strip() + " values"
    return stem.replace("_", " ")


def doc_tabs(cfg: Config) -> list[dict]:
    """Merged doc-tab list: toml-configured HTML tabs first (served by the existing
    /doc/{i} route), then auto-discovered root markdown design docs."""
    tabs = [{"id": f"html{i}", "title": t.title, "kind": "html", "ref": i}
            for i, t in enumerate(cfg.sidecar_tabs)]
    order = {n: k for k, n in enumerate(_DOC_ORDER)}
    md = sorted((p for p in cfg.root.glob("*.md") if p.name not in _DOC_SKIP),
                key=lambda p: (order.get(p.name, 999), p.name.lower()))
    tabs += [{"id": f"md:{p.name}", "title": _doc_title(p.name), "kind": "md",
              "ref": p.name} for p in md]
    return tabs


def render_doc_md(cfg: Config, name: str) -> str:
    """Render a root markdown design doc to a styled standalone HTML page for the iframe
    DocView. Path-guarded to a *.md directly in the repo root."""
    if not re.fullmatch(r"[A-Za-z0-9._\-]+\.md", name or ""):
        raise ValueError("bad doc name")
    p = cfg.root / name
    if p.parent.resolve() != cfg.root.resolve() or not p.is_file():
        raise ValueError(f"no such doc: {name}")
    return _md_to_html(p.read_text(errors="replace", encoding="utf-8"), name)


def _md_to_html(text: str, title: str) -> str:
    try:
        import markdown
        body = markdown.markdown(
            text, extensions=["tables", "fenced_code", "sane_lists", "toc"])
    except Exception:   # noqa: BLE001 — markdown lib missing/broken: show raw, never 500
        body = "<pre>" + _html.escape(text) + "</pre>"
    return _DOC_SHELL.replace("{{TITLE}}", _html.escape(title)).replace("{{BODY}}", body)


_DOC_SHELL = """<!doctype html><html><head><meta charset="utf-8">
<title>{{TITLE}}</title><style>
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;padding:26px 30px 80px;max-width:980px;
  background:#0d0f12;color:#d6d9de;
  font:14px/1.65 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
h1,h2,h3,h4{color:#fff;line-height:1.25;margin:1.6em 0 .5em;font-weight:650}
h1{font-size:1.5em;border-bottom:1px solid #2a2d33;padding-bottom:.3em;margin-top:.2em}
h2{font-size:1.25em;border-bottom:1px solid #21242a;padding-bottom:.25em}
h3{font-size:1.08em}
a{color:#6db3f2;text-decoration:none}a:hover{text-decoration:underline}
p,li{color:#cdd2d8}
code{background:#1b1e24;border:1px solid #262a31;border-radius:4px;
  padding:.1em .4em;font:12.5px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace}
pre{background:#15181d;border:1px solid #23272e;border-radius:8px;padding:12px 14px;
  overflow:auto}pre code{background:none;border:0;padding:0}
blockquote{margin:1em 0;padding:.2em 1em;border-left:3px solid #3a4350;
  color:#aeb4bd;background:#14171c}
table{border-collapse:collapse;margin:1em 0;width:100%;font-size:13px}
th,td{border:1px solid #2a2e35;padding:6px 10px;text-align:left;vertical-align:top}
th{background:#1a1d23;color:#fff;font-weight:600}
tr:nth-child(even) td{background:#121519}
hr{border:0;border-top:1px solid #262a31;margin:1.8em 0}
img{max-width:100%}
</style></head><body>{{BODY}}</body></html>"""


# ── notes (freeform) ──────────────────────────────────────────────────────────
def read_notes(cfg: Config) -> str:
    return _read_text(cfg, NOTES_NAME)


def write_notes(cfg: Config, text: str) -> None:
    _write_text(cfg, NOTES_NAME, text if isinstance(text, str) else "")


# ── todos (a human-readable markdown checklist) ───────────────────────────────
# Stored as `- [ ] foo` / `- [x] bar` lines so the file diffs cleanly and can be edited by
# hand. Mutations rewrite only the matched checklist line, preserving any other prose.
_TODO_RE = re.compile(r"^(\s*[-*]\s*\[)([ xX])(\]\s?)(.*)$")


def _todo_lines(text: str) -> list[tuple[int, bool, str]]:
    out = []
    for i, line in enumerate(text.splitlines()):
        m = _TODO_RE.match(line)
        if m:
            out.append((i, m.group(2).lower() == "x", m.group(4).rstrip()))
    return out


def read_todos(cfg: Config) -> list[dict]:
    return [{"id": k, "text": body, "done": done}
            for k, (_, done, body) in enumerate(_todo_lines(_read_text(cfg, TODOS_NAME)))]


def add_todo(cfg: Config, text: str) -> list[dict]:
    text = (text or "").strip()
    if not text:
        raise ValueError("empty todo")
    body = _read_text(cfg, TODOS_NAME)
    if not body.strip():
        body = f"# TODOs — {cfg.root.name}\n\n"
    if not body.endswith("\n"):
        body += "\n"
    body += f"- [ ] {text}\n"
    _write_text(cfg, TODOS_NAME, body)
    return read_todos(cfg)


def _mutate_todo(cfg: Config, tid: int, fn) -> list[dict]:
    text = _read_text(cfg, TODOS_NAME)
    lines = text.splitlines()
    todos = _todo_lines(text)
    if not 0 <= tid < len(todos):
        raise ValueError(f"no such todo: {tid}")
    li, done, body = todos[tid]
    new = fn(lines[li], done, body)
    if new is None:
        del lines[li]
    else:
        lines[li] = new
    _write_text(cfg, TODOS_NAME, "\n".join(lines) + "\n")
    return read_todos(cfg)


def set_todo(cfg: Config, tid: int, *, done=None, text=None) -> list[dict]:
    def fn(line: str, cur_done: bool, cur_body: str) -> str:
        m = _TODO_RE.match(line)
        mark = "x" if (cur_done if done is None else bool(done)) else " "
        new_body = cur_body if text is None else str(text).strip()
        return f"{m.group(1)}{mark}{m.group(3)}{new_body}"
    return _mutate_todo(cfg, tid, fn)


def delete_todo(cfg: Config, tid: int) -> list[dict]:
    return _mutate_todo(cfg, tid, lambda *_: None)
