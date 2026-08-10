import React, { useMemo, useState } from "react";
import HelpTip from "./HelpTip";

const SKIP_KEYS = new Set([
  "raw_json",
  "failure_reason",
  "error",
  "summary",
  "http_status",
  "method",
  "endpoint",
  "response_body",
  "result_status",
  "rejected_legs",
  "messages",
  "messages_tail",
  "phase",
  "stack",
  "name",
]);

function fmtVal(v) {
  if (v == null || v === "") return null;
  if (typeof v === "number") return Number.isFinite(v) ? String(v) : null;
  if (typeof v === "boolean") return v ? "true" : "false";
  if (typeof v === "object") return null;
  const s = String(v);
  return s.trim() ? s : null;
}

function legLine(leg) {
  const bits = [
    leg.transaction || leg.side,
    leg.option_type,
    leg.strike != null ? `@ ${leg.strike}` : null,
    leg.trading_symbol,
    leg.lots != null ? `${leg.lots} lot(s)` : null,
    leg.qty != null ? `qty ${leg.qty}` : null,
    leg.filled_qty != null ? `filled ${leg.filled_qty}` : null,
    leg.product,
    leg.status,
    leg.avg_price != null && Number(leg.avg_price) ? `avg ${leg.avg_price}` : null,
    leg.avg_entry_price != null && Number(leg.avg_entry_price)
      ? `entry ${leg.avg_entry_price}`
      : null,
    leg.avg_exit_price != null && Number(leg.avg_exit_price)
      ? `exit ${leg.avg_exit_price}`
      : null,
    leg.ltp != null && Number(leg.ltp) ? `ltp ${leg.ltp}` : null,
    leg.pnl != null ? `pnl ${leg.pnl}` : null,
    leg.message,
    leg.order_id || leg.entry_order_id
      ? `id ${leg.order_id || leg.entry_order_id}`
      : null,
    leg.leg_id != null ? `leg ${leg.leg_id}` : null,
  ].filter(Boolean);
  return bits.join(" · ");
}

