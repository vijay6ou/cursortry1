import React, { useMemo, useRef, useState } from "react";
import HelpTip from "./HelpTip";

/** IST session window for chart axis 09:15 → 15:40 */
const SESSION_START = 9 * 60 + 15;
const SESSION_END = 15 * 60 + 40;

const RANGES = [
  ["FULL", "Full day", null, "Entire session 09:15 → 15:40 IST"],
  ["4H", "4h", 240, "Last 4 hours of ticks"],
  ["2H", "2h", 120, "Last 2 hours of ticks"],
  ["1H", "1h", 60, "Last 60 minutes"],
  ["30M", "30m", 30, "Last 30 minutes"],
  ["15M", "15m", 15, "Last 15 minutes"],
  ["5M", "5m", 5, "Last 5 minutes — tick detail"],
];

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
  return kept.slice(-6000);
}

function fmtAxisMinute(m) {
  const totalSec = Math.round(m * 60);
  const h = Math.floor(totalSec / 3600);
  const mm = Math.floor((totalSec % 3600) / 60);
  const ss = totalSec % 60;
  if (ss === 0) return `${String(h).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
  return `${String(h).padStart(2, "0")}:${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
}

/**
 * Live broker Net PnL / MTM — tick-by-tick, rich time filters, crosshair X/Y.
 */
export default function NetPnlChart({ samples, fmt, height = 280 }) {
  const [range, setRange] = useState("FULL");
  const [showDD, setShowDD] = useState(true);
  const [hover, setHover] = useState(null);
  const svgRef = useRef(null);

  const day = nowIstParts().date;
  const allTicks = useMemo(
    () =>
      (samples || [])
        .filter((s) => s.date === day && Number.isFinite(s.pnl))
        .sort((a, b) => (a.minute ?? 0) - (b.minute ?? 0)),
    [samples, day]
  );

  const withDD = useMemo(() => {
    let peak = -Infinity;
    return allTicks.map((s) => {
      peak = Math.max(peak, s.pnl);
      return { ...s, dd: s.pnl - peak };
    });
  }, [allTicks]);

  const rangeMin = RANGES.find((r) => r[0] === range)?.[2] ?? null;
  const lastMinute = withDD.length ? withDD[withDD.length - 1].minute : istMinutes();
  const winStart = rangeMin != null ? Math.max(SESSION_START, lastMinute - rangeMin) : SESSION_START;
  const winEnd = rangeMin != null ? Math.max(winStart + 1, lastMinute) : SESSION_END;

  const ticks = useMemo(
    () => withDD.filter((s) => s.minute >= winStart && s.minute <= winEnd),
    [withDD, winStart, winEnd]
  );

  const stats = useMemo(() => {
    if (!allTicks.length) return null;
    const vals = allTicks.map((s) => s.pnl);
    const last = vals[vals.length - 1];
    const hi = Math.max(...vals);
    const lo = Math.min(...vals);
    const maxDD = Math.min(...withDD.map((s) => s.dd), 0);
    return { last, hi, lo, maxDD, count: allTicks.length };
  }, [allTicks, withDD]);

  const w = 920;
  const h = height;
  const pad = { l: 62, r: 18, t: 16, b: 36 };
  const innerW = w - pad.l - pad.r;
  const innerH = h - pad.t - pad.b;

  const pnlVals = ticks.map((p) => p.pnl);
  const ddVals = showDD ? ticks.map((p) => p.dd) : [];
  let minV = Math.min(...(pnlVals.length ? pnlVals : [-1]), ...(ddVals.length ? ddVals : [0]), 0);
  let maxV = Math.max(...(pnlVals.length ? pnlVals : [1]), 0);
  if (minV === maxV) {
    minV -= 1;
    maxV += 1;
  }
  const span = maxV - minV || 1;
  const spanM = winEnd - winStart || 1;

  const xAt = (minute) => pad.l + ((minute - winStart) / spanM) * innerW;
  const yAt = (v) => pad.t + (1 - (v - minV) / span) * innerH;

  const pnlPath = ticks
    .map((p, idx) => `${idx === 0 ? "M" : "L"}${xAt(p.minute).toFixed(1)},${yAt(p.pnl).toFixed(1)}`)
    .join(" ");
  const ddPath = showDD
    ? ticks
        .map((p, idx) => `${idx === 0 ? "M" : "L"}${xAt(p.minute).toFixed(1)},${yAt(p.dd).toFixed(1)}`)
        .join(" ")
    : "";
  const ddArea =
    showDD && ticks.length
      ? `M${xAt(ticks[0].minute).toFixed(1)},${yAt(0).toFixed(1)} ` +
        ticks.map((p) => `L${xAt(p.minute).toFixed(1)},${yAt(p.dd).toFixed(1)}`).join(" ") +
        ` L${xAt(ticks[ticks.length - 1].minute).toFixed(1)},${yAt(0).toFixed(1)} Z`
      : "";

  const zeroY = yAt(0);
  const last = ticks.length ? ticks[ticks.length - 1] : null;
  const xTicks = [];
  const stepM = spanM > 240 ? 30 : spanM > 90 ? 15 : spanM > 20 ? 5 : 1;
  for (let m = Math.ceil(winStart / stepM) * stepM; m <= winEnd; m += stepM) xTicks.push(m);

  const onMove = (e) => {
    if (!ticks.length || !svgRef.current) return;
    const rect = svgRef.current.getBoundingClientRect();
    const px = ((e.clientX - rect.left) / rect.width) * w;
    const minute = winStart + ((px - pad.l) / innerW) * spanM;
    if (minute < winStart || minute > winEnd) {
      setHover(null);
      return;
    }
    let best = ticks[0];
    let bestDist = Math.abs(ticks[0].minute - minute);
    for (let i = 1; i < ticks.length; i++) {
      const d = Math.abs(ticks[i].minute - minute);
      if (d < bestDist) {
        best = ticks[i];
        bestDist = d;
      }
    }
    setHover({
      ...best,
      x: xAt(best.minute),
      y: yAt(best.pnl),
      yDd: yAt(best.dd),
    });
  };

  const readoutLeft = hover
    ? Math.min(Math.max(hover.x + 12, pad.l), w - pad.r - 168)
    : 0;
  const readoutTop = hover ? Math.max(pad.t, hover.y - 52) : 0;

  return (
    <div className="pnl-chart-wrap">
      <div className="pnl-chart-head">
        <div className="pnl-chart-title-row">
          <strong>Net PnL · live MTM</strong>
          <HelpTip
            title="Net PnL chart"
            how="Tick-by-tick broker MTM for today's IST session. Hover the chart to read exact time (X) and PnL (Y). Use the time filters to zoom the window."
            steps={[
              "FULL = whole session 09:15–15:40 IST",
              "5m / 15m / … zoom into the latest window",
              "Drawdown shows distance below the running peak",
            ]}
          />
        </div>
        <span className="muted">
          Broker terminal · IST {fmtAxisMinute(winStart)} → {fmtAxisMinute(Math.min(winEnd, SESSION_END))} ·{" "}
          {ticks.length} ticks
          {stats ? ` · ${stats.count} today` : ""}
        </span>
      </div>

      <div className="pnl-chart-tools">
        <div className="pnl-range-bar" role="group" aria-label="Time filter">
          <span className="pnl-range-label">Time</span>
          {RANGES.map(([id, label, , tip]) => (
            <HelpTip key={id} title={`Time filter · ${label}`} how={tip} placement="below">
              <button
                type="button"
                className={`pct-chip pnl-range-chip ${range === id ? "active" : ""}`}
                onClick={() => setRange(id)}
              >
                {label}
              </button>
            </HelpTip>
          ))}
        </div>
        <HelpTip
          title="Drawdown curve"
          how="Dashed red line = how far Net PnL sits below the session peak (max adverse excursion). Toggle off to focus on raw MTM."
        >
          <button
            type="button"
            className={`pct-chip roll ${showDD ? "active" : ""}`}
            onClick={() => setShowDD((v) => !v)}
          >
            Drawdown
          </button>
        </HelpTip>
        {stats && (
          <span className="pnl-stats mono">
            <span className={stats.last >= 0 ? "pnl-pos" : "pnl-neg"}>
              Now {fmt ? fmt(stats.last, 0) : stats.last}
            </span>
            {" · "}High {fmt ? fmt(stats.hi, 0) : stats.hi}
            {" · "}Low {fmt ? fmt(stats.lo, 0) : stats.lo}
            {" · "}
            <span className="pnl-neg">Max DD {fmt ? fmt(stats.maxDD, 0) : stats.maxDD}</span>
          </span>
        )}
      </div>

      <div className="pnl-chart-stage">
        <svg
          ref={svgRef}
          viewBox={`0 0 ${w} ${h}`}
          className="pnl-chart"
          role="img"
          aria-label="Net PnL tick chart"
          onMouseMove={onMove}
          onMouseLeave={() => setHover(null)}
        >
          <rect
            x={pad.l}
            y={pad.t}
            width={innerW}
            height={innerH}
            fill="transparent"
            className="pnl-chart-hit"
          />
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
            <text key={m} x={xAt(m)} y={h - 8} textAnchor="middle" className="pnl-chart-label">
              {fmtAxisMinute(m)}
            </text>
          ))}
          {ddArea && <path d={ddArea} fill="rgba(180, 35, 24, 0.10)" stroke="none" />}
          {ddPath && (
            <path
              d={ddPath}
              fill="none"
              stroke="rgba(180, 35, 24, 0.55)"
              strokeWidth="1.1"
              strokeDasharray="3 2"
            />
          )}
          {pnlPath && (
            <path
              d={pnlPath}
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
            />
          )}
          {hover && (
            <g className="pnl-crosshair" pointerEvents="none">
              <line
                x1={hover.x}
                x2={hover.x}
                y1={pad.t}
                y2={h - pad.b}
                stroke="rgba(40,55,70,0.55)"
                strokeWidth="1"
                strokeDasharray="3 3"
              />
              <line
                x1={pad.l}
                x2={w - pad.r}
                y1={hover.y}
                y2={hover.y}
                stroke="rgba(40,55,70,0.35)"
                strokeWidth="1"
                strokeDasharray="3 3"
              />
              <circle
                cx={hover.x}
                cy={hover.y}
                r="4.5"
                fill={hover.pnl >= 0 ? "var(--ok)" : "var(--danger)"}
                stroke="#fff"
                strokeWidth="1.5"
              />
              {showDD && (
                <circle
                  cx={hover.x}
                  cy={hover.yDd}
                  r="3"
                  fill="rgba(180, 35, 24, 0.85)"
                  stroke="#fff"
                  strokeWidth="1"
                />
              )}
            </g>
          )}
        </svg>
        {hover && (
          <div
            className="pnl-hover-readout mono"
            style={{ left: `${(readoutLeft / w) * 100}%`, top: `${(readoutTop / h) * 100}%` }}
          >
            <div className="pnl-hover-x">X · {fmtAxisMinute(hover.minute)} IST</div>
            <div className={`pnl-hover-y ${hover.pnl >= 0 ? "pnl-pos" : "pnl-neg"}`}>
              Y · Net PnL {fmt ? fmt(hover.pnl) : hover.pnl}
            </div>
            {showDD && (
              <div className="pnl-hover-dd pnl-neg">
                DD {fmt ? fmt(hover.dd) : hover.dd}
              </div>
            )}
          </div>
        )}
      </div>
      {!ticks.length && (
        <div className="muted" style={{ padding: "4px 2px 8px" }}>
          Waiting for live broker MTM ticks during market hours…
        </div>
      )}
    </div>
  );
}
