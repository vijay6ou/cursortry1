"""Live market data feed over Jainam Binary Market Data quotes API."""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Callable, Optional

from app.brokers.jainam_xts import JainamAPIError, jainam_client
from app.core.enums import Exchange
from app.core.settings import get_settings
from app.market.instruments import UNDERLYINGS
from app.market.live_instruments import live_instruments
from app.models.schemas import MarketSnapshot, Quote

logger = logging.getLogger("options.live_feed")


class LiveMarketFeed:
    def __init__(self, poll_ms: int = 700) -> None:
        self.poll_ms = poll_ms
        self._lock = threading.RLock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._subscribers: list[Callable[[MarketSnapshot], None]] = []
        self._quotes: dict[str, Quote] = {}  # trading_symbol -> quote
        self._id_to_tsym: dict[int, str] = {}
        self._spots: dict[str, float] = {
            s: float(m["spot_base"]) for s, m in UNDERLYINGS.items()
        }
        self._day_open: dict[str, float] = dict(self._spots)
        self._prev_close: dict[str, float] = dict(self._spots)
        self._prev_high: dict[str, float] = dict(self._spots)
        self._prev_low: dict[str, float] = dict(self._spots)
        self._watch: list[dict] = []  # {exchangeSegment, exchangeInstrumentID}
        self.speed: float = 1.0
        self.paused: bool = False
        self.last_error: Optional[str] = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="live-md")
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)

    def subscribe(self, cb: Callable[[MarketSnapshot], None]) -> None:
        self._subscribers.append(cb)

    def watch_instruments(self, instruments: list[dict]) -> None:
        """instruments: [{exchangeSegment, exchangeInstrumentID, tradingSymbol?}]"""
        with self._lock:
            existing = {
                (w["exchangeSegment"], int(w["exchangeInstrumentID"])) for w in self._watch
            }
            for inst in instruments:
                key = (inst["exchangeSegment"], int(inst["exchangeInstrumentID"]))
                if key not in existing:
                    self._watch.append(
                        {
                            "exchangeSegment": inst["exchangeSegment"],
                            "exchangeInstrumentID": int(inst["exchangeInstrumentID"]),
                        }
                    )
                    if inst.get("tradingSymbol"):
                        self._id_to_tsym[int(inst["exchangeInstrumentID"])] = inst[
                            "tradingSymbol"
                        ]

    def get_spot(self, symbol: str) -> float:
        with self._lock:
            return self._spots.get(symbol, float(UNDERLYINGS[symbol]["spot_base"]))

    def get_future(self, symbol: str) -> float:
        return self.get_spot(symbol) * 1.001

    def day_open(self, symbol: str) -> float:
        return self._day_open.get(symbol, self.get_spot(symbol))

    def prev_close(self, symbol: str) -> float:
        return self._prev_close.get(symbol, self.get_spot(symbol))

    def prev_high(self, symbol: str) -> float:
        return self._prev_high.get(symbol, self.get_spot(symbol))

    def prev_low(self, symbol: str) -> float:
        return self._prev_low.get(symbol, self.get_spot(symbol))

    def bump(self, symbol: str, points: float) -> None:
        # no-op in live; keep API compatible
        logger.info("bump ignored in LIVE mode (%s %+s)", symbol, points)

    def set_spot(self, symbol: str, value: float) -> None:
        with self._lock:
            self._spots[symbol] = value

    def quote(self, trading_sym: str, symbol_hint: str | None = None) -> Optional[Quote]:
        with self._lock:
            q = self._quotes.get(trading_sym)
            if q:
                return q
        # try resolve instrument and fetch once
        return self._fetch_one(trading_sym, symbol_hint)

    def _fetch_one(self, trading_sym: str, symbol_hint: str | None) -> Optional[Quote]:
        inst = live_instruments.by_key.get(f"TSYM|{trading_sym}")
        if not inst:
            return None
        self.watch_instruments(
            [
                {
                    "exchangeSegment": inst.exchange_segment,
                    "exchangeInstrumentID": inst.exchange_instrument_id,
                    "tradingSymbol": trading_sym,
                }
            ]
        )
        try:
            self._poll_once()
        except Exception as exc:
            self.last_error = str(exc)
            return None
        with self._lock:
            return self._quotes.get(trading_sym)

    def snapshot(self, symbol: str) -> MarketSnapshot:
        with self._lock:
            spot = self._spots.get(symbol, float(UNDERLYINGS[symbol]["spot_base"]))
            exchange = UNDERLYINGS[symbol]["exchange"]
            quotes = {
                k: v
                for k, v in self._quotes.items()
                if k.startswith(symbol) or k == f"{symbol}-INDEX"
            }
            return MarketSnapshot(
                underlying=symbol,
                exchange=exchange,
                spot=spot,
                future=spot * 1.001,
                day_open=self._day_open.get(symbol, spot),
                prev_close=self._prev_close.get(symbol, spot),
                prev_high=self._prev_high.get(symbol, spot),
                prev_low=self._prev_low.get(symbol, spot),
                quotes=quotes,
                timestamp=datetime.utcnow(),
            )

    def get_leg_range(self, trading_sym: str) -> tuple[float, float]:
        q = self.quote(trading_sym)
        if not q:
            return 0.0, 0.0
        return q.high or q.ltp, q.low or q.ltp

    def reset_leg_range(self, trading_sym: str) -> None:
        pass

    def _loop(self) -> None:
        while self._running:
            if not self.paused and get_settings().is_live and jainam_client.market_logged_in:
                try:
                    self._poll_once()
                except Exception as exc:
                    self.last_error = str(exc)
                    logger.warning("Live poll error: %s", exc)
            time.sleep(max(0.2, self.poll_ms / 1000.0))

    def _poll_once(self) -> None:
        with self._lock:
            watch = list(self._watch)
        if not watch:
            return
        # chunk to avoid huge payloads
        for i in range(0, len(watch), 50):
            chunk = watch[i : i + 50]
            result = jainam_client.get_quotes(chunk, xts_message_code=1502, publish_format="JSON")
            self._ingest_quotes(result)

    def _ingest_quotes(self, result: dict) -> None:
        # result shapes vary: listQuotes / quotesList / dict
        rows = []
        if isinstance(result, dict):
            rows = (
                result.get("listQuotes")
                or result.get("quotes")
                or result.get("quoteList")
                or []
            )
            if not rows:
                # sometimes values are JSON strings
                for v in result.values():
                    if isinstance(v, list):
                        rows = v
                        break
        elif isinstance(result, list):
            rows = result

        with self._lock:
            for row in rows:
                if isinstance(row, str):
                    import json

                    try:
                        row = json.loads(row)
                    except Exception:
                        continue
                if not isinstance(row, dict):
                    continue
                iid = int(
                    row.get("ExchangeInstrumentID")
                    or row.get("exchangeInstrumentID")
                    or 0
                )
                tsym = self._id_to_tsym.get(iid) or str(
                    row.get("TradingSymbol") or row.get("tradingSymbol") or iid
                )
                ltp = float(
                    row.get("LastTradedPrice")
                    or row.get("Touchline", {}).get("LastTradedPrice")
                    or row.get("ltp")
                    or 0
                )
                bid = float(
                    row.get("BidInfo", {}).get("Price")
                    or row.get("Touchline", {}).get("BidInfo", {}).get("Price")
                    or row.get("bid")
                    or ltp
                )
                ask = float(
                    row.get("AskInfo", {}).get("Price")
                    or row.get("Touchline", {}).get("AskInfo", {}).get("Price")
                    or row.get("ask")
                    or ltp
                )
                q = Quote(
                    token=str(iid),
                    trading_symbol=tsym,
                    ltp=ltp,
                    bid=bid,
                    ask=ask,
                    open=float(row.get("Open") or row.get("Touchline", {}).get("Open") or ltp),
                    high=float(row.get("High") or row.get("Touchline", {}).get("High") or ltp),
                    low=float(row.get("Low") or row.get("Touchline", {}).get("Low") or ltp),
                    close=float(row.get("Close") or row.get("Touchline", {}).get("Close") or ltp),
                )
                self._quotes[tsym] = q
                # update spot if index-like
                for sym in UNDERLYINGS:
                    if tsym.upper() in (sym, f"{sym}-INDEX") or (
                        UNDERLYINGS[sym].get("index") and tsym.upper() == sym
                    ):
                        self._spots[sym] = ltp

            for sym in list(self._spots.keys()):
                snap = self.snapshot(sym)
                for cb in list(self._subscribers):
                    try:
                        cb(snap)
                    except Exception:
                        pass


live_market = LiveMarketFeed()