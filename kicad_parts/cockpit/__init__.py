"""cockpit — the unified multi-board KiCad dashboard (FastAPI + Vue 3).

Replaces `kb sidecar` (board audit/preview/datasheets/parts, now multi-board) and, in later
phases, absorbs the `kp web` parts library. The backend reuses kicad-bench's `BoardState`
(per board) and kicad-parts' own library modules; the Vue SPA is built into `static/`.

  kp cockpit --host 0.0.0.0 --port 8765
"""
