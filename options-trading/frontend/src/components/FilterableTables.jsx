import React, { useEffect, useMemo, useState } from "react";
import { SortTh, TableToolbar, useTableQuery } from "./TableTools";
import StrategyTagEditor, { STRATEGY_DEFAULTS_TEMPLATE } from "./StrategyTagEditor";
import RunningAdjust from "./RunningAdjust";

const PAGE_SIZE = 25;

export function PortfoliosPanel({
  portfolios,
  underlyings = [],
  fmt,
  pnlClass,
  act,
  executePortfolio,
  isLive = false,
  connLive = false,
  busy = false,
  dirtyPortfolioId = null,
  loadPortfolio,
  refresh,
  api,
}) {
  const [cloneFor, setCloneFor] = useState(null); // portfolio id
  const [cloneSymbol, setCloneSymbol] = useState("NIFTY");
  const [cloneName, setCloneName] = useState("");
  const [adjustFor, setAdjustFor] = useState(null); // portfolio id — inline adjust row

  const flat = useMemo(
    () =>
      portfolios.map((p) => ({
        ...p,
        _name: p.config?.name,
        _symbol: p.config?.symbol,
        _exchange: p.config?.exchange,
        _tag: p.config?.strategy_tag,
        _id: p.config?.id,
      })),
    [portfolios]
  );
  const tq = useTableQuery(flat, {
    searchKeys: ["_name", "_symbol", "_exchange", "status", "_tag"],
    defaultSort: "_name",
    defaultDir: "asc",
  });

  const openClone = (p) => {
    setCloneFor(p._id);
    setCloneSymbol(p._symbol || "NIFTY");
    setCloneName(`${p._name} (clone)`);
  };

  const doClone = () => {
    if (!cloneFor) return;
    act(
      () =>
        api.clonePortfolio(cloneFor, {
          symbol: cloneSymbol,
          name: cloneName || undefined,
          apply_group_defaults: true,
        }),
      `Cloned → ${cloneSymbol}`,
      {
        kind: "portfolio",
        details: {
          action: "clone",
          portfolio_id: cloneFor,
          symbol: cloneSymbol,
          name: cloneName || undefined,
        },
      }
    );
    setCloneFor(null);
  };

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Portfolios</h2>
        <button className="btn" onClick={refresh}>
          Refresh
        </button>
      </div>
      <div className="panel-body">
        <p className="muted" style={{ margin: "0 0 8px" }}>
          Saved to disk — survive API restarts. Use <strong>Adj</strong> for Running Adjust
          (add/exit qty, add/delete legs) or <strong>Re↗</strong> to re-execute.
        </p>
        <TableToolbar
          q={tq.q}
          setQ={tq.setQ}
          placeholder="Filter name / symbol / tag / status…"
          shown={tq.rows.length}
          total={tq.total}
        />
        {cloneFor && (
          <div className="clone-bar">
            <span className="pct-label">Clone to</span>
            <select value={cloneSymbol} onChange={(e) => setCloneSymbol(e.target.value)}>
              {(underlyings.length
                ? underlyings
                : [{ symbol: "NIFTY" }, { symbol: "BANKNIFTY" }, { symbol: "SENSEX" }]
              ).map((u) => (
                <option key={u.symbol} value={u.symbol}>
                  {u.symbol}
                </option>
              ))}
            </select>
            <input
              value={cloneName}
              onChange={(e) => setCloneName(e.target.value)}
              placeholder="New name"
              style={{ minWidth: 180 }}
            />
            <button type="button" className="btn btn-primary" onClick={doClone}>
              Create Clone
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => setCloneFor(null)}>
              Cancel
            </button>
          </div>
        )}
        <div className="table-wrap">
          <table className="dense-table">
            <thead>
              <tr>
                <SortTh label="Name" colKey="_name" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Symbol" colKey="_symbol" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Exch" colKey="_exchange" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Status" colKey="status" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Value/Lot" colKey="value_per_lot" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="PnL" colKey="pnl" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Delta" colKey="delta" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Tag" colKey="_tag" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {tq.rows.map((p) => (
                <React.Fragment key={p._id}>
                <tr>
                  <td>
                    <button className="btn btn-ghost" onClick={() => loadPortfolio(p)}>
                      {p._name}
                    </button>
                  </td>
                  <td>{p._symbol}</td>
                  <td>
                    <span className={`badge ${p._exchange}`}>{p._exchange}</span>
                  </td>
                  <td>
                    <span className={`badge ${p.status}`}>{p.status}</span>
                  </td>
                  <td className="mono tabular">{fmt(p.value_per_lot)}</td>
                  <td className={`mono tabular ${pnlClass(p.pnl)}`}>{fmt(p.pnl)}</td>
                  <td className="mono tabular">{fmt(p.delta, 3)}</td>
                  <td>{p._tag}</td>
                  <td>
                    <div className="actions-row">
                      <button
                        className="btn"
                        title={
                          dirtyPortfolioId === p._id
                            ? "Save or discard the open Builder draft before executing this portfolio"
                            : isLive && !connLive
                            ? "LIVE execution blocked until the market feed is healthy"
                            : isLive
                              ? "Execute LIVE"
                              : "Execute"
                        }
                        disabled={
                          dirtyPortfolioId === p._id || (isLive && !connLive)
                        }
                        onClick={() => {
                          if (executePortfolio) {
                            executePortfolio(p._id, p._name);
                            return;
                          }
                          act(
                            () =>
                              isLive
                                ? api.executeLive(p._id)
                                : api.execute(p._id),
                            isLive ? `LIVE · ${p._name}` : `Executed · ${p._name}`,
                            {
                              kind: "execute",
                              details: {
                                portfolio_id: p._id,
                                portfolio_name: p._name,
                                symbol: p._symbol,
                                live: !!isLive,
                              },
                            }
                          );
                        }}
                      >
                        ▶
                      </button>
                      <button
                        className="btn"
                        title={
                          dirtyPortfolioId === p._id
                            ? "Save or discard the open Builder draft before re-executing this portfolio"
                            : isLive && !connLive
                            ? "LIVE re-execution blocked until the market feed is healthy"
                            : "Re-execute: clones this portfolio and punches the copy — current book untouched"
                        }
                        disabled={
                          dirtyPortfolioId === p._id || (isLive && !connLive)
                        }
                        onClick={() =>
                          act(
                            () => api.reexecute(p._id),
                            `Re-exec (fresh copy) · ${p._name}`,
                            {
                              kind: "execute",
                              details: {
                                portfolio_id: p._id,
                                portfolio_name: p._name,
                                symbol: p._symbol,
                                action: "reexecute",
                              },
                            }
                          )
                        }
                      >
                        Re↗
                      </button>
                      <button
                        className={`btn ${adjustFor === p._id ? "btn-primary" : ""}`}
                        title="Adjust here — legs, add/exit qty, add/delete legs"
                        onClick={() =>
                          setAdjustFor((cur) => (cur === p._id ? null : p._id))
                        }
                      >
                        {adjustFor === p._id ? "Close" : "Adjust"}
                      </button>
                      <button
                        className="btn"
                        title="Clone to another index/script"
                        onClick={() => openClone(p)}
                      >
                        Clone
                      </button>
                      <button
                        className="btn btn-danger"
                        onClick={() => {
                          if (!window.confirm(`Square off "${p._name}"?`)) return;
                          act(() => api.squareOff(p._id), "SqOff", {
                            kind: "sqoff",
                            details: {
                              portfolio_id: p._id,
                              portfolio_name: p._name,
                              symbol: p._symbol,
                              action: "squareoff",
                            },
                          });
                        }}
                      >
                        SqOff
                      </button>
                      <button
                        className="btn btn-ghost"
                        onClick={() =>
                          act(() => api.deletePortfolio(p._id), "Deleted", {
                            kind: "portfolio",
                            details: {
                              portfolio_id: p._id,
                              portfolio_name: p._name,
                              symbol: p._symbol,
                              action: "delete",
                            },
                          })
                        }
                      >
                        Del
                      </button>
                    </div>
                  </td>
                </tr>
                {adjustFor === p._id && (
                  <tr className="adjust-row">
                    <td colSpan={9}>
                      <RunningAdjust
                        selected={p}
                        selectedId={p._id}
                        busy={busy}
                        isLive={isLive}
                        fmt={fmt}
                        pnlClass={pnlClass}
                        act={act}
                        api={api}
                      />
                    </td>
                  </tr>
                )}
                </React.Fragment>
              ))}
              {tq.total === 0 && (
                <tr>
                  <td colSpan={9}>No portfolios yet — build one in Portfolio Builder.</td>
                </tr>
              )}
              {tq.total > 0 && tq.rows.length === 0 && (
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

export function OrdersPanel({ orders, fmt, act, api }) {
  const [page, setPage] = useState(0);
  const flat = useMemo(
    () =>
      orders.map((o) => ({
        ...o,
        _time: o.placed_at ? new Date(o.placed_at).getTime() : 0,
      })),
    [orders]
  );
  const tq = useTableQuery(flat, {
    searchKeys: ["portfolio_name", "trading_symbol", "transaction", "status"],
    defaultSort: "_time",
    defaultDir: "desc",
  });

  useEffect(() => {
    setPage(0);
  }, [tq.q, tq.sortKey, tq.sortDir, orders.length]);

  const pageCount = Math.max(1, Math.ceil(tq.rows.length / PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const pageRows = tq.rows.slice(safePage * PAGE_SIZE, safePage * PAGE_SIZE + PAGE_SIZE);

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Order Book</h2>
        <span className="muted mono">
          newest first · {PAGE_SIZE}/page
        </span>
      </div>
      <div className="panel-body">
        <TableToolbar
          q={tq.q}
          setQ={tq.setQ}
          placeholder="Filter portfolio / symbol / status…"
          shown={pageRows.length}
          total={tq.total}
        />
        <div className="table-wrap">
          <table className="dense-table">
            <thead>
              <tr>
                <SortTh label="Time" colKey="_time" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Portfolio" colKey="portfolio_name" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Symbol" colKey="trading_symbol" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Side" colKey="transaction" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <th>Qty</th>
                <SortTh label="Price" colKey="avg_price" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Status" colKey="status" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {pageRows.map((o) => (
                <tr key={o.id}>
                  <td className="mono tabular">
                    {o.placed_at ? new Date(o.placed_at).toLocaleTimeString() : "—"}
                  </td>
                  <td>{o.portfolio_name}</td>
                  <td className="mono">{o.trading_symbol}</td>
                  <td>
                    {o.transaction} {o.is_exit ? "(EXIT)" : ""}
                  </td>
                  <td className="mono tabular">
                    {o.filled_qty}/{o.qty}
                  </td>
                  <td className="mono tabular">{fmt(o.avg_price)}</td>
                  <td>
                    <span className={`badge ${o.status}`}>{o.status}</span>
                  </td>
                  <td>
                    <div className="actions-row">
                      <button
                        className="btn"
                        disabled={
                          !["OPEN", "PENDING", "TRIGGER_PENDING", "PARTIALLYFILLED", "PARTIAL"].includes(
                            String(o.status || "").toUpperCase()
                          )
                        }
                        title={
                          ["OPEN", "PENDING", "TRIGGER_PENDING", "PARTIALLYFILLED", "PARTIAL"].includes(
                            String(o.status || "").toUpperCase()
                          )
                            ? "Cancel working order"
                            : `Cancel unavailable for status ${o.status}`
                        }
                        onClick={() => {
                          if (!window.confirm(`Cancel order ${o.trading_symbol}?`)) return;
                          act(() => api.cancelOrder(o.id), "Cancelled", {
                            kind: "order",
                            details: {
                              action: "cancel",
                              order_id: o.id,
                              trading_symbol: o.trading_symbol,
                              transaction: o.transaction,
                              qty: o.qty,
                              filled_qty: o.filled_qty,
                              status: o.status,
                              avg_price: o.avg_price,
                              portfolio_name: o.portfolio_name,
                              portfolio_id: o.portfolio_id,
                            },
                          });
                        }}
                      >
                        Cancel
                      </button>
                      <button
                        className="btn"
                        disabled={
                          !["OPEN", "PENDING", "TRIGGER_PENDING", "PARTIALLYFILLED", "PARTIAL"].includes(
                            String(o.status || "").toUpperCase()
                          )
                        }
                        title={
                          ["OPEN", "PENDING", "TRIGGER_PENDING", "PARTIALLYFILLED", "PARTIAL"].includes(
                            String(o.status || "").toUpperCase()
                          )
                            ? "Convert to market"
                            : `To-market unavailable for status ${o.status}`
                        }
                        onClick={() => {
                          if (!window.confirm(`Convert ${o.trading_symbol} to market?`)) return;
                          act(() => api.orderMarket(o.id), "To market", {
                            kind: "order",
                            details: {
                              action: "to_market",
                              order_id: o.id,
                              trading_symbol: o.trading_symbol,
                              transaction: o.transaction,
                              qty: o.qty,
                              filled_qty: o.filled_qty,
                              status: o.status,
                              portfolio_name: o.portfolio_name,
                            },
                          });
                        }}
                      >
                        Mkt
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
              {tq.total === 0 && (
                <tr>
                  <td colSpan={8}>No orders yet.</td>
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
        {tq.rows.length > PAGE_SIZE && (
          <div className="pager">
            <button
              type="button"
              className="btn"
              disabled={safePage <= 0}
              onClick={() => setPage((p) => Math.max(0, p - 1))}
            >
              Prev
            </button>
            <span className="mono tabular">
              {safePage + 1} / {pageCount}
            </span>
            <button
              type="button"
              className="btn"
              disabled={safePage >= pageCount - 1}
              onClick={() => setPage((p) => Math.min(pageCount - 1, p + 1))}
            >
              Next
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

export function TagsPanel({ tags, fmt, pnlClass, act, api, refresh, enums }) {
  const tq = useTableQuery(tags, {
    searchKeys: ["name"],
    defaultSort: "name",
    defaultDir: "asc",
  });
  const [edit, setEdit] = useState(null);
  const [draft, setDraft] = useState({});
  const [limits, setLimits] = useState({ max_profit: "", max_loss: "" });
  const [newTag, setNewTag] = useState("");

  const createTag = () => {
    const name = newTag.trim().toUpperCase().replace(/\s+/g, "_");
    if (!name) return;
    if (tags.some((t) => t.name === name)) return;
    act(async () => {
      await api.saveTag({ name, defaults: { ...STRATEGY_DEFAULTS_TEMPLATE } });
      if (refresh) await refresh();
    }, `Created tag ${name}`);
    setNewTag("");
  };

  const startEdit = (t) => {
    setEdit(t.name);
    // Merge template so Target/SL/etc. never appear blank
    setDraft({ ...STRATEGY_DEFAULTS_TEMPLATE, ...(t.defaults || {}) });
    setLimits({
      max_profit: t.max_profit ?? "",
      max_loss: t.max_loss ?? "",
    });
  };

  const saveDefaults = () => {
    const tag = tags.find((t) => t.name === edit);
    if (!tag) return;
    const cleaned = { ...draft };
    for (const k of [
      "default_lots",
      "reexecute_count",
      "delay_between_legs_seconds",
      "execute_legs_delay_seconds",
      "portfolio_reexec_safety_seconds",
      "leg_reexec_safety_seconds",
      "straddle_width_multiplier",
      "hedge_min_distance",
      "hedge_max_distance",
      "hedge_max_premium",
    ]) {
      if (cleaned[k] === "" || cleaned[k] === null || cleaned[k] === undefined) {
        if (k === "straddle_width_multiplier" || k === "leg_wait_and_trade" || k === "combined_wait_and_trade") {
          cleaned[k] = null;
        } else if (k in cleaned && cleaned[k] === "") {
          delete cleaned[k];
        }
      } else if (cleaned[k] != null && k !== "leg_wait_and_trade" && k !== "combined_wait_and_trade") {
        const n = Number(cleaned[k]);
        if (!Number.isNaN(n) && String(cleaned[k]).trim() !== "" && !String(cleaned[k]).includes("%")) {
          cleaned[k] = n;
        }
      }
    }
    // empty strings for optional text → null
    for (const k of ["leg_wait_and_trade", "combined_wait_and_trade", "combined_target_value", "combined_sl_value"]) {
      if (cleaned[k] === "") cleaned[k] = null;
    }
    act(
      async () => {
        await api.saveTag({
          ...tag,
          max_profit: limits.max_profit === "" ? null : Number(limits.max_profit),
          max_loss: limits.max_loss === "" ? null : Number(limits.max_loss),
          defaults: cleaned,
        });
        if (refresh) await refresh();
      },
      `Saved strategy settings for ${edit}`
    );
    setEdit(null);
  };

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Strategy Tags · Master Settings</h2>
      </div>
      <div className="panel-body">
        <p className="hint" style={{ marginTop: 0 }}>
          Edit flags, execution, tgt/SL, hedge, and monitoring here once — every portfolio under the
          tag inherits them. Use Apply → All to push onto existing inactive portfolios.
        </p>
        <div className="clone-bar">
          <span className="pct-label">New tag</span>
          <input
            value={newTag}
            onChange={(e) => setNewTag(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && createTag()}
            placeholder="e.g. EXPIRY_DAY, HEDGED_IC…"
            style={{ minWidth: 220 }}
          />
          <button
            type="button"
            className="btn btn-primary"
            disabled={!newTag.trim()}
            onClick={createTag}
          >
            Add Tag
          </button>
          <span className="hint-inline">Create as many tags as you need — saved on disk.</span>
        </div>
        <TableToolbar
          q={tq.q}
          setQ={tq.setQ}
          placeholder="Filter tag…"
          shown={tq.rows.length}
          total={tq.total}
        />
        <div className="table-wrap">
          <table className="dense-table">
            <thead>
              <tr>
                <SortTh label="Tag" colKey="name" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Max Profit" colKey="max_profit" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="Max Loss" colKey="max_loss" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <SortTh label="PnL" colKey="pnl" sortKey={tq.sortKey} sortDir={tq.sortDir} onSort={tq.toggleSort} />
                <th>Inherited Snapshot</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {tq.rows.map((t) => {
                const d = t.defaults || {};
                return (
                  <tr key={t.name}>
                    <td>
                      <strong>{t.name}</strong>
                    </td>
                    <td className="mono tabular">{fmt(t.max_profit)}</td>
                    <td className="mono tabular">{fmt(t.max_loss)}</td>
                    <td className={`mono tabular ${pnlClass(t.pnl)}`}>{fmt(t.pnl)}</td>
                    <td style={{ whiteSpace: "normal", maxWidth: 320 }}>
                      <span className="tag-chip">{d.product || "NRML"}</span>{" "}
                      <span className="tag-chip">
                        {d.target_value || "65%"}/{d.sl_value || "125%"}
                      </span>{" "}
                      <span className="muted" style={{ fontSize: 11 }}>
                        {[
                          d.buy_trades_first && "BuyFirst",
                          d.move_sl_to_cost && "SL→Cost",
                          d.positional && "Pos",
                          d.dynamic_hedge_enabled &&
                            `Hedge ${d.hedge_min_distance || 10}-${d.hedge_max_distance || 40}≤${d.hedge_max_premium || 5}`,
                          d.leg_wait_and_trade && `W&T ${d.leg_wait_and_trade}`,
                          !d.leg_sl_at_broker && "NoBrkSL",
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </td>
                    <td>
                      <div className="actions-row">
                        <button className="btn btn-primary" onClick={() => startEdit(t)}>
                          Edit Settings
                        </button>
                        <button
                          className="btn"
                          onClick={() => {
                            if (
                              !window.confirm(
                                `Apply strategy tag "${t.name}" defaults to all inactive portfolios under this tag?`
                              )
                            ) {
                              return;
                            }
                            act(() => api.applyTagDefaults(t.name), `Applied ${t.name} → all`);
                          }}
                        >
                          Apply → All
                        </button>
                        <button
                          className="btn btn-danger"
                          onClick={() => {
                            if (!window.confirm(`Square off all portfolios under strategy "${t.name}"?`)) {
                              return;
                            }
                            act(() => api.strategySqOff(t.name), `Strategy ${t.name} squared off`);
                          }}
                        >
                          SqOff
                        </button>
                        {t.name !== "DEFAULT" && (
                          <button
                            className="btn btn-ghost"
                            title="Delete tag (blocked while portfolios use it)"
                            onClick={() => {
                              if (!window.confirm(`Delete strategy tag "${t.name}"?`)) return;
                              act(async () => {
                                await api.deleteTag(t.name);
                                if (refresh) await refresh();
                              }, `Deleted tag ${t.name}`);
                            }}
                          >
                            Del
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
              {tq.total === 0 && (
                <tr>
                  <td colSpan={6}>No strategy tags.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {edit && (
          <div className="stack">
            <div className="grid-form tag-risk-limits">
              <div className="field">
                <label>Strategy Max Profit</label>
                <input
                  type="number"
                  min="0"
                  value={limits.max_profit}
                  onChange={(e) =>
                    setLimits((cur) => ({ ...cur, max_profit: e.target.value }))
                  }
                  placeholder="No limit"
                />
              </div>
              <div className="field">
                <label>Strategy Max Loss</label>
                <input
                  type="number"
                  min="0"
                  value={limits.max_loss}
                  onChange={(e) =>
                    setLimits((cur) => ({ ...cur, max_loss: e.target.value }))
                  }
                  placeholder="No limit"
                />
              </div>
            </div>
            <StrategyTagEditor
              tagName={edit}
              draft={draft}
              setDraft={setDraft}
              onSave={saveDefaults}
              onCancel={() => setEdit(null)}
              enums={enums}
            />
          </div>
        )}
      </div>
    </div>
  );
}
