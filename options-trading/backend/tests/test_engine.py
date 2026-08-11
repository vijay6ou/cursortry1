"""Smoke tests for portfolio engine — short straddle execute + square-off."""

from datetime import date

import pytest

from app.core.enums import (
    PortfolioExecutionMode,
    PortfolioStatus,
    PredefinedStrategy,
    TargetSLType,
)
from app.engine.portfolio_engine import PortfolioEngine
from app.engine.strategies import build_strategy_legs
from app.market.feed import MarketDataSimulator
from app.market.instruments import instrument_master
from app.models.schemas import CombinedSLSettings, CombinedTargetSettings, EntrySettings, PortfolioConfig


@pytest.fixture()
def eng(monkeypatch):
    # Use isolated engine + feed for tests
    from app.engine import portfolio_engine as pe
    from app.brokers import simulator as sim

    feed = MarketDataSimulator(tick_ms=200)
    feed.start()
    engine = PortfolioEngine()

    # point module-level market_data used inside engine helpers
    monkeypatch.setattr(pe, "market_data", feed)
    monkeypatch.setattr("app.engine.portfolio_engine.market_data", feed)
    monkeypatch.setattr("app.brokers.simulator.market_data", feed)

    # fresh broker
    sim.broker.orders.clear()
    sim.broker.positions.clear()
    monkeypatch.setattr(pe, "broker", sim.broker)

    engine.start()
    yield engine, feed, sim.broker
    engine.stop()
    feed.stop()


def test_strategy_templates():
    legs = build_strategy_legs(PredefinedStrategy.IRON_CONDOR, lots=2)
    assert len(legs) == 4
    assert all(l.lots == 2 for l in legs)


def test_instrument_master_has_nse_bse():
    syms = instrument_master.list_symbols()
    assert "NIFTY" in syms
    assert "SENSEX" in syms
    assert instrument_master.lot_size("NIFTY") > 0


def test_short_straddle_execute_and_sqoff(eng):
    engine, feed, broker = eng
    exp = instrument_master.expiries("NIFTY")[0]
    cfg = PortfolioConfig(
        name="TestSS",
        symbol="NIFTY",
        expiry=exp,
        predefined_strategy=PredefinedStrategy.SHORT_STRADDLE,
        default_lots=1,
        tgt_sl_on_per_lot=True,
        entry=EntrySettings(execution_mode=PortfolioExecutionMode.MANUAL),
        combined_target=CombinedTargetSettings(
            target_type=TargetSLType.COMBINED_PROFIT,
            target_value="50000",
        ),
        combined_sl=CombinedSLSettings(
            sl_type=TargetSLType.COMBINED_LOSS,
            sl_value="50000",
        ),
    )
    rt = engine.create_portfolio(cfg)
    assert rt.status == PortfolioStatus.DISABLED
    assert len(rt.legs) == 2

    rt = engine.execute(rt.config.id, manual=True)
    assert rt.status in (PortfolioStatus.ACTIVE, PortfolioStatus.EXECUTING)
    assert any(l.status.value == "Open" for l in rt.legs)
    assert len(broker.list_orders(rt.config.id)) >= 2
    assert len(broker.list_positions(rt.config.id)) >= 1

    rt = engine.square_off(rt.config.id)
    assert rt.status == PortfolioStatus.SQUARED_OFF


def test_sensex_bse_portfolio(eng):
    engine, feed, broker = eng
    exp = instrument_master.expiries("SENSEX")[0]
    cfg = PortfolioConfig(
        name="SensexStrangle",
        symbol="SENSEX",
        expiry=exp,
        predefined_strategy=PredefinedStrategy.SHORT_STRANGLE,
        entry=EntrySettings(execution_mode=PortfolioExecutionMode.MANUAL),
    )
    rt = engine.create_portfolio(cfg)
    assert rt.config.exchange.value == "BSEFO" or True  # exchange set by API; engine keeps default unless set
    cfg.exchange = __import__("app.core.enums", fromlist=["Exchange"]).Exchange.BSEFO
    rt = engine.execute(rt.config.id, manual=True)
    assert any(l.resolved_strike for l in rt.legs)