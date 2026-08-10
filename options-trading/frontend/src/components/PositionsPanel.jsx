import React, { useEffect, useState } from "react";
import { PCT_CHIPS, SortTh, TableToolbar, useTableQuery } from "./TableTools";

const ROLL_STEPS = [1, 2, 3, 4, 5];

/** Client-side roll preview from trading symbol + spot (snappy, no round-trip). */
export function previewRoll(p, { mode, steps, value, underlyings }) {
  const tsym = String(p.trading_symbol || "");
  const m = tsym
    .trim()
    .toUpperCase()
    .match(/^([A-Z0-9]+)\s+(\d{1,2}[A-Z]{3}\d{4})\s+(CE|PE)\s+(\d+(?:\.\d+)?)$/);
  const absQty = Math.abs(Number(p.qty ?? p.net_qty ?? 0));
  let qty = absQty;
  const v = String(value || "100%").trim();
  if (v.endsWith("%")) {
    const pct = Number(v.slice(0, -1) || 100);
    qty = pct >= 100 ? absQty : Math.max(1, Math.round((absQty * pct) / 100));
  } else if (v) {
    qty = Math.min(absQty, Math.max(1, Number(v) || 1));
  }

  const underlyingGuess = m ? m[1] : String(tsym).split(/\s+/)[0];
  const uMeta = (underlyings || []).find((x) => x.symbol === underlyingGuess);
  const lot = Math.max(1, Number(uMeta?.lot_size || p.lot_size || 1));
  qty = Math.floor(qty / lot) * lot;
  if (qty <= 0 && absQty >= lot) qty = lot;
  qty = Math.min(qty, Math.floor(absQty / lot) * lot || absQty);

  if (!m) {
    return {
      ok: false,
      summary: `Cannot parse ${tsym}`,
      qty,
      lot_size: lot,
    };
  }
  const [, underlying, expS, opt, strikeS] = m;
  const curStrike = Number(strikeS);
  const u = (underlyings || []).find((x) => x.symbol === underlying);
  const step = Number(u?.strike_step || (underlying.includes("SENSEX") ? 100 : 50));
  const spot = Number(u?.spot || 0);
  const atm = spot ? Math.round(spot / step) * step : curStrike;
  let toStrike = curStrike;
  const n = Math.max(1, Math.min(5, Number(steps) || 1));

  if (spot) {
    if (Math.abs(curStrike - atm) < step * 0.25) {
      const delta = mode === "closer_atm" ? 0 : n * step;
      toStrike = opt === "CE" ? atm + delta : atm - delta;
    } else if (curStrike > atm) {
      toStrike = mode === "closer_atm" ? curStrike - n * step : curStrike + n * step;
    } else {
      toStrike = mode === "closer_atm" ? curStrike + n * step : curStrike - n * step;
    }
    toStrike = Math.round(toStrike / step) * step;
    if (toStrike === curStrike && mode === "closer_atm") toStrike = atm;
  }

  const label =
    mode === "closer_atm"
      ? `Closer ATM (${opt})`
      : `Farther ATM (${opt})`;
  const toSym = `${underlying} ${expS} ${opt} ${toStrike}`;
  return {
    ok: true,
    from_strike: curStrike,
    to_strike: toStrike,
    from_symbol: tsym,
    to_symbol: toSym,
    qty,
    atm,
    spot,
    steps: n,
    option_type: opt,
    roll_mode: mode,
    summary: `${qty} qty · ${curStrike} → ${toStrike} · ${label} ×${n}`,
  };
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

  const tq = useTableQuery(positions, {
    searchKeys: ["trading_symbol", "symbol", "transaction", "option_type", "account_id"],
    defaultSort: "trading_symbol",
    defaultDir: "asc",
  });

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
    const plan = previewRoll(p, { mode, steps: rollSteps, value, underlyings });
    setPreview({ ...plan, trading_symbol: p.trading_symbol, mode });
  };

  const punchRoll = (p, mode) => {
    const value = posDraft[p.trading_symbol]?.value || masterPct;
    const plan = previewRoll(p, { mode, steps: rollSteps, value, underlyings });
    setPreview({ ...plan, trading_symbol: p.trading_symbol, mode });
    fire(p, "roll", value, { roll_mode: mode, steps: rollSteps });
  };

  const rollLive = brokerLive && connLive;

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Positions · Adjustments</h2>
        <span className={`mono tabular ${pnlClass(totalPnl)}`}>Σ {fmt(totalPnl)}</span>
      </div>
      <div className="panel-body">
        <div className="master-bar">
          <span className="pct-label">Master %</span>
          {PCT_CHIPS.map((pct) => (
            <button
              key={pct}
              type="button"
              className={`pct-chip ${masterPct === pct ? "active" : ""} ${pct === "100%" ? "danger" : ""}`}
              onClick={() => setMasterPct(pct)}
              title={`Default qty % for Buy / Sell / Roll = ${pct}`}
            >
              {pct}
            </button>
          ))}
          <span className="pct-label" style={{ marginLeft: 12 }}>
            Roll Steps
          </span>
          {ROLL_STEPS.map((n) => (
            <button
              key={n}
              type="button"
              className={`pct-chip roll ${rollSteps === n ? "active" : ""}`}
              onClick={() => setRollSteps(n)}
              title={`${n} strike step${n > 1 ? "s" : ""} closer/farther from ATM`}
            >
              {n}
            </button>
          ))}
          <span className="hint-inline">
            Buy/Sell = absolute side · Roll = Closer / Farther ATM · no confirm · failures toast only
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

        <TableToolbar
          q={tq.q}
          setQ={tq.setQ}
          placeholder="Filter symbol / side / account…"
          shown={tq.rows.length}
          total={tq.total}
        />
        <div className="table-wrap">
          <table className="dense-table">
            <thead>
              <tr>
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
              {tq.rows.map((p) => {
                const absQty = Math.abs(Number(p.qty ?? p.net_qty ?? 0));
                const draft = posDraft[p.trading_symbol]?.value || masterPct;
                const rowKey = p.exchange_instrument_id
                  ? `${p.exchange}:${p.exchange_instrument_id}:${p.product}`
                  : p.id || p.trading_symbol;
                const can = absQty >= 1;
                const closer = previewRoll(p, {
                  mode: "closer_atm",
                  steps: rollSteps,
                  value: draft,
                  underlyings,
                });
                const farther = previewRoll(p, {
                  mode: "farther_atm",
                  steps: rollSteps,
                  value: draft,
                  underlyings,
                });
                return (
                  <tr key={rowKey}>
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
                            title={
                              closer.ok
                                ? `Closer ATM: ${closer.from_strike} → ${closer.to_strike} · qty ${closer.qty}`
                                : "Closer to ATM"
                            }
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
                            title={
                              farther.ok
                                ? `Farther ATM: ${farther.from_strike} → ${farther.to_strike} · qty ${farther.qty}`
                                : "Farther from ATM"
                            }
                            onMouseEnter={() => showPreview(p, "farther_atm")}
                            onClick={() => punchRoll(p, "farther_atm")}
                          >
                            Farther ATM
                          </button>
                          {(closer.ok || farther.ok) && (
                            <span className="roll-hint mono">
                              {closer.ok && (
                                <>
                                  C {closer.from_strike}→{closer.to_strike}
                                </>
                              )}
                              {closer.ok && farther.ok && " · "}
                              {farther.ok && (
                                <>
                                  F {farther.from_strike}→{farther.to_strike}
                                </>
                              )}
                              {" · "}qty {closer.qty || farther.qty}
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
                  <td colSpan={8}>No open positions.</td>
                </tr>
              )}
              {tq.total > 0 && tq.rows.length === 0 && (
                <tr>
                  <td colSpan={8}>No rows match filter.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
