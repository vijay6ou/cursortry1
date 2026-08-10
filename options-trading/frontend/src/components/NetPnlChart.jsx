import React, { useMemo } from "react";

/** IST session window for chart axis 09:15 → 15:40 */
const SESSION_START = 9 * 60 + 15;
const SESSION_END = 15 * 60 + 40;

export function nowIstParts(d = new Date()) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).formatToParts(d);
  const get = (t) => parts.find((p) => p.type === t)?.value;
  return {
    date: `${get("year")}-${get("month")}-${get("day")}`,
    hour: Number(get("hour")),
    minute: Number(get("minute")),
    second: Number(get("second")),
  };
}

export function istMinutes(d = new Date()) {
  const p = nowIstParts(d);
  return p.hour * 60 + p.minute + Number(p.second) / 60;
}

export function inPnlSession(d = new Date()) {
  const m = istMinutes(d);
  return m >= SESSION_START && m <= SESSION_END;
}

/**
 * Record raw broker MTM / Net PnL tick (no averaging).
 * samples: [{ t, pnl, date, minute }]
 */
export function recordPnlSample(samples, pnl, d = new Date()) {
  const parts = nowIstParts(d);
  if (!inPnlSession(d) || !Number.isFinite(pnl)) return samples || [];
  const kept = (samples || []).filter((s) => s.date === parts.date);
  kept.push({
    t: d.getTime(),
    pnl: Number(pnl),
    date: parts.date,
    minute: istMinutes(d),
  });
  // Keep dense ticks for the session (~4s poll → ~ few thousand max)
  return kept.slice(-5000);
}

function fmtAxisMinute(m) {
  const h = Math.floor(m / 60);
  const mm = Math.floor(m % 60);
  return `${String(h).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
}

/**
 * SVG chart — live broker Net PnL / MTM, tick-by-tick across the session.
 */
export default function NetPnlChart({ samples, fmt, height = 220 }) {
  const day = nowIstParts().date;
  const ticks = useMemo(
    () => (samples || []).filter((s) => s.date === day && Number.isFinite(s.pnl)),
    [samples, day]
  );

  const w = 920;
  const h = height;
  const pad = { l: 54, r: 16, t: 16, b: 36 };
  const innerW = w - pad.l - pad.r;
  const innerH = h - pad.t - pad.b;

  const vals = ticks.map((p) => p.pnl);
  let minV = vals.length ? Math.min(...vals, 0) : -1;
  let maxV = vals.length ? Math.max(...vals, 0) : 1;
  if (minV === maxV) {
    minV -= 1;
    maxV += 1;
  }
  const span = maxV - minV || 1;
  const spanM = SESSION_END - SESSION_START || 1;

  const xAt = (minute) => pad.l + ((minute - SESSION_START) / spanM) * innerW;
  const yAt = (v) => pad.t + (1 - (v - minV) / span) * innerH;

  const path = ticks
    .map((p, idx) => {
      const x = xAt(p.minute ?? SESSION_START);
      const y = yAt(p.pnl);
      return `${idx === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");

  const zeroY = yAt(0);
  const last = ticks.length ? ticks[ticks.length - 1] : null;
  const xTicks = [];
  for (let m = SESSION_START; m <= SESSION_END; m += 30) xTicks.push(m);

  return (
    <div className="pnl-chart-wrap">
      <div className="pnl-chart-head">
        <strong>Net PnL · live MTM (tick-by-tick)</strong>
        <span className="muted">
          Broker terminal · IST 09:15 → 15:40 · {ticks.length} ticks
          {last
            ? ` · last ${fmtAxisMinute(last.minute)} = ${fmt ? fmt(last.pnl) : last.pnl}`
            : ""}
        </span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="pnl-chart" role="img" aria-label="Net PnL tick chart">
        <line
          x1={pad.l}
          x2={w - pad.r}
          y1={zeroY}
          y2={zeroY}
          stroke="rgba(120,130,140,0.45)"
          strokeDasharray="4 4"
        />
        {[maxV, 0, minV].map((v, i) => (
          <text key={i} x={pad.l - 8} y={yAt(v) + 4} textAnchor="end" className="pnl-chart-label">
            {fmt ? fmt(v, 0) : Math.round(v)}
          </text>
        ))}
        {xTicks.map((m) => (
          <text
            key={m}
            x={xAt(m)}
            y={h - 10}
            textAnchor="middle"
            className="pnl-chart-label"
          >
            {fmtAxisMinute(m)}
          </text>
        ))}
        {path && (
          <path
            d={path}
            fill="none"
            stroke={last && last.pnl >= 0 ? "var(--ok)" : "var(--danger)"}
            strokeWidth="1.8"
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        )}
        {last && (
          <circle
            cx={xAt(last.minute)}
            cy={yAt(last.pnl)}
            r="3.2"
            fill={last.pnl >= 0 ? "var(--ok)" : "var(--danger)"}
          >
            <title>
              {fmtAxisMinute(last.minute)} · {fmt ? fmt(last.pnl) : last.pnl}
            </title>
          </circle>
        )}
      </svg>
      {!ticks.length && (
        <div className="muted" style={{ padding: "4px 2px 8px" }}>
          Waiting for live broker MTM ticks during market hours…
        </div>
      )}
    </div>
  );
}
