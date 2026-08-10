import React, { useMemo } from "react";

/** IST minutes since midnight for market session 09:15 → 15:40 */
const SESSION_START = 9 * 60 + 15;
const SESSION_END = 15 * 60 + 40;
const BUCKET_MIN = 3;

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
  return p.hour * 60 + p.minute;
}

export function inPnlSession(d = new Date()) {
  const m = istMinutes(d);
  return m >= SESSION_START && m <= SESSION_END;
}

export function bucketIndex(d = new Date()) {
  const m = istMinutes(d);
  if (m < SESSION_START || m > SESSION_END) return -1;
  return Math.floor((m - SESSION_START) / BUCKET_MIN);
}

export function bucketLabel(idx) {
  const start = SESSION_START + idx * BUCKET_MIN;
  const h = Math.floor(start / 60);
  const m = start % 60;
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}`;
}

/**
 * Push a live PnL sample into 3-minute IST buckets (09:15–15:40).
 * samples: [{ t, pnl, bucket, date }]
 */
export function recordPnlSample(samples, pnl, d = new Date()) {
  const parts = nowIstParts(d);
  const b = bucketIndex(d);
  if (b < 0 || !Number.isFinite(pnl)) return samples;
  const next = [...(samples || [])];
  // Drop other days
  const kept = next.filter((s) => s.date === parts.date);
  kept.push({ t: d.getTime(), pnl: Number(pnl), bucket: b, date: parts.date });
  // Cap raw ticks
  return kept.slice(-2000);
}

export function bucketAverages(samples, date) {
  const day = date || nowIstParts().date;
  const buckets = new Map();
  for (const s of samples || []) {
    if (s.date !== day) continue;
    const arr = buckets.get(s.bucket) || [];
    arr.push(s.pnl);
    buckets.set(s.bucket, arr);
  }
  const maxBucket = Math.floor((SESSION_END - SESSION_START) / BUCKET_MIN);
  const points = [];
  for (let i = 0; i <= maxBucket; i++) {
    const arr = buckets.get(i);
    if (!arr || !arr.length) {
      points.push({ bucket: i, label: bucketLabel(i), avg: null, n: 0 });
    } else {
      const avg = arr.reduce((a, b) => a + b, 0) / arr.length;
      points.push({ bucket: i, label: bucketLabel(i), avg, n: arr.length });
    }
  }
  return points;
}

/**
 * SVG chart — 3-minute average Net PnL from market open to 15:40 IST.
 */
export default function NetPnlChart({ samples, fmt, height = 220 }) {
  const points = useMemo(() => bucketAverages(samples), [samples]);
  const plotted = points.filter((p) => p.avg != null);
  const w = 920;
  const h = height;
  const pad = { l: 54, r: 16, t: 16, b: 36 };
  const innerW = w - pad.l - pad.r;
  const innerH = h - pad.t - pad.b;

  const vals = plotted.map((p) => p.avg);
  let minV = vals.length ? Math.min(...vals, 0) : -1;
  let maxV = vals.length ? Math.max(...vals, 0) : 1;
  if (minV === maxV) {
    minV -= 1;
    maxV += 1;
  }
  const span = maxV - minV || 1;

  const xAt = (i) => pad.l + (i / Math.max(points.length - 1, 1)) * innerW;
  const yAt = (v) => pad.t + (1 - (v - minV) / span) * innerH;

  const path = plotted
    .map((p, idx) => {
      const x = xAt(p.bucket);
      const y = yAt(p.avg);
      return `${idx === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");

  const zeroY = yAt(0);
  const last = plotted.length ? plotted[plotted.length - 1] : null;
  const tickEvery = 10; // ~30 min labels

  return (
    <div className="pnl-chart-wrap">
      <div className="pnl-chart-head">
        <strong>Net PnL · 3-min average</strong>
        <span className="muted">
          IST 09:15 → 15:40 · {plotted.length} buckets with data
          {last ? ` · last ${last.label} avg ${fmt ? fmt(last.avg) : last.avg}` : ""}
        </span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="pnl-chart" role="img" aria-label="Net PnL chart">
        <rect x="0" y="0" width={w} height={h} fill="transparent" />
        {/* zero line */}
        <line
          x1={pad.l}
          x2={w - pad.r}
          y1={zeroY}
          y2={zeroY}
          stroke="rgba(120,130,140,0.45)"
          strokeDasharray="4 4"
        />
        {/* y labels */}
        {[maxV, 0, minV].map((v, i) => (
          <text
            key={i}
            x={pad.l - 8}
            y={yAt(v) + 4}
            textAnchor="end"
            className="pnl-chart-label"
          >
            {fmt ? fmt(v, 0) : Math.round(v)}
          </text>
        ))}
        {/* x labels */}
        {points.map((p, i) =>
          i % tickEvery === 0 || i === points.length - 1 ? (
            <text
              key={p.bucket}
              x={xAt(p.bucket)}
              y={h - 10}
              textAnchor="middle"
              className="pnl-chart-label"
            >
              {p.label}
            </text>
          ) : null
        )}
        {path && (
          <path
            d={path}
            fill="none"
            stroke={last && last.avg >= 0 ? "var(--ok)" : "var(--danger)"}
            strokeWidth="2.2"
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        )}
        {plotted.map((p) => (
          <circle
            key={p.bucket}
            cx={xAt(p.bucket)}
            cy={yAt(p.avg)}
            r="2.4"
            fill={p.avg >= 0 ? "var(--ok)" : "var(--danger)"}
          >
            <title>
              {p.label} · avg {fmt ? fmt(p.avg) : p.avg} · n={p.n}
            </title>
          </circle>
        ))}
      </svg>
      {!plotted.length && (
        <div className="muted" style={{ padding: "4px 2px 8px" }}>
          Collecting samples during market hours (09:15–15:40 IST)…
        </div>
      )}
    </div>
  );
}
