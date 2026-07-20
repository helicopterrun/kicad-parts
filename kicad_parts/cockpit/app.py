"""app — the FastAPI cockpit factory + the `kp cockpit` command.

Sync route handlers run in Starlette's threadpool, so a slow `kicad-cli` export blocks only
its worker thread (same semantics as the legacy ThreadingHTTPServer); the ~30s 3D raytrace
stays on BoardState's daemon thread and never blocks a request. The built Vue SPA is served
from `static/` (mounted last so `/api/*` wins).
"""
from __future__ import annotations

import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles

from . import auth
from .jobs import ReleaseChecker, StageRunner
from .registry import BoardRegistry
from .boardstate import BoardStatePool
from .libstate import LibraryState
from .sse import EventBroker, LibraryBroker
from .routers import board, boards, events, feedback, library, shots, stage

_MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
# Paths that accept mutating methods without the operator token (open to all users).
_TOKEN_EXEMPT = {"/api/feedback"}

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
    app.state.mutation_token, app.state.token_generated = auth.load_token()
    app.state.stage_runner = StageRunner()
    app.state.release_checker = ReleaseChecker()

    @app.middleware("http")
    async def _mutation_guard(request: Request, call_next):
        # Writes need the operator secret; reads stay open. The cockpit is reachable through
        # a public tunnel, so client IP / X-Forwarded-For prove nothing — never exempted.
        # Feedback is intentionally token-exempt so any user can submit reports.
        path = request.url.path.rstrip("/") or request.url.path
        if (request.url.path.startswith("/api/")
                and request.method in _MUTATING
                and path not in _TOKEN_EXEMPT):
            sent = request.headers.get("X-Cockpit-Token", "")
            if not (sent and secrets.compare_digest(sent, app.state.mutation_token)):
                return JSONResponse(status_code=403,
                                    content={"detail": "invalid or missing mutation token"})
        return await call_next(request)

    @app.get("/api/auth/check")
    def _auth_required():
        return {"required": True}

    @app.post("/api/auth/check")
    def _auth_ok():
        # Reaching here means the middleware accepted the header — the token is valid.
        return {"ok": True}

    @app.exception_handler(ValueError)
    async def _value_error(request: Request, exc: ValueError):
        # mirror kp-web: a ValueError from a handler is a 400 with its message (the editor's
        # "changed on disk" reload flow and scaffold/validation errors depend on this).
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    app.include_router(boards.router)
    app.include_router(board.router)
    app.include_router(stage.router)
    app.include_router(library.router)
    app.include_router(events.router)
    app.include_router(shots.router)
    app.include_router(feedback.router)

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
    app = create_app()
    if app.state.token_generated:
        print(f"mutation token (set {auth.TOKEN_ENV} or write {auth.DEFAULT_TOKEN_FILE} "
              f"to persist): {app.state.mutation_token}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def add_parser(sub):
    p = sub.add_parser("cockpit", help="unified multi-board dashboard (FastAPI + Vue) — supersedes `kb sidecar`")
    p.add_argument("--host", default="0.0.0.0", help="bind host (default 0.0.0.0 for LAN)")
    p.add_argument("--port", type=int, default=8765, help="port (default 8765)")
    p.set_defaults(func=run)
