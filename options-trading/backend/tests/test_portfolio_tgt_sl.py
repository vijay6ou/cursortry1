"""Portfolio builder / On Target / On SL / SqOff session clock tests."""

from datetime import datetime, time

import pytest

from app.core.enums import (
    OnAction,
    PortfolioExecutionMode,
    PortfolioStatus,
    PredefinedStrategy,
    TargetSLType,
    TransactionType,
)
from app.engine.market_clock import now_ist
from app.engine.portfolio_engine import PortfolioEngine
from app.market.feed import MarketDataSimulator
from app.market.instruments import instrument_master
from app.models.schemas import (
    CombinedSLSettings,
    CombinedTargetSettings,
    EntrySettings,
    LegConfig,
    PortfolioConfig,
)


@pytest.fixture()
def eng(monkeypatch):
    from app.engine import portfolio_engine as pe
    from app.brokers import simulator as sim

    feed = MarketDataSimulator(tick_ms=200)
    feed.start()
    engine = PortfolioEngine()
    monkeypatch.setattr(pe, "market_data", feed)
    monkeypatch.setattr("app.engine.portfolio_engine.market_data", feed)
    monkeypatch.setattr("app.brokers.simulator.market_data", feed)
    sim.broker.orders.clear()
    sim.broker.positions.clear()
    monkeypatch.setattr(pe, "broker", sim.broker)
    engine.start()
    yield engine, feed, sim.broker
    engine.stop()
    feed.stop()


def test_market_clock_is_ist():
    n = now_ist()
    # Must be naive IST components (not raw UTC when host is UTC)
    assert n.tzinfo is None
    eng = PortfolioEngine()
    assert abs((eng.now() - n).total_seconds()) < 2


def test_sell_premium_tgt_sl_levels():
    """SELL Premium 65% / 125% → target 35% of entry, SL 225% of entry."""
    eng = PortfolioEngine()
    from app.models.schemas import LegRuntime

    leg = LegRuntime(
        config=LegConfig(
            id=1,
            transaction=TransactionType.SELL,
            target_type=TargetSLType.PREMIUM,
            target_value="65%",
            sl_type=TargetSLType.PREMIUM,
            sl_value="125%",
            on_target=OnAction.SQOFF_CURRENT_PORTFOLIO,
            on_sl=OnAction.SQOFF_CURRENT_PORTFOLIO,
        )
    )
    leg.avg_entry_price = 100.0
    rt = type("RT", (), {"config": PortfolioConfig(name="x"), "legs": [leg]})()
    eng._set_leg_tgt_sl(rt, leg)
    assert leg.target_price == 35.0
    assert leg.sl_price == 225.0
    assert eng._leg_target_hit(rt, leg, 35.0) is True
    assert eng._leg_target_hit(rt, leg, 36.0) is False
    assert eng._leg_sl_hit(rt, leg, 225.0) is True
    assert eng._leg_sl_hit(rt, leg, 224.0) is False


def test_buy_premium_tgt_sl_levels():
    eng = PortfolioEngine()
    from app.models.schemas import LegRuntime

    leg = LegRuntime(
        config=LegConfig(
            id=1,
            transaction=TransactionType.BUY,
            target_type=TargetSLType.PREMIUM,
            target_value="65%",
            sl_type=TargetSLType.PREMIUM,
            sl_value="50%",
        )
    )
    leg.avg_entry_price = 100.0
    rt = type("RT", (), {"config": PortfolioConfig(name="x"), "legs": [leg]})()
    eng._set_leg_tgt_sl(rt, leg)
    assert leg.target_price == 165.0
    assert leg.sl_price == 50.0
    assert eng._leg_target_hit(rt, leg, 165.0) is True
    assert eng._leg_sl_hit(rt, leg, 50.0) is True


def test_builder_legs_preserve_on_target_actions():
    """create with explicit legs must not stomp On Target / On SL from tag defaults."""
    eng = PortfolioEngine()
    exp = instrument_master.expiries("NIFTY")[0]
    cfg = PortfolioConfig(
        name="PreserveActions",
        symbol="NIFTY",
        expiry=exp,
        strategy_tag="DEFAULT",
        entry=EntrySettings(execution_mode=PortfolioExecutionMode.MANUAL),
        legs=[
            LegConfig(
                id=1,
                transaction=TransactionType.SELL,
                option_type=__import__("app.core.enums", fromlist=["OptionType"]).OptionType.CE,
                relative_strike=__import__("app.core.enums", fromlist=["RelativeStrike"]).RelativeStrike.ATM,
                target_type=TargetSLType.PREMIUM,
                target_value="40%",
                sl_type=TargetSLType.PREMIUM,
                sl_value="80%",
                on_target=OnAction.NONE,
                on_sl=OnAction.KEEP_LEG_RUNNING,
            ),
            LegConfig(
                id=2,
                transaction=TransactionType.SELL,
                option_type=__import__("app.core.enums", fromlist=["OptionType"]).OptionType.PE,
                relative_strike=__import__("app.core.enums", fromlist=["RelativeStrike"]).RelativeStrike.ATM,
                target_type=TargetSLType.PREMIUM,
                target_value="40%",
                on_target=OnAction.REEXECUTE,
                on_sl=OnAction.NONE,
            ),
        ],
    )
    rt = eng.create_portfolio(cfg, apply_defaults=False)
    assert rt.config.legs[0].on_target == OnAction.NONE
    assert rt.config.legs[0].on_sl == OnAction.KEEP_LEG_RUNNING
    assert rt.config.legs[0].target_value == "40%"
    assert rt.config.legs[1].on_target == OnAction.REEXECUTE


