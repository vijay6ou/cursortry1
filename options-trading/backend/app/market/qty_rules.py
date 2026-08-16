"""Lot-size alignment and freeze-qty order slicing for NSE/BSE FO."""

from __future__ import annotations

from typing import Optional


def infer_underlying(trading_symbol: str | None) -> str:
    """Best-effort underlying from a trading symbol / display name."""
    from app.market.instruments import UNDERLYINGS

    t = (trading_symbol or "").strip().upper()
    if not t:
        return ""
    # Spaced display: "NIFTY 25JAN2024 CE 24500"
    if " " in t:
        head = t.split()[0]
        if head in UNDERLYINGS:
            return head
    matches = [s for s in UNDERLYINGS if t == s or t.startswith(s)]
    if matches:
        return max(matches, key=len)
    # Strip trailing index/fut noise
    for sep in ("-INDEX", "FUT"):
        if t.endswith(sep):
            cand = t[: -len(sep)]
            if cand in UNDERLYINGS:
                return cand
    return t.split()[0] if t else ""


def align_qty(qty: int | float, lot_size: int, *, round_mode: str = "floor") -> int:
    """Force quantity onto an integer multiple of lot_size.

    round_mode:
      floor — never overshoot (default for entries / slices)
      nearest — banker's-style nearest lot (min 1 lot if qty > 0)
      ceil — round up to next lot (capped by caller)
    """
    lot = max(1, int(lot_size or 1))
    q = int(qty or 0)
    if q <= 0:
        return 0
    if round_mode == "ceil":
        n = (q + lot - 1) // lot
        return n * lot
    if round_mode == "nearest":
        n = max(1, int(round(q / lot)))
        return n * lot
    return (q // lot) * lot


def freeze_chunk(freeze_qty: int, lot_size: int) -> int:
    """Largest lot-multiple chunk that does not exceed exchange freeze qty."""
    lot = max(1, int(lot_size or 1))
    freeze = int(freeze_qty or 0)
    if freeze <= 0:
        # No freeze configured — allow up to a large but finite chunk (200 lots)
        return lot * 200
    chunk = (freeze // lot) * lot
    return chunk if chunk >= lot else lot


def slice_quantity(
    qty: int,
    lot_size: int,
    freeze_qty: int,
    *,
    lots_per_order: int | None = None,
) -> list[int]:
    """Split qty into exchange-legal slices (lot multiples, each ≤ freeze).

    If lots_per_order is set, prefer that many lots per child order (still
    capped by freeze).
    """
    lot = max(1, int(lot_size or 1))
    total = align_qty(qty, lot, round_mode="floor")
    if total <= 0:
        return []

    max_chunk = freeze_chunk(freeze_qty, lot)
    if lots_per_order and lots_per_order > 0:
        preferred = int(lots_per_order) * lot
        max_chunk = min(max_chunk, preferred) if preferred >= lot else max_chunk
    max_chunk = max(lot, max_chunk)

    slices: list[int] = []
    left = total
    while left > 0:
        take = min(left, max_chunk)
        take = align_qty(take, lot, round_mode="floor")
        if take < lot:
            break
        slices.append(take)
        left -= take
    return slices


def resolve_lot_and_freeze(
    symbol: str | None = None,
    *,
    trading_symbol: str | None = None,
    exchange_instrument_id: int | None = None,
) -> tuple[int, int]:
    """Best-effort lot_size + freeze_qty for an underlying / contract."""
    from app.market.instruments import UNDERLYINGS, instrument_master

    sym = (symbol or "").strip().upper() or infer_underlying(trading_symbol)
    lot = 1
    freeze = 0
    meta = UNDERLYINGS.get(sym) or {}
    if meta:
        lot = int(meta.get("lot_size") or 1)
        freeze = int(meta.get("freeze_qty") or 0)
    if sym:
        try:
            lot = int(instrument_master.lot_size(sym) or lot)
            freeze = int(instrument_master.meta(sym).get("freeze_qty") or freeze)
        except Exception:
            pass

    # Prefer live master contract lot when available
    try:
        from app.market.live_instruments import live_instruments

        inst = None
        if exchange_instrument_id and live_instruments.by_id:
            inst = live_instruments.by_id.get(int(exchange_instrument_id))
        if inst is None and trading_symbol and live_instruments.by_key:
            inst = live_instruments.by_key.get(f"TSYM|{trading_symbol}")
            if inst is None:
                # case / spacing variants
                for k, v in live_instruments.by_key.items():
                    if k.startswith("TSYM|") and k.upper() == f"TSYM|{trading_symbol}".upper():
                        inst = v
                        break
        if inst is not None:
            live_lot = int(getattr(inst, "lot_size", 0) or 0)
            if live_lot > 0:
                lot = live_lot
            if not sym and getattr(inst, "name_underlying", None):
                sym = str(inst.name_underlying).upper()
                meta2 = UNDERLYINGS.get(sym) or {}
                if meta2 and not freeze:
                    freeze = int(meta2.get("freeze_qty") or 0)
    except Exception:
        pass

    lot = max(1, lot)
    if freeze <= 0:
        freeze = lot * 24  # sensible default cap
    # Ensure freeze itself is expressed as at least one lot
    freeze = max(lot, freeze)
    return lot, freeze


def normalize_order_qty(
    qty: int,
    *,
    symbol: str | None = None,
    trading_symbol: str | None = None,
    exchange_instrument_id: int | None = None,
    lots_per_order: int | None = None,
) -> tuple[int, int, list[int]]:
    """Return (lot, freeze, slices) for an order quantity."""
    lot, freeze = resolve_lot_and_freeze(
        symbol,
        trading_symbol=trading_symbol,
        exchange_instrument_id=exchange_instrument_id,
    )
    slices = slice_quantity(qty, lot, freeze, lots_per_order=lots_per_order)
    return lot, freeze, slices


def sync_underlying_lots_from_live() -> dict[str, int]:
    """Update UNDERLYINGS lot_size from the live instrument master when loaded."""
    from collections import Counter

    from app.market.instruments import UNDERLYINGS
    from app.market.live_instruments import live_instruments

    updated: dict[str, int] = {}
    if not live_instruments.loaded:
        return updated
    counts: dict[str, Counter] = {s: Counter() for s in UNDERLYINGS}
    for inst in live_instruments.by_id.values():
        name = (inst.name_underlying or "").upper()
        if name in counts and inst.lot_size and inst.option_type in ("CE", "PE"):
            counts[name][int(inst.lot_size)] += 1
    for sym, counter in counts.items():
        if not counter:
            continue
        lot, _n = counter.most_common(1)[0]
        if lot > 0 and int(UNDERLYINGS[sym].get("lot_size") or 0) != lot:
            UNDERLYINGS[sym]["lot_size"] = lot
            # Keep freeze as a lot multiple
            fr = int(UNDERLYINGS[sym].get("freeze_qty") or 0)
            UNDERLYINGS[sym]["freeze_qty"] = max(lot, (fr // lot) * lot) if fr else lot * 24
            updated[sym] = lot
    return updated
