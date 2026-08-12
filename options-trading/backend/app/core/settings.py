"""Application settings loaded from environment / .env (never commit secrets)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # SIM | LIVE — LIVE places real orders with real money
    trading_mode: Literal["SIM", "LIVE"] = Field(default="SIM", alias="TRADING_MODE")

    # Jainam Symphony XTS — SMPA root (HostLookup + interactive + market)
    jainam_base_url: str = Field(
        default="https://smpa.jainam.in:6543", alias="JAINAM_BASE_URL"
    )
    jainam_hostlookup_url: str = Field(
        default="https://smpa.jainam.in:6543/hostlookup",
        alias="JAINAM_HOSTLOOKUP_URL",
    )
    jainam_market_prefix: str = Field(
        default="apibinarymarketdata", alias="JAINAM_MARKET_PREFIX"
    )
    jainam_hostlookup_password: str = Field(
        default="2021HostLookUpAccess", alias="JAINAM_HOSTLOOKUP_PASSWORD"
    )
    jainam_hostlookup_version: str = Field(
        default="interactive_1.0.1", alias="JAINAM_HOSTLOOKUP_VERSION"
    )
    # SMPA typically requires HostLookup; set true only if broker says direct login
    jainam_skip_hostlookup: bool = Field(
        default=False, alias="JAINAM_SKIP_HOSTLOOKUP"
    )

    jainam_interactive_app_key: Optional[str] = Field(
        default=None, alias="JAINAM_INTERACTIVE_APP_KEY"
    )
    jainam_interactive_secret_key: Optional[str] = Field(
        default=None, alias="JAINAM_INTERACTIVE_SECRET_KEY"
    )
    jainam_market_app_key: Optional[str] = Field(
        default=None, alias="JAINAM_MARKET_APP_KEY"
    )
    jainam_market_secret_key: Optional[str] = Field(
        default=None, alias="JAINAM_MARKET_SECRET_KEY"
    )
    # Dealer trading client code (e.g. TB2433). Investor can leave blank.
    jainam_client_id: Optional[str] = Field(default=None, alias="JAINAM_CLIENT_ID")
    jainam_source: str = Field(default="WebAPI", alias="JAINAM_SOURCE")
    jainam_api_order_source: str = Field(
        default="WebAPI", alias="JAINAM_API_ORDER_SOURCE"
    )
    jainam_disable_ssl_verify: bool = Field(
        default=False, alias="JAINAM_DISABLE_SSL_VERIFY"
    )
    jainam_timeout_seconds: float = Field(default=45.0, alias="JAINAM_TIMEOUT_SECONDS")

    # Dashboard gate — exactly 6 digits enables PIN protection (empty = open local)
    dashboard_pin: Optional[str] = Field(default=None, alias="DASHBOARD_PIN")
    dashboard_session_secret: Optional[str] = Field(
        default=None, alias="DASHBOARD_SESSION_SECRET"
    )
    # Comma-separated origins for CORS (empty = localhost defaults). Never use * with credentials.
    cors_allow_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000",
        alias="CORS_ALLOW_ORIGINS",
    )
    # Comma-separated proxy IPs allowed to supply X-Forwarded-For for PIN rate limits
    trusted_proxy_ips: str = Field(default="", alias="TRUSTED_PROXY_IPS")
    # Optional webhook for freeze / park / repair / persist alerts (POST JSON)
    alert_webhook_url: Optional[str] = Field(default=None, alias="ALERT_WEBHOOK_URL")
    # Refuse start if another worker holds data/worker.lease (default on)
    enforce_single_worker: bool = Field(default=True, alias="ENFORCE_SINGLE_WORKER")

    @property
    def is_live(self) -> bool:
        return self.trading_mode.upper() == "LIVE"

    def interactive_ready(self) -> bool:
        return bool(
            self.jainam_interactive_app_key and self.jainam_interactive_secret_key
        )

    def market_ready(self) -> bool:
        return bool(self.jainam_market_app_key and self.jainam_market_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
