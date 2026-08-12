"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

# Load .env BEFORE importing settings-dependent modules
_env = Path(__file__).resolve().parents[1] / ".env"
if _env.exists():
    try:
        from dotenv import load_dotenv

        load_dotenv(_env, override=True)
    except ImportError:
        pass

# When deployment replaces the code/.env but keeps APEX_DATA_DIR, recover the
# operator's last explicit mode choice. An actual environment variable remains
# authoritative.
if "TRADING_MODE" not in os.environ:
    try:
        from app.storage.dashboard_store import load_state

        _saved_mode = (load_state("trading_mode", {}) or {}).get("mode")
        if _saved_mode in ("SIM", "LIVE"):
            os.environ["TRADING_MODE"] = _saved_mode
    except Exception:
        pass

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import auth as auth_api
from app.api.routes import router
from app.brokers.runtime import runtime
from app.core.settings import get_settings, reload_settings
from app.engine.portfolio_engine import engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = reload_settings()
    if settings.is_live and not auth_api.auth_required():
        raise RuntimeError(
            "LIVE mode requires a 6-digit DASHBOARD_PIN — refusing to start unprotected"
        )
    if settings.enforce_single_worker:
        from app.core.worker_lease import acquire_worker_lease

        acquire_worker_lease()
    runtime.ensure_started()
    engine.start()
    try:
        from app.brokers.desk_health import start_keepalive

        start_keepalive()
    except Exception as exc:
        logging.getLogger("options").warning("Desk keepalive failed to start: %s", exc)
    logging.getLogger("options").info(
        "Started in %s mode (base=%s) pin_gate=%s ssl_verify=%s",
        settings.trading_mode,
        settings.jainam_base_url,
        auth_api.auth_required(),
        not settings.jainam_disable_ssl_verify,
    )
    if settings.jainam_disable_ssl_verify:
        logging.getLogger("options").warning(
            "JAINAM_DISABLE_SSL_VERIFY=true — TLS certificate verification is OFF. "
            "Documented exception only; see docs/SSL_POSTURE.md. Prefer verify=on in production."
        )
    yield
    try:
        from app.brokers.desk_health import stop_keepalive

        stop_keepalive()
    except Exception:
        pass
    engine.stop()
    try:
        from app.core.worker_lease import release_worker_lease

        release_worker_lease()
    except Exception:
        pass
    try:
        runtime.market.stop()
    except Exception:
        pass


app = FastAPI(
    title="Advanced Options Strategy Execution",
    description="Multi-leg options trading for NSE FO & BSE FO — Jainam XTS LIVE + Simulator",
    version="1.1.0",
    lifespan=lifespan,
)

def _cors_origins() -> list[str]:
    raw = (get_settings().cors_allow_origins or "").strip()
    if not raw or raw == "*":
        # Never pair wildcard origins with credentials
        return [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]
    return [o.strip() for o in raw.split(",") if o.strip()]


app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def dashboard_pin_gate(request: Request, call_next):
    path = request.url.path
    if path == "/health" or path.startswith("/api/auth/"):
        return await call_next(request)
    if path.startswith("/api/") and auth_api.auth_required():
        token = auth_api.extract_token(
            request, request.headers.get("authorization")
        )
        if auth_api.verify_token(token) is None:
            return JSONResponse(
                status_code=401,
                content={"detail": "Access code required"},
            )
    return await call_next(request)


app.include_router(auth_api.router, prefix="/api")
app.include_router(router, prefix="/api")


@app.get("/health")
def health():
    s = get_settings()
    return {
        "status": "ok",
        "module": "options-trading",
        "trading_mode": s.trading_mode,
        "exchanges": ["NSEFO", "BSEFO"],
        "broker": "JAINAM_XTS" if s.is_live else "SIMULATOR",
        "interactive_keys": s.interactive_ready(),
        "market_keys": s.market_ready(),
        "client_id_set": bool(s.jainam_client_id),
        "auth_required": auth_api.auth_required(),
    }
