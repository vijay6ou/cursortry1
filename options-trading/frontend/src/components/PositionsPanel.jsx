import React, { useEffect, useMemo, useState } from "react";
import { PCT_CHIPS, SortTh, TableToolbar, useTableQuery } from "./TableTools";
import HelpTip from "./HelpTip";
import { api } from "../api/client";

const ROLL_STEPS = [1, 2, 3, 4, 5];

/** Normalize backend dry_run roll plan for the preview strip. */
export function summarizeRollPlan(plan, { mode, trading_symbol } = {}) {
  if (!plan) {
    return { ok: false, summary: "No plan", trading_symbol, mode };
  }
  if (plan.ok === false) {
    return {
      ok: false,
      summary: plan.detail || plan.message || plan.error || "Roll preview failed",
      trading_symbol,
      mode,
      ...plan,
    };
  }
  const fromStrike = plan.from_strike ?? plan.plan?.from_strike ?? plan.strike;
  const toStrike = plan.to_strike ?? plan.plan?.to_strike ?? plan.rolled_strike;
  const toSym = plan.to_symbol || plan.rolled_to || plan.plan?.to_symbol;
  const qty = plan.qty ?? plan.plan?.qty;
  const label = mode === "closer_atm" ? "Closer ATM" : "Farther ATM";
  return {
    ok: true,
    trading_symbol,
    mode,
    from_strike: fromStrike,
    to_strike: toStrike,
    to_symbol: toSym,
    qty,
    summary:
      plan.summary ||
      `${qty ?? "?"} qty · ${fromStrike ?? "?"} → ${toStrike ?? "?"} · ${label}`,
    ...plan,
  };
}

async function fetchRollPreview(p, { mode, steps, value }) {
  const body = {
    action: "roll",
    dry_run: true,
    trading_symbol: p.trading_symbol,
    portfolio_id: p.portfolio_id,
    leg_id: p.leg_id || null,
    value: value || "100%",
    exchange: p.exchange,
    exchange_instrument_id: p.exchange_instrument_id,
    transaction: p.transaction,
    product: p.product,
    option_type: p.option_type,
    strike: p.strike,
    expiry: p.expiry,
    roll_mode: mode || "closer_atm",
    steps: steps || 1,
  };
  return api.positionAction(body);
}

/**
 * Absolute Buy / Sell (% of open qty) + Closer/Farther ATM roll (1–5 steps).
 * Clicks are fire-and-forget — parent must not block the UI.
 */
