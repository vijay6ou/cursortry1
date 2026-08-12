"""Simulated live market data feed for NSE FO / BSE FO underlyings."""

from __future__ import annotations

import math
import random
import threading
import time
from datetime import date, datetime
from typing import Callable, Optional

from app.core.enums import Exchange, OptionType
from app.market.greeks import bs_price, round_to_strike
from app.market.instruments import UNDERLYINGS, instrument_master, trading_symbol
from app.models.schemas import MarketSnapshot, Quote


class MarketDataSimulator:
    """Generates realistic option chain quotes with Brownian-like underlying moves."""

    def __init__(self, tick_ms: int = 500) -> None:
        self.tick_ms = tick_ms
        self._lock = threading.RLock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._subscribers: list[Callable[[MarketSnapshot], None]] = []
        self._spots: dict[str, float] = {
            s: float(m["spot_base"]) for s, m in UNDERLYINGS.items()
        }
        self._day_open: dict[str, float] = dict(self._spots)
        self._prev_close: dict[str, float] = {
            s: v * (1 - random.uniform(-0.005, 0.005)) for s, v in self._spots.items()
        }
        self._prev_high: dict[str, float] = {
            s: v * 1.01 for s, v in self._prev_close.items()
        }
        self._prev_low: dict[str, float] = {
            s: v * 0.99 for s, v in self._prev_close.items()
        }
        self._iv_base: dict[str, float] = {
            s: 0.14 if m.get("index") else 0.22 for s, m in UNDERLYINGS.items()
        }
        self._highs: dict[str, float] = dict(self._spots)
        self._lows: dict[str, float] = dict(self._spots)
        self._leg_highs: dict[str, float] = {}
        self._leg_lows: dict[str, float] = {}
        self.speed: float = 1.0  # simulation speed multiplier
        self.paused: bool = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="md-sim")
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)

    def subscribe(self, cb: Callable[[MarketSnapshot], None]) -> None:
        self._subscribers.append(cb)

    def get_spot(self, symbol: str) -> float:
        with self._lock:
            return self._spots[symbol]

    def get_future(self, symbol: str) -> float:
        # simple basis
        return self.get_spot(symbol) * 1.0015

    def day_open(self, symbol: str) -> float:
        return self._day_open[symbol]

    def prev_close(self, symbol: str) -> float:
        return self._prev_close[symbol]

    def prev_high(self, symbol: str) -> float:
        return self._prev_high[symbol]

    def prev_low(self, symbol: str) -> float:
        return self._prev_low[symbol]

    def set_spot(self, symbol: str, value: float) -> None:
        with self._lock:
            self._spots[symbol] = value

    def bump(self, symbol: str, points: float) -> None:
        with self._lock:
            self._spots[symbol] = max(1.0, self._spots[symbol] + points)

    def _loop(self) -> None:
        while self._running:
            if not self.paused:
                self._tick()
            time.sleep(max(0.05, self.tick_ms / 1000.0 / max(self.speed, 0.1)))

    def _tick(self) -> None:
        snapshots: list[MarketSnapshot] = []
        with self._lock:
            for symbol, meta in UNDERLYINGS.items():
                vol = 0.00015 if meta.get("index") else 0.0004
                shock = random.gauss(0, vol) * self._spots[symbol]
                # mild mean reversion
                shock += (meta["spot_base"] - self._spots[symbol]) * 0.00002
                self._spots[symbol] = max(1.0, self._spots[symbol] + shock)
                spot = self._spots[symbol]
                self._highs[symbol] = max(self._highs[symbol], spot)
                self._lows[symbol] = min(self._lows[symbol], spot)

                snap = self._build_snapshot(symbol, spot, meta["exchange"])
                snapshots.append(snap)

        for snap in snapshots:
            for cb in list(self._subscribers):
                try:
                    cb(snap)
                except Exception:
                    pass

    def _build_snapshot(self, symbol: str, spot: float, exchange: Exchange) -> MarketSnapshot:
        meta = UNDERLYINGS[symbol]
        step = meta["strike_step"]
        fut = spot * 1.0015
        atm = round_to_strike(spot, step)
        expiries = instrument_master.expiries(symbol)[:3]
        quotes: dict[str, Quote] = {}

        # Index / spot
        spot_sym = f"{symbol}-INDEX"
        quotes[spot_sym] = Quote(
            token=instrument_master.get(spot_sym).token if instrument_master.get(spot_sym) else "0",
            trading_symbol=spot_sym,
            ltp=round(spot, 2),
            bid=round(spot - 0.05, 2),
            ask=round(spot + 0.05, 2),
            open=self._day_open[symbol],
            high=self._highs[symbol],
            low=self._lows[symbol],
            close=self._prev_close[symbol],
        )

        iv = self._iv_base[symbol] * (1 + random.uniform(-0.02, 0.02))
        r = 0.07
        now = datetime.utcnow()

        for exp in expiries:
            t_days = max((exp - date.today()).days, 0) + 0.3
            t = t_days / 365.0
            fut_sym = trading_symbol(symbol, exp, None, OptionType.FUT)
            quotes[fut_sym] = Quote(
                token=instrument_master.get(fut_sym).token if instrument_master.get(fut_sym) else "0",
                trading_symbol=fut_sym,
                ltp=round(fut, 2),
                bid=round(fut - 0.5, 2),
                ask=round(fut + 0.5, 2),
                open=fut,
                high=fut,
                low=fut,
                close=fut,
            )

            for i in range(-15, 16):
                strike = round_to_strike(atm + i * step, step)
                for is_call, opt in ((True, OptionType.CE), (False, OptionType.PE)):
                    # skew: OTM slightly higher IV
                    moneyness = abs(math.log(max(spot, 1) / strike))
                    local_iv = iv * (1 + 0.5 * moneyness)
                    px = bs_price(spot, strike, t, r, local_iv, is_call)
                    # add tiny noise
                    px = max(0.05, px * (1 + random.uniform(-0.003, 0.003)))
                    spread = max(0.05, px * 0.008)
                    bid = max(0.05, round(px - spread / 2, 2))
                    ask = round(px + spread / 2, 2)
                    ltp = round((bid + ask) / 2, 2)
                    tsym = trading_symbol(symbol, exp, strike, opt)
                    q = Quote(
                        token=instrument_master.get(tsym).token if instrument_master.get(tsym) else "0",
                        trading_symbol=tsym,
                        ltp=ltp,
                        bid=bid,
                        ask=ask,
                        bid_qty=random.randint(50, 500),
                        ask_qty=random.randint(50, 500),
                        open=ltp,
                        high=ltp,
                        low=ltp,
                        close=ltp,
                        volume=random.randint(1000, 50000),
                        oi=random.randint(10000, 500000),
                        depth_bids=[bid, bid - 0.05, bid - 0.1],
                        depth_asks=[ask, ask + 0.05, ask + 0.1],
                    )
                    quotes[tsym] = q
                    # track highs/lows for range breakout
                    prev_h = self._leg_highs.get(tsym, ltp)
                    prev_l = self._leg_lows.get(tsym, ltp)
                    self._leg_highs[tsym] = max(prev_h, ltp)
                    self._leg_lows[tsym] = min(prev_l, ltp)

        return MarketSnapshot(
            underlying=symbol,
            exchange=exchange,
            spot=round(spot, 2),
            future=round(fut, 2),
            day_open=self._day_open[symbol],
            prev_close=self._prev_close[symbol],
            prev_high=self._prev_high[symbol],
            prev_low=self._prev_low[symbol],
            quotes=quotes,
            timestamp=now,
        )

    def quote(self, trading_sym: str, symbol_hint: str | None = None) -> Optional[Quote]:
        """Build a one-off quote for a trading symbol."""
        with self._lock:
            # find symbol
            symbol = symbol_hint
            if not symbol:
                for s in UNDERLYINGS:
                    if trading_sym.startswith(s):
                        symbol = s
                        break
            if not symbol:
                return None
            snap = self._build_snapshot(symbol, self._spots[symbol], UNDERLYINGS[symbol]["exchange"])
            return snap.quotes.get(trading_sym)

    def get_leg_range(self, trading_sym: str) -> tuple[float, float]:
        return (
            self._leg_highs.get(trading_sym, 0.0),
            self._leg_lows.get(trading_sym, 0.0),
        )

    def reset_leg_range(self, trading_sym: str) -> None:
        self._leg_highs.pop(trading_sym, None)
        self._leg_lows.pop(trading_sym, None)

    def snapshot(self, symbol: str) -> MarketSnapshot:
        with self._lock:
            return self._build_snapshot(symbol, self._spots[symbol], UNDERLYINGS[symbol]["exchange"])


market_data = MarketDataSimulator()