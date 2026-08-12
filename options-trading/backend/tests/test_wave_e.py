"""Wave E: max-loss kill switch, account-flat, engine-only SL posture."""

from __future__ import annotations

from types import SimpleNamespace


def test_loss_kill_blocks_writable_and_clears(monkeypatch, tmp_path):
    import pytest

    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))
    from app.core.settings import reload_settings
    from app.engine.portfolio_engine import PortfolioEngine

    reload_settings()
    eng = PortfolioEngine()
    assert eng.loss_kill_status()["active"] is False

    eng.trip_loss_kill("user max_loss")
    assert eng.loss_kill_status()["active"] is True
    assert eng._new_risk_allowed() is False
    with pytest.raises(ValueError, match="max_loss|kill"):
        eng.require_writable()

    cleared = eng.clear_loss_kill()
    assert cleared["was_active"] is True
    assert eng.loss_kill_status()["active"] is False
    eng.require_writable()


def test_user_max_loss_trips_kill(monkeypatch, tmp_path):
    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TRADING_MODE", "SIM")
    from app.core.settings import reload_settings
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import UserAccount

    reload_settings()
    eng = PortfolioEngine()
    eng.users["SIMULATOR"] = UserAccount(id="SIMULATOR", max_loss=100)
    from app.core.enums import PortfolioStatus
    from app.models.schemas import PortfolioConfig

    rt = eng.create_portfolio(PortfolioConfig(name="lossbook", strategy_tag="DEFAULT"))
    rt.pnl = -250.0
    rt.status = PortfolioStatus.ACTIVE

    reason = eng._tick_user_limits()
    assert eng.loss_kill_status()["active"] is True
    assert reason is None  # SIM — no LIVE account-flat reason


def test_account_flat_engine_books(monkeypatch, tmp_path):
    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TRADING_MODE", "SIM")
    from app.core.enums import LegStatus, PortfolioStatus, TransactionType
    from app.core.settings import reload_settings
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import LegConfig, PortfolioConfig

    reload_settings()
    eng = PortfolioEngine()
    cfg = PortfolioConfig(
        name="flatme",
        strategy_tag="DEFAULT",
        legs=[
            LegConfig(
                id=1,
                transaction=TransactionType.SELL,
                option_type="CE",
                lots=1,
            )
        ],
    )
    rt = eng.create_portfolio(cfg)
    rt.status = PortfolioStatus.ACTIVE
    leg = rt.legs[0]
    leg.status = LegStatus.OPEN
    leg.filled_qty = 50
    leg.trading_symbol = "NIFTY24CE"

    calls = []

    def fake_sqoff(runtime, reason):
        calls.append((runtime.config.id, reason))
        runtime.status = PortfolioStatus.SQUARED_OFF
        for l in runtime.legs:
            if l.status in eng._OPENISH:
                l.status = LegStatus.COMPLETED
                l.filled_qty = 0

    monkeypatch.setattr(eng, "_square_off_portfolio", fake_sqoff)
    result = eng.account_flat_emergency("test flat")
    assert result["ok"] is True
    assert rt.config.id in result["engine_squared"]
    assert calls


def test_place_broker_sl_skipped_in_live(monkeypatch, tmp_path):
    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TRADING_MODE", "LIVE")
    from app.core.settings import reload_settings
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import LegConfig, PortfolioConfig
    from app.core.enums import TransactionType

    reload_settings()
    eng = PortfolioEngine()
    cfg = PortfolioConfig(
        name="sl",
        strategy_tag="DEFAULT",
        legs=[
            LegConfig(
                id=1,
                transaction=TransactionType.SELL,
                option_type="CE",
                lots=1,
            )
        ],
    )
    rt = eng.create_portfolio(cfg)
    leg = rt.legs[0]
    leg.sl_price = 10.0
    leg.trading_symbol = "NIFTY24CE"
    leg.filled_qty = 50
    eng._place_broker_sl(rt, leg)
    assert leg.sl_order_id is None
    assert any("ignored in LIVE" in n or "engine SL" in n for n in (rt.messages or []))
