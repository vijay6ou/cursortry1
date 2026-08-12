from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace


def test_dashboard_state_and_minute_books_survive_reopen(tmp_path, monkeypatch):
    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))

    from app.storage.dashboard_store import (
        load_minute_snapshots,
        load_state,
        save_minute_snapshot,
        save_state,
        storage_status,
    )

    save_state(
        "dashboard_workspace",
        {"tab": "running", "selected_id": "p-1", "draft": {"legs": [1, 2]}},
    )
    assert load_state("dashboard_workspace")["selected_id"] == "p-1"

    captured = datetime(2026, 8, 11, 9, 31, 5)
    first = {
        "trading_mode": "SIM",
        "portfolios": [{"config": {"id": "p-1"}, "legs": [{"filled_qty": 25}]}],
        "orders": [{"id": "o-1", "filled_qty": 25}],
        "positions": [{"id": "pos-1", "pnl": 125.5}],
    }
    save_minute_snapshot(captured, first)

    # A later tick in the same minute replaces the minute with the most recent
    # complete book rather than creating ambiguous duplicate points.
    latest = {
        **first,
        "orders": [*first["orders"], {"id": "o-2", "filled_qty": 25}],
        "positions": [{"id": "pos-1", "pnl": 150.0}],
    }
    save_minute_snapshot(captured.replace(second=58), latest)

    rows = load_minute_snapshots("2026-08-11")
    assert len(rows) == 1
    assert rows[0]["minute"] == "09:31"
    assert rows[0]["net_pnl"] == 150.0
    assert rows[0]["order_count"] == 2
    assert rows[0]["payload"]["portfolios"][0]["legs"][0]["filled_qty"] == 25
    assert storage_status()["integrity"] == "ok"


def test_atomic_portfolio_checkpoint_recovers_previous_good_file(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))

    from app.storage.portfolio_store import (
        load_snapshots,
        portfolios_path,
        save_snapshots,
    )

    save_snapshots([{"runtime": {"config": {"id": "first"}}}])
    save_snapshots([{"runtime": {"config": {"id": "second"}}}])
    portfolios_path().write_text("{truncated", encoding="utf-8")

    recovered = load_snapshots()
    assert recovered[0]["runtime"]["config"]["id"] == "first"


def test_simulator_book_is_restored(tmp_path, monkeypatch):
    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))

    from app.core.enums import (
        Exchange,
        OptionType,
        OrderStatus,
        OrderType,
        Product,
        TransactionType,
    )
    from app.models.schemas import Order, Position
    from app.brokers.simulator import SimulatorBroker

    broker = SimulatorBroker()
    order = Order(
        id="order-1",
        portfolio_id="portfolio-1",
        portfolio_name="Recovery",
        leg_id=1,
        exchange=Exchange.NSEFO,
        trading_symbol="NIFTY26AUG25000CE",
        transaction=TransactionType.SELL,
        option_type=OptionType.CE,
        product=Product.NRML,
        order_type=OrderType.MARKET,
        qty=25,
        filled_qty=25,
        avg_price=100,
        status=OrderStatus.COMPLETE,
    )
    position = Position(
        portfolio_id="portfolio-1",
        portfolio_name="Recovery",
        leg_id=1,
        exchange=Exchange.NSEFO,
        trading_symbol=order.trading_symbol,
        option_type=OptionType.CE,
        product=Product.NRML,
        transaction=TransactionType.SELL,
        qty=25,
        avg_price=100,
    )
    broker.orders[order.id] = order
    broker.positions["portfolio-1:1:NIFTY26AUG25000CE"] = position
    broker._persist()

    restored = SimulatorBroker()
    assert restored.orders["order-1"].filled_qty == 25
    assert restored.positions[
        "portfolio-1:1:NIFTY26AUG25000CE"
    ].trading_symbol == order.trading_symbol


def test_orders_cancel_control_has_a_registered_backend_route():
    from app.api.routes import router

    routes = {
        (route.path, method)
        for route in router.routes
        for method in getattr(route, "methods", set())
    }
    assert ("/orders/{order_id}/cancel", "POST") in routes


