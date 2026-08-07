import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api/client";

const emptyLeg = (id = 1) => ({
  id,
  idle: false,
  transaction: "SELL",
  option_type: "CE",
  lots: 1,
  strike: null,
  relative_strike: "ATM",
  expiry: null,
  hedge_required: false,
  wait_and_trade: null,
  target_type: "None",
  target_value: null,
  sl_type: "None",
  sl_value: null,
  profit_lock: {},
  sl_trail: {},
  sl_wait_seconds: null,
  on_target: "None",
  on_sl: "None",
  on_target_leg_id: null,
  on_sl_leg_id: null,
  target_portfolio_name: null,
  sl_portfolio_name: null,
  start_time: null,
  spread_limit: null,
  greek_selector: { enabled: false, value_type: "Premium", max_depth: 5, side: "BOTH" },
  breakout_not_required: false,
});

const defaultConfig = () => ({
  name: "Short Straddle",
  exchange: "NSEFO",
  symbol: "NIFTY",
  expiry: null,
  default_lots: 1,
  predefined_strategy: "Short Straddle",
  strike_selection: "Relative",
  underlying: "Spot",
  price_type: "LTP",
  strike_step: null,
  move_sl_to_cost: false,
  positional: false,
  buy_trades_first: true,
  allow_far_strikes: false,
  implied_future: false,
  trail_sl_only_after_move_to_cost: false,
  leg_sl_at_broker: false,
  tgt_sl_on_per_lot: true,
  premium_greek_legs: false,
  product: "MIS",
  strategy_tag: "DEFAULT",
  on_leg_fail: "ExitPlacedLegs",
  legs_execution: "Parallel",
  qty_by_exposure: null,
  max_lots: null,
  premium_gap: null,
  run_on_days: ["Mon", "Tue", "Wed", "Thu", "Fri"],
  start_time: "09:20:00",
  end_time: "15:20:00",
  sqoff_time: "15:25:00",
  legs: [emptyLeg(1), { ...emptyLeg(2), option_type: "PE" }],
  entry: {
    execution_mode: "Manual",
    entry_price: null,
    underlying_level: null,
    order_type: "MARKET",
    limit_price_adjust: null,
    wait_seconds: null,
    on_wait_action: "ConvertToMarket",
  },
  exit: {
    order_type: "MARKET",
    limit_price_adjust: null,
    wait_seconds: null,
    exit_sell_trades_first: true,
    stop_if_no_positions: false,
    on_complete_reexecute: false,
  },
  range_breakout: {
    enabled: false,
    opposite_side_sl: false,
    range_end_time: null,
    range_buffer: null,
    breakout_not_req_legs: [],
  },
  dynamic_hedge: {
    enabled: false,
    min_hedge_distance: 10,
    max_hedge_distance: 40,
    max_premium: 5,
    unsatisfied_action: "StopPortfolio",
  },
  extra: {
    combined_wait_and_trade: null,
    force_other_legs_on_wt: false,
    all_ce_max_loss: null,
    all_pe_max_loss: null,
  },
  combined_target: {
    target_type: "None",
    target_value: null,
    on_target: "None",
    profit_protection: {},
  },
  combined_sl: {
    sl_type: "None",
    sl_value: null,
    sl_wait_seconds: null,
    sqoff_only_loss_making: false,
    on_sl: "None",
    sl_trail: {},
  },
  other: {
    trail_wait_and_trade: false,
    execute_legs_delay_seconds: 0,
    execute_portfolio_delay_seconds: 0,
    straddle_width_multiplier: null,
    delay_between_legs_seconds: 0,
    on_target_action_on: "OnTarget_N_Trailing_Both",
    on_sl_action_on: "OnSL_N_Trailing_Both",
    reexecute_count: 3,
    portfolio_reexec_safety_seconds: 5,
    leg_reexec_safety_seconds: 3,
    cancel_other_side_on_one_activated: false,
    order_slicing: "NotReqd",
    lots_per_order: 1,
    slicing_wait_seconds: 0.1,
    reentry: {
      monitoring_type: "Realtime",
      min_delay_seconds: 0,
      at_original_avg: true,
      order_type: "MARKET",
      trigger_on: "None",
      no_reentry_if_moved_sl_to_cost: true,
    },
    leg_tgt_monitoring: "Realtime",
    leg_sl_monitoring: "Realtime",
    combined_monitoring: "Realtime",
  },
  enabled: true,
});

function fmt(n, d = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  return Number(n).toLocaleString("en-IN", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  });
}

function pnlClass(n) {
  if (n > 0) return "pnl-pos";
  if (n < 0) return "pnl-neg";
  return "";
}

function Field({ label, children, className = "" }) {
  return (
    <div className={`field ${className}`}>
      <label>{label}</label>
      {children}
    </div>
  );
}

