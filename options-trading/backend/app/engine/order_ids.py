"""Deterministic LIVE client order identifiers (idempotency)."""

from __future__ import annotations

import hashlib
import re


_SAFE = re.compile(r"[^A-Za-z0-9_-]+")


def make_client_order_id(
    *,
    portfolio_id: str,
    leg_id: int,
    intent: str,
    slice_idx: int = 0,
    generation: int = 0,
) -> str:
    """Stable key for a trading intent — same inputs ⇒ same broker unique id.

    Jainam orderUniqueIdentifier is limited in length; keep ≤ 20 chars.
    Persist this *before* the network call so crash/retry can detect duplicates.
    """
    raw = f"{portfolio_id}|{int(leg_id)}|{intent}|{int(slice_idx)}|{int(generation)}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    prefix = _SAFE.sub("", f"{intent[:3]}{leg_id}")[:4] or "ord"
    return f"{prefix}{digest}"[:20]
