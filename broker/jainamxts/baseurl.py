"""Jainam XTS broker base URLs.

Defaults to Jainam's public jtrade gateway. Override with env vars to use the
SMPA HostLookup gateway from the cursortry1 Apex FO desk:

    JAINAM_BASE_URL=https://smpa.jainam.in:6543
    JAINAM_HOSTLOOKUP_URL=https://smpa.jainam.in:6543/hostlookup
"""

from __future__ import annotations

import os
import logging
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://jtrade.jainam.in:5000"
DEFAULT_MARKET_PREFIX = "apibinarymarketdata"
DEFAULT_HOSTLOOKUP_PASSWORD = "2021HostLookUpAccess"
DEFAULT_HOSTLOOKUP_VERSION = "interactive_1.0.1"

_runtime_base_url: str | None = None
_unique_key: str | None = None


def get_base_url() -> str:
    """Active Jainam API root (runtime HostLookup override, then env, then default)."""
    return (
        _runtime_base_url
        or os.getenv("JAINAM_BASE_URL")
        or DEFAULT_BASE_URL
    ).rstrip("/")


def get_market_prefix() -> str:
    return (os.getenv("JAINAM_MARKET_PREFIX") or DEFAULT_MARKET_PREFIX).strip("/")


def get_market_data_url() -> str:
    return f"{get_base_url()}/{get_market_prefix()}"


def get_interactive_url() -> str:
    return f"{get_base_url()}/interactive"


def get_unique_key() -> str | None:
    return _unique_key


def set_runtime_base_url(url: str | None) -> None:
    global _runtime_base_url
    _runtime_base_url = url.rstrip("/") if url else None


def set_unique_key(key: str | None) -> None:
    global _unique_key
    _unique_key = key or None


def reset_runtime_state() -> None:
    """Clear HostLookup overrides. Used by tests."""
    set_runtime_base_url(None)
    set_unique_key(None)


def _truthy(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "t", "yes"}


def maybe_hostlookup(client) -> str | None:
    """Run SMPA HostLookup when configured. Returns uniqueKey or None.

    Matches the cursortry1 Apex FO client: HostLookup first, then strip any
    `/Nhostlookup` suffix from connectionString and keep uniqueKey for session login.
    """
    if _truthy(os.getenv("JAINAM_SKIP_HOSTLOOKUP")):
        return get_unique_key()

    lookup_url = (os.getenv("JAINAM_HOSTLOOKUP_URL") or "").strip()
    if not lookup_url:
        return get_unique_key()

    password = os.getenv("JAINAM_HOSTLOOKUP_PASSWORD") or DEFAULT_HOSTLOOKUP_PASSWORD
    version = os.getenv("JAINAM_HOSTLOOKUP_VERSION") or DEFAULT_HOSTLOOKUP_VERSION
    headers = {"Content-Type": "application/json"}
    bodies = (
        {"accessPassword": password, "version": version},
        {"accesspassword": password, "version": version},
    )

    payload = None
    last_error = None
    for body in bodies:
        try:
            response = client.post(lookup_url, json=body, headers=headers)
            response.raise_for_status()
            payload = response.json()
            break
        except Exception as exc:
            last_error = exc
            logger.debug("Jainam HostLookup attempt failed: %s", exc)

    if payload is None:
        logger.warning("Jainam HostLookup skipped/failed: %s", last_error)
        return get_unique_key()

    result = payload.get("result") or {}
    unique_key = result.get("uniqueKey") or result.get("UniqueKey")
    connection_string = result.get("connectionString") or result.get("ConnectionString")
    set_unique_key(unique_key)

    if connection_string:
        cs = str(connection_string).strip().rstrip("/")
        if not cs.startswith("http"):
            cs = f"https://{cs}"
        parsed = urlparse(cs)
        path = (parsed.path or "").lower()
        if "hostlookup" in path or path not in ("", "/"):
            cs = f"{parsed.scheme}://{parsed.netloc}"
        if parsed.netloc:
            set_runtime_base_url(cs)

    logger.info(
        "Jainam HostLookup OK uniqueKey=%s root=%s",
        ((unique_key or "")[:8] + "...") if unique_key else None,
        get_base_url(),
    )
    return unique_key


# Back-compat names for modules that still import constants. Prefer the getters:
# already-imported string aliases will not pick up a later HostLookup override.
BASE_URL = get_base_url()
MARKET_DATA_URL = get_market_data_url()
INTERACTIVE_URL = get_interactive_url()
