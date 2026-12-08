import asyncio
import contextlib
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db, events
from .routers import api

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT.parent / "frontend" / "dist"


def create_app(db_path: str | None = None, reset: bool = False) -> FastAPI:
    db.connect(Path(db_path) if db_path else None, reset=reset)
    if reset:
        from . import breakout

        breakout.reset_schedules()
    app = FastAPI(title="远程跟会演示协作", version="1.0.0", docs_url="/api/docs",
                  openapi_url="/api/openapi.json")
    app.include_router(api.router)

    @app.on_event("startup")
    async def _startup():
        app.state.ticker = asyncio.create_task(events.ticker())

    @app.on_event("shutdown")
    async def _shutdown():
        app.state.ticker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await app.state.ticker
        db.close()

    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/")
        def index():
            return FileResponse(DIST / "index.html")

        @app.get("/{path:path}")
        def spa(path: str):
            if path.startswith("api/"):
                return JSONResponse(status_code=404, content={"ok": False, "error": "not found"})
            f = DIST / path
            return FileResponse(f) if f.is_file() else FileResponse(DIST / "index.html")
    return app


app = create_app(os.environ.get("MEETING_DB"))
