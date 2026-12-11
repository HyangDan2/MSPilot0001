"""MSPilot0001 backend entry point (TASK-07: systemd + health check).

Run: ``uvicorn app.main:app --host 127.0.0.1 --port 8000``
The frontend production build (``frontend/dist``) is served statically
at ``/`` when present; the API lives under ``/api/v1``.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .api.sse import sse_stream
from .runtime.dispatcher import AsyncEventBridge
from .services import AppServices

logger = logging.getLogger("mspilot")

_SERVICES: AppServices | None = None


def get_services() -> AppServices:
    assert _SERVICES is not None, "services not initialised"
    return _SERVICES


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _SERVICES
    _SERVICES = AppServices()
    _SERVICES._sse_bridge = AsyncEventBridge(_SERVICES.dispatcher, asyncio.get_running_loop())
    recovered = _SERVICES.startup()
    logger.info("MSPilot0001 started; interrupted jobs recovered: %s", recovered)
    yield
    _SERVICES.shutdown()
    _SERVICES = None


app = FastAPI(
    title="MSPilot0001 — KRX Quantitative Analysis Server", version="0.1.0", lifespan=lifespan
)
app.include_router(router)


@app.get("/api/v1/stream")
async def stream():
    return sse_stream(get_services())


@app.get("/api/v1/version")
def version():
    return {"app": "mspilot-quant-server", "version": "0.1.0", "data_kind": "mock"}


# Serve the frontend production build when it exists (TASK-06).
_FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if _FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="frontend")


def main() -> None:
    import uvicorn

    from .config import load_settings

    settings = load_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