export default function PositionsPanel({
  positions,
  totalPnl,
  fmt,
  pnlClass,
  runPosAction,
  busy: _busyIgnored,
  brokerLive,
  connLive,
  posDraft,
  setPosDraft,
  underlyings = [],
}) {
  const [masterPct, setMasterPct] = useState("50%");
  const [rollSteps, setRollSteps] = useState(1);
  const [preview, setPreview] = useState(null);
  const [pending, setPending] = useState(() => new Set());
  const [sideF, setSideF] = useState("ALL");
  const [typeF, setTypeF] = useState("ALL");
  const [symF, setSymF] = useState("ALL");
  const [checked, setChecked] = useState(() => new Set());

  const tq = useTableQuery(positions, {
    searchKeys: ["trading_symbol", "symbol", "transaction", "option_type", "account_id"],
    defaultSort: "trading_symbol",
    defaultDir: "asc",
  });

  const rowKeyOf = (p) =>
    p.exchange_instrument_id
      ? `${p.exchange}:${p.exchange_instrument_id}:${p.product}`
      : p.id || p.trading_symbol;

  const symbols = useMemo(
    () =>
      [...new Set(positions.map((p) => String(p.trading_symbol || "").split(/\s+/)[0]))]
        .filter(Boolean)
        .sort(),
    [positions]
  );

  const rows = useMemo(
    () =>
      tq.rows.filter(
        (p) =>
          (sideF === "ALL" || p.transaction === sideF) &&
          (typeF === "ALL" || p.option_type === typeF) &&
          (symF === "ALL" ||
            String(p.trading_symbol || "").split(/\s+/)[0] === symF)
      ),
    [tq.rows, sideF, typeF, symF]
  );

  // Drop stale checked keys when positions change
  useEffect(() => {
    setChecked((prev) => {
      const alive = new Set(positions.map(rowKeyOf));
      const next = new Set([...prev].filter((k) => alive.has(k)));
      return next.size === prev.size ? prev : next;
    });
  }, [positions]);

  const toggleCheck = (key) =>
    setChecked((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  const visibleKeys = rows.map(rowKeyOf);
  const allVisibleChecked =
    visibleKeys.length > 0 && visibleKeys.every((k) => checked.has(k));
  const toggleAll = () =>
    setChecked((prev) => {
      const next = new Set(prev);
      if (allVisibleChecked) visibleKeys.forEach((k) => next.delete(k));
      else visibleKeys.forEach((k) => next.add(k));
      return next;
    });

  const selectedRows = rows.filter((p) => checked.has(rowKeyOf(p)));

  useEffect(() => {
    setPosDraft((d) => {
      const next = { ...d };
      let changed = false;
      const keys = new Set(positions.map((p) => p.trading_symbol));
      for (const key of keys) {
        if (!next[key]) {
          next[key] = { value: masterPct, fromMaster: true };
          changed = true;
        } else if (next[key].fromMaster && next[key].value !== masterPct) {
          next[key] = { value: masterPct, fromMaster: true };
          changed = true;
        }
      }
      return changed ? next : d;
    });
  }, [masterPct, positions, setPosDraft]);

  const markPending = (key, on) => {
    setPending((prev) => {
      const next = new Set(prev);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });
  };

  const fire = (p, action, value, extra = {}) => {
    const key = `${p.trading_symbol}:${action}:${value}:${extra.roll_mode || ""}`;
    markPending(key, true);
    Promise.resolve(runPosAction(p, action, value, extra)).finally(() =>
      markPending(key, false)
    );
  };

  const showPreview = (p, mode) => {
    const value = posDraft[p.trading_symbol]?.value || masterPct;
    setPreview({
      ok: true,
      summary: "Loading broker roll plan…",
      trading_symbol: p.trading_symbol,
      mode,
    });
    fetchRollPreview(p, { mode, steps: rollSteps, value })
      .then((plan) =>
        setPreview(summarizeRollPlan(plan, { mode, trading_symbol: p.trading_symbol }))
      )
      .catch((e) =>
        setPreview({
          ok: false,
          summary: String(e?.message || e || "Roll preview failed"),
          trading_symbol: p.trading_symbol,
          mode,
        })
      );
  };

  const punchRoll = async (p, mode) => {
    const value = posDraft[p.trading_symbol]?.value || masterPct;
    const label = mode === "closer_atm" ? "Closer ATM" : "Farther ATM";
    let planSummary = "…";
    try {
      const plan = await fetchRollPreview(p, { mode, steps: rollSteps, value });
      const summarized = summarizeRollPlan(plan, {
        mode,
        trading_symbol: p.trading_symbol,
      });
      setPreview(summarized);
      if (!summarized.ok) {
        window.alert(`Roll preview failed: ${summarized.summary}`);
        return;
      }
      planSummary = summarized.summary;
    } catch (e) {
      window.alert(`Roll preview failed: ${e?.message || e}`);
      return;
    }
    if (
      !window.confirm(
        `Punch ROLL ${label} on ${p.trading_symbol} for ${value}?\n\n${planSummary}\n\nThis uses the same broker plan as the preview.`
      )
    ) {
      return;
    }
    fire(p, "roll", value, { roll_mode: mode, steps: rollSteps });
  };

  const rollLive = brokerLive && connLive;

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>
          Positions · Adjustments{" "}
          <HelpTip
            title="Positions adjustments"
            how="Trade open broker/SIM positions directly. Buy/Sell use Master % of open qty. Bulk Exit uses part_exit. Roll shows a preview then asks confirm before punching (LIVE only). Failures toast + full detail in Activity."
          />
        </h2>
        <span className={`mono tabular ${pnlClass(totalPnl)}`}>Σ {fmt(totalPnl)}</span>
      </div>
      <div className="panel-body">
        <div className="master-bar">
          <HelpTip
            title="Master %"
            how="Default quantity slice for Buy / Sell / Roll on every row. 100% = full open qty. Change here once — all row chips inherit it."
          >
            <span className="pct-label">Master %</span>
          </HelpTip>
          {PCT_CHIPS.map((pct) => (
            <button
              key={pct}
              type="button"
              className={`pct-chip ${masterPct === pct ? "active" : ""} ${pct === "100%" ? "danger" : ""}`}
              onClick={() => setMasterPct(pct)}
            >
              {pct}
            </button>
          ))}
          <HelpTip
            title="Roll Steps"
            how="How many strike steps to move when rolling Closer ATM or Farther ATM (1–5). Preview shows before you punch."
          >
            <span className="pct-label" style={{ marginLeft: 12 }}>
              Roll Steps
            </span>
          </HelpTip>
          {ROLL_STEPS.map((n) => (
            <button
              key={n}
              type="button"
              className={`pct-chip roll ${rollSteps === n ? "active" : ""}`}
              onClick={() => setRollSteps(n)}
            >
              {n}
            </button>
          ))}
          <span className="hint-inline">
            Buy/Sell = absolute side · Roll = Closer / Farther ATM · failures → Activity with reason
          </span>
        </div>

        {preview && (
          <div className="roll-preview">
            <strong>Roll</strong>
            <span className="mono">
              {preview.ok
                ? `${preview.qty} qty · ${preview.from_strike} → ${preview.to_strike} · ${preview.to_symbol}`
                : preview.summary}
            </span>
            <button type="button" className="btn btn-ghost" onClick={() => setPreview(null)}>
              Dismiss
            </button>
          </div>
        )}

        <div className="filter-bar">
          <span className="pct-label">Side</span>
          {["ALL", "BUY", "SELL"].map((s) => (
            <button
              key={`sf-${s}`}
              type="button"
              className={`pct-chip ${sideF === s ? "active" : ""}`}
              onClick={() => setSideF(s)}
            >
              {s}
            </button>
          ))}
          <span className="pct-label">Type</span>
          {["ALL", "CE", "PE"].map((t) => (
            <button
              key={`tf-${t}`}
              type="button"
              className={`pct-chip ${typeF === t ? "active" : ""}`}
              onClick={() => setTypeF(t)}
            >
              {t}
            </button>
          ))}
          <span className="pct-label">Symbol</span>
          {["ALL", ...symbols].map((s) => (
            <button
              key={`yf-${s}`}
              type="button"
              className={`pct-chip ${symF === s ? "active" : ""}`}
              onClick={() => setSymF(s)}
            >
              {s}
            </button>
          ))}
        </div>

        {selectedRows.length > 0 && (
          <div className="bulk-bar">
            <strong>{selectedRows.length} selected</strong>
            <span className="pct-label">Buy</span>
            {PCT_CHIPS.map((pct) => (
              <button
                key={`bb-${pct}`}
                type="button"
                className="pct-chip add"
                onClick={() => selectedRows.forEach((p) => fire(p, "buy", pct))}
              >
                {pct}
              </button>
            ))}
            <span className="pct-label">Sell</span>
            {PCT_CHIPS.map((pct) => (
              <button
                key={`bs-${pct}`}
                type="button"
                className="pct-chip danger"
                onClick={() => selectedRows.forEach((p) => fire(p, "sell", pct))}
              >
                {pct}
              </button>
            ))}
            <span className="pct-label">Exit</span>
            {PCT_CHIPS.map((pct) => (
              <button
                key={`be-${pct}`}
                type="button"
                className="pct-chip danger"
                title="Exit % of open qty (reduces the position)"
                onClick={() => selectedRows.forEach((p) => fire(p, "part_exit", pct))}
              >
                {pct}
              </button>
            ))}
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => setChecked(new Set())}
            >
              Clear
            </button>
          </div>
        )}

        <TableToolbar
          q={tq.q}
          setQ={tq.setQ}
          placeholder="Filter symbol / side / account…"
          shown={rows.length}
          total={tq.total}
        />
        <div className="table-wrap">
          <table className="dense-table">
            <thead>
              <tr>
                <th style={{ width: 30 }}>
                  <input
                    type="checkbox"
                    checked={allVisibleChecked}
                    onChange={toggleAll}
                    title="Select all visible"
                  />
                </th>
                <SortTh
                  label="Trading Symbol"
                  colKey="trading_symbol"
                  sortKey={tq.sortKey}
                  sortDir={tq.sortDir}
                  onSort={tq.toggleSort}
                />
                <SortTh
                  label="Side"
                  colKey="transaction"
                  sortKey={tq.sortKey}
                  sortDir={tq.sortDir}
                  onSort={tq.toggleSort}
                />
                <SortTh
                  label="Qty"
                  colKey="qty"
                  sortKey={tq.sortKey}
                  sortDir={tq.sortDir}
                  onSort={tq.toggleSort}
                />
                <SortTh
                  label="Avg"
                  colKey="avg_price"
                  sortKey={tq.sortKey}
                  sortDir={tq.sortDir}
                  onSort={tq.toggleSort}
                />
                <SortTh
                  label="LTP"
                  colKey="ltp"
                  sortKey={tq.sortKey}
                  sortDir={tq.sortDir}
                  onSort={tq.toggleSort}
                />
                <SortTh
                  label="PnL"
                  colKey="pnl"
                  sortKey={tq.sortKey}
                  sortDir={tq.sortDir}
                  onSort={tq.toggleSort}
                />
                <th>Qty / %</th>
                <th style={{ minWidth: 480 }}>Buy · Sell · Roll</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => {
                const absQty = Math.abs(Number(p.qty ?? p.net_qty ?? 0));
                const draft = posDraft[p.trading_symbol]?.value || masterPct;
                const rowKey = rowKeyOf(p);
                const can = absQty >= 1;
                const rowPreview =
                  preview?.trading_symbol === p.trading_symbol ? preview : null;
                return (
                  <tr key={rowKey} className={checked.has(rowKey) ? "row-checked" : ""}>
                    <td>
                      <input
                        type="checkbox"
                        checked={checked.has(rowKey)}
                        onChange={() => toggleCheck(rowKey)}
                      />
                    </td>
                    <td className="mono">{p.trading_symbol}</td>
                    <td>
                      <span className={`side ${p.transaction}`}>{p.transaction}</span>{" "}
                      {p.option_type}
                    </td>
                    <td className="mono tabular">{p.qty ?? p.net_qty}</td>
                    <td className="mono tabular">{fmt(p.avg_price)}</td>
                    <td className="mono tabular">{fmt(p.ltp)}</td>
                    <td className={`mono tabular ${pnlClass(p.pnl)}`}>{fmt(p.pnl)}</td>
                    <td>
                      <input
                        className="num-md"
                        style={{ width: 72 }}
                        placeholder={masterPct}
                        value={draft}
                        onChange={(e) =>
                          setPosDraft((d) => ({
                            ...d,
                            [p.trading_symbol]: { value: e.target.value, fromMaster: false },
                          }))
                        }
                      />
                    </td>
                    <td>
                      <div className="pos-adjust">
                        <div className="pct-row">
                          <span className="pct-label buy-label">Buy</span>
                          {PCT_CHIPS.map((pct) => {
                            const key = `${p.trading_symbol}:buy:${pct}:`;
                            return (
                              <button
                                key={`b-${pct}`}
                                type="button"
                                className={`pct-chip add ${draft === pct ? "active" : ""} ${
                                  pending.has(key) ? "pending" : ""
                                }`}
                                disabled={!can}
                                title={`BUY ${pct} of open qty`}
                                onClick={() => fire(p, "buy", pct)}
                              >
                                {pct}
                              </button>
                            );
                          })}
                        </div>
                        <div className="pct-row">
                          <span className="pct-label sell-label">Sell</span>
                          {PCT_CHIPS.map((pct) => {
                            const key = `${p.trading_symbol}:sell:${pct}:`;
                            return (
                              <button
                                key={`s-${pct}`}
                                type="button"
                                className={`pct-chip danger ${draft === pct ? "active" : ""} ${
                                  pending.has(key) ? "pending" : ""
                                }`}
                                disabled={!can}
                                title={`SELL ${pct} of open qty`}
                                onClick={() => fire(p, "sell", pct)}
                              >
                                {pct}
                              </button>
                            );
                          })}
                        </div>
                        <div className="pct-row">
                          <span className="pct-label">Roll×{rollSteps}</span>
                          <button
                            type="button"
                            className={`pct-chip roll ${
                              pending.has(`${p.trading_symbol}:roll:${draft}:closer_atm`)
                                ? "pending"
                                : ""
                            }`}
                            disabled={!can || !rollLive}
                            title="Hover for broker roll plan (same math as punch)"
                            onMouseEnter={() => showPreview(p, "closer_atm")}
                            onClick={() => punchRoll(p, "closer_atm")}
                          >
                            Closer ATM
                          </button>
                          <button
                            type="button"
                            className={`pct-chip roll ${
                              pending.has(`${p.trading_symbol}:roll:${draft}:farther_atm`)
                                ? "pending"
                                : ""
                            }`}
                            disabled={!can || !rollLive}
                            title="Hover for broker roll plan (same math as punch)"
                            onMouseEnter={() => showPreview(p, "farther_atm")}
                            onClick={() => punchRoll(p, "farther_atm")}
                          >
                            Farther ATM
                          </button>
                          {rowPreview?.ok && (
                            <span className="roll-hint mono" title={rowPreview.summary}>
                              {rowPreview.from_strike}→{rowPreview.to_strike}
                              {rowPreview.qty != null ? ` · qty ${rowPreview.qty}` : ""}
                            </span>
                          )}
                        </div>
                      </div>
                    </td>
                  </tr>
                );
              })}
              {tq.total === 0 && (
                <tr>
                  <td colSpan={9}>No open positions.</td>
                </tr>
              )}
              {tq.total > 0 && rows.length === 0 && (
                <tr>
                  <td colSpan={9}>No rows match filter.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
