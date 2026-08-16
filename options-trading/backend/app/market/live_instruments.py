"""Load NSEFO / BSE FO instrument master from Jainam XTS market data API."""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

from app.brokers.jainam_xts import JainamAPIError, jainam_client
from app.core.enums import Exchange, OptionType
from app.market.greeks import atm_strike, round_to_strike
from app.market.instruments import UNDERLYINGS

logger = logging.getLogger("options.xts_master")


@dataclass
class XTSInstrument:
    exchange_segment: str
    exchange_instrument_id: int
    name: str
    description: str
    series: str
    name_underlying: str
    instrument_type: str  # CE/PE/FUT/OPTIDX/...
    option_type: Optional[str]
    strike: Optional[float]
    expiry: Optional[date]
    lot_size: int
    tick_size: float
    trading_symbol: str


def _parse_expiry(raw: str) -> Optional[date]:
    raw = (raw or "").strip()
    if not raw or raw in ("0", "-1"):
        return None
    # Prefer explicit date strings — never treat large instrument IDs as epochs
    for fmt in (
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%d",
        "%d%b%Y",
        "%d-%b-%Y",
        "%d%b%y",
        "%d-%m-%Y",
    ):
        try:
            return datetime.strptime(raw.replace(" ", "")[:26], fmt).date()
        except ValueError:
            continue
    return None


def _parse_master_line(line: str) -> Optional[XTSInstrument]:
    """
    Jainam SMPD master columns (observed):
    0 ExchangeSegment | 1 ExchangeInstrumentID | 2 InstTypeNum | 3 Name |
    4 TradingSymbol | 5 Series | 6 SeriesName | 7 InstrumentID |
    8 HighBand | 9 LowBand | … | Expiry(ISO) | Strike(opt) | OptCode | DisplayName | …
    """
    parts = [p.strip() for p in line.strip().split("|")]
    if len(parts) < 12:
        return None
    try:
        segment = parts[0]
        if segment not in ("NSEFO", "BSEFO", "2", "12"):
            if segment.isdigit():
                segment = {2: "NSEFO", 12: "BSEFO"}.get(int(segment), segment)
            else:
                return None
        iid = int(float(parts[1]))
    except Exception:
        return None

    name = parts[3] if len(parts) > 3 else ""
    trading_symbol = parts[4] if len(parts) > 4 else name
    series = (parts[5] if len(parts) > 5 else "").upper()
    description = parts[6] if len(parts) > 6 else trading_symbol

    option_type = None
    instrument_type = series or "UNK"
    strike = None
    expiry = None
    lot_size = 1
    tick_size = 0.05

    # Expiry + strike sit after the ISO expiry column
    for i, p in enumerate(parts):
        if "T" in p and p[:4].isdigit():
            exp = _parse_expiry(p)
            if exp and 2024 <= exp.year <= 2035:
                expiry = exp
                # Options: next field is strike
                if i + 1 < len(parts):
                    try:
                        cand = float(parts[i + 1])
                        if series.startswith("OPT") or series in ("IO", "IF"):
                            if 50 <= cand <= 200000:
                                strike = cand
                    except ValueError:
                        pass
                break

    tsu = (trading_symbol or "").upper()
    if series.startswith("OPT") or series in ("IO",):
        if tsu.endswith("CE") or re.search(r"\bCE\b", " ".join(parts).upper()):
            option_type = "CE"
            instrument_type = "CE"
        elif tsu.endswith("PE") or re.search(r"\bPE\b", " ".join(parts).upper()):
            option_type = "PE"
            instrument_type = "PE"
    elif series.startswith("FUT") or series in ("IF", "FF"):
        instrument_type = "FUT"
        option_type = None

    # Lot / tick: prefer modest integers near the middle of the row
    for p in parts[10:16]:
        try:
            v = float(p)
            if v in (0.05, 0.1, 0.01, 0.25):
                tick_size = v
            elif v >= 1 and v == int(v) and 1 <= v <= 50000:
                # lot-like; take last reasonable
                if v not in (1,) or lot_size == 1:
                    if v > 1:
                        lot_size = int(v)
        except ValueError:
            continue

    # Strike fallback from trading symbol e.g. NIFTY2681124500CE
    if strike is None and option_type:
        m = re.search(r"(\d{3,6})(CE|PE)$", tsu)
        if m:
            strike = float(m.group(1))

    underlying = (name or "").upper().split()[0] if name else ""
    for sym in UNDERLYINGS:
        if underlying == sym or underlying.startswith(sym) or sym in (name or "").upper():
            underlying = sym
            break
    # Avoid mapping MIDCPNIFTY → NIFTY via substring; prefer longest match
    for sym in sorted(UNDERLYINGS.keys(), key=len, reverse=True):
        if sym in (name or "").upper() or sym in tsu:
            underlying = sym
            break

    return XTSInstrument(
        exchange_segment="NSEFO" if "NSE" in str(segment) else "BSEFO",
        exchange_instrument_id=iid,
        name=name or underlying,
        description=description,
        series=series,
        name_underlying=underlying or name,
        instrument_type=instrument_type or "UNK",
        option_type=option_type,
        strike=strike,
        expiry=expiry,
        lot_size=lot_size or 1,
        tick_size=tick_size or 0.05,
        trading_symbol=trading_symbol or name,
    )


