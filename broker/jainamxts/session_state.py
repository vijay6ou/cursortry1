"""Runtime Jainam dealer vs investor session (SMPA).

Investor clients use /portfolio/positions and /orders.
Dealer clients use /portfolio/dealerpositions and /orders/dealerorderbook,
and balance requires the login userID as clientID.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from utils.logging import get_logger

logger = get_logger(__name__)

_SESSION_PATH = Path(__file__).resolve().parents[2] / "db" / "jainamxts_session.json"

_state: dict = {
    "is_investor_client": None,
    "user_id": None,
    "client_id": None,
}


def reset_session_state() -> None:
    _state["is_investor_client"] = None
    _state["user_id"] = None
    _state["client_id"] = None


def _load_persisted() -> dict:
    try:
        if _SESSION_PATH.exists():
            return json.loads(_SESSION_PATH.read_text())
    except Exception as exc:
        logger.debug("Could not read Jainam session file: %s", exc)
    return {}


def _persist() -> None:
    try:
        _SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
        _SESSION_PATH.write_text(json.dumps(_state, indent=2))
    except Exception as exc:
        logger.warning("Could not persist Jainam session file: %s", exc)


def set_session_state(
    *,
    is_investor_client: bool | None,
    user_id: str | None = None,
    client_id: str | None = None,
    persist: bool = True,
) -> None:
    if is_investor_client is not None:
        _state["is_investor_client"] = bool(is_investor_client)
    if user_id:
        _state["user_id"] = str(user_id)
    if client_id:
        _state["client_id"] = str(client_id)
    if persist:
        _persist()


def set_from_login_result(result: dict) -> None:
    """Capture dealer flags from POST /user/session result (no token stored)."""
    is_investor = bool(result.get("isInvestorClient", True))
    user_id = result.get("userID") or result.get("userId")
    codes = result.get("clientCodes") or []
    env_client = (os.getenv("JAINAM_CLIENT_ID") or "").strip()
    client_id = env_client or (str(codes[0]) if codes else None)
    if not is_investor and not client_id:
        client_id = str(result.get("dealerProId") or "") or None
    set_session_state(
        is_investor_client=is_investor,
        user_id=str(user_id) if user_id else None,
        client_id=client_id,
    )
    logger.info(
        "Jainam session is_investor=%s user_id=%s client_id=%s",
        is_investor,
        bool(user_id),
        bool(client_id),
    )


def _hydrated() -> dict:
    if _state["is_investor_client"] is not None or _state["user_id"] or _state["client_id"]:
        return _state
    persisted = _load_persisted()
    if persisted:
        _state["is_investor_client"] = persisted.get("is_investor_client")
        _state["user_id"] = persisted.get("user_id")
        _state["client_id"] = persisted.get("client_id")
    env_client = (os.getenv("JAINAM_CLIENT_ID") or "").strip()
    if env_client:
        _state["client_id"] = env_client
    return _state


def is_investor_client() -> bool | None:
    return _hydrated().get("is_investor_client")


def trading_client_id() -> str | None:
    return _hydrated().get("client_id") or None


def balance_client_id() -> str | None:
    """Balance uses the login userID, not the trading client code."""
    return _hydrated().get("user_id") or None


def dealer_query_params() -> dict:
    params: dict[str, str] = {}
    cid = trading_client_id()
    if cid:
        params["clientID"] = cid
    return params


def attach_client_id(payload: dict) -> dict:
    """Add clientID to dealer order payloads when known."""
    if is_investor_client() is False:
        cid = trading_client_id()
        if cid and "clientID" not in payload:
            payload = dict(payload)
            payload["clientID"] = cid
    return payload
