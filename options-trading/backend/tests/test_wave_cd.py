"""Wave C/D hardening: persist fail-closed, lease, alerts, hedges, idempotency."""

from __future__ import annotations

from types import SimpleNamespace


def test_persist_fail_closed_freezes_mutations(monkeypatch, tmp_path):
    import pytest

    monkeypatch.setenv("APEX_DATA_DIR", str(tmp_path))
    from app.core.persist_errors import PersistError
    from app.core.settings import reload_settings
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import PortfolioConfig

    reload_settings()
    eng = PortfolioEngine()

    def boom(_snaps):
        raise PersistError("disk full")

    monkeypatch.setattr("app.storage.portfolio_store.save_snapshots", boom)

    cfg = PortfolioConfig(name="p", strategy_tag="DEFAULT")
    with pytest.raises(PersistError):
        eng.create_portfolio(cfg)
    assert eng._persist_frozen is True
    with pytest.raises(PersistError):
        eng.require_writable()


def test_worker_lease_exclusive(tmp_path):
    import fcntl
    import os

    from app.core import worker_lease

    worker_lease._lease_fd = None
    worker_lease._lease_path = None

    path = tmp_path / "worker.lease"
    worker_lease.acquire_worker_lease(path)
    assert path.exists()

    fd2 = os.open(str(path), os.O_RDWR)
    try:
        try:
            fcntl.flock(fd2, fcntl.LOCK_EX | fcntl.LOCK_NB)
            exclusive = False
        except BlockingIOError:
            exclusive = True
        assert exclusive is True
    finally:
        os.close(fd2)

    worker_lease.release_worker_lease()


def test_alert_webhook_fires_for_freeze(monkeypatch):
    import time

    import httpx

    from app.core import alerts

    posted = []

    def fake_post(url, json=None, timeout=4.0):
        posted.append((url, json))
        return SimpleNamespace()

    monkeypatch.setattr(
        "app.core.settings.get_settings",
        lambda: SimpleNamespace(alert_webhook_url="https://example.test/hook"),
    )
    monkeypatch.setattr(httpx, "post", fake_post)

    alerts.send_alert_async({"level": "warn", "kind": "freeze", "text": "Desk FROZEN"})
    for _ in range(40):
        if posted:
            break
        time.sleep(0.05)
    assert posted
    assert posted[0][0] == "https://example.test/hook"
    assert posted[0][1]["kind"] == "freeze"


def test_hedge_prefer_side_itm_searches_opposite_band(monkeypatch):
    from app.core.enums import (
        LegStatus,
        OptionType,
        PortfolioStatus,
        TransactionType,
    )
    from app.engine import portfolio_engine as pe
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import (
        DynamicHedgeSettings,
        LegConfig,
        LegRuntime,
        PortfolioConfig,
        PortfolioRuntime,
    )

    eng = PortfolioEngine()
    cfg = PortfolioConfig(
        name="hedge",
        strategy_tag="DEFAULT",
        dynamic_hedge=DynamicHedgeSettings(
            enabled=True,
            min_hedge_distance=1,
            max_hedge_distance=2,
            max_premium=999,
            prefer_side="ITM",
            unsatisfied_action="ContinueWithoutHedge",
        ),
    )
    sell = LegRuntime(
        config=LegConfig(
            id=1,
            transaction=TransactionType.SELL,
            option_type=OptionType.CE,
            lots=1,
            hedge_required=True,
        ),
        status=LegStatus.OPEN,
        filled_qty=50,
        trading_symbol="NIFTY TEST CE",
        resolved_strike=25000,
    )
    rt = PortfolioRuntime(config=cfg, status=PortfolioStatus.ACTIVE, legs=[sell])
    rt.underlying_price = 25000

    seen: list[str] = []

    def fake_quote(tsym, _sym=None):
        seen.append(str(tsym))
        return SimpleNamespace(ltp=1.0, bid=0.9, ask=1.1)

    monkeypatch.setattr(pe, "market_data", SimpleNamespace(quote=fake_quote))
    monkeypatch.setattr(pe, "atm_strike", lambda underlying, step: 25000)
    monkeypatch.setattr(
        pe.instrument_master, "strike_step", lambda *a, **k: 50
    )
    monkeypatch.setattr(pe, "round_to_strike", lambda x, step: round(x / step) * step)
    monkeypatch.setattr(
        pe,
        "trading_symbol",
        lambda sym, exp, strike, opt: f"{sym}-{int(strike)}-{getattr(opt, 'value', opt)}",
    )
    monkeypatch.setattr(eng, "_enter_leg", lambda *a, **k: True)
    monkeypatch.setattr(eng, "_underlying_price", lambda c: 25000)

    eng._add_dynamic_hedges(rt)
    joined = " ".join(seen)
    assert "24950" in joined or "24900" in joined