def test_monitoring_modes_follow_dashboard_cadence():
    from app.core.enums import MonitoringType
    from app.engine.portfolio_engine import PortfolioEngine

    engine = PortfolioEngine()
    now = datetime(2026, 8, 11, 10, 0, 30)

    assert engine._monitor_due("p", "rt", MonitoringType.REALTIME, 99, now)
    assert not engine._monitor_due("p", "close", MonitoringType.MINUTE_CLOSE, 1, now)
    assert not engine._monitor_due(
        "p", "close", MonitoringType.MINUTE_CLOSE, 1, now.replace(second=59)
    )
    assert engine._monitor_due(
        "p", "close", MonitoringType.MINUTE_CLOSE, 1, now + timedelta(minutes=1)
    )

    assert engine._monitor_due("p", "interval", MonitoringType.INTERVAL, 3, now)
    assert not engine._monitor_due(
        "p", "interval", MonitoringType.INTERVAL, 3, now + timedelta(minutes=2)
    )
    assert engine._monitor_due(
        "p", "interval", MonitoringType.INTERVAL, 3, now + timedelta(minutes=3)
    )


def test_sim_pause_never_touches_active_live_feed(monkeypatch):
    from app.api.routes import SimControl, sim_control
    from app.brokers.runtime import runtime
    from app.market.feed import market_data as simulator_market

    previous_market = runtime.market
    previous_paused = simulator_market.paused
    fake_live = SimpleNamespace(paused=False)
    try:
        runtime.market = fake_live
        simulator_market.paused = False
        result = sim_control(SimControl(paused=True))
        assert result["paused"] is True
        assert simulator_market.paused is True
        assert fake_live.paused is False
    finally:
        runtime.market = previous_market
        simulator_market.paused = previous_paused


def test_live_execution_requires_healthy_market_feed(monkeypatch):
    import pytest
    from fastapi import HTTPException

    from app.api import routes
    from app.brokers import runtime as runtime_module
    from app.brokers.jainam_xts import jainam_client

    settings = SimpleNamespace(
        is_live=True,
    )
    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    monkeypatch.setattr(jainam_client, "interactive_logged_in", True)
    monkeypatch.setattr(
        runtime_module,
        "broker_status",
        lambda: {
            "connection": {
                "state": "DEGRADED",
                "detail": "feed stale",
            }
        },
    )

    with pytest.raises(HTTPException) as exc:
        routes._require_live_ready()
    assert exc.value.status_code == 409
    assert "feed stale" in str(exc.value.detail)


def test_all_dashboard_mutators_checkpoint_immediately(monkeypatch):
    from app.core.enums import PortfolioExecutionMode, PortfolioStatus
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import PortfolioConfig, PortfolioRuntime

    engine = PortfolioEngine()
    config = PortfolioConfig(name="Immediate checkpoint", strategy_tag="DEFAULT")
    runtime = PortfolioRuntime(config=config, status=PortfolioStatus.DISABLED)
    engine.portfolios[config.id] = runtime

    calls = []
    monkeypatch.setattr(engine, "persist", lambda: calls.append(runtime.status))

    engine.disable(config.id)
    assert len(calls) == 1

    runtime.config.entry.execution_mode = PortfolioExecutionMode.START_TIME
    engine.enable(config.id)
    assert len(calls) == 2

    runtime.status = PortfolioStatus.DISABLED
    engine.apply_predefined(config.id, "Short Straddle")
    assert len(calls) == 3

    engine.apply_tag_defaults_to_group("DEFAULT")
    assert len(calls) == 4

    current = engine.portfolios[config.id]
    current.status = PortfolioStatus.MONITORING
    engine.strategy_square_off("DEFAULT")
    assert len(calls) == 5

    current.status = PortfolioStatus.EXECUTING
    engine.user_square_off("SIMULATOR")
    assert len(calls) == 6


def test_broker_stop_logs_out_and_returns_to_sim(monkeypatch, tmp_path):
    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TRADING_MODE", "LIVE")

    from app.api import routes
    from app.brokers import runtime as runtime_module
    from app.brokers.jainam_xts import jainam_client
    from app.core.settings import reload_settings
    from app.market import live_feed

    reload_settings()
    calls = {"logout": 0, "stop": 0, "started": [], "disarm": 0}

    monkeypatch.setattr(
        jainam_client, "logout", lambda: calls.__setitem__("logout", calls["logout"] + 1)
    )
    monkeypatch.setattr(
        live_feed.live_market,
        "stop",
        lambda: calls.__setitem__("stop", calls["stop"] + 1),
    )
    monkeypatch.setattr(
        runtime_module.runtime,
        "ensure_started",
        lambda do_login=True: calls["started"].append(do_login),
    )
    monkeypatch.setattr(
        routes.engine,
        "disarm_live",
        lambda force=False: (
            calls.__setitem__("disarm", calls["disarm"] + 1)
            or {"ok": True, "flattened": [], "parked": [], "residual_engine": [], "residual_broker": []}
        ),
    )
    monkeypatch.setattr(
        routes,
        "broker_status",
        lambda: {
            "trading_mode": "SIM",
            "is_live": False,
            "connection": {"state": "SIM"},
        },
    )

    result = routes.broker_stop()
    assert result["ok"] is True
    assert result["trading_mode"] == "SIM"
    assert result["disarmed"] is True
    assert calls["disarm"] == 1
    assert calls["logout"] == 1
    assert calls["stop"] == 1
    assert calls["started"] == [False]


