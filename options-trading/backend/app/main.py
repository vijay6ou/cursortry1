"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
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

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.brokers.runtime import runtime
from app.core.settings import get_settings, reload_settings
from app.engine.portfolio_engine import engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = reload_settings()
    runtime.ensure_started()
    engine.start()
    logging.getLogger("options").info(
        "Started in %s mode (base=%s)",
        settings.trading_mode,
        settings.jainam_base_url,
    )
    yield
    engine.stop()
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

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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
    }