def test_submit_broker_order_uses_stable_key(monkeypatch):
    from app.core.enums import (
        Exchange,
        LegStatus,
        OptionType,
        OrderStatus,
        OrderType,
        PortfolioStatus,
        Product,
        TransactionType,
    )
    from app.engine.portfolio_engine import PortfolioEngine
    from app.models.schemas import (
        LegConfig,
        LegRuntime,
        Order,
        PortfolioConfig,
        PortfolioRuntime,
    )

    eng = PortfolioEngine()
    eng._persist_frozen = False
    eng.persist = lambda: None
    cfg = PortfolioConfig(name="idem", strategy_tag="DEFAULT")
    leg = LegRuntime(
        config=LegConfig(
            id=1, transaction=TransactionType.BUY, option_type=OptionType.CE, lots=1
        ),
        status=LegStatus.PENDING,
    )
    rt = PortfolioRuntime(config=cfg, status=PortfolioStatus.EXECUTING, legs=[leg])
    placed: list[str] = []

    def fake_place(order, wait_fill=True):
        placed.append(order.client_order_id)
        order.status = OrderStatus.COMPLETE
        order.app_order_id = "999"
        order.id = "999"
        order.filled_qty = order.qty
        order.avg_price = 10.0
        return order

    monkeypatch.setattr("app.engine.portfolio_engine.broker.place_order", fake_place)
    monkeypatch.setattr(
        "app.core.settings.get_settings",
        lambda: SimpleNamespace(is_live=True),
    )

    order = Order(
        portfolio_id=cfg.id,
        portfolio_name=cfg.name,
        leg_id=1,
        exchange=Exchange.NSEFO,
        trading_symbol="X",
        transaction=TransactionType.BUY,
        option_type=OptionType.CE,
        product=Product.NRML,
        order_type=OrderType.MARKET,
        qty=50,
    )
    out1 = eng._submit_broker_order(rt, leg, order, intent="entry", slice_idx=0)
    assert out1.app_order_id == "999"
    assert len(placed) == 1
    key = placed[0]

    # Duplicate intent must not call place again
    eng._client_order_index[key] = "999"
    monkeypatch.setattr(
        eng,
        "_call_without_engine_lock",
        lambda fn, *a, **k: SimpleNamespace(
            id="999",
            app_order_id="999",
            client_order_id=key,
            status=OrderStatus.COMPLETE,
            filled_qty=50,
            avg_price=10.0,
            message="reuse",
            qty=50,
        ),
    )
    order2 = Order(
        portfolio_id=cfg.id,
        portfolio_name=cfg.name,
        leg_id=1,
        exchange=Exchange.NSEFO,
        trading_symbol="X",
        transaction=TransactionType.BUY,
        option_type=OptionType.CE,
        product=Product.NRML,
        order_type=OrderType.MARKET,
        qty=50,
    )
    out2 = eng._submit_broker_order(rt, leg, order2, intent="entry", slice_idx=0)
    assert out2.id == "999"
    assert len(placed) == 1