def test_broker_stop_refuses_residual_without_force(monkeypatch, tmp_path):
    import pytest
    from fastapi import HTTPException

    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TRADING_MODE", "LIVE")

    from app.api import routes
    from app.core.settings import reload_settings

    reload_settings()
    monkeypatch.setattr(
        routes.engine,
        "disarm_live",
        lambda force=False: {
            "ok": False,
            "detail": "Refuse Stop LIVE: open risk remains",
            "residual_engine": [{"portfolio_id": "x"}],
            "residual_broker": [],
        },
    )
    with pytest.raises(HTTPException) as exc:
        routes.broker_stop(force=False)
    assert exc.value.status_code == 409


def test_deterministic_client_order_id_stable():
    from app.engine.order_ids import make_client_order_id

    a = make_client_order_id(
        portfolio_id="p1", leg_id=2, intent="entry", slice_idx=0, generation=0
    )
    b = make_client_order_id(
        portfolio_id="p1", leg_id=2, intent="entry", slice_idx=0, generation=0
    )
    c = make_client_order_id(
        portfolio_id="p1", leg_id=2, intent="entry", slice_idx=1, generation=0
    )
    assert a == b
    assert a != c
    assert len(a) <= 20


def test_logout_revokes_session_token():
    from app.api import auth as auth_api

    token, _exp = auth_api.issue_token(ttl=3600)
    assert auth_api.verify_token(token) is not None
    auth_api.revoke_token(token)
    assert auth_api.verify_token(token) is None


def test_xff_ignored_from_untrusted_peer():
    from types import SimpleNamespace

    from app.api import auth as auth_api

    class Req:
        def __init__(self):
            self.headers = {"x-forwarded-for": "9.9.9.9"}
            self.client = SimpleNamespace(host="203.0.113.10")

    # Untrusted peer → use peer IP, not spoofed XFF
    assert auth_api.client_key(Req()) == "203.0.113.10"


def test_mark_completed_blocked_in_live_with_open_risk(monkeypatch):
    import pytest
    from types import SimpleNamespace

    from app.core.enums import LegStatus, PortfolioStatus
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import LegConfig, LegRuntime, PortfolioConfig, PortfolioRuntime

    engine = PortfolioEngine()
    cfg = PortfolioConfig(name="Open book", strategy_tag="DEFAULT")
    leg = LegRuntime(
        config=LegConfig(id=1, transaction="SELL", option_type="CE", lots=1),
        status=LegStatus.OPEN,
        filled_qty=65,
        trading_symbol="NIFTY25AUG24000CE",
    )
    rt = PortfolioRuntime(config=cfg, status=PortfolioStatus.ACTIVE, legs=[leg])
    engine.portfolios[cfg.id] = rt
    monkeypatch.setattr(
        "app.engine.portfolio_engine.get_settings",
        lambda: SimpleNamespace(is_live=True),
        raising=False,
    )
    # patch via settings import site used inside mark_completed
    import app.core.settings as settings_mod

    monkeypatch.setattr(settings_mod, "get_settings", lambda: SimpleNamespace(is_live=True))

    with pytest.raises(ValueError, match="Cannot mark completed"):
        engine.mark_completed(cfg.id)