def test_after_hours_execute_stays_active(eng):
    """Past SqOff Time on IST must not instantly square-off a just-fired portfolio."""
    engine, feed, broker = eng
    exp = instrument_master.expiries("NIFTY")[0]
    # Simulate 18:30 IST — after 15:25 sqoff
    engine.set_sim_time(datetime(2026, 8, 10, 18, 30, 0))
    cfg = PortfolioConfig(
        name="AfterHours",
        symbol="NIFTY",
        expiry=exp,
        predefined_strategy=PredefinedStrategy.SHORT_STRADDLE,
        default_lots=1,
        sqoff_time=time(15, 25),
        entry=EntrySettings(execution_mode=PortfolioExecutionMode.MANUAL),
        combined_target=CombinedTargetSettings(target_type=TargetSLType.NONE),
        combined_sl=CombinedSLSettings(sl_type=TargetSLType.NONE),
    )
    # Disable aggressive per-leg exits for this stability check
    rt = engine.create_portfolio(cfg, apply_defaults=True)
    for leg in rt.config.legs:
        leg.target_type = TargetSLType.NONE
        leg.sl_type = TargetSLType.NONE
        leg.on_target = OnAction.NONE
        leg.on_sl = OnAction.NONE
    rt = engine.execute(rt.config.id, manual=True)
    assert rt.status == PortfolioStatus.ACTIVE, rt.messages
    # Force a monitor tick past sqoff — must stay Active (after-hours entry)
    engine._tick_portfolio(rt)
    rt = engine.get_portfolio(rt.config.id)
    assert rt.status == PortfolioStatus.ACTIVE, rt.messages
    assert not any("SqOff Time" in m for m in rt.messages)


def test_session_sqoff_fires_for_intraday_entry(eng):
    engine, feed, broker = eng
    exp = instrument_master.expiries("NIFTY")[0]
    engine.set_sim_time(datetime(2026, 8, 10, 10, 0, 0))
    cfg = PortfolioConfig(
        name="IntradaySqOff",
        symbol="NIFTY",
        expiry=exp,
        predefined_strategy=PredefinedStrategy.SHORT_STRADDLE,
        default_lots=1,
        positional=False,
        sqoff_time=time(15, 25),
        entry=EntrySettings(execution_mode=PortfolioExecutionMode.MANUAL),
        combined_target=CombinedTargetSettings(target_type=TargetSLType.NONE),
        combined_sl=CombinedSLSettings(sl_type=TargetSLType.NONE),
    )
    rt = engine.create_portfolio(cfg, apply_defaults=True)
    for leg in rt.config.legs:
        leg.target_type = TargetSLType.NONE
        leg.sl_type = TargetSLType.NONE
    rt = engine.execute(rt.config.id, manual=True)
    assert rt.status == PortfolioStatus.ACTIVE
    # Jump past sqoff — should square off (entered before sqoff)
    engine.set_sim_time(datetime(2026, 8, 10, 15, 26, 0))
    engine._tick_portfolio(rt)
    rt = engine.get_portfolio(rt.config.id)
    assert rt.status == PortfolioStatus.SQUARED_OFF
    assert any("SqOff Time" in m for m in rt.messages)


def test_combined_premium_sl_is_adverse():
    eng = PortfolioEngine()
    from app.models.schemas import PortfolioRuntime

    cfg = PortfolioConfig(
        name="CPSL",
        combined_sl=CombinedSLSettings(
            sl_type=TargetSLType.COMBINED_PREMIUM,
            sl_value="50%",
        ),
    )
    rt = PortfolioRuntime(config=cfg)
    rt.entry_combined_premium = -200.0
    # adverse for credit: more negative
    assert eng._combined_premium_sl_hit(rt, TargetSLType.COMBINED_PREMIUM, "50%", -300.0) is True
    assert eng._combined_premium_sl_hit(rt, TargetSLType.COMBINED_PREMIUM, "50%", -250.0) is False
    # improvement should NOT trip SL
    assert eng._combined_premium_sl_hit(rt, TargetSLType.COMBINED_PREMIUM, "50%", -100.0) is False
