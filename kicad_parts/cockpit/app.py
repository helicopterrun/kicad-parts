"""app — the FastAPI cockpit factory + the `kp cockpit` command.

Sync route handlers run in Starlette's threadpool, so a slow `kicad-cli` export blocks only
its worker thread (same semantics as the legacy ThreadingHTTPServer); the ~30s 3D raytrace
stays on BoardState's daemon thread and never blocks a request. The built Vue SPA is served
from `static/` (mounted last so `/api/*` wins).
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from .registry import BoardRegistry
from .boardstate import BoardStatePool
from .libstate import LibraryState
from .sse import EventBroker, LibraryBroker
from .routers import board, boards, events, library, shots

STATIC_DIR = Path(__file__).parent / "static"


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.broker = EventBroker(app.state.registry, app.state.pool)
        app.state.libbroker = LibraryBroker(app.state.library)
        yield

    app = FastAPI(title="KiCad Cockpit", lifespan=lifespan,
                  docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.registry = BoardRegistry()
    app.state.pool = BoardStatePool(app.state.registry)
    app.state.library = LibraryState()

    @app.exception_handler(ValueError)
    async def _value_error(request: Request, exc: ValueError):
        # mirror kp-web: a ValueError from a handler is a 400 with its message (the editor's
        # "changed on disk" reload flow and scaffold/validation errors depend on this).
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    app.include_router(boards.router)
    app.include_router(board.router)
    app.include_router(library.router)
    app.include_router(events.router)
    app.include_router(shots.router)

    if STATIC_DIR.is_dir():
        # Serve index.html with no-cache so a rebuilt SPA is always picked up (the hashed
        # /assets/* stay immutable-cacheable under the StaticFiles mount). Registered before
        # the mount so "/" hits this route, not the static handler.
        @app.get("/", include_in_schema=False)
        def _index():
            return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

        app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True))
    return app


# ── `kp cockpit` ────────────────────────────────────────────────────────────────
def run(args) -> int:
    import uvicorn
    if not STATIC_DIR.is_dir():
        print("note: SPA not built yet (kicad_parts/cockpit/static missing) — API only. "
              "Build it with `npm run build` in kicad_parts/cockpit/web.")
    print(f"KiCad cockpit → http://{args.host}:{args.port}   (Ctrl-C to stop)")
    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="warning")
    return 0


def add_parser(sub):
    p = sub.add_parser("cockpit", help="unified multi-board dashboard (FastAPI + Vue) — supersedes `kb sidecar`")
    p.add_argument("--host", default="0.0.0.0", help="bind host (default 0.0.0.0 for LAN)")
    p.add_argument("--port", type=int, default=8765, help="port (default 8765)")
    p.set_defaults(func=run)