def test_reconcile_parks_mismatch(monkeypatch):
    from types import SimpleNamespace

    from app.core.enums import LegStatus, PortfolioStatus, TransactionType
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import LegConfig, LegRuntime, PortfolioConfig, PortfolioRuntime, Position

    engine = PortfolioEngine()
    cfg = PortfolioConfig(name="Mismatch", strategy_tag="DEFAULT")
    leg = LegRuntime(
        config=LegConfig(id=1, transaction="SELL", option_type="CE", lots=1),
        status=LegStatus.OPEN,
        filled_qty=65,
        trading_symbol="NIFTY25AUG24000CE",
    )
    rt = PortfolioRuntime(config=cfg, status=PortfolioStatus.ACTIVE, legs=[leg])
    engine.portfolios[cfg.id] = rt

    import app.core.settings as settings_mod
    import app.brokers.jainam_xts as jx

    monkeypatch.setattr(settings_mod, "get_settings", lambda: SimpleNamespace(is_live=True))
    monkeypatch.setattr(jx.jainam_client, "interactive_logged_in", True)
    monkeypatch.setattr(
        jx.jainam_broker,
        "list_positions",
        lambda use_cache=False: [
            Position(
                id="x",
                portfolio_id="LIVE",
                portfolio_name="x",
                leg_id=0,
                exchange="NSEFO",
                trading_symbol="NIFTY25AUG24000CE",
                option_type="CE",
                product="NRML",
                transaction=TransactionType.SELL,
                qty=130,
                avg_price=100,
            )
        ],
    )
    monkeypatch.setattr(engine, "persist", lambda: None)

    result = engine.reconcile_live_books()
    assert result["ok"] is False
    assert cfg.id in result["parked"]
    assert engine.portfolios[cfg.id].status == PortfolioStatus.RECOVERY_REQUIRED


