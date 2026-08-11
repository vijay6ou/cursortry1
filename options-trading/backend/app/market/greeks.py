"""Black-Scholes Greeks and implied volatility helpers."""

from __future__ import annotations

import math
from datetime import date, datetime

from scipy.stats import norm

from app.models.schemas import Greeks


RISK_FREE_RATE = 0.07


def _years_to_expiry(expiry: date, now: datetime | None = None) -> float:
    now = now or datetime.utcnow()
    days = max((expiry - now.date()).days, 0) + max(0, (15.5 - (now.hour + now.minute / 60)) / 24)
    return max(days / 365.0, 1 / (365 * 24))  # min ~1 hour


def bs_price(
    spot: float,
    strike: float,
    t: float,
    r: float,
    sigma: float,
    is_call: bool,
) -> float:
    if t <= 0 or sigma <= 0 or spot <= 0 or strike <= 0:
        intrinsic = max(spot - strike, 0) if is_call else max(strike - spot, 0)
        return float(intrinsic)

    d1 = (math.log(spot / strike) + (r + 0.5 * sigma**2) * t) / (sigma * math.sqrt(t))
    d2 = d1 - sigma * math.sqrt(t)
    if is_call:
        return float(spot * norm.cdf(d1) - strike * math.exp(-r * t) * norm.cdf(d2))
    return float(strike * math.exp(-r * t) * norm.cdf(-d2) - spot * norm.cdf(-d1))


def bs_greeks(
    spot: float,
    strike: float,
    expiry: date,
    premium: float,
    is_call: bool,
    r: float = RISK_FREE_RATE,
    now: datetime | None = None,
) -> Greeks:
    t = _years_to_expiry(expiry, now)
    iv = implied_volatility(spot, strike, t, r, premium, is_call)
    sigma = max(iv, 1e-6)
    sqrt_t = math.sqrt(t)
    d1 = (math.log(spot / strike) + (r + 0.5 * sigma**2) * t) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t

    delta = float(norm.cdf(d1) if is_call else -norm.cdf(-d1))
    gamma = float(norm.pdf(d1) / (spot * sigma * sqrt_t))
    theta_raw = (
        -spot * norm.pdf(d1) * sigma / (2 * sqrt_t)
        - r * strike * math.exp(-r * t) * (norm.cdf(d2) if is_call else norm.cdf(-d2))
    )
    # per day
    theta = float(theta_raw / 365.0)
    vega = float(spot * norm.pdf(d1) * sqrt_t / 100.0)  # per 1% IV
    theo = bs_price(spot, strike, t, r, sigma, is_call)
    return Greeks(delta=delta, gamma=gamma, theta=theta, vega=vega, iv=iv, theoretical=theo)


def implied_volatility(
    spot: float,
    strike: float,
    t: float,
    r: float,
    market_price: float,
    is_call: bool,
    tol: float = 1e-5,
    max_iter: int = 100,
) -> float:
    if market_price <= 0 or spot <= 0 or strike <= 0:
        return 0.2

    low, high = 1e-4, 5.0
    for _ in range(max_iter):
        mid = (low + high) / 2
        price = bs_price(spot, strike, t, r, mid, is_call)
        if abs(price - market_price) < tol:
            return float(mid)
        if price > market_price:
            high = mid
        else:
            low = mid
    return float((low + high) / 2)


def round_to_strike(price: float, step: float) -> float:
    if step <= 0:
        return price
    return round(round(price / step) * step, 2)


def atm_strike(underlying: float, step: float) -> float:
    return round_to_strike(underlying, step)