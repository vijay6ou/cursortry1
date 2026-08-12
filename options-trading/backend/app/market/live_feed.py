"""Live market data feed over Jainam Binary Market Data quotes API."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from typing import Callable, Optional

from app.brokers.jainam_xts import JainamAPIError, jainam_client
from app.core.settings import get_settings
from app.market.instruments import UNDERLYINGS
from app.market.live_instruments import live_instruments
from app.models.schemas import MarketSnapshot, Quote

logger = logging.getLogger("options.live_feed")

# Cash-segment index instrument IDs (from /instruments/indexlist)
INDEX_INSTRUMENTS: dict[str, tuple[int, int]] = {
    # symbol -> (exchangeSegment, exchangeInstrumentID)
    "NIFTY": (1, 26000),
    "BANKNIFTY": (1, 26001),
    "FINNIFTY": (1, 26034),
    "MIDCPNIFTY": (1, 26121),
    "SENSEX": (11, 26065),
}


class LiveMarketFeed:
    def __init__(self, poll_ms: int = 700) -> None:
        self.poll_ms = poll_ms
        self._lock = threading.RLock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._subscribers: list[Callable[[MarketSnapshot], None]] = []
        self._quotes: dict[str, Quote] = {}  # trading_symbol -> quote
        self._id_to_tsym: dict[int, str] = {}
        self._id_to_underlying: dict[int, str] = {}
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
        self.last_poll_at: Optional[datetime] = None
        self.last_quote_count: int = 0

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="live-md")
        self._thread.start()
        logger.info("Live market feed started")

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
        self._thread = None
        logger.info("Live market feed stopped")

    def activate(self) -> dict:
        """Seed index watches, sync open positions, start polling. Call after Jainam login."""
        self.seed_indices()
        self.sync_position_instruments()
        self.start()
        try:
            self._poll_once()
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("Initial live poll: %s", exc)
        return {
            "running": self._running,
            "watching": len(self._watch),
            "spots": dict(self._spots),
            "last_error": self.last_error,
            "last_quote_count": self.last_quote_count,
        }

    def seed_indices(self) -> None:
        for sym, (seg, iid) in INDEX_INSTRUMENTS.items():
            if sym not in UNDERLYINGS:
                continue
            self.watch_instruments(
                [
                    {
                        "exchangeSegment": seg,
                        "exchangeInstrumentID": iid,
                        "tradingSymbol": f"{sym}-INDEX",
                        "underlying": sym,
                    }
                ]
            )

    def sync_position_instruments(self) -> None:
        """Watch instruments from dealer NetWise positions for LTP."""
        try:
            raw = jainam_client.get_positions("NetWise")
        except Exception as exc:
            logger.warning("Could not sync position instruments: %s", exc)
            return
        rows = []
        if isinstance(raw, dict):
            rows = raw.get("positionList") or []
        elif isinstance(raw, list):
            rows = raw
        instruments = []
        for row in rows:
            try:
                qty = int(float(row.get("Quantity") or 0))
            except Exception:
                qty = 0
            if qty == 0:
                continue
            iid = row.get("ExchangeInstrumentId") or row.get("ExchangeInstrumentID")
            if not iid:
                continue
            seg = row.get("ExchangeSegment") or "NSEFO"
            if isinstance(seg, str) and not seg.isdigit():
                from app.brokers.jainam_xts import SEGMENT_CODE

                seg = SEGMENT_CODE.get(seg, 2 if "NSE" in seg else 12)
            tsym = str(row.get("TradingSymbol") or iid)
            instruments.append(
                {
                    "exchangeSegment": int(seg) if str(seg).isdigit() else seg,
                    "exchangeInstrumentID": int(iid),
                    "tradingSymbol": tsym,
                }
            )
        if instruments:
            self.watch_instruments(instruments)

    def subscribe(self, cb: Callable[[MarketSnapshot], None]) -> None:
        self._subscribers.append(cb)

    def watch_instruments(self, instruments: list[dict]) -> None:
        """instruments: [{exchangeSegment, exchangeInstrumentID, tradingSymbol?, underlying?}]"""
        with self._lock:
            existing = {
                (int(w["exchangeSegment"]) if str(w["exchangeSegment"]).isdigit() else w["exchangeSegment"],
                 int(w["exchangeInstrumentID"]))
                for w in self._watch
            }
            for inst in instruments:
                seg = inst["exchangeSegment"]
                if isinstance(seg, str) and seg.isdigit():
                    seg = int(seg)
                iid = int(inst["exchangeInstrumentID"])
                key = (seg, iid)
                if key not in existing:
                    self._watch.append(
                        {"exchangeSegment": seg, "exchangeInstrumentID": iid}
                    )
                    existing.add(key)
                if inst.get("tradingSymbol"):
                    self._id_to_tsym[iid] = inst["tradingSymbol"]
                if inst.get("underlying"):
                    self._id_to_underlying[iid] = inst["underlying"]

    def get_spot(self, symbol: str) -> float:
        with self._lock:
            return self._spots.get(symbol, float(UNDERLYINGS[symbol]["spot_base"]))

    def get_future(self, symbol: str) -> float:
        # Prefer nearest future quote if watched; else spot proxy
        with self._lock:
            for tsym, q in self._quotes.items():
                if tsym.startswith(symbol) and "FUT" in tsym.upper() and q.ltp:
                    return q.ltp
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
        logger.info("bump ignored in LIVE mode (%s %+s)", symbol, points)

    def set_spot(self, symbol: str, value: float) -> None:
        with self._lock:
            self._spots[symbol] = value

    def quote_by_id(self, exchange_instrument_id: int) -> Optional[Quote]:
        iid = int(exchange_instrument_id)
        with self._lock:
            tsym = self._id_to_tsym.get(iid)
            if tsym and tsym in self._quotes:
                return self._quotes[tsym]
            for q in self._quotes.values():
                if q.token == str(iid):
                    return q
        return None

    def quote(self, trading_sym: str, symbol_hint: str | None = None) -> Optional[Quote]:
        with self._lock:
            q = self._quotes.get(trading_sym)
            if q:
                return q
        return self._fetch_one(trading_sym, symbol_hint)

    def _fetch_one(self, trading_sym: str, symbol_hint: str | None) -> Optional[Quote]:
        inst = live_instruments.by_key.get(f"TSYM|{trading_sym}")
        if not inst:
            # DisplayName style "NIFTY 11AUG2026 CE 24500" — try resolve via API
            return None
        from app.brokers.jainam_xts import SEGMENT_CODE

        seg = SEGMENT_CODE.get(inst.exchange_segment, inst.exchange_segment)
        self.watch_instruments(
            [
                {
                    "exchangeSegment": seg,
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

    def status(self) -> dict:
        with self._lock:
            return {
                "running": self._running,
                "watching": len(self._watch),
                "quotes_cached": len(self._quotes),
                "last_poll_at": self.last_poll_at.isoformat() if self.last_poll_at else None,
                "last_quote_count": self.last_quote_count,
                "last_error": self.last_error,
                "spots": dict(self._spots),
            }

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
        # Prefer full quote (1512); touchline (1501) as fallback
        for code in (1512, 1501):
            try:
                result = jainam_client.get_quotes(
                    watch, xts_message_code=code, publish_format="JSON"
                )
                n = self._ingest_quotes(result)
                if n > 0:
                    self.last_quote_count = n
                    self.last_poll_at = datetime.utcnow()
                    self.last_error = None
                    return
            except JainamAPIError as exc:
                self.last_error = str(exc)
                if "Token" in str(exc) or "Authorization" in str(exc):
                    raise
        # still record poll time even if empty (market closed)
        self.last_poll_at = datetime.utcnow()

    def _ingest_quotes(self, result: dict) -> int:
        rows = []
        if isinstance(result, dict):
            rows = (
                result.get("listQuotes")
                or result.get("quotes")
                or result.get("quoteList")
                or []
            )
            if not rows:
                for v in result.values():
                    if isinstance(v, list) and v and (
                        isinstance(v[0], (dict, str))
                    ):
                        rows = v
                        break
        elif isinstance(result, list):
            rows = result

        ingested = 0
        with self._lock:
            for row in rows:
                if isinstance(row, str):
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
                if not iid:
                    continue
                touch = row.get("Touchline") if isinstance(row.get("Touchline"), dict) else {}
                tsym = self._id_to_tsym.get(iid) or str(
                    row.get("TradingSymbol") or row.get("tradingSymbol") or iid
                )
                ltp = float(
                    row.get("LastTradedPrice")
                    or touch.get("LastTradedPrice")
                    or row.get("ltp")
                    or 0
                )
                if not ltp:
                    continue
                bid = float(
                    (row.get("BidInfo") or {}).get("Price")
                    or (touch.get("BidInfo") or {}).get("Price")
                    or row.get("bid")
                    or ltp
                )
                ask = float(
                    (row.get("AskInfo") or {}).get("Price")
                    or (touch.get("AskInfo") or {}).get("Price")
                    or row.get("ask")
                    or ltp
                )
                q = Quote(
                    token=str(iid),
                    trading_symbol=tsym,
                    ltp=ltp,
                    bid=bid,
                    ask=ask,
                    open=float(row.get("Open") or touch.get("Open") or ltp),
                    high=float(row.get("High") or touch.get("High") or ltp),
                    low=float(row.get("Low") or touch.get("Low") or ltp),
                    close=float(row.get("Close") or touch.get("Close") or ltp),
                )
                self._quotes[tsym] = q
                ingested += 1
                underlying = self._id_to_underlying.get(iid)
                if underlying:
                    self._spots[underlying] = ltp
                    if underlying not in self._day_open or self._day_open[underlying] == float(
                        UNDERLYINGS.get(underlying, {}).get("spot_base", 0)
                    ):
                        self._day_open[underlying] = float(row.get("Open") or touch.get("Open") or ltp)
                    self._prev_close[underlying] = float(
                        row.get("Close") or touch.get("Close") or ltp
                    )

            for sym in list(self._spots.keys()):
                snap = MarketSnapshot(
                    underlying=sym,
                    exchange=UNDERLYINGS[sym]["exchange"],
                    spot=self._spots[sym],
                    future=self._spots[sym] * 1.001,
                    day_open=self._day_open.get(sym, self._spots[sym]),
                    prev_close=self._prev_close.get(sym, self._spots[sym]),
                    prev_high=self._prev_high.get(sym, self._spots[sym]),
                    prev_low=self._prev_low.get(sym, self._spots[sym]),
                    quotes={
                        k: v
                        for k, v in self._quotes.items()
                        if k.startswith(sym) or k == f"{sym}-INDEX"
                    },
                    timestamp=datetime.utcnow(),
                )
                for cb in list(self._subscribers):
                    try:
                        cb(snap)
                    except Exception:
                        pass
        return ingested


live_market = LiveMarketFeed()