def test_user_sqoff_rejected_in_live(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from types import SimpleNamespace

    from app.api import routes

    monkeypatch.setattr(routes, "get_settings", lambda: SimpleNamespace(is_live=True))
    with pytest.raises(HTTPException) as exc:
        routes.user_sqoff("SIMULATOR")
    assert exc.value.status_code == 400


def test_apply_history_complete_from_cumulative_qty():
    from app.brokers.jainam_xts import JainamBroker
    from app.core.enums import Exchange, OptionType, OrderStatus, OrderType, Product, TransactionType
    from app.models.schemas import Order

    broker = JainamBroker()
    order = Order(
        portfolio_id="p",
        portfolio_name="p",
        leg_id=1,
        exchange=Exchange.NSEFO,
        trading_symbol="NIFTY25AUG24000CE",
        transaction=TransactionType.BUY,
        option_type=OptionType.CE,
        product=Product.NRML,
        order_type=OrderType.MARKET,
        qty=65,
    )
    hist = [
        {
            "OrderStatus": "Filled",
            "CumulativeQuantity": 65,
            "OrderQuantity": 65,
            "OrderAverageTradedPrice": 12.5,
        }
    ]
    broker._apply_history(order, hist)
    assert order.status == OrderStatus.COMPLETE
    assert order.filled_qty == 65
    assert order.avg_price == 12.5


def test_day_pnl_from_order_book_matched_fills():
    from app.brokers.jainam_xts import JainamBroker
    from app.core.enums import (
        Exchange,
        OptionType,
        OrderStatus,
        OrderType,
        Product,
        TransactionType,
    )
    from app.models.schemas import Order

    broker = JainamBroker()
    orders = []
    for side, qty, px in (("SELL", 65, 20.0), ("BUY", 65, 12.0)):
        orders.append(
            Order(
                portfolio_id="LIVE",
                portfolio_name="x",
                leg_id=1,
                exchange=Exchange.NSEFO,
                trading_symbol="NIFTY TEST CE",
                transaction=TransactionType.BUY if side == "BUY" else TransactionType.SELL,
                option_type=OptionType.CE,
                product=Product.NRML,
                order_type=OrderType.MARKET,
                qty=qty,
                filled_qty=qty,
                avg_price=px,
                status=OrderStatus.COMPLETE,
            )
        )
    broker.list_orders = lambda portfolio_id=None: orders
    summary = broker.day_pnl_from_order_book()
    assert summary["realized_pnl"] == 520.0  # (20-12)*65
    assert summary["complete_orders"] == 2


def test_emergency_sqoff_allows_degraded_feed(monkeypatch):
    """Emergency SqOff needs interactive login only — not full LIVE feed."""
    import pytest
    from fastapi import HTTPException

    from app.api import routes
    from app.brokers.jainam_xts import jainam_client

    settings = SimpleNamespace(is_live=True)
    monkeypatch.setattr(routes, "get_settings", lambda: settings)
    monkeypatch.setattr(jainam_client, "interactive_logged_in", True)
    routes._require_interactive_emergency()  # must not raise

    monkeypatch.setattr(jainam_client, "interactive_logged_in", False)
    with pytest.raises(HTTPException) as exc:
        routes._require_interactive_emergency()
    assert exc.value.status_code == 400


def test_desk_freeze_when_not_live(monkeypatch):
    from app.brokers import desk_health

    monkeypatch.setenv("TRADING_MODE", "LIVE")
    from app.core.settings import reload_settings

    reload_settings()
    desk = desk_health.set_armed_from_connection("DEGRADED", "feed stale")
    assert desk["frozen"] is True
    assert desk["risk_mode"] == "FROZEN"
    assert desk_health.is_live_armed() is False

    desk2 = desk_health.set_armed_from_connection("LIVE", "ok")
    assert desk2["armed"] is True
    assert desk2["risk_mode"] == "ARMED"
    assert desk_health.is_live_armed() is True


def test_order_preserves_client_order_id_and_app_id():
    from app.brokers.jainam_xts import JainamBroker
    from app.core.enums import (
        Exchange,
        OptionType,
        OrderStatus,
        OrderType,
        Product,
        TransactionType,
    )
    from app.models.schemas import Order

    broker = JainamBroker()
    order = Order(
        id="client-abc-123",
        portfolio_id="p1",
        portfolio_name="t",
        leg_id=1,
        exchange=Exchange.NSEFO,
        trading_symbol="NIFTY24CE",
        transaction=TransactionType.BUY,
        option_type=OptionType.CE,
        product=Product.NRML,
        order_type=OrderType.MARKET,
        qty=65,
    )
    order.client_order_id = order.id

    def fake_place(**kwargs):
        assert kwargs["order_unique_identifier"] == "client-abc-123"
        return {"AppOrderID": 998877}

    broker.client.place_order = fake_place
    broker.client.get_order_history = lambda oid: [
        {
            "OrderStatus": "Filled",
            "CumulativeQuantity": 65,
            "OrderQuantity": 65,
            "OrderAverageTradedPrice": 10.0,
        }
    ]
    broker._update_position = lambda o: None
    broker.invalidate_positions_cache = lambda: None
    broker.register_instrument("NIFTY24CE", 111)

    out = broker._place_single(order, 111, wait_fill=True)
    assert out.client_order_id == "client-abc-123"
    assert out.app_order_id == "998877"
    assert out.id == "998877"
    assert out.status == OrderStatus.COMPLETE


def test_engine_schedules_instead_of_sleeping_on_sl_wait(monkeypatch):
    from app.core.enums import LegStatus, PortfolioStatus, TargetSLType, TransactionType
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import LegConfig, LegRuntime, PortfolioConfig, PortfolioRuntime

    eng = PortfolioEngine()
    monkeypatch.setattr(eng, "_live_risk_armed", lambda: True)
    cfg = PortfolioConfig(name="sl-wait", strategy_tag="DEFAULT")
    leg_cfg = LegConfig(
        id=1,
        transaction=TransactionType.SELL,
        option_type="CE",
        lots=1,
        sl_type=TargetSLType.PREMIUM,
        sl_value="10",
        sl_wait_seconds=2,
    )
    leg = LegRuntime(
        config=leg_cfg,
        status=LegStatus.OPEN,
        avg_entry_price=100.0,
        filled_qty=65,
        qty=65,
        sl_price=110.0,
        ltp=115.0,
        trading_symbol="NIFTY TEST CE",
    )
    rt = PortfolioRuntime(config=cfg, status=PortfolioStatus.ACTIVE, legs=[leg])
    eng.portfolios[cfg.id] = rt
    monkeypatch.setattr(eng, "_leg_price", lambda rt, leg: 115.0)
    monkeypatch.setattr(eng, "_leg_target_hit", lambda *a, **k: False)
    monkeypatch.setattr(eng, "_update_leg_profit_trail", lambda *a, **k: None)
    monkeypatch.setattr(eng, "_update_leg_sl_trail", lambda *a, **k: None)
    called = {"exit": 0}
    monkeypatch.setattr(
        eng,
        "_handle_leg_action",
        lambda *a, **k: called.__setitem__("exit", called["exit"] + 1),
    )
    eng._monitor_leg_tgt_sl(rt, check_target=False, check_sl=True)
    assert called["exit"] == 0
    assert any(s.get("kind") == "sl_confirm" for s in eng._scheduled)
    assert leg.sl_confirm_after is not None
