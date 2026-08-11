"""Instrument masters and strike helpers for NSE FO / BSE FO."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Optional

from app.core.enums import Exchange, OptionType, RelativeStrike
from app.market.greeks import atm_strike, round_to_strike
from app.models.schemas import Instrument


# Lot sizes / strike steps as of typical 2024-2026 FO contracts
UNDERLYINGS: dict[str, dict] = {
    "NIFTY": {
        "exchange": Exchange.NSEFO,
        "lot_size": 75,
        "strike_step": 50,
        "spot_base": 24500.0,
        "freeze_qty": 1800,
        "tick_size": 0.05,
        "weekly": True,
        "index": True,
    },
    "BANKNIFTY": {
        "exchange": Exchange.NSEFO,
        "lot_size": 30,
        "strike_step": 100,
        "spot_base": 52000.0,
        "freeze_qty": 600,
        "tick_size": 0.05,
        "weekly": True,
        "index": True,
    },
    "FINNIFTY": {
        "exchange": Exchange.NSEFO,
        "lot_size": 60,
        "strike_step": 50,
        "spot_base": 23500.0,
        "freeze_qty": 1800,
        "tick_size": 0.05,
        "weekly": True,
        "index": True,
    },
    "MIDCPNIFTY": {
        "exchange": Exchange.NSEFO,
        "lot_size": 120,
        "strike_step": 25,
        "spot_base": 13000.0,
        "freeze_qty": 2760,  # 23 lots (exchange freeze ~2800 floored to lot)
        "tick_size": 0.05,
        "weekly": True,
        "index": True,
    },
    "SENSEX": {
        "exchange": Exchange.BSEFO,
        "lot_size": 20,
        "strike_step": 100,
        "spot_base": 80500.0,
        "freeze_qty": 500,
        "tick_size": 0.05,
        "weekly": True,
        "index": True,
    },
    "BANKEX": {
        "exchange": Exchange.BSEFO,
        "lot_size": 30,
        "strike_step": 100,
        "spot_base": 58500.0,
        "freeze_qty": 600,
        "tick_size": 0.05,
        "weekly": True,
        "index": True,
    },
    "RELIANCE": {
        "exchange": Exchange.NSEFO,
        "lot_size": 500,
        "strike_step": 20,
        "spot_base": 2950.0,
        "freeze_qty": 2500,  # floor of exchange ~2501 to lot multiple
        "tick_size": 0.05,
        "weekly": False,
        "index": False,
    },
    "TCS": {
        "exchange": Exchange.NSEFO,
        "lot_size": 150,
        "strike_step": 50,
        "spot_base": 4100.0,
        "freeze_qty": 600,  # 4 lots (floor of ~700)
        "tick_size": 0.05,
        "weekly": False,
        "index": False,
    },
    "INFY": {
        "exchange": Exchange.NSEFO,
        "lot_size": 400,
        "strike_step": 20,
        "spot_base": 1850.0,
        "freeze_qty": 3200,
        "tick_size": 0.05,
        "weekly": False,
        "index": False,
    },
    "HDFCBANK": {
        "exchange": Exchange.NSEFO,
        "lot_size": 550,
        "strike_step": 20,
        "spot_base": 1720.0,
        "freeze_qty": 2200,  # 4 lots (floor of ~2700)
        "tick_size": 0.05,
        "weekly": False,
        "index": False,
    },
}


def next_weekday(d: date, weekday: int) -> date:
    """weekday: Mon=0 .. Sun=6"""
    days_ahead = weekday - d.weekday()
    if days_ahead <= 0:
        days_ahead += 7
    return d + timedelta(days=days_ahead)


def generate_expiries(symbol: str, from_date: date | None = None, count: int = 8) -> list[date]:
    meta = UNDERLYINGS[symbol]
    from_date = from_date or date.today()
    expiries: list[date] = []
    # Weekly: Tue for Sensex/Bankex, Thu for Nifty family (approx)
    if meta["exchange"] == Exchange.BSEFO:
        weekly_wd = 1  # Tuesday
    else:
        weekly_wd = 3  # Thursday

    cur = from_date
    while len(expiries) < count:
        if meta.get("weekly"):
            exp = next_weekday(cur, weekly_wd)
            if exp not in expiries and exp >= from_date:
                expiries.append(exp)
            cur = exp + timedelta(days=1)
        else:
            # Monthly last Thursday / Tuesday
            y, m = cur.year, cur.month
            if m == 12:
                y, m = y + 1, 1
            else:
                m += 1
            first_next = date(y, m, 1)
            last = first_next - timedelta(days=1)
            while last.weekday() != weekly_wd:
                last -= timedelta(days=1)
            if last >= from_date and last not in expiries:
                expiries.append(last)
            cur = first_next
    return sorted(expiries)[:count]


def trading_symbol(symbol: str, expiry: date, strike: float | None, opt: OptionType) -> str:
    exp_str = expiry.strftime("%d%b%y").upper()
    if opt == OptionType.FUT:
        return f"{symbol}{exp_str}FUT"
    return f"{symbol}{exp_str}{int(strike)}{opt.value}"


def token_for(trading_sym: str) -> str:
    return str(abs(hash(trading_sym)) % (10**9))


class InstrumentMaster:
    def __init__(self) -> None:
        self.instruments: dict[str, Instrument] = {}
        self._build()

    def _build(self) -> None:
        for symbol, meta in UNDERLYINGS.items():
            exchange: Exchange = meta["exchange"]
            lot = meta["lot_size"]
            step = meta["strike_step"]
            base = meta["spot_base"]
            freeze = meta["freeze_qty"]
            tick = meta["tick_size"]

            # Index / spot pseudo instrument
            spot_sym = f"{symbol}-INDEX"
            self.instruments[spot_sym] = Instrument(
                exchange=exchange,
                symbol=symbol,
                trading_symbol=spot_sym,
                token=token_for(spot_sym),
                instrument_type="INDEX",
                lot_size=lot,
                tick_size=tick,
                freeze_qty=freeze,
            )

            expiries = generate_expiries(symbol)
            atm = atm_strike(base, step)
            strikes = [round_to_strike(atm + i * step, step) for i in range(-40, 41)]

            for exp in expiries:
                fut_sym = trading_symbol(symbol, exp, None, OptionType.FUT)
                self.instruments[fut_sym] = Instrument(
                    exchange=exchange,
                    symbol=symbol,
                    trading_symbol=fut_sym,
                    token=token_for(fut_sym),
                    instrument_type="FUT",
                    expiry=exp,
                    lot_size=lot,
                    tick_size=tick,
                    freeze_qty=freeze,
                )
                for strike in strikes:
                    for opt in (OptionType.CE, OptionType.PE):
                        tsym = trading_symbol(symbol, exp, strike, opt)
                        self.instruments[tsym] = Instrument(
                            exchange=exchange,
                            symbol=symbol,
                            trading_symbol=tsym,
                            token=token_for(tsym),
                            instrument_type=opt.value,
                            expiry=exp,
                            strike=strike,
                            lot_size=lot,
                            tick_size=tick,
                            freeze_qty=freeze,
                        )

    def get(self, trading_sym: str) -> Optional[Instrument]:
        return self.instruments.get(trading_sym)

    def list_symbols(self, exchange: Exchange | None = None) -> list[str]:
        syms = sorted({i.symbol for i in self.instruments.values()})
        if exchange:
            return [s for s in syms if UNDERLYINGS[s]["exchange"] == exchange]
        return syms

    def expiries(self, symbol: str) -> list[date]:
        return generate_expiries(symbol)

    def meta(self, symbol: str) -> dict:
        return UNDERLYINGS[symbol]

    def strike_step(self, symbol: str, override: float | None = None) -> float:
        if override and override > 0:
            return override
        return float(UNDERLYINGS[symbol]["strike_step"])

    def lot_size(self, symbol: str) -> int:
        return int(UNDERLYINGS[symbol]["lot_size"])

    def resolve_relative_strike(
        self,
        symbol: str,
        underlying: float,
        relative: RelativeStrike,
        option_type: OptionType,
        step_override: float | None = None,
    ) -> float:
        step = self.strike_step(symbol, step_override)
        atm = atm_strike(underlying, step)

        mapping = {
            RelativeStrike.ATM: 0,
            RelativeStrike.ATM_PLUS_1: 1,
            RelativeStrike.ATM_PLUS_2: 2,
            RelativeStrike.ATM_PLUS_3: 3,
            RelativeStrike.ATM_PLUS_4: 4,
            RelativeStrike.ATM_PLUS_5: 5,
            RelativeStrike.ATM_MINUS_1: -1,
            RelativeStrike.ATM_MINUS_2: -2,
            RelativeStrike.ATM_MINUS_3: -3,
            RelativeStrike.ATM_MINUS_4: -4,
            RelativeStrike.ATM_MINUS_5: -5,
            RelativeStrike.OTM1: 1,
            RelativeStrike.OTM2: 2,
            RelativeStrike.OTM3: 3,
            RelativeStrike.ITM1: -1,
            RelativeStrike.ITM2: -2,
            RelativeStrike.ITM3: -3,
        }
        offset = mapping.get(relative, 0)

        # For PE, OTM is below ATM and ITM is above
        if option_type == OptionType.PE and relative in (
            RelativeStrike.OTM1,
            RelativeStrike.OTM2,
            RelativeStrike.OTM3,
            RelativeStrike.ITM1,
            RelativeStrike.ITM2,
            RelativeStrike.ITM3,
        ):
            offset = -offset

        return round_to_strike(atm + offset * step, step)

    def strikes_around(
        self,
        symbol: str,
        underlying: float,
        depth: int = 20,
        step_override: float | None = None,
    ) -> list[float]:
        step = self.strike_step(symbol, step_override)
        atm = atm_strike(underlying, step)
        return [round_to_strike(atm + i * step, step) for i in range(-depth, depth + 1)]


instrument_master = InstrumentMaster()