export default function App() {
  const [tab, setTab] = useState("builder");
  const [underlyings, setUnderlyings] = useState([]);
  const [templates, setTemplates] = useState([]);
  const [enums, setEnums] = useState(null);
  const [portfolios, setPortfolios] = useState([]);
  const [orders, setOrders] = useState([]);
  const [positions, setPositions] = useState([]);
  const [balance, setBalance] = useState(null);
  const [conn, setConn] = useState(null);
  const [posDraft, setPosDraft] = useState({}); // trading_symbol -> {value}
  const [tags, setTags] = useState([]);
  const [config, setConfig] = useState(defaultConfig);
  const [expiries, setExpiries] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [msg, setMsg] = useState(null);
  const [err, setErr] = useState(null);
  const [editorTab, setEditorTab] = useState("legs");
  const [busy, setBusy] = useState(false);
  const [simPaused, setSimPaused] = useState(false);
  const [partValue, setPartValue] = useState("1");
  const [broker, setBroker] = useState(null);
  const LIVE_PHRASE = "I_UNDERSTAND_LIVE_ORDERS";

  const selected = useMemo(
    () => portfolios.find((p) => p.config.id === selectedId) || null,
    [portfolios, selectedId]
  );

  const flash = (text, isErr = false) => {
    if (isErr) {
      setErr(text);
      setMsg(null);
    } else {
      setMsg(text);
      setErr(null);
    }
    setTimeout(() => {
      setMsg(null);
      setErr(null);
    }, 4000);
  };

  const refresh = useCallback(async () => {
    try {
      const [p, o, pos, t, b] = await Promise.all([
        api.portfolios(),
        api.orders(),
        api.positions(),
        api.tags(),
        api.brokerStatus(),
      ]);
      setPortfolios(p);
      setOrders(o);
      setPositions(pos);
      setTags(t);
      setBroker(b);
      if (b?.is_live && b?.jainam?.interactive_logged_in) {
        try {
          const bal = await api.brokerBalance();
          setBalance(bal?.balance || null);
        } catch {
          setBalance(null);
        }
      } else {
        setBalance(null);
      }
    } catch (e) {
      /* ignore transient */
    }
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const [u, tmpl, en] = await Promise.all([
          api.underlyings(),
          api.templates(),
          api.enums(),
        ]);
        setUnderlyings(u);
        setTemplates(tmpl);
        setEnums(en);
        const ex = await api.expiries("NIFTY");
        setExpiries(ex);
        setConfig((c) => ({ ...c, expiry: ex[0] }));
        await refresh();
      } catch (e) {
        flash(e.message, true);
      }
    })();
  }, [refresh]);

  useEffect(() => {
    const id = setInterval(refresh, 1200);
    return () => clearInterval(id);
  }, [refresh]);

  // Real broker heartbeat — separate from book refresh
  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      try {
        const p = await api.brokerPing(true);
        if (!cancelled) setConn(p);
      } catch (e) {
        if (!cancelled)
          setConn({
            ok: false,
            connection_state: broker?.is_live ? "DISCONNECTED" : "SIM",
            connection: {
              state: broker?.is_live ? "DISCONNECTED" : "SIM",
              detail: e.message || "Ping failed",
            },
          });
      }
    };
    tick();
    const id = setInterval(tick, 4000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [broker?.is_live]);

  useEffect(() => {
    const id = setInterval(async () => {
      try {
        setUnderlyings(await api.underlyings());
      } catch {}
    }, 1000);
    return () => clearInterval(id);
  }, []);

  const set = (path, value) => {
    setConfig((prev) => {
      const next = structuredClone(prev);
      const parts = path.split(".");
      let cur = next;
      for (let i = 0; i < parts.length - 1; i++) cur = cur[parts[i]];
      cur[parts[parts.length - 1]] = value;
      return next;
    });
  };

  const onSymbolChange = async (symbol) => {
    const meta = underlyings.find((u) => u.symbol === symbol);
    setConfig((c) => ({
      ...c,
      symbol,
      exchange: meta?.exchange || c.exchange,
    }));
    const ex = await api.expiries(symbol);
    setExpiries(ex);
    setConfig((c) => ({ ...c, expiry: ex[0], symbol, exchange: meta?.exchange || c.exchange }));
  };

  const applyTemplate = (name) => {
    const t = templates.find((x) => x.name === name);
    if (!t) return;
    setConfig((c) => ({
      ...c,
      predefined_strategy: name,
      name: name,
      legs: t.legs.map((l, i) => ({
        ...emptyLeg(i + 1),
        ...l,
        lots: c.default_lots,
        expiry: c.expiry,
      })),
    }));
  };

  const addLeg = () => {
    setConfig((c) => ({
      ...c,
      legs: [...c.legs, emptyLeg(c.legs.length + 1)],
    }));
  };

  const updateLeg = (idx, key, value) => {
    setConfig((c) => {
      const legs = c.legs.map((l, i) => (i === idx ? { ...l, [key]: value } : l));
      return { ...c, legs };
    });
  };

  const removeLeg = (idx) => {
    setConfig((c) => ({
      ...c,
      legs: c.legs.filter((_, i) => i !== idx).map((l, i) => ({ ...l, id: i + 1 })),
    }));
  };

  const savePortfolio = async () => {
    setBusy(true);
    try {
      const payload = structuredClone(config);
      payload.legs = payload.legs.map((l, i) => ({
        ...l,
        id: i + 1,
        expiry: l.expiry || payload.expiry,
        lots: l.lots || payload.default_lots,
        wait_and_trade: l.wait_and_trade || null,
        target_value: l.target_value || null,
        sl_value: l.sl_value || null,
      }));
      let rt;
      if (selectedId && selected?.status !== "Active" && selected?.status !== "Executing") {
        rt = await api.updatePortfolio(selectedId, { ...payload, id: selectedId });
      } else {
        delete payload.id;
        rt = await api.createPortfolio(payload);
        setSelectedId(rt.config.id);
      }
      flash(`Saved ${rt.config.name}`);
      await refresh();
    } catch (e) {
      flash(e.message, true);
    } finally {
      setBusy(false);
    }
  };

  const loadPortfolio = (p) => {
    setSelectedId(p.config.id);
    setConfig(structuredClone(p.config));
    setTab("builder");
  };

  const act = async (fn, okMsg) => {
    setBusy(true);
    try {
      await fn();
      flash(okMsg);
      await refresh();
    } catch (e) {
      flash(e.message, true);
    } finally {
      setBusy(false);
    }
  };

  const totalPnl = positions.reduce((s, p) => s + (p.pnl || 0), 0);
  const connState = conn?.connection_state || conn?.connection?.state || (broker?.is_live ? "…" : "SIM");
  const connDetail = conn?.connection?.detail || broker?.warning || "";
  const connClass =
    connState === "LIVE"
      ? "conn-live"
      : connState === "SIM"
        ? "conn-sim"
        : connState === "DEGRADED"
          ? "conn-degraded"
          : "conn-dead";

  const runPosAction = async (p, action, valueOverride) => {
    const value = valueOverride || posDraft[p.trading_symbol]?.value || (action === "squareoff" ? "100%" : "1");
    await act(async () => {
      const body = {
        action,
        trading_symbol: p.trading_symbol,
        portfolio_id: p.portfolio_id,
        leg_id: p.leg_id || null,
        value,
        exchange: p.exchange,
        exchange_instrument_id: p.exchange_instrument_id,
        transaction: p.transaction,
        product: p.product,
        option_type: p.option_type,
        strike: p.strike,
        expiry: p.expiry,
      };
      if (broker?.is_live) body.confirm = LIVE_PHRASE;
      return api.positionAction(body);
    }, `${action} ${p.trading_symbol}`);
    await refresh();
  };

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <h1>
            Apex <em>FO</em>
          </h1>
          <p>Multi-leg options execution for NSE FO &amp; BSE FO</p>
        </div>
        <div className="top-actions">
          <span className="pill">
            Mode{" "}
            <strong className={broker?.is_live ? "pnl-neg" : ""}>
              {broker?.trading_mode || "…"}
            </strong>
          </span>
          <span className={`pill conn-pill ${connClass}`} title={connDetail}>
            Feed{" "}
            <strong>
              {connState}
              {conn?.ping_ms != null ? ` · ${Math.round(conn.ping_ms)}ms` : ""}
              {conn?.connection?.last_tick_age_sec != null
                ? ` · ${Number(conn.connection.last_tick_age_sec).toFixed(0)}s`
                : ""}
            </strong>
          </span>
          <span className="pill">
            Orders <strong>{orders.length}</strong>
          </span>
          <span className="pill">
            Pos <strong>{positions.length}</strong>
          </span>
          {balance?.BalanceList?.[0]?.limitObject?.RMSSubLimits && (
            <span className="pill">
              Margin{" "}
              <strong>
                {fmt(
                  Number(
                    balance.BalanceList[0].limitObject.RMSSubLimits.netMarginAvailable || 0
                  )
                )}
              </strong>
            </span>
          )}
          <span className="pill">
            Net PnL{" "}
            <strong className={pnlClass(totalPnl)}>{fmt(totalPnl)}</strong>
          </span>
          <button
            className="btn btn-warn"
            onClick={() =>
              act(async () => {
                await api.setMode("LIVE", LIVE_PHRASE);
                const login = await api.brokerLogin();
                const ex = await api.expiries(config.symbol || "NIFTY");
                setExpiries(ex);
                if (ex?.length) setConfig((c) => ({ ...c, expiry: ex[0] }));
                const p = await api.brokerPing(true);
                setConn(p);
                await refresh();
                return login;
              }, "LIVE login + feed armed")
            }
          >
            Go LIVE + Login
          </button>
          <button
            className="btn"
            onClick={() => act(() => api.setMode("SIM"), "Back to Simulator")}
          >
            Use Simulator
          </button>
          <button
            className="btn"
            onClick={() =>
              act(async () => {
                const r = await api.sim({ paused: !simPaused });
                setSimPaused(r.paused);
              }, simPaused ? "Feed resumed" : "Feed paused")
            }
          >
            {simPaused ? "Resume Feed" : "Pause Feed"}
          </button>
          <button
            className="btn btn-danger"
            onClick={() => act(() => api.userSqOff("SIMULATOR"), "User square-off done")}
          >
            User SqOff
          </button>
        </div>
      </header>

      <div className="ticker">
        {underlyings.slice(0, 6).map((u) => (
          <div className="tick" key={u.symbol}>
            <div className="sym">
              <span>{u.symbol}</span>
              <span className={`badge ${u.exchange}`}>{u.exchange}</span>
            </div>
            <div className="px">{fmt(u.spot)}</div>
            <div className="chg">
              Fut {fmt(u.future)} · Lot {u.lot_size}
              {!broker?.is_live && (
                <div className="actions-row" style={{ marginTop: 6 }}>
                  <button
                    className="btn btn-ghost"
                    style={{ padding: "4px 8px", fontSize: 12 }}
                    onClick={() => api.bump(u.symbol, -10).then(() => api.underlyings().then(setUnderlyings))}
                  >
                    −10
                  </button>
                  <button
                    className="btn btn-ghost"
                    style={{ padding: "4px 8px", fontSize: 12 }}
                    onClick={() => api.bump(u.symbol, 10).then(() => api.underlyings().then(setUnderlyings))}
                  >
                    +10
                  </button>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>

      {(msg || err) && <div className={`msg ${err ? "error" : ""}`}>{err || msg}</div>}
      {(connDetail || broker?.warning) && connState !== "LIVE" && connState !== "SIM" && (
        <div className={`msg ${connState === "DEGRADED" ? "" : "error"}`}>
          {connDetail || broker?.warning}
        </div>
      )}

      <nav className="tabs">
        {[
          ["builder", "Portfolio Builder"],
          ["book", "Portfolios"],
          ["orders", "Order Book"],
          ["positions", "Positions"],
          ["strategies", "Strategy Tags"],
          ["chain", "Option Chain"],
        ].map(([id, label]) => (
          <button
            key={id}
            className={`tab ${tab === id ? "active" : ""}`}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      {tab === "builder" && (
        <div className="grid-2">
          <div className="panel">
            <div className="panel-head">
              <h2>Default Portfolio Settings</h2>
              <div className="actions-row">
                <button className="btn" disabled={busy} onClick={() => setConfig(defaultConfig())}>
                  New
                </button>
                <button className="btn btn-primary" disabled={busy} onClick={savePortfolio}>
                  Save Portfolio
                </button>
              </div>
            </div>
            <div className="panel-body stack">
              <div className="grid-form">
                <Field label="Name">
                  <input value={config.name} onChange={(e) => set("name", e.target.value)} />
                </Field>
                <Field label="Symbol">
                  <select value={config.symbol} onChange={(e) => onSymbolChange(e.target.value)}>
                    {underlyings.map((u) => (
                      <option key={u.symbol} value={u.symbol}>
                        {u.symbol} ({u.exchange})
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Expiry">
                  <select value={config.expiry || ""} onChange={(e) => set("expiry", e.target.value)}>
                    {expiries.map((x) => (
                      <option key={x} value={x}>
                        {x}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Default Lots">
                  <input
                    type="number"
                    min={1}
                    value={config.default_lots}
                    onChange={(e) => set("default_lots", Number(e.target.value))}
                  />
                </Field>
                <Field label="Predefined Strategy">
                  <select
                    value={config.predefined_strategy}
                    onChange={(e) => applyTemplate(e.target.value)}
                  >
                    {(enums?.predefined_strategies || []).map((s) => (
                      <option key={s} value={s}>
                        {s}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Strike Selection">
                  <select
                    value={config.strike_selection}
                    onChange={(e) => set("strike_selection", e.target.value)}
                  >
                    {(enums?.strike_selection || []).map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </Field>
                <Field label="Underlying">
                  <select value={config.underlying} onChange={(e) => set("underlying", e.target.value)}>
                    {(enums?.underlying_types || []).map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </Field>
                <Field label="Price Type">
                  <select value={config.price_type} onChange={(e) => set("price_type", e.target.value)}>
                    {(enums?.price_types || []).map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </Field>
                <Field label="Strike Step">
                  <input
                    type="number"
                    placeholder="auto"
                    value={config.strike_step ?? ""}
                    onChange={(e) =>
                      set("strike_step", e.target.value === "" ? null : Number(e.target.value))
                    }
                  />
                </Field>
                <Field label="Product">
                  <select value={config.product} onChange={(e) => set("product", e.target.value)}>
                    {(enums?.products || []).map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </Field>
                <Field label="Strategy Tag">
                  <select
                    value={config.strategy_tag}
                    onChange={(e) => set("strategy_tag", e.target.value)}
                  >
                    {tags.map((t) => (
                      <option key={t.name}>{t.name}</option>
                    ))}
                  </select>
                </Field>
                <Field label="Execution Mode">
                  <select
                    value={config.entry.execution_mode}
                    onChange={(e) => set("entry.execution_mode", e.target.value)}
                  >
                    {(enums?.execution_modes || []).map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </Field>
              </div>

              <div className="grid-form">
                {[
                  ["buy_trades_first", "Buy Trades First"],
                  ["tgt_sl_on_per_lot", "Tgt/SL Per Lot"],
                  ["move_sl_to_cost", "Move SL to Cost"],
                  ["positional", "Positional Portfolio"],
                  ["implied_future", "Implied Future"],
                  ["allow_far_strikes", "Allow Far Strikes"],
                  ["premium_greek_legs", "Premium / Greek Legs"],
                  ["leg_sl_at_broker", "Leg SL at Broker"],
                  ["trail_sl_only_after_move_to_cost", "Trail SL after Move to Cost"],
                ].map(([key, label]) => (
                  <Field key={key} label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={!!config[key]}
                        onChange={(e) => set(key, e.target.checked)}
                      />
                      {label}
                    </label>
                  </Field>
                ))}
              </div>

              <div className="drawer-tabs">
                {[
                  ["legs", "Legs"],
                  ["entry", "Entry / Timing"],
                  ["target", "Combined Tgt / SL"],
                  ["extra", "Extra / Range / Hedge"],
                  ["other", "Other Settings"],
                ].map(([id, label]) => (
                  <button
                    key={id}
                    className={editorTab === id ? "active" : ""}
                    onClick={() => setEditorTab(id)}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {editorTab === "legs" && (
                <div>
                  <div className="actions-row" style={{ marginBottom: 10 }}>
                    <button className="btn" onClick={addLeg}>
                      Add Leg
                    </button>
                  </div>
                  {config.legs.map((leg, idx) => (
                    <div key={idx} style={{ marginBottom: 12 }}>
                      <div className="leg-row">
                        <span className="mono">#{leg.id}</span>
                        <label className="field checkbox" style={{ display: "flex" }}>
                          <input
                            type="checkbox"
                            checked={leg.idle}
                            onChange={(e) => updateLeg(idx, "idle", e.target.checked)}
                          />{" "}
                          Idle
                        </label>
                        <select
                          value={leg.transaction}
                          onChange={(e) => updateLeg(idx, "transaction", e.target.value)}
                        >
                          <option>BUY</option>
                          <option>SELL</option>
                        </select>
                        <select
                          value={leg.option_type}
                          onChange={(e) => updateLeg(idx, "option_type", e.target.value)}
                        >
                          <option>CE</option>
                          <option>PE</option>
                          <option>FUT</option>
                        </select>
                        <input
                          type="number"
                          min={1}
                          value={leg.lots}
                          onChange={(e) => updateLeg(idx, "lots", Number(e.target.value))}
                        />
                        <select
                          value={leg.relative_strike || "ATM"}
                          onChange={(e) => updateLeg(idx, "relative_strike", e.target.value)}
                        >
                          {(enums?.relative_strikes || []).map((s) => (
                            <option key={s}>{s}</option>
                          ))}
                        </select>
                        <input
                          placeholder="W&T e.g. -1%"
                          value={leg.wait_and_trade || ""}
                          onChange={(e) => updateLeg(idx, "wait_and_trade", e.target.value || null)}
                        />
                        <button className="btn btn-ghost" onClick={() => removeLeg(idx)}>
                          Remove
                        </button>
                      </div>
                      <div className="grid-form" style={{ marginTop: 8 }}>
                        <Field label="Target Type">
                          <select
                            value={leg.target_type}
                            onChange={(e) => updateLeg(idx, "target_type", e.target.value)}
                          >
                            {(enums?.target_sl_types || []).map((s) => (
                              <option key={s}>{s}</option>
                            ))}
                          </select>
                        </Field>
                        <Field label="Target Value">
                          <input
                            placeholder="2% or 5"
                            value={leg.target_value || ""}
                            onChange={(e) => updateLeg(idx, "target_value", e.target.value || null)}
                          />
                        </Field>
                        <Field label="SL Type">
                          <select
                            value={leg.sl_type}
                            onChange={(e) => updateLeg(idx, "sl_type", e.target.value)}
                          >
                            {(enums?.target_sl_types || []).map((s) => (
                              <option key={s}>{s}</option>
                            ))}
                          </select>
                        </Field>
                        <Field label="SL Value">
                          <input
                            placeholder="10% or 20"
                            value={leg.sl_value || ""}
                            onChange={(e) => updateLeg(idx, "sl_value", e.target.value || null)}
                          />
                        </Field>
                        <Field label="On Target">
                          <select
                            value={leg.on_target}
                            onChange={(e) => updateLeg(idx, "on_target", e.target.value)}
                          >
                            {(enums?.on_actions || []).map((s) => (
                              <option key={s}>{s}</option>
                            ))}
                          </select>
                        </Field>
                        <Field label="On SL">
                          <select
                            value={leg.on_sl}
                            onChange={(e) => updateLeg(idx, "on_sl", e.target.value)}
                          >
                            {(enums?.on_actions || []).map((s) => (
                              <option key={s}>{s}</option>
                            ))}
                          </select>
                        </Field>
                        {(leg.on_target === "SqOff_Leg" || leg.on_target === "Execute_Leg") && (
                          <Field label="On Target → Leg #">
                            <select
                              value={leg.on_target_leg_id ?? ""}
                              onChange={(e) =>
                                updateLeg(
                                  idx,
                                  "on_target_leg_id",
                                  e.target.value === "" ? null : Number(e.target.value)
                                )
                              }
                            >
                              <option value="">Select leg</option>
                              {config.legs
                                .filter((l) => l.id !== leg.id)
                                .map((l) => (
                                  <option key={l.id} value={l.id}>
                                    #{l.id} {l.transaction} {l.option_type}{" "}
                                    {l.idle ? "(idle)" : ""}
                                  </option>
                                ))}
                            </select>
                          </Field>
                        )}
                        {(leg.on_sl === "SqOff_Leg" || leg.on_sl === "Execute_Leg") && (
                          <Field label="On SL → Leg #">
                            <select
                              value={leg.on_sl_leg_id ?? ""}
                              onChange={(e) =>
                                updateLeg(
                                  idx,
                                  "on_sl_leg_id",
                                  e.target.value === "" ? null : Number(e.target.value)
                                )
                              }
                            >
                              <option value="">Select leg</option>
                              {config.legs
                                .filter((l) => l.id !== leg.id)
                                .map((l) => (
                                  <option key={l.id} value={l.id}>
                                    #{l.id} {l.transaction} {l.option_type}{" "}
                                    {l.idle ? "(idle)" : ""}
                                  </option>
                                ))}
                            </select>
                          </Field>
                        )}
                        {(leg.on_target === "SqOff_Other_Portfolio" ||
                          leg.on_target === "Execute_Other_Portfolio") && (
                          <Field label="On Target → Portfolio Name">
                            <input
                              placeholder="exact portfolio name"
                              value={leg.target_portfolio_name || ""}
                              onChange={(e) =>
                                updateLeg(idx, "target_portfolio_name", e.target.value || null)
                              }
                            />
                          </Field>
                        )}
                        {(leg.on_sl === "SqOff_Other_Portfolio" ||
                          leg.on_sl === "Execute_Other_Portfolio") && (
                          <Field label="On SL → Portfolio Name">
                            <input
                              placeholder="exact portfolio name"
                              value={leg.sl_portfolio_name || ""}
                              onChange={(e) =>
                                updateLeg(idx, "sl_portfolio_name", e.target.value || null)
                              }
                            />
                          </Field>
                        )}
                        {(leg.on_target === "ReEntry" ||
                          leg.on_target === "ReExecuteLeg" ||
                          leg.on_sl === "ReEntry" ||
                          leg.on_sl === "ReExecuteLeg") && (
                          <Field label="Max ReEntry / ReExec Count">
                            <input
                              type="number"
                              min={1}
                              placeholder="e.g. 3"
                              value={leg.target_portfolio_name || ""}
                              onChange={(e) =>
                                updateLeg(idx, "target_portfolio_name", e.target.value || null)
                              }
                            />
                          </Field>
                        )}
                        <Field label="Leg Start Time (idle delay)">
                          <input
                            placeholder="HH:MM:SS"
                            value={leg.start_time || ""}
                            onChange={(e) => updateLeg(idx, "start_time", e.target.value || null)}
                          />
                        </Field>
                        <Field label="SL Wait (sec)">
                          <input
                            type="number"
                            value={leg.sl_wait_seconds ?? ""}
                            onChange={(e) =>
                              updateLeg(
                                idx,
                                "sl_wait_seconds",
                                e.target.value === "" ? null : Number(e.target.value)
                              )
                            }
                          />
                        </Field>
                        <Field label="Profit Lock — If Reaches">
                          <input
                            type="number"
                            placeholder="points"
                            value={leg.profit_lock?.if_profit_reaches ?? ""}
                            onChange={(e) =>
                              updateLeg(idx, "profit_lock", {
                                ...(leg.profit_lock || {}),
                                if_profit_reaches:
                                  e.target.value === "" ? null : Number(e.target.value),
                              })
                            }
                          />
                        </Field>
                        <Field label="Profit Lock — Lock At">
                          <input
                            type="number"
                            placeholder="min profit"
                            value={leg.profit_lock?.lock_minimum_profit_at ?? ""}
                            onChange={(e) =>
                              updateLeg(idx, "profit_lock", {
                                ...(leg.profit_lock || {}),
                                lock_minimum_profit_at:
                                  e.target.value === "" ? null : Number(e.target.value),
                              })
                            }
                          />
                        </Field>
                        <Field label=" " className="checkbox">
                          <label>
                            <input
                              type="checkbox"
                              checked={!!leg.hedge_required}
                              onChange={(e) => updateLeg(idx, "hedge_required", e.target.checked)}
                            />
                            Hedge Required
                          </label>
                        </Field>
                        <Field label=" " className="checkbox">
                          <label>
                            <input
                              type="checkbox"
                              checked={!!leg.greek_selector?.enabled}
                              onChange={(e) =>
                                updateLeg(idx, "greek_selector", {
                                  ...leg.greek_selector,
                                  enabled: e.target.checked,
                                })
                              }
                            />
                            Greek / Premium Strike
                          </label>
                        </Field>
                      </div>
                    </div>
                  ))}
                  <div
                    className="msg"
                    style={{ marginTop: 12, background: "var(--accent-soft)" }}
                  >
                    <strong>Leg interconnection</strong>
                    <ul style={{ margin: "8px 0 0", paddingLeft: 18 }}>
                      {config.legs.map((leg) => {
                        const bits = [];
                        if (leg.idle) bits.push("IDLE — waits for Execute_Leg");
                        if (leg.wait_and_trade) bits.push(`W&T ${leg.wait_and_trade}`);
                        if (leg.on_target && leg.on_target !== "None") {
                          let t = `OnTarget → ${leg.on_target}`;
                          if (leg.on_target_leg_id) t += ` #${leg.on_target_leg_id}`;
                          if (
                            leg.target_portfolio_name &&
                            (leg.on_target.includes("Portfolio") ||
                              leg.on_target.includes("ReEntry") ||
                              leg.on_target.includes("ReExecute"))
                          )
                            t += ` (${leg.target_portfolio_name})`;
                          bits.push(t);
                        }
                        if (leg.on_sl && leg.on_sl !== "None") {
                          let t = `OnSL → ${leg.on_sl}`;
                          if (leg.on_sl_leg_id) t += ` #${leg.on_sl_leg_id}`;
                          if (leg.sl_portfolio_name) t += ` (${leg.sl_portfolio_name})`;
                          bits.push(t);
                        }
                        if (leg.hedge_required) bits.push("needs Dynamic Hedge");
                        return (
                          <li key={leg.id}>
                            <span className="mono">#{leg.id}</span> {leg.transaction}{" "}
                            {leg.option_type} {leg.relative_strike}:{" "}
                            {bits.length ? bits.join(" · ") : "no follow-up action"}
                          </li>
                        );
                      })}
                      {config.extra?.combined_wait_and_trade && (
                        <li>
                          Combined W&T {config.extra.combined_wait_and_trade} — portfolio waits
                          before placing any legs
                        </li>
                      )}
                      {config.move_sl_to_cost && (
                        <li>Move SL to Cost armed on sibling legs after one SL hit</li>
                      )}
                    </ul>
                  </div>
                </div>
              )}

              {editorTab === "entry" && (
                <div className="grid-form">
                  <Field label="Entry Price / Level">
                    <input
                      type="number"
                      value={config.entry.entry_price ?? ""}
                      onChange={(e) =>
                        set(
                          "entry.entry_price",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label="Entry Order Type">
                    <select
                      value={config.entry.order_type}
                      onChange={(e) => set("entry.order_type", e.target.value)}
                    >
                      {(enums?.order_types || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Limit Price Adjust">
                    <input
                      placeholder="1% or 2"
                      value={config.entry.limit_price_adjust || ""}
                      onChange={(e) => set("entry.limit_price_adjust", e.target.value || null)}
                    />
                  </Field>
                  <Field label="Legs Execution">
                    <select
                      value={config.legs_execution}
                      onChange={(e) => set("legs_execution", e.target.value)}
                    >
                      {(enums?.legs_execution || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Start Time">
                    <input
                      type="time"
                      step="1"
                      value={(config.start_time || "").slice(0, 8)}
                      onChange={(e) => set("start_time", e.target.value + (e.target.value.length === 5 ? ":00" : ""))}
                    />
                  </Field>
                  <Field label="End Time">
                    <input
                      type="time"
                      step="1"
                      value={(config.end_time || "").slice(0, 8)}
                      onChange={(e) => set("end_time", e.target.value + (e.target.value.length === 5 ? ":00" : ""))}
                    />
                  </Field>
                  <Field label="SqOff Time">
                    <input
                      type="time"
                      step="1"
                      value={(config.sqoff_time || "").slice(0, 8)}
                      onChange={(e) => set("sqoff_time", e.target.value + (e.target.value.length === 5 ? ":00" : ""))}
                    />
                  </Field>
                  <Field label="Premium Gap">
                    <input
                      placeholder="10% or 15"
                      value={config.premium_gap || ""}
                      onChange={(e) => set("premium_gap", e.target.value || null)}
                    />
                  </Field>
                  <Field label="Qty by Exposure">
                    <input
                      type="number"
                      value={config.qty_by_exposure ?? ""}
                      onChange={(e) =>
                        set(
                          "qty_by_exposure",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label="Max Lots">
                    <input
                      type="number"
                      value={config.max_lots ?? ""}
                      onChange={(e) =>
                        set("max_lots", e.target.value === "" ? null : Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="Exit Order Type">
                    <select
                      value={config.exit.order_type}
                      onChange={(e) => set("exit.order_type", e.target.value)}
                    >
                      {(enums?.order_types || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.exit.exit_sell_trades_first}
                        onChange={(e) => set("exit.exit_sell_trades_first", e.target.checked)}
                      />
                      Exit Sell Trades First
                    </label>
                  </Field>
                </div>
              )}

              {editorTab === "target" && (
                <div className="grid-form">
                  <Field label="Combined Target Type">
                    <select
                      value={config.combined_target.target_type}
                      onChange={(e) => set("combined_target.target_type", e.target.value)}
                    >
                      {(enums?.target_sl_types || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Target Value">
                    <input
                      value={config.combined_target.target_value || ""}
                      onChange={(e) =>
                        set("combined_target.target_value", e.target.value || null)
                      }
                    />
                  </Field>
                  <Field label="On Target">
                    <select
                      value={config.combined_target.on_target}
                      onChange={(e) => set("combined_target.on_target", e.target.value)}
                    >
                      {(enums?.on_actions || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Lock Profit At (If reaches)">
                    <input
                      type="number"
                      placeholder="if profit reaches"
                      value={config.combined_target.profit_protection?.if_profit_reaches ?? ""}
                      onChange={(e) =>
                        set("combined_target.profit_protection", {
                          ...config.combined_target.profit_protection,
                          if_profit_reaches:
                            e.target.value === "" ? null : Number(e.target.value),
                        })
                      }
                    />
                  </Field>
                  <Field label="Combined SL Type">
                    <select
                      value={config.combined_sl.sl_type}
                      onChange={(e) => set("combined_sl.sl_type", e.target.value)}
                    >
                      {(enums?.target_sl_types || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="SL Value">
                    <input
                      value={config.combined_sl.sl_value || ""}
                      onChange={(e) => set("combined_sl.sl_value", e.target.value || null)}
                    />
                  </Field>
                  <Field label="On SL">
                    <select
                      value={config.combined_sl.on_sl}
                      onChange={(e) => set("combined_sl.on_sl", e.target.value)}
                    >
                      {(enums?.on_actions || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="SL Wait Seconds">
                    <input
                      type="number"
                      value={config.combined_sl.sl_wait_seconds ?? ""}
                      onChange={(e) =>
                        set(
                          "combined_sl.sl_wait_seconds",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.combined_sl.sqoff_only_loss_making}
                        onChange={(e) =>
                          set("combined_sl.sqoff_only_loss_making", e.target.checked)
                        }
                      />
                      SqOff Only Loss-Making Legs
                    </label>
                  </Field>
                </div>
              )}

              {editorTab === "extra" && (
                <div className="grid-form">
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.range_breakout.enabled}
                        onChange={(e) => set("range_breakout.enabled", e.target.checked)}
                      />
                      Range Breakout
                    </label>
                  </Field>
                  <Field label="Range End Time">
                    <input
                      type="time"
                      value={(config.range_breakout.range_end_time || "").slice(0, 5)}
                      onChange={(e) =>
                        set("range_breakout.range_end_time", e.target.value + ":00")
                      }
                    />
                  </Field>
                  <Field label="Range Buffer">
                    <input
                      value={config.range_breakout.range_buffer || ""}
                      onChange={(e) =>
                        set("range_breakout.range_buffer", e.target.value || null)
                      }
                    />
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.range_breakout.opposite_side_sl}
                        onChange={(e) =>
                          set("range_breakout.opposite_side_sl", e.target.checked)
                        }
                      />
                      Opposite Side SL
                    </label>
                  </Field>
                  <Field label="Combined Wait & Trade">
                    <input
                      placeholder="10% or -5"
                      value={config.extra.combined_wait_and_trade || ""}
                      onChange={(e) =>
                        set("extra.combined_wait_and_trade", e.target.value || null)
                      }
                    />
                  </Field>
                  <Field label="CE Max Loss">
                    <input
                      type="number"
                      value={config.extra.all_ce_max_loss ?? ""}
                      onChange={(e) =>
                        set(
                          "extra.all_ce_max_loss",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label="PE Max Loss">
                    <input
                      type="number"
                      value={config.extra.all_pe_max_loss ?? ""}
                      onChange={(e) =>
                        set(
                          "extra.all_pe_max_loss",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.dynamic_hedge.enabled}
                        onChange={(e) => set("dynamic_hedge.enabled", e.target.checked)}
                      />
                      Dynamic Hedge
                    </label>
                  </Field>
                  <Field label="Min Hedge Distance">
                    <input
                      type="number"
                      value={config.dynamic_hedge.min_hedge_distance}
                      onChange={(e) =>
                        set("dynamic_hedge.min_hedge_distance", Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="Max Hedge Distance">
                    <input
                      type="number"
                      value={config.dynamic_hedge.max_hedge_distance}
                      onChange={(e) =>
                        set("dynamic_hedge.max_hedge_distance", Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="Max Hedge Premium">
                    <input
                      type="number"
                      value={config.dynamic_hedge.max_premium}
                      onChange={(e) =>
                        set("dynamic_hedge.max_premium", Number(e.target.value))
                      }
                    />
                  </Field>
                </div>
              )}

              {editorTab === "other" && (
                <div className="grid-form">
                  <Field label="Straddle Width Multiplier">
                    <input
                      type="number"
                      step="0.1"
                      value={config.other.straddle_width_multiplier ?? ""}
                      onChange={(e) =>
                        set(
                          "other.straddle_width_multiplier",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label="Delay Between Legs (s)">
                    <input
                      type="number"
                      step="0.1"
                      value={config.other.delay_between_legs_seconds}
                      onChange={(e) =>
                        set("other.delay_between_legs_seconds", Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="ReExecute Count">
                    <input
                      type="number"
                      value={config.other.reexecute_count}
                      onChange={(e) => set("other.reexecute_count", Number(e.target.value))}
                    />
                  </Field>
                  <Field label="Portfolio ReExec Safety (s)">
                    <input
                      type="number"
                      value={config.other.portfolio_reexec_safety_seconds}
                      onChange={(e) =>
                        set("other.portfolio_reexec_safety_seconds", Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="Order Slicing">
                    <select
                      value={config.other.order_slicing}
                      onChange={(e) => set("other.order_slicing", e.target.value)}
                    >
                      <option>NotReqd</option>
                      <option>TimeSliced</option>
                      <option>ExecutionMode</option>
                    </select>
                  </Field>
                  <Field label="Lots Per Order">
                    <input
                      type="number"
                      value={config.other.lots_per_order}
                      onChange={(e) => set("other.lots_per_order", Number(e.target.value))}
                    />
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.other.trail_wait_and_trade}
                        onChange={(e) => set("other.trail_wait_and_trade", e.target.checked)}
                      />
                      Trail Wait &amp; Trade
                    </label>
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.other.cancel_other_side_on_one_activated}
                        onChange={(e) =>
                          set("other.cancel_other_side_on_one_activated", e.target.checked)
                        }
                      />
                      Cancel Other Side When One Activates
                    </label>
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.exit.on_complete_reexecute}
                        onChange={(e) => set("exit.on_complete_reexecute", e.target.checked)}
                      />
                      On Complete ReExecute Portfolio
                    </label>
                  </Field>
                  <Field label="ReEntry Trigger">
                    <select
                      value={config.other.reentry.trigger_on}
                      onChange={(e) =>
                        set("other.reentry", {
                          ...config.other.reentry,
                          trigger_on: e.target.value,
                        })
                      }
                    >
                      <option>None</option>
                      <option>SLPrice</option>
                      <option>EntryPrice</option>
                    </select>
                  </Field>
                </div>
              )}
            </div>
          </div>

          <div className="stack">
            <div className="panel">
              <div className="panel-head">
                <h2>Live Preview</h2>
                {selectedId && <span className="badge">{selectedId}</span>}
              </div>
              <div className="panel-body stack">
                <div className="grid-3">
                  <div>
                    <div className="chg">Exchange</div>
                    <div className={`badge ${config.exchange}`}>{config.exchange}</div>
                  </div>
                  <div>
                    <div className="chg">Legs</div>
                    <div className="mono">{config.legs.length}</div>
                  </div>
                  <div>
                    <div className="chg">Mode</div>
                    <div className="mono">{config.entry.execution_mode}</div>
                  </div>
                </div>
                {selected && (
                  <>
                    <div className="grid-3">
                      <div>
                        <div className="chg">Status</div>
                        <span className={`badge ${selected.status}`}>{selected.status}</span>
                      </div>
                      <div>
                        <div className="chg">Value / Lot</div>
                        <div className="mono">{fmt(selected.value_per_lot)}</div>
                      </div>
                      <div>
                        <div className="chg">PnL</div>
                        <div className={`mono ${pnlClass(selected.pnl)}`}>{fmt(selected.pnl)}</div>
                      </div>
                      <div>
                        <div className="chg">Delta</div>
                        <div className="mono">{fmt(selected.delta, 3)}</div>
                      </div>
                      <div>
                        <div className="chg">Theta</div>
                        <div className="mono">{fmt(selected.theta, 3)}</div>
                      </div>
                      <div>
                        <div className="chg">Underlying</div>
                        <div className="mono">{fmt(selected.underlying_price)}</div>
                      </div>
                    </div>
                    <div className="actions-row">
                      <button
                        className="btn btn-primary"
                        disabled={busy || (broker?.is_live && connState !== "LIVE")}
                        onClick={() =>
                          act(async () => {
                            if (broker?.is_live) {
                              await api.executeLive(selectedId, LIVE_PHRASE);
                            } else {
                              await api.execute(selectedId);
                            }
                          }, broker?.is_live ? "LIVE order sent" : "Portfolio executed")
                        }
                      >
                        {broker?.is_live ? "Execute LIVE" : "Execute"}
                      </button>
                      {broker?.is_live && connState !== "LIVE" && (
                        <span className="msg error" style={{ margin: 0, padding: "6px 10px" }}>
                          Feed not LIVE — {connDetail || "login / ping first"}
                        </span>
                      )}
                      <button
                        className="btn"
                        disabled={busy}
                        onClick={() => act(() => api.enable(selectedId), "Enabled / monitoring")}
                      >
                        Enable
                      </button>
                      <button
                        className="btn btn-danger"
                        disabled={busy}
                        onClick={() =>
                          act(() => api.squareOff(selectedId), "Squared off")
                        }
                      >
                        SqOff
                      </button>
                      <button
                        className="btn"
                        disabled={busy}
                        onClick={() =>
                          act(() => api.complete(selectedId), "Marked completed")
                        }
                      >
                        Complete
                      </button>
                      <button
                        className="btn"
                        disabled={busy}
                        onClick={() => act(() => api.reset(selectedId), "Reset")}
                      >
                        Reset
                      </button>
                    </div>
                    <div className="actions-row">
                      <input
                        style={{ width: 90 }}
                        value={partValue}
                        onChange={(e) => setPartValue(e.target.value)}
                        placeholder="1 or 50%"
                      />
                      <button
                        className="btn"
                        onClick={() =>
                          act(
                            () =>
                              api.part({
                                portfolio_id: selectedId,
                                value: partValue,
                                action: "entry",
                              }),
                            "Part entry done"
                          )
                        }
                      >
                        Part Entry
                      </button>
                      <button
                        className="btn"
                        onClick={() =>
                          act(
                            () =>
                              api.part({
                                portfolio_id: selectedId,
                                value: partValue,
                                action: "exit",
                              }),
                            "Part exit done"
                          )
                        }
                      >
                        Part Exit
                      </button>
                    </div>
                    {selected.messages?.length > 0 && (
                      <div className="msg">{selected.messages.slice(-3).join(" · ")}</div>
                    )}
                    <div className="table-wrap">
                      <table>
                        <thead>
                          <tr>
                            <th>Leg</th>
                            <th>Side</th>
                            <th>Strike</th>
                            <th>LTP</th>
                            <th>Avg</th>
                            <th>Status</th>
                            <th>PnL</th>
                          </tr>
                        </thead>
                        <tbody>
                          {selected.legs?.map((l) => (
                            <tr key={l.config.id}>
                              <td className="mono">{l.config.id}</td>
                              <td>
                                {l.config.transaction} {l.config.option_type}
                              </td>
                              <td className="mono">{l.resolved_strike ?? "—"}</td>
                              <td className="mono">{fmt(l.ltp)}</td>
                              <td className="mono">{fmt(l.avg_entry_price)}</td>
                              <td>
                                <span className={`badge ${l.status}`}>{l.status}</span>
                              </td>
                              <td className={`mono ${pnlClass(l.pnl)}`}>{fmt(l.pnl)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
                {!selected && (
                  <p style={{ color: "var(--muted)", margin: 0 }}>
                    Save a portfolio, then Execute from here. Prefer Simulator while learning settings.
                  </p>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {tab === "book" && (
        <div className="panel">
          <div className="panel-head">
            <h2>Portfolios</h2>
            <button className="btn" onClick={refresh}>
              Refresh
            </button>
          </div>
          <div className="panel-body">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Symbol</th>
                    <th>Exch</th>
                    <th>Status</th>
                    <th>Value/Lot</th>
                    <th>PnL</th>
                    <th>Delta</th>
                    <th>Tag</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {portfolios.map((p) => (
                    <tr key={p.config.id}>
                      <td>
                        <button className="btn btn-ghost" onClick={() => loadPortfolio(p)}>
                          {p.config.name}
                        </button>
                      </td>
                      <td>{p.config.symbol}</td>
                      <td>
                        <span className={`badge ${p.config.exchange}`}>{p.config.exchange}</span>
                      </td>
                      <td>
                        <span className={`badge ${p.status}`}>{p.status}</span>
                      </td>
                      <td className="mono">{fmt(p.value_per_lot)}</td>
                      <td className={`mono ${pnlClass(p.pnl)}`}>{fmt(p.pnl)}</td>
                      <td className="mono">{fmt(p.delta, 3)}</td>
                      <td>{p.config.strategy_tag}</td>
                      <td>
                        <div className="actions-row">
                          <button className="btn" onClick={() => act(() => api.execute(p.config.id), "Executed")}>
                            Play
                          </button>
                          <button
                            className="btn btn-danger"
                            onClick={() => act(() => api.squareOff(p.config.id), "SqOff")}
                          >
                            SqOff
                          </button>
                          <button
                            className="btn btn-ghost"
                            onClick={() =>
                              act(() => api.deletePortfolio(p.config.id), "Deleted")
                            }
                          >
                            Del
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                  {portfolios.length === 0 && (
                    <tr>
                      <td colSpan={9}>No portfolios yet — build one in Portfolio Builder.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === "orders" && (
        <div className="panel">
          <div className="panel-head">
            <h2>Order Book</h2>
          </div>
          <div className="panel-body">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Time</th>
                    <th>Portfolio</th>
                    <th>Symbol</th>
                    <th>Side</th>
                    <th>Qty</th>
                    <th>Price</th>
                    <th>Status</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {orders.map((o) => (
                    <tr key={o.id}>
                      <td className="mono">{new Date(o.placed_at).toLocaleTimeString()}</td>
                      <td>{o.portfolio_name}</td>
                      <td className="mono">{o.trading_symbol}</td>
                      <td>
                        {o.transaction} {o.is_exit ? "(EXIT)" : ""}
                      </td>
                      <td className="mono">{o.filled_qty}/{o.qty}</td>
                      <td className="mono">{fmt(o.avg_price)}</td>
                      <td>
                        <span className={`badge ${o.status}`}>{o.status}</span>
                      </td>
                      <td>
                        <div className="actions-row">
                          <button className="btn" onClick={() => act(() => api.cancelOrder(o.id), "Cancelled")}>
                            Cancel
                          </button>
                          <button className="btn" onClick={() => act(() => api.orderMarket(o.id), "To market")}>
                            Mkt
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                  {orders.length === 0 && (
                    <tr>
                      <td colSpan={8}>No orders yet.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === "positions" && (
        <div className="panel">
          <div className="panel-head">
            <h2>Positions</h2>
            <span className={`mono ${pnlClass(totalPnl)}`}>Σ {fmt(totalPnl)}</span>
          </div>
          <div className="panel-body">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Symbol</th>
                    <th>Side</th>
                    <th>Qty</th>
                    <th>Avg</th>
                    <th>LTP</th>
                    <th>PnL</th>
                    <th>Qty / %</th>
                    <th>Quick Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {positions.map((p) => (
                    <tr key={p.id || p.trading_symbol}>
                      <td className="mono">{p.trading_symbol}</td>
                      <td>
                        {p.transaction} {p.option_type}
                      </td>
                      <td className="mono">{p.qty}</td>
                      <td className="mono">{fmt(p.avg_price)}</td>
                      <td className="mono">{fmt(p.ltp)}</td>
                      <td className={`mono ${pnlClass(p.pnl)}`}>{fmt(p.pnl)}</td>
                      <td>
                        <input
                          style={{ width: 72 }}
                          placeholder="1 or 50%"
                          value={posDraft[p.trading_symbol]?.value || ""}
                          onChange={(e) =>
                            setPosDraft((d) => ({
                              ...d,
                              [p.trading_symbol]: { value: e.target.value },
                            }))
                          }
                        />
                      </td>
                      <td>
                        <div className="actions-row" style={{ flexWrap: "wrap", gap: 4 }}>
                          <button
                            className="btn btn-ghost"
                            style={{ padding: "4px 8px", fontSize: 12 }}
                            onClick={() => runPosAction(p, "part_exit", posDraft[p.trading_symbol]?.value || "1")}
                          >
                            Exit
                          </button>
                          <button
                            className="btn btn-ghost"
                            style={{ padding: "4px 8px", fontSize: 12 }}
                            onClick={() => runPosAction(p, "part_entry", posDraft[p.trading_symbol]?.value || "1")}
                          >
                            Add
                          </button>
                          <button
                            className="btn btn-ghost"
                            style={{ padding: "4px 8px", fontSize: 12 }}
                            onClick={() => runPosAction(p, "part_exit", "50%")}
                          >
                            Exit 50%
                          </button>
                          <button
                            className="btn btn-danger"
                            style={{ padding: "4px 8px", fontSize: 12 }}
                            onClick={() => runPosAction(p, "squareoff", "100%")}
                          >
                            SqOff
                          </button>
                          <button
                            className="btn"
                            style={{ padding: "4px 8px", fontSize: 12 }}
                            disabled={!broker?.is_live || connState !== "LIVE"}
                            title="Exit this expiry and open next expiry same strike"
                            onClick={() => runPosAction(p, "roll", posDraft[p.trading_symbol]?.value || "100%")}
                          >
                            Roll
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                  {positions.length === 0 && (
                    <tr>
                      <td colSpan={8}>No open positions.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === "strategies" && (
        <div className="panel">
          <div className="panel-head">
            <h2>Strategy Tags</h2>
          </div>
          <div className="panel-body">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Tag</th>
                    <th>Max Profit</th>
                    <th>Max Loss</th>
                    <th>PnL</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {tags.map((t) => (
                    <tr key={t.name}>
                      <td>{t.name}</td>
                      <td className="mono">{fmt(t.max_profit)}</td>
                      <td className="mono">{fmt(t.max_loss)}</td>
                      <td className={`mono ${pnlClass(t.pnl)}`}>{fmt(t.pnl)}</td>
                      <td>
                        <button
                          className="btn btn-danger"
                          onClick={() =>
                            act(() => api.strategySqOff(t.name), `Strategy ${t.name} squared off`)
                          }
                        >
                          Strategy SqOff
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === "chain" && <OptionChain underlyings={underlyings} />}
    </div>
  );
}

function OptionChain({ underlyings }) {
  const [symbol, setSymbol] = useState("NIFTY");
  const [expiry, setExpiry] = useState("");
  const [expiries, setExpiries] = useState([]);
  const [chain, setChain] = useState(null);

  useEffect(() => {
    api.expiries(symbol).then((ex) => {
      setExpiries(ex);
      setExpiry(ex[0]);
    });
  }, [symbol]);

  useEffect(() => {
    if (!expiry) return;
    const load = () => api.chain(symbol, expiry).then(setChain).catch(() => {});
    load();
    const id = setInterval(load, 1500);
    return () => clearInterval(id);
  }, [symbol, expiry]);

  const strikes = useMemo(() => {
    if (!chain) return [];
    const map = new Map();
    for (const row of chain.chain) {
      if (!map.has(row.strike)) map.set(row.strike, { strike: row.strike });
      map.get(row.strike)[row.type] = row;
    }
    return [...map.values()].sort((a, b) => a.strike - b.strike);
  }, [chain]);

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Option Chain</h2>
        <div className="actions-row">
          <select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
            {underlyings.map((u) => (
              <option key={u.symbol} value={u.symbol}>
                {u.symbol}
              </option>
            ))}
          </select>
          <select value={expiry} onChange={(e) => setExpiry(e.target.value)}>
            {expiries.map((e) => (
              <option key={e} value={e}>
                {e}
              </option>
            ))}
          </select>
          {chain && <span className="pill">Spot <strong>{fmt(chain.spot)}</strong></span>}
        </div>
      </div>
      <div className="panel-body">
        <div className="table-wrap" style={{ maxHeight: 520 }}>
          <table>
            <thead>
              <tr>
                <th>CE LTP</th>
                <th>CE Bid</th>
                <th>CE Ask</th>
                <th>Strike</th>
                <th>PE Bid</th>
                <th>PE Ask</th>
                <th>PE LTP</th>
              </tr>
            </thead>
            <tbody>
              {strikes.map((r) => (
                <tr key={r.strike}>
                  <td className="mono">{fmt(r.CE?.ltp)}</td>
                  <td className="mono">{fmt(r.CE?.bid)}</td>
                  <td className="mono">{fmt(r.CE?.ask)}</td>
                  <td className="mono" style={{ fontWeight: 700 }}>
                    {r.strike}
                  </td>
                  <td className="mono">{fmt(r.PE?.bid)}</td>
                  <td className="mono">{fmt(r.PE?.ask)}</td>
                  <td className="mono">{fmt(r.PE?.ltp)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}