function orderLine(o) {
  return [
    o.transaction,
    o.trading_symbol,
    o.qty != null ? `qty ${o.qty}` : null,
    o.filled_qty != null ? `filled ${o.filled_qty}` : null,
    o.status,
    o.avg_price ? `avg ${o.avg_price}` : null,
    o.product,
    o.message,
    o.id ? `id ${o.id}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

function kvLines(obj, prefix = "") {
  if (!obj || typeof obj !== "object") return [];
  const lines = [];
  for (const [k, v] of Object.entries(obj)) {
    if (SKIP_KEYS.has(k)) continue;
    if (
      k === "legs" ||
      k === "orders" ||
      k === "order" ||
      k === "summary" ||
      k === "net_pnl" ||
      k === "messages_tail" ||
      k === "messages" ||
      k === "rejected_legs" ||
      k === "broker" ||
      k === "legs_before" ||
      k === "config_legs"
    ) {
      continue;
    }
    if (v == null || v === "") continue;
    if (Array.isArray(v)) {
      if (!v.length) continue;
      if (typeof v[0] === "object") {
        lines.push(`${prefix}${k}:`);
        v.forEach((item, i) => {
          if (item && typeof item === "object") {
            const compact = Object.entries(item)
              .filter(([, x]) => x != null && x !== "" && typeof x !== "object")
              .map(([kk, vv]) => `${kk}=${vv}`)
              .join(" · ");
            lines.push(`  [${i}] ${compact || JSON.stringify(item)}`);
          } else {
            lines.push(`  [${i}] ${item}`);
          }
        });
      } else {
        lines.push(`${prefix}${k}: ${v.join(", ")}`);
      }
      continue;
    }
    if (typeof v === "object") {
      const nested = kvLines(v, `${prefix}${k}.`);
      if (nested.length) lines.push(...nested);
      else lines.push(`${prefix}${k}: ${JSON.stringify(v)}`);
      continue;
    }
    const s = fmtVal(v);
    if (s != null) lines.push(`${prefix}${k}: ${s}`);
  }
  return lines;
}

function detailLines(entry) {
  const d = entry.details || {};
  const lines = [];
  if (d.failure_reason) lines.push(`REASON · ${d.failure_reason}`);
  else if (d.summary) lines.push(String(d.summary));
  if (d.error && d.error !== d.failure_reason && d.error !== d.summary) {
    lines.push(`error: ${d.error}`);
  }
  if (d.http_status != null) {
    lines.push(
      [`HTTP ${d.http_status}`, d.method, d.endpoint].filter(Boolean).join(" · ")
    );
  }
  if (d.result_status) lines.push(`result status: ${d.result_status}`);

  if (d.portfolio_name || d.portfolio_id) {
    lines.push(
      [
        d.portfolio_name,
        d.portfolio_id ? `id ${d.portfolio_id}` : null,
        d.symbol,
        d.status,
        d.mode,
      ]
        .filter(Boolean)
        .join(" · ")
    );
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
        d.leg_id != null ? `leg ${d.leg_id}` : null,
        d.open_qty != null ? `open ${d.open_qty}` : null,
      ]
        .filter(Boolean)
        .join(" · ")
    );
  }

  if (d.rejected_legs?.length) {
    lines.push(`rejected legs (${d.rejected_legs.length}):`);
    for (const leg of d.rejected_legs) {
      const notes = Array.isArray(leg.notes) ? leg.notes.slice(-3).join(" | ") : null;
      lines.push(`  ✗ ${legLine(leg)}${notes ? ` · ${notes}` : ""}`);
    }
  }
  if (d.legs?.length) {
    for (const leg of d.legs) lines.push(legLine(leg));
  }
  const msgs = d.messages?.length ? d.messages : d.messages_tail;
  if (msgs?.length) {
    for (const m of msgs.slice(-8)) lines.push(`msg: ${m}`);
  }
  if (d.orders?.length) {
    for (const o of d.orders) lines.push(orderLine(o));
  }
  if (d.order && typeof d.order === "object") {
    lines.push(orderLine(d.order));
  }
  if (d.exit) lines.push(`exit: ${typeof d.exit === "string" ? d.exit : orderLine(d.exit)}`);
  if (d.entry) lines.push(`entry: ${typeof d.entry === "string" ? d.entry : orderLine(d.entry)}`);
  if (d.plan != null) {
    lines.push(`plan: ${typeof d.plan === "string" ? d.plan : JSON.stringify(d.plan)}`);
  }
  if (d.slices != null) {
    lines.push(`slices: ${typeof d.slices === "string" ? d.slices : JSON.stringify(d.slices)}`);
  }
  if (d.raw && typeof d.raw === "string") lines.push(d.raw);

  // Catch-all: every remaining scalar / nested field so nothing is lost
  for (const ln of kvLines(d)) {
    if (!lines.includes(ln)) lines.push(ln);
  }

  return lines.length ? lines : [entry.text];
}

/**
 * Dedicated Activity tab — rich structured log of every punch / reject / mode change /
 * adjust / engine book delta with complete leg/qty/status detail.
 */
export default function ActivityLog({ entries, onClear, fmt }) {
  const [q, setQ] = useState("");
  const [level, setLevel] = useState("all");
  const [expanded, setExpanded] = useState({});

  const filtered = useMemo(() => {
    const qq = q.trim().toLowerCase();
    return (entries || []).filter((e) => {
      if (level !== "all" && e.level !== level) return false;
      if (!qq) return true;
      const blob = `${e.text} ${e.kind || ""} ${JSON.stringify(e.details || {})}`.toLowerCase();
      return blob.includes(qq);
    });
  }, [entries, q, level]);

  return (
    <div className="panel activity-panel">
      <div className="panel-head">
        <h2>
          Activity{" "}
          <HelpTip
            title="Activity brain"
            how="Complete audit trail for troubleshooting: every punch, adjust, execute, mode change, engine exit and book delta — with failure REASON, legs, qty, status, order ids and HTTP errors. Persisted on the server so refresh/deploy does not wipe it."
            steps={[
              "Filter by text or level (err = failures)",
              "Expand a card for every detail line",
              "SIM Failed executes show REASON · … from engine messages",
            ]}
          />
        </h2>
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
            placeholder="Filter symbol / side / qty / portfolio…"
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
              No activity yet — every chain punch, position adjust, execute, mode change, engine
              exit and book delta lands here with full leg / qty / status detail (server-persisted).
            </div>
          )}
          {filtered.map((e) => {
            const lines = detailLines(e);
            const open = !!expanded[e.id];
            const shown = open ? lines : lines.slice(0, 8);
            return (
              <article key={e.id} className={`activity-card level-${e.level}`}>
                <header>
                  <span className="activity-ts mono">{e.ts}</span>
                  <span className="activity-lvl">{e.level}</span>
                  <span className="activity-kind">{e.kind || "event"}</span>
                  <strong className="activity-title">{e.text}</strong>
                </header>
                <ul className="activity-details">
                  {shown.map((ln, i) => (
                    <li key={i} className="mono">
                      {ln}
                    </li>
                  ))}
                </ul>
                {lines.length > 8 && (
                  <button
                    type="button"
                    className="btn btn-ghost activity-more"
                    onClick={() =>
                      setExpanded((m) => ({ ...m, [e.id]: !m[e.id] }))
                    }
                  >
                    {open ? "Show less" : `Show all ${lines.length} detail lines`}
                  </button>
                )}
                {e.details?.net_pnl != null && (
                  <div
                    className={`activity-pnl mono ${
                      Number(e.details.net_pnl) >= 0 ? "pnl-pos" : "pnl-neg"
                    }`}
                  >
                    Net PnL @ event: {fmt ? fmt(e.details.net_pnl) : e.details.net_pnl}
                  </div>
                )}
                {e.details?.pnl != null && e.details?.net_pnl == null && (
                  <div
                    className={`activity-pnl mono ${
                      Number(e.details.pnl) >= 0 ? "pnl-pos" : "pnl-neg"
                    }`}
                  >
                    Portfolio PnL @ event: {fmt ? fmt(e.details.pnl) : e.details.pnl}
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
