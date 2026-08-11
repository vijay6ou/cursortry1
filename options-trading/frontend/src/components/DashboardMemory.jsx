import React, { useCallback, useEffect, useState } from "react";

function localIstDate() {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
}

export default function DashboardMemory({ api, fmt }) {
  const [day, setDay] = useState(localIstDate);
  const [health, setHealth] = useState(null);
  const [rows, setRows] = useState([]);
  const [detail, setDetail] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    setBusy(true);
    setError("");
    try {
      const [recovery, history] = await Promise.all([
        api.dashboardRecovery(),
        api.dashboardHistory(day, false),
      ]);
      setHealth(recovery);
      setRows(history?.snapshots || []);
      setDetail(null);
    } catch (e) {
      setError(e.message || String(e));
    } finally {
      setBusy(false);
    }
  }, [api, day]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const inspect = async (row) => {
    setBusy(true);
    setError("");
    try {
      const result = await api.dashboardHistory(day, true, 1, row.minute);
      setDetail(result?.snapshots?.[0] || null);
    } catch (e) {
      setError(e.message || String(e));
    } finally {
      setBusy(false);
    }
  };

  const payload = detail?.payload || {};

  return (
    <div className="stack">
      <div className="panel">
        <div className="panel-head">
          <h2>Recovery Memory</h2>
          <button type="button" className="btn" disabled={busy} onClick={refresh}>
            {busy ? "Checking…" : "Refresh"}
          </button>
        </div>
        <div className="panel-body stack">
          {error && <div className="msg error">{error}</div>}
          <div className="memory-metrics">
            <div className="metric">
              <span className="metric-lbl">Integrity</span>
              <span className={`metric-val ${health?.integrity === "ok" ? "pnl-pos" : "pnl-neg"}`}>
                {health?.integrity || "…"}
              </span>
            </div>
            <div className="metric">
              <span className="metric-lbl">Minute Books</span>
              <span className="metric-val mono">{health?.minute_snapshots ?? "…"}</span>
            </div>
            <div className="metric">
              <span className="metric-lbl">Latest Capture</span>
              <span className="metric-val mono">{health?.latest_snapshot_at || "—"}</span>
            </div>
            <div className="metric">
              <span className="metric-lbl">Retention</span>
              <span className="metric-val mono">{health?.retention_days ?? "—"} days</span>
            </div>
          </div>
          <div className={`banner ${health?.external_data_dir_configured ? "ok" : "err"}`}>
            <strong>
              {health?.external_data_dir_configured
                ? "Persistent volume configured"
                : "Redeployment warning"}
            </strong>
            {" — "}
            {health?.deployment_note || "Checking storage…"}
          </div>
          <div className="mono muted memory-path">{health?.database || ""}</div>
        </div>
      </div>

      <div className="panel">
        <div className="panel-head">
          <h2>Every-Minute Trading Book</h2>
          <label className="memory-date">
            IST date
            <input type="date" value={day} onChange={(e) => setDay(e.target.value)} />
          </label>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Minute</th>
                <th>Mode</th>
                <th>Net PnL</th>
                <th>Portfolios</th>
                <th>Orders</th>
                <th>Positions</th>
                <th>Book</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={`${row.day}-${row.minute}`}>
                  <td className="mono">{row.minute}</td>
                  <td><span className="badge">{row.mode}</span></td>
                  <td className={`mono ${row.net_pnl > 0 ? "pnl-pos" : row.net_pnl < 0 ? "pnl-neg" : ""}`}>
                    {fmt(row.net_pnl)}
                  </td>
                  <td className="mono">{row.portfolio_count}</td>
                  <td className="mono">{row.order_count}</td>
                  <td className="mono">{row.position_count}</td>
                  <td>
                    <button type="button" className="btn btn-ghost" onClick={() => inspect(row)}>
                      Inspect
                    </button>
                  </td>
                </tr>
              ))}
              {!rows.length && !busy && (
                <tr><td colSpan={7} className="empty">No minute snapshots for this IST date.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {detail && (
        <div className="panel">
          <div className="panel-head">
            <h2>Book at {detail.day} {detail.minute} IST</h2>
            <span className="badge">{payload.trading_mode || detail.mode}</span>
          </div>
          <div className="panel-body stack">
            {(payload.portfolios || []).map((portfolio) => (
              <div className="memory-book" key={portfolio.config?.id}>
                <div className="memory-book-head">
                  <strong>{portfolio.config?.name || portfolio.config?.id}</strong>
                  <span className={`badge ${portfolio.status}`}>{portfolio.status}</span>
                  <span className="mono">PnL {fmt(portfolio.pnl)}</span>
                </div>
                <div className="memory-legs">
                  {(portfolio.legs || []).map((leg) => (
                    <span className="pill" key={`${portfolio.config?.id}-${leg.config?.id}`}>
                      L{leg.config?.id} {leg.config?.transaction} {leg.config?.option_type}{" "}
                      {leg.resolved_strike ?? leg.config?.relative_strike} · {leg.status} · qty{" "}
                      {leg.filled_qty || 0} · PnL {fmt(leg.pnl)}
                    </span>
                  ))}
                </div>
              </div>
            ))}
            <div className="muted">
              Complete capture: {(payload.orders || []).length} orders ·{" "}
              {(payload.positions || []).length} positions · {(payload.strategy_tags || []).length} strategy tags ·{" "}
              {(payload.users || []).length} users
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
