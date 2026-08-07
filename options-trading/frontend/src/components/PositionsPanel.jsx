import React from "react";
import { PCT_CHIPS, SortTh, TableToolbar, useTableQuery } from "./TableTools";

/**
 * Stoxxo-style position adjustments: 25/50/75/100% exit chips + ATM roll.
 */
export default function PositionsPanel({
  positions,
  totalPnl,
  fmt,
  pnlClass,
  runPosAction,
  busy,
  brokerLive,
  connLive,
  posDraft,
  setPosDraft,
}) {
  const tq = useTableQuery(positions, {
    searchKeys: ["trading_symbol", "symbol", "transaction", "option_type", "account_id"],
    defaultSort: "trading_symbol",
    defaultDir: "asc",
  });

  const canTrade = !busy;

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Positions · Adjustments</h2>
        <span className={`mono ${pnlClass(totalPnl)}`}>Σ {fmt(totalPnl)}</span>
      </div>
      <div className="panel-body">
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
                <th style={{ minWidth: 380 }}>Position Adjustments</th>
              </tr>
            </thead>
            <tbody>
              {tq.rows.map((p) => {
                const absQty = Math.abs(Number(p.qty ?? p.net_qty ?? 0));
                const draft = posDraft[p.trading_symbol]?.value || "";
                return (
                  <tr key={p.id || p.trading_symbol}>
                    <td className="mono">{p.trading_symbol}</td>
                    <td>
                      <span className={`side ${p.transaction}`}>{p.transaction}</span>{" "}
                      {p.option_type}
                    </td>
                    <td className="mono">{p.qty ?? p.net_qty}</td>
                    <td className="mono">{fmt(p.avg_price)}</td>
                    <td className="mono">{fmt(p.ltp)}</td>
                    <td className={`mono ${pnlClass(p.pnl)}`}>{fmt(p.pnl)}</td>
                    <td>
                      <input
                        className="num-md"
                        style={{ width: 72 }}
                        placeholder="1 or 50%"
                        value={draft}
                        onChange={(e) =>
                          setPosDraft((d) => ({
                            ...d,
                            [p.trading_symbol]: { value: e.target.value },
                          }))
                        }
                      />
                    </td>
                    <td>
                      <div className="pos-adjust">
                        <div className="pct-row">
                          <span className="pct-label">Exit</span>
                          {PCT_CHIPS.map((pct) => (
                            <button
                              key={pct}
                              type="button"
                              className={`pct-chip ${pct === "100%" ? "danger" : ""}`}
                              disabled={!canTrade || absQty < 1}
                              title={`Exit ${pct} of position`}
                              onClick={() =>
                                runPosAction(
                                  p,
                                  pct === "100%" ? "squareoff" : "part_exit",
                                  pct
                                )
                              }
                            >
                              {pct}
                            </button>
                          ))}
                          <button
                            type="button"
                            className="pct-chip add"
                            disabled={!canTrade || absQty < 1}
                            title="Add same size (or draft qty/%)"
                            onClick={() => runPosAction(p, "part_entry", draft || "100%")}
                          >
                            +Add
                          </button>
                          <button
                            type="button"
                            className="pct-chip danger"
                            disabled={!canTrade || absQty < 1}
                            title="Square-off 100%"
                            onClick={() => runPosAction(p, "squareoff", "100%")}
                          >
                            SqOff
                          </button>
                        </div>
                        <div className="pct-row">
                          <span className="pct-label">Roll</span>
                          <button
                            type="button"
                            className="pct-chip roll"
                            disabled={!canTrade || absQty < 1 || !brokerLive || !connLive}
                            title="Move strike closer to ATM"
                            onClick={() =>
                              runPosAction(p, "roll", draft || "100%", {
                                roll_mode: "closer_atm",
                                steps: 1,
                              })
                            }
                          >
                            ← Closer ATM
                          </button>
                          <button
                            type="button"
                            className="pct-chip roll"
                            disabled={!canTrade || absQty < 1 || !brokerLive || !connLive}
                            title="Move strike farther from ATM"
                            onClick={() =>
                              runPosAction(p, "roll", draft || "100%", {
                                roll_mode: "farther_atm",
                                steps: 1,
                              })
                            }
                          >
                            Farther ATM →
                          </button>
                          <button
                            type="button"
                            className="pct-chip roll"
                            disabled={!canTrade || absQty < 1 || !brokerLive || !connLive}
                            title="Roll to next expiry same strike"
                            onClick={() =>
                              runPosAction(p, "roll", draft || "100%", {
                                roll_mode: "next_expiry",
                              })
                            }
                          >
                            Next Expiry
                          </button>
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
        <div className="hint" style={{ marginTop: 10 }}>
          Exit 25 / 50 / 75 / 100% · Add · SqOff · Roll closer/farther from ATM or next expiry.
          LIVE rolls require Feed LIVE.
        </div>
      </div>
    </div>
  );
}
