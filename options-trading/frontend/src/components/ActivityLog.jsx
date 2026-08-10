import React, { useMemo, useState } from "react";

function detailLines(entry) {
  const d = entry.details || {};
  const lines = [];
  if (d.summary) lines.push(d.summary);
  if (d.legs?.length) {
    for (const leg of d.legs) {
      const bits = [
        leg.transaction || leg.side,
        leg.option_type,
        leg.strike != null ? `@ ${leg.strike}` : null,
        leg.trading_symbol,
        leg.lots != null ? `${leg.lots} lot(s)` : null,
        leg.qty != null ? `qty ${leg.qty}` : null,
        leg.product,
        leg.status,
        leg.avg_price != null && Number(leg.avg_price) ? `avg ${leg.avg_price}` : null,
        leg.filled_qty != null && leg.filled_qty !== leg.qty ? `filled ${leg.filled_qty}` : null,
        leg.message,
        leg.order_id ? `id ${leg.order_id}` : null,
      ].filter(Boolean);
      lines.push(bits.join(" · "));
    }
  }
  if (d.action) {
    lines.push(
      [
        d.action,
        d.side,
        d.qty != null ? `qty ${d.qty}` : null,
        d.lot_size != null ? `lot ${d.lot_size}` : null,
        d.value,
        d.roll_mode,
        d.steps != null ? `steps ${d.steps}` : null,
        d.rolled_to,
        d.trading_symbol,
      ]
        .filter(Boolean)
        .join(" · ")
    );
  }
  if (d.order) {
    const o = d.order;
    lines.push(
      [
        o.transaction,
        o.trading_symbol,
        o.qty != null ? `qty ${o.qty}` : null,
        o.status,
        o.avg_price ? `avg ${o.avg_price}` : null,
        o.message,
        o.id ? `id ${o.id}` : null,
      ]
        .filter(Boolean)
        .join(" · ")
    );
  }
  if (d.error) lines.push(String(d.error));
  if (d.raw && typeof d.raw === "string") lines.push(d.raw);
  return lines.length ? lines : [entry.text];
}

/**
 * Dedicated Activity tab — rich structured log of every punch / reject / mode change.
 */
export default function ActivityLog({ entries, onClear, fmt }) {
  const [q, setQ] = useState("");
  const [level, setLevel] = useState("all");

  const filtered = useMemo(() => {
    const qq = q.trim().toLowerCase();
    return (entries || []).filter((e) => {
      if (level !== "all" && e.level !== level) return false;
      if (!qq) return true;
      const blob = `${e.text} ${JSON.stringify(e.details || {})}`.toLowerCase();
      return blob.includes(qq);
    });
  }, [entries, q, level]);

  return (
    <div className="panel activity-panel">
      <div className="panel-head">
        <h2>Activity</h2>
        <div className="actions-row">
          <span className="pill tabular">{entries.length} events</span>
          <button type="button" className="btn" onClick={onClear}>
            Clear
          </button>
        </div>
      </div>
      <div className="panel-body">
        <div className="master-bar">
          <input
            className="num-md"
            style={{ minWidth: 220, width: 280 }}
            placeholder="Filter symbol / side / qty…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          {["all", "info", "ok", "err"].map((lv) => (
            <button
              key={lv}
              type="button"
              className={`pct-chip ${level === lv ? "active" : ""} ${lv === "err" ? "danger" : ""}`}
              onClick={() => setLevel(lv)}
            >
              {lv}
            </button>
          ))}
        </div>
        <div className="activity-tab-list">
          {filtered.length === 0 && (
            <div className="activity-empty muted">
              No activity yet — every chain punch, position adjust, execute and reject lands here with full leg detail.
            </div>
          )}
          {filtered.map((e) => {
            const lines = detailLines(e);
            return (
              <article key={e.id} className={`activity-card level-${e.level}`}>
                <header>
                  <span className="activity-ts mono">{e.ts}</span>
                  <span className="activity-lvl">{e.level}</span>
                  <span className="activity-kind">{e.kind || "event"}</span>
                  <strong className="activity-title">{e.text}</strong>
                </header>
                <ul className="activity-details">
                  {lines.map((ln, i) => (
                    <li key={i} className="mono">
                      {ln}
                    </li>
                  ))}
                </ul>
                {e.details?.net_pnl != null && (
                  <div className={`activity-pnl mono ${Number(e.details.net_pnl) >= 0 ? "pnl-pos" : "pnl-neg"}`}>
                    Net PnL @ event: {fmt ? fmt(e.details.net_pnl) : e.details.net_pnl}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      </div>
    </div>
  );
}
