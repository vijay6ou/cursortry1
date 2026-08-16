"""Dashboard access gate — 6-digit PIN + signed session tokens."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core.settings import get_settings

router = APIRouter(prefix="/auth", tags=["auth"])

COOKIE_NAME = "apex_fo_session"
_TOKEN_TTL_SECONDS = 60 * 60 * 12  # 12 hours (was 7 days)
_MAX_ATTEMPTS = 8
_LOCK_SECONDS = 60
_attempts: dict[str, list[float]] = {}
_revoked: dict[str, float] = {}  # nonce → revoke expiry
_revoked_lock = threading.Lock()


class PinLoginRequest(BaseModel):
    pin: str = Field(..., min_length=6, max_length=6, pattern=r"^\d{6}$")


class AuthStatus(BaseModel):
    authenticated: bool
    auth_required: bool
    expires_at: Optional[float] = None


def auth_required() -> bool:
    pin = (get_settings().dashboard_pin or "").strip()
    return len(pin) == 6 and pin.isdigit()


def _signing_key() -> bytes:
    s = get_settings()
    secret = (s.dashboard_session_secret or "").strip()
    if not secret:
        # Derive a stable-enough key from the PIN so restarts keep sessions
        # when an explicit secret is not configured.
        pin = (s.dashboard_pin or "000000").strip()
        secret = f"apex-fo::{pin}"
    return secret.encode("utf-8")


def issue_token(ttl: int = _TOKEN_TTL_SECONDS) -> tuple[str, float]:
    expires_at = time.time() + ttl
    nonce = secrets.token_urlsafe(16)
    payload = f"{int(expires_at)}.{nonce}"
    sig = hmac.new(_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}", expires_at


def _purge_revoked() -> None:
    now = time.time()
    with _revoked_lock:
        dead = [n for n, exp in _revoked.items() if exp <= now]
        for n in dead:
            _revoked.pop(n, None)


def revoke_token(token: Optional[str]) -> None:
    if not token or token.count(".") != 2:
        return
    exp_s, nonce, _sig = token.split(".", 2)
    try:
        exp = float(exp_s)
    except ValueError:
        return
    with _revoked_lock:
        _revoked[nonce] = max(exp, time.time())
    _purge_revoked()


def verify_token(token: Optional[str]) -> Optional[float]:
    if not token or token.count(".") != 2:
        return None
    exp_s, nonce, sig = token.split(".", 2)
    if not exp_s.isdigit() or not nonce:
        return None
    with _revoked_lock:
        if nonce in _revoked:
            return None
    payload = f"{exp_s}.{nonce}"
    expected = hmac.new(_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return None
    expires_at = float(exp_s)
    if time.time() > expires_at:
        return None
    return expires_at


def extract_token(request: Request, authorization: Optional[str] = None) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return request.cookies.get(COOKIE_NAME)


def client_key(request: Request) -> str:
    """Rate-limit key. Only trust X-Forwarded-For when peer is a configured proxy."""
    peer = request.client.host if request.client else "unknown"
    s = get_settings()
    trusted = {
        x.strip()
        for x in (getattr(s, "trusted_proxy_ips", None) or "").split(",")
        if x.strip()
    }
    if peer in trusted or peer in ("127.0.0.1", "::1"):
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return peer


def _locked_until(key: str) -> float:
    now = time.time()
    stamps = [t for t in _attempts.get(key, []) if now - t < _LOCK_SECONDS]
    _attempts[key] = stamps
    if len(stamps) >= _MAX_ATTEMPTS:
        return stamps[0] + _LOCK_SECONDS
    return 0.0


def _record_failure(key: str) -> None:
    _attempts.setdefault(key, []).append(time.time())


def _clear_failures(key: str) -> None:
    _attempts.pop(key, None)


def pin_matches(pin: str) -> bool:
    expected = (get_settings().dashboard_pin or "").strip()
    if len(expected) != 6 or not expected.isdigit():
        return False
    return hmac.compare_digest(expected, pin)


@router.get("/status", response_model=AuthStatus)
def auth_status(
    request: Request,
    authorization: Optional[str] = Header(default=None),
):
    if not auth_required():
        return AuthStatus(authenticated=True, auth_required=False)
    token = extract_token(request, authorization)
    exp = verify_token(token)
    return AuthStatus(
        authenticated=exp is not None,
        auth_required=True,
        expires_at=exp,
    )


@router.post("/login")
def login(body: PinLoginRequest, request: Request, response: Response):
    if not auth_required():
        return {"ok": True, "auth_required": False, "token": None, "expires_at": None}

    key = client_key(request)
    locked = _locked_until(key)
    if locked > time.time():
        wait = int(locked - time.time()) + 1
        raise HTTPException(429, f"Too many attempts — try again in {wait}s")

    if not pin_matches(body.pin):
        _record_failure(key)
        raise HTTPException(401, "Incorrect access code")

    _clear_failures(key)
    token, expires_at = issue_token()
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=_TOKEN_TTL_SECONDS,
        path="/",
    )
    return {
        "ok": True,
        "auth_required": True,
        "token": token,
        "expires_at": expires_at,
    }


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    authorization: Optional[str] = Header(default=None),
):
    token = extract_token(request, authorization)
    revoke_token(token)
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True, "revoked": bool(token)}
