import React, { useMemo } from "react";
import { SortTh, TableToolbar, useTableQuery } from "./TableTools";

export function PortfoliosPanel({ portfolios, fmt, pnlClass, act, loadPortfolio, refresh, api }) {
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

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Portfolios</h2>
        <button className="btn" onClick={refresh}>
          Refresh
        </button>
      </div>
      <div className="panel-body">
        <TableToolbar
          q={tq.q}
          setQ={tq.setQ}
          placeholder="Filter name / symbol / tag / status…"
          shown={tq.rows.length}
          total={tq.total}
        />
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
                <tr key={p._id}>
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
                  <td className="mono">{fmt(p.value_per_lot)}</td>
                  <td className={`mono ${pnlClass(p.pnl)}`}>{fmt(p.pnl)}</td>
                  <td className="mono">{fmt(p.delta, 3)}</td>
                  <td>{p._tag}</td>
                  <td>
                    <div className="actions-row">
                      <button
                        className="btn"
                        title="Execute"
                        onClick={() => act(() => api.execute(p._id), "Executed")}
                      >
                        ▶
                      </button>
                      <button
                        className="btn btn-danger"
                        onClick={() => act(() => api.squareOff(p._id), "SqOff")}
                      >
                        SqOff
                      </button>
                      <button
                        className="btn btn-ghost"
                        onClick={() => act(() => api.deletePortfolio(p._id), "Deleted")}
                      >
                        Del
                      </button>
                    </div>
                  </td>
                </tr>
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
  const flat = orders.map((o) => ({
    ...o,
    _time: o.placed_at ? new Date(o.placed_at).getTime() : 0,
  }));
  const tq = useTableQuery(flat, {
    searchKeys: ["portfolio_name", "trading_symbol", "transaction", "status"],
    defaultSort: "_time",
    defaultDir: "desc",
  });

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Order Book</h2>
      </div>
      <div className="panel-body">
        <TableToolbar
          q={tq.q}
          setQ={tq.setQ}
          placeholder="Filter portfolio / symbol / status…"
          shown={tq.rows.length}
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
              {tq.rows.map((o) => (
                <tr key={o.id}>
                  <td className="mono">
                    {o.placed_at ? new Date(o.placed_at).toLocaleTimeString() : "—"}
                  </td>
                  <td>{o.portfolio_name}</td>
                  <td className="mono">{o.trading_symbol}</td>
                  <td>
                    {o.transaction} {o.is_exit ? "(EXIT)" : ""}
                  </td>
                  <td className="mono">
                    {o.filled_qty}/{o.qty}
                  </td>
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
      </div>
    </div>
  );
}

export function TagsPanel({ tags, fmt, pnlClass, act, api }) {
  const tq = useTableQuery(tags, {
    searchKeys: ["name"],
    defaultSort: "name",
    defaultDir: "asc",
  });

  return (
    <div className="panel">
      <div className="panel-head">
        <h2>Strategy Tags</h2>
      </div>
      <div className="panel-body">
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
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {tq.rows.map((t) => (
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
              {tq.total === 0 && (
                <tr>
                  <td colSpan={5}>No strategy tags.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
