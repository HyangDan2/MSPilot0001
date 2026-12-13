"""MSPilot0001 backend entry point (TASK-07: systemd + health check).

Run: ``uvicorn app.main:app --host 127.0.0.1 --port 8000``
The frontend production build (``frontend/dist``) is served statically
at ``/`` when present; the API lives under ``/api/v1``.

Stage 06 access control: when an admin password is configured
(``MSP_ADMIN_PASSWORD`` or set via Settings), every ``/api/v1`` route
except ``/health``, ``/version`` and ``/auth/*`` requires a session
(HttpOnly cookie or Bearer token). Default bind is localhost; binding
a non-loopback address without an admin password is refused.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .api.sse import sse_stream
from .api.viz import router as viz_router
from .runtime.dispatcher import AsyncEventBridge
from .services import AppServices

logger = logging.getLogger("mspilot")
from . import __version__ as VERSION

_SERVICES: AppServices | None = None

_PUBLIC_API_PATHS = ("/api/v1/health", "/api/v1/version", "/api/v1/auth/")


def get_services() -> AppServices:
    assert _SERVICES is not None, "services not initialised"
    return _SERVICES


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _SERVICES
    _SERVICES = AppServices()
    # Bind-safety also on direct uvicorn/systemd launch (not only main()):
    # MSP_HOST non-loopback without admin auth refuses startup. The
    # systemd unit passes MSP_HOST/MSP_PORT through, so env and socket agree.
    check_bind_safety(_SERVICES.settings.host, _SERVICES.settings_service.auth_required())
    _SERVICES._sse_bridge = AsyncEventBridge(_SERVICES.dispatcher, asyncio.get_running_loop())
    recovered = _SERVICES.startup()
    logger.info("MSPilot0001 started; interrupted jobs recovered: %s", recovered)
    yield
    _SERVICES.shutdown()
    _SERVICES = None


app = FastAPI(
    title="MSPilot0001 — KRX Quantitative Analysis Server", version=VERSION, lifespan=lifespan
)


@app.middleware("http")
async def admin_auth_gate(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/v1/") and not path.startswith(_PUBLIC_API_PATHS):
        services = _SERVICES
        if services is not None and services.settings_service.auth_required():
            token = request.cookies.get("msp_session")
            if not token:
                auth = request.headers.get("authorization", "")
                if auth.lower().startswith("bearer "):
                    token = auth[7:]
            if not services.settings_service.sessions.verify(token):
                return JSONResponse({"detail": "admin authentication required"}, status_code=401)
    return await call_next(request)


app.include_router(router)
app.include_router(viz_router)


@app.get("/api/v1/stream")
async def stream():
    return sse_stream(get_services())


@app.get("/api/v1/version")
def version():
    active = get_services().settings_service.active_provider()
    return {
        "app": "mspilot-quant-server",
        "version": VERSION,
        "active_provider": active,
        "data_kind": "mock" if active == "mock" else "live",
    }


# Serve the frontend production build when it exists (TASK-06).
_FRONTEND_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
if _FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="frontend")


def _is_loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_bind_safety(host: str, auth_configured: bool) -> None:
    """Refuse network exposure without admin authentication."""
    if not _is_loopback(host) and not auth_configured:
        raise SystemExit(
            f"refusing to bind {host}: set MSP_ADMIN_PASSWORD (or an admin "
            "password via Settings on localhost) before network exposure"
        )


def main() -> None:
    import uvicorn

    from .config import load_settings

    settings = load_settings()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # A UI-set admin password also counts; check the persisted store.
    auth_configured = bool(settings.admin_password)
    if not auth_configured:
        from .store import Store

        probe = Store(settings)
        try:
            rows = probe.meta_query(
                "SELECT value FROM app_settings WHERE key = 'admin_password_hash'"
            )
            auth_configured = bool(rows)
        finally:
            probe.close()
    check_bind_safety(settings.host, auth_configured)
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