class LiveInstrumentStore:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.by_id: dict[int, XTSInstrument] = {}
        self.by_key: dict[str, XTSInstrument] = {}  # SYMBOL|EXP|STRIKE|CE
        self.loaded: bool = False
        self.last_error: Optional[str] = None

    def load(self, force: bool = False) -> int:
        with self._lock:
            if self.loaded and not force:
                return len(self.by_id)
            try:
                text = jainam_client.get_master(["NSEFO", "BSEFO"])
            except JainamAPIError as exc:
                self.last_error = str(exc)
                logger.error("Master download failed: %s", exc)
                raise
            count = 0
            self.by_id.clear()
            self.by_key.clear()
            for line in text.splitlines():
                if not line or line.startswith("ExchangeSegment"):
                    continue
                inst = _parse_master_line(line)
                if not inst:
                    continue
                self.by_id[inst.exchange_instrument_id] = inst
                key = self._key(
                    inst.name_underlying,
                    inst.expiry,
                    inst.strike,
                    inst.option_type or inst.instrument_type,
                )
                self.by_key[key] = inst
                # also index by trading symbol
                self.by_key[f"TSYM|{inst.trading_symbol}"] = inst
                count += 1
            self.loaded = count > 0
            self.last_error = None if self.loaded else "Empty master"
            if self.loaded:
                try:
                    from app.market.qty_rules import sync_underlying_lots_from_live

                    updated = sync_underlying_lots_from_live()
                    if updated:
                        logger.info("Synced live lot sizes: %s", updated)
                except Exception as exc:
                    logger.warning("Lot sync skipped: %s", exc)
            logger.info("Loaded %s live instruments", count)
            return count

    def _key(
        self,
        symbol: str,
        expiry: Optional[date],
        strike: Optional[float],
        opt: Optional[str],
    ) -> str:
        exp = expiry.isoformat() if expiry else ""
        st = f"{float(strike):.2f}" if strike is not None else ""
        return f"{symbol.upper()}|{exp}|{st}|{(opt or '').upper()}"

    def resolve(
        self,
        symbol: str,
        expiry: date,
        strike: Optional[float],
        option_type: OptionType,
    ) -> Optional[XTSInstrument]:
        if not self.loaded:
            try:
                self.load()
            except Exception:
                return None
        opt = "FUT" if option_type == OptionType.FUT else option_type.value
        key = self._key(symbol, expiry, None if opt == "FUT" else strike, opt)
        inst = self.by_key.get(key)
        if inst:
            return inst
        # nearest strike fallback
        if opt != "FUT" and strike is not None:
            candidates = [
                i
                for i in self.by_id.values()
                if i.name_underlying.upper() == symbol.upper()
                and i.expiry == expiry
                and i.option_type == opt
                and i.strike is not None
            ]
            if candidates:
                return min(candidates, key=lambda i: abs((i.strike or 0) - strike))
        # future
        if opt == "FUT":
            candidates = [
                i
                for i in self.by_id.values()
                if i.name_underlying.upper() == symbol.upper()
                and i.expiry == expiry
                and i.instrument_type == "FUT"
            ]
            return candidates[0] if candidates else None
        return None

    def expiries(self, symbol: str) -> list[date]:
        if not self.loaded:
            return []
        exps = sorted(
            {
                i.expiry
                for i in self.by_id.values()
                if i.name_underlying.upper() == symbol.upper() and i.expiry
            }
        )
        return exps

    def strikes(self, symbol: str, expiry: date, underlying: float, depth: int = 20) -> list[float]:
        step = float(UNDERLYINGS.get(symbol, {}).get("strike_step", 50))
        atm = atm_strike(underlying, step)
        live = sorted(
            {
                i.strike
                for i in self.by_id.values()
                if i.name_underlying.upper() == symbol.upper()
                and i.expiry == expiry
                and i.strike is not None
            }
        )
        if not live:
            return [round_to_strike(atm + i * step, step) for i in range(-depth, depth + 1)]
        # take around ATM
        idx = min(range(len(live)), key=lambda i: abs(live[i] - atm))
        lo = max(0, idx - depth)
        hi = min(len(live), idx + depth + 1)
        return live[lo:hi]


live_instruments = LiveInstrumentStore()