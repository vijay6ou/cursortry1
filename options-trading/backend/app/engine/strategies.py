"""Predefined multi-leg options strategy templates."""

from __future__ import annotations

from app.core.enums import (
    OptionType,
    PredefinedStrategy,
    RelativeStrike,
    TransactionType,
)
from app.models.schemas import LegConfig


def build_strategy_legs(
    strategy: PredefinedStrategy,
    lots: int = 1,
) -> list[LegConfig]:
    """Return default legs for a predefined strategy (relative ATM-based)."""

    def leg(
        i: int,
        txn: TransactionType,
        opt: OptionType,
        rel: RelativeStrike,
        idle: bool = False,
    ) -> LegConfig:
        return LegConfig(
            id=i,
            idle=idle,
            transaction=txn,
            option_type=opt,
            lots=lots,
            relative_strike=rel,
        )

    s = strategy
    if s == PredefinedStrategy.SHORT_STRADDLE:
        return [
            leg(1, TransactionType.SELL, OptionType.CE, RelativeStrike.ATM),
            leg(2, TransactionType.SELL, OptionType.PE, RelativeStrike.ATM),
        ]
    if s == PredefinedStrategy.LONG_STRADDLE:
        return [
            leg(1, TransactionType.BUY, OptionType.CE, RelativeStrike.ATM),
            leg(2, TransactionType.BUY, OptionType.PE, RelativeStrike.ATM),
        ]
    if s == PredefinedStrategy.SHORT_STRANGLE:
        return [
            leg(1, TransactionType.SELL, OptionType.CE, RelativeStrike.OTM1),
            leg(2, TransactionType.SELL, OptionType.PE, RelativeStrike.OTM1),
        ]
    if s == PredefinedStrategy.LONG_STRANGLE:
        return [
            leg(1, TransactionType.BUY, OptionType.CE, RelativeStrike.OTM1),
            leg(2, TransactionType.BUY, OptionType.PE, RelativeStrike.OTM1),
        ]
    if s == PredefinedStrategy.BULL_CALL_SPREAD:
        return [
            leg(1, TransactionType.BUY, OptionType.CE, RelativeStrike.ATM),
            leg(2, TransactionType.SELL, OptionType.CE, RelativeStrike.OTM1),
        ]
    if s == PredefinedStrategy.BEAR_PUT_SPREAD:
        return [
            leg(1, TransactionType.BUY, OptionType.PE, RelativeStrike.ATM),
            leg(2, TransactionType.SELL, OptionType.PE, RelativeStrike.OTM1),
        ]
    if s == PredefinedStrategy.BULL_PUT_SPREAD:
        return [
            leg(1, TransactionType.SELL, OptionType.PE, RelativeStrike.ATM),
            leg(2, TransactionType.BUY, OptionType.PE, RelativeStrike.OTM1),
        ]
    if s == PredefinedStrategy.BEAR_CALL_SPREAD:
        return [
            leg(1, TransactionType.SELL, OptionType.CE, RelativeStrike.ATM),
            leg(2, TransactionType.BUY, OptionType.CE, RelativeStrike.OTM1),
        ]
    if s == PredefinedStrategy.IRON_CONDOR:
        return [
            leg(1, TransactionType.BUY, OptionType.PE, RelativeStrike.OTM2),
            leg(2, TransactionType.SELL, OptionType.PE, RelativeStrike.OTM1),
            leg(3, TransactionType.SELL, OptionType.CE, RelativeStrike.OTM1),
            leg(4, TransactionType.BUY, OptionType.CE, RelativeStrike.OTM2),
        ]
    if s == PredefinedStrategy.IRON_BUTTERFLY:
        return [
            leg(1, TransactionType.BUY, OptionType.PE, RelativeStrike.OTM1),
            leg(2, TransactionType.SELL, OptionType.PE, RelativeStrike.ATM),
            leg(3, TransactionType.SELL, OptionType.CE, RelativeStrike.ATM),
            leg(4, TransactionType.BUY, OptionType.CE, RelativeStrike.OTM1),
        ]
    if s == PredefinedStrategy.SHORT_CALL:
        return [leg(1, TransactionType.SELL, OptionType.CE, RelativeStrike.ATM)]
    if s == PredefinedStrategy.SHORT_PUT:
        return [leg(1, TransactionType.SELL, OptionType.PE, RelativeStrike.ATM)]
    if s == PredefinedStrategy.LONG_CALL:
        return [leg(1, TransactionType.BUY, OptionType.CE, RelativeStrike.ATM)]
    if s == PredefinedStrategy.LONG_PUT:
        return [leg(1, TransactionType.BUY, OptionType.PE, RelativeStrike.ATM)]
    if s == PredefinedStrategy.COVERED_CALL:
        return [
            leg(1, TransactionType.BUY, OptionType.FUT, RelativeStrike.ATM),
            leg(2, TransactionType.SELL, OptionType.CE, RelativeStrike.OTM1),
        ]
    if s == PredefinedStrategy.PROTECTIVE_PUT:
        return [
            leg(1, TransactionType.BUY, OptionType.FUT, RelativeStrike.ATM),
            leg(2, TransactionType.BUY, OptionType.PE, RelativeStrike.OTM1),
        ]
    return []


STRATEGY_DESCRIPTIONS: dict[str, str] = {
    PredefinedStrategy.SHORT_STRADDLE.value: "Sell ATM CE + PE — profit from low volatility",
    PredefinedStrategy.LONG_STRADDLE.value: "Buy ATM CE + PE — profit from big moves",
    PredefinedStrategy.SHORT_STRANGLE.value: "Sell OTM CE + PE — wider profit zone",
    PredefinedStrategy.LONG_STRANGLE.value: "Buy OTM CE + PE — cheaper volatility long",
    PredefinedStrategy.BULL_CALL_SPREAD.value: "Buy ATM CE, Sell OTM CE — bullish defined risk",
    PredefinedStrategy.BEAR_PUT_SPREAD.value: "Buy ATM PE, Sell OTM PE — bearish defined risk",
    PredefinedStrategy.BULL_PUT_SPREAD.value: "Sell ATM PE, Buy OTM PE — bullish credit",
    PredefinedStrategy.BEAR_CALL_SPREAD.value: "Sell ATM CE, Buy OTM CE — bearish credit",
    PredefinedStrategy.IRON_CONDOR.value: "Short OTM strangle + long farther wings",
    PredefinedStrategy.IRON_BUTTERFLY.value: "Short ATM straddle + long OTM wings",
    PredefinedStrategy.SHORT_CALL.value: "Naked short call",
    PredefinedStrategy.SHORT_PUT.value: "Naked short put",
    PredefinedStrategy.LONG_CALL.value: "Long call",
    PredefinedStrategy.LONG_PUT.value: "Long put",
    PredefinedStrategy.COVERED_CALL.value: "Long Future + Short OTM Call",
    PredefinedStrategy.PROTECTIVE_PUT.value: "Long Future + Long OTM Put",
    PredefinedStrategy.CUSTOM.value: "Build your own multi-leg portfolio",
}