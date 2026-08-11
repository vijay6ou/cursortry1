import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";

const COL_DEFS = [
  { key: "ltp", label: "LTP", defaultOn: true },
  { key: "bid", label: "Bid", defaultOn: true },
  { key: "ask", label: "Ask", defaultOn: true },
  { key: "oi", label: "OI", defaultOn: false },
  { key: "volume", label: "Vol", defaultOn: false },
  { key: "delta", label: "Δ", defaultOn: true },
  { key: "gamma", label: "Γ", defaultOn: false },
  { key: "theta", label: "Θ", defaultOn: false },
  { key: "vega", label: "Vega", defaultOn: false },
  { key: "iv", label: "IV%", defaultOn: false },
];

function fmt(n, d = 2) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
  return Number(n).toLocaleString("en-IN", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  });
}

function fmtInt(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
  return Number(n).toLocaleString("en-IN", { maximumFractionDigits: 0 });
}

function cellVal(side, key) {
  if (!side) return "—";
  const v = side[key];
  if (key === "oi" || key === "volume") return fmtInt(v);
  if (key === "delta" || key === "gamma") return fmt(v, 3);
  if (key === "iv") return fmt(v, 1);
  return fmt(v);
}

function legKey(leg) {
  return `${leg.option_type}|${leg.strike}|${leg.transaction}|${leg.trading_symbol}`;
}

export default function OptionChainPanel({
  underlyings,
  isLive = false,
  connLive = false,
  onNotify,
}) {
  const [symbol, setSymbol] = useState("NIFTY");
  const [expiry, setExpiry] = useState("");
  const [expiries, setExpiries] = useState([]);
  const [chain, setChain] = useState(null);
  const [lots, setLots] = useState(1);
  const [product, setProduct] = useState("NRML");
  const [strategyMode, setStrategyMode] = useState(false);
  const [cols, setCols] = useState(() =>
    Object.fromEntries(COL_DEFS.map((c) => [c.key, c.defaultOn]))
  );
  const [basket, setBasket] = useState([]);
  const [flash, setFlash] = useState(null);

  const activeCols = COL_DEFS.filter((c) => cols[c.key]);

  useEffect(() => {
    api.expiries(symbol).then((ex) => {
      setExpiries(ex);
      setExpiry(ex[0] || "");
    });
    setBasket([]);
  }, [symbol]);

  useEffect(() => {
    if (!strategyMode) setBasket([]);
  }, [strategyMode]);

  useEffect(() => {
    if (!expiry) return;
    let dead = false;
    let inflight = false;
    const load = () => {
      if (dead || inflight) return;
      // Skip refresh while tab is hidden — keep clicks snappy
      if (typeof document !== "undefined" && document.hidden) return;
      inflight = true;
      api
        .chain(symbol, expiry)
        .then((c) => {
          if (!dead) setChain(c);
        })
        .catch(() => {})
        .finally(() => {
          inflight = false;
        });
    };
    load();
    const id = setInterval(load, 2500);
    return () => {
      dead = true;
      clearInterval(id);
    };
  }, [symbol, expiry]);

  const strikes = useMemo(() => {
    if (!chain?.chain) return [];
    const map = new Map();
    for (const row of chain.chain) {
      if (!map.has(row.strike)) map.set(row.strike, { strike: row.strike });
      map.get(row.strike)[row.type] = row;
    }
    return [...map.values()].sort((a, b) => a.strike - b.strike);
  }, [chain]);

  const strikeList = useMemo(() => strikes.map((s) => s.strike), [strikes]);

  const atm = chain?.atm;
  const spot = chain?.spot;
  const lotSize = chain?.lot_size || 1;
  const qtyPerLotMult = Math.max(1, Number(lots) || 1);
  const defaultQty = lotSize * qtyPerLotMult;

  const toggleCol = (key) => setCols((c) => ({ ...c, [key]: !c[key] }));

  const findContract = (optionType, strike) => {
    const row = strikes.find((s) => Number(s.strike) === Number(strike));
    return row?.[optionType] || null;
  };

  const placeLegs = (legs) => {
    if (!legs.length || !expiry) return;
    if (isLive && !connLive) {
      const text = "LIVE chain punch blocked — market feed is not LIVE";
      setFlash({ ok: false, text });
      setTimeout(() => setFlash((f) => (f && f.text === text ? null : f)), 5000);
      onNotify?.({ ok: false, text, res: null, legs });
      return;
    }
    if (
      isLive &&
      !window.confirm(
        `Place ${legs.length} LIVE chain order(s) on ${symbol}?\n\nReal money via Jainam.`
      )
    ) {
      return;
    }
    // Fire-and-forget: keep chain clickable for multi-order punching
    const body = {
      symbol,
      expiry,
      lot_multiplier: 1, // qty already baked into each leg.lots
      product,
      legs: legs.map((l) => ({
        trading_symbol: l.trading_symbol,
        transaction: l.transaction,
        option_type: l.option_type,
        strike: l.strike,
        lots: Math.max(1, Number(l.lots) || 1),
        exchange_instrument_id: l.exchange_instrument_id || undefined,
      })),
    };
    setBasket([]);
    api
      .quickTrade(body)
      .then((res) => {
        const legsMeta = body.legs.map((l) => {
          const match = (res.orders || []).find(
            (o) => o.trading_symbol === l.trading_symbol && o.transaction === l.transaction
          );
          return {
            ...l,
            qty: (l.lots || 1) * (res.lot_size || lotSize),
            product,
            status: match?.status,
            avg_price: match?.avg_price,
            filled_qty: match?.filled_qty,
            message: match?.message,
            id: match?.id,
          };
        });
        if (!res.ok) {
          const failed = (res.orders || [])
            .filter((o) => String(o.status || "").toUpperCase() === "REJECTED")
            .map(
              (o) =>
                `${o.transaction || ""} ${o.trading_symbol || "?"} qty ${o.qty}: ${
                  o.message || o.status
                }`
            )
            .join(" · ");
          const text = failed || `Quick trade failed · ${res.count || 0} leg(s)`;
          setFlash({ ok: false, text });
          setTimeout(() => setFlash((f) => (f && f.text === text ? null : f)), 5000);
          onNotify?.({ ok: false, text, res, legs: legsMeta });
        } else {
          setFlash(null);
          const detail = (res.orders || [])
            .map(
              (o) =>
                `${o.transaction} ${o.trading_symbol} qty ${o.qty}${
                  o.avg_price ? ` @ ${o.avg_price}` : ""
                } · ${o.status}`
            )
            .join(" | ");
          onNotify?.({
            ok: true,
            text: detail || `Placed ${res.count} leg(s) · ${product}`,
            res,
            legs: legsMeta,
          });
        }
      })
      .catch((e) => {
        const text = e.message || String(e);
        setFlash({ ok: false, text });
        setTimeout(() => setFlash((f) => (f && f.text === text ? null : f)), 5000);
        onNotify?.({ ok: false, text, legs: body.legs });
      });
  };

  const onBsClick = (sideObj, optionType, transaction) => {
    if (!sideObj) return;
    if (!strategyMode) {
      placeLegs([
        {
          trading_symbol: sideObj.trading_symbol,
          transaction,
          option_type: optionType,
          strike: sideObj.strike,
          exchange_instrument_id: sideObj.exchange_instrument_id,
          lots: qtyPerLotMult,
          ltp: sideObj.ltp,
        },
      ]);
      return;
    }
    // Strategy builder: add/replace in basket
    const entry = {
      trading_symbol: sideObj.trading_symbol,
      transaction,
      option_type: optionType,
      strike: sideObj.strike,
      exchange_instrument_id: sideObj.exchange_instrument_id || null,
      ltp: sideObj.ltp,
      lots: qtyPerLotMult,
    };
    setBasket((prev) => {
      const without = prev.filter(
        (p) =>
          !(
            p.option_type === entry.option_type &&
            Number(p.strike) === Number(entry.strike)
          )
      );
      const same = prev.find(
        (p) =>
          p.option_type === entry.option_type &&
          Number(p.strike) === Number(entry.strike) &&
          p.transaction === entry.transaction
      );
      if (same) return without; // toggle off
      return [...without, entry];
    });
  };

  const updateBasketLeg = (idx, patch) => {
    setBasket((prev) => {
      const next = [...prev];
      const cur = { ...next[idx], ...patch };
      // if strike/type changed, re-resolve trading symbol from chain
      if (patch.strike != null || patch.option_type != null) {
        const opt = cur.option_type;
        const st = cur.strike;
        const found = findContract(opt, st);
        if (found) {
          cur.trading_symbol = found.trading_symbol;
          cur.exchange_instrument_id = found.exchange_instrument_id || null;
          cur.ltp = found.ltp;
          cur.strike = found.strike;
        }
      }
      next[idx] = cur;
      return next;
    });
  };

  const removeBasket = (idx) => setBasket((prev) => prev.filter((_, i) => i !== idx));

  const isSelected = (sideObj, txn) =>
    strategyMode &&
    sideObj &&
    basket.some(
      (b) =>
        b.trading_symbol === sideObj.trading_symbol && b.transaction === txn
    );

  return (
    <div className="panel chain-panel">
      <div className="panel-head">
        <h2>Option Chain</h2>
        <div className="actions-row chain-controls">
          <select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
            {underlyings.map((u) => (
              <option key={u.symbol} value={u.symbol}>
                {u.symbol}
              </option>
            ))}
          </select>
          <select value={expiry} onChange={(e) => setExpiry(e.target.value)}>
            {expiries.map((e) => (
              <option key={e} value={e}>
                {e}
              </option>
            ))}
          </select>
          <label className="chain-lots">
            Lots ×
            <input
              type="number"
              min={1}
              max={100}
              value={lots}
              onChange={(e) => setLots(Math.max(1, Number(e.target.value) || 1))}
            />
            <span className="muted mono">
              (qty {fmtInt(defaultQty)} · lot {lotSize})
            </span>
          </label>
          <select value={product} onChange={(e) => setProduct(e.target.value)}>
            <option value="NRML">NRML</option>
            <option value="MIS">MIS</option>
          </select>
          <label className="chain-strategy-toggle">
            <input
              type="checkbox"
              checked={strategyMode}
              onChange={(e) => setStrategyMode(e.target.checked)}
            />
            Strategy builder
          </label>
          {chain && (
            <span className="pill chain-spot-pill">
              Spot <strong>{fmt(spot)}</strong>
              <span className="muted"> · ATM {fmt(atm, 0)}</span>
            </span>
          )}
        </div>
      </div>

      <div className="panel-body">
        <div className="chain-col-picker">
          <span className="muted">Columns</span>
          {COL_DEFS.map((c) => (
            <button
              key={c.key}
              type="button"
              className={`chip ${cols[c.key] ? "on" : ""}`}
              onClick={() => toggleCol(c.key)}
            >
              {c.label}
            </button>
          ))}
          <span className="hint-inline">
            {strategyMode
              ? "B/S adds to strategy basket — review & edit before Place"
              : "B/S places that leg immediately"}
          </span>
        </div>

        {flash && (
          <div className={`banner ${flash.ok ? "ok" : "err"}`} style={{ marginBottom: 10 }}>
            {flash.text}
          </div>
        )}

        <div className="table-wrap chain-table-wrap">
          <table className="dense-table chain-table">
            <thead>
              <tr>
                <th className="act-col">CE</th>
                {activeCols.map((c) => (
                  <th key={`ce-${c.key}`} className="ce-col">
                    {c.label}
                  </th>
                ))}
                <th className="strike-col">Strike</th>
                {activeCols.map((c) => (
                  <th key={`pe-${c.key}`} className="pe-col">
                    {c.label}
                  </th>
                ))}
                <th className="act-col">PE</th>
              </tr>
            </thead>
            <tbody>
              {strikes.map((r) => {
                const isAtm =
                  atm != null && Math.abs(Number(r.strike) - Number(atm)) < 0.01;
                return (
                  <tr key={r.strike} className={isAtm ? "atm-row" : ""}>
                    <td className="act-col">
                      <div className="chain-bs">
                        <button
                          type="button"
                          className={`bs buy ${isSelected(r.CE, "BUY") ? "sel" : ""}`}
                          disabled={!r.CE}
                          onClick={() => onBsClick(r.CE, "CE", "BUY")}
                        >
                          B
                        </button>
                        <button
                          type="button"
                          className={`bs sell ${isSelected(r.CE, "SELL") ? "sel" : ""}`}
                          disabled={!r.CE}
                          onClick={() => onBsClick(r.CE, "CE", "SELL")}
                        >
                          S
                        </button>
                      </div>
                    </td>
                    {activeCols.map((c) => (
                      <td key={`ce-${r.strike}-${c.key}`} className="mono ce-col">
                        {cellVal(r.CE, c.key)}
                      </td>
                    ))}
                    <td className="strike-col mono">
                      <div className="strike-cell">
                        <span className="strike-val">{fmt(r.strike, 0)}</span>
                        {isAtm && (
                          <span className="atm-spot" title="Live index at ATM">
                            {fmt(spot)}
                          </span>
                        )}
                      </div>
                    </td>
                    {activeCols.map((c) => (
                      <td key={`pe-${r.strike}-${c.key}`} className="mono pe-col">
                        {cellVal(r.PE, c.key)}
                      </td>
                    ))}
                    <td className="act-col">
                      <div className="chain-bs">
                        <button
                          type="button"
                          className={`bs buy ${isSelected(r.PE, "BUY") ? "sel" : ""}`}
                          disabled={!r.PE}
                          onClick={() => onBsClick(r.PE, "PE", "BUY")}
                        >
                          B
                        </button>
                        <button
                          type="button"
                          className={`bs sell ${isSelected(r.PE, "SELL") ? "sel" : ""}`}
                          disabled={!r.PE}
                          onClick={() => onBsClick(r.PE, "PE", "SELL")}
                        >
                          S
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {strategyMode && (
          <div className="chain-basket strategy-review">
            <div className="chain-basket-head">
              <div>
                <strong>Strategy order ticket</strong>
                <div className="muted" style={{ fontSize: "0.8rem", marginTop: 2 }}>
                  {basket.length
                    ? `${basket.length} leg(s) ready — edit lots / strike / side before placing`
                    : "Select B/S on the chain to build a multi-leg strategy"}
                </div>
              </div>
              <div className="actions-row">
                <button
                  type="button"
                  className="btn"
                  disabled={!basket.length}
                  onClick={() => setBasket([])}
                >
                  Clear
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!basket.length}
                  onClick={() => placeLegs(basket)}
                >
                  {`Place ${basket.length || ""} leg${basket.length === 1 ? "" : "s"}`}
                </button>
              </div>
            </div>

            {basket.length > 0 && (
              <div className="table-wrap" style={{ marginTop: 10 }}>
                <table className="dense-table strategy-ticket-table">
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>Side</th>
                      <th>Type</th>
                      <th>Strike</th>
                      <th>Lots</th>
                      <th>Qty</th>
                      <th>LTP</th>
                      <th>Symbol</th>
                      <th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {basket.map((b, idx) => (
                      <tr key={legKey(b) + idx}>
                        <td className="mono">{idx + 1}</td>
                        <td>
                          <select
                            className={`side-select ${b.transaction}`}
                            value={b.transaction}
                            onChange={(e) =>
                              updateBasketLeg(idx, { transaction: e.target.value })
                            }
                          >
                            <option>BUY</option>
                            <option>SELL</option>
                          </select>
                        </td>
                        <td>
                          <select
                            value={b.option_type}
                            onChange={(e) =>
                              updateBasketLeg(idx, { option_type: e.target.value })
                            }
                          >
                            <option>CE</option>
                            <option>PE</option>
                          </select>
                        </td>
                        <td>
                          <select
                            value={b.strike}
                            onChange={(e) =>
                              updateBasketLeg(idx, { strike: Number(e.target.value) })
                            }
                          >
                            {strikeList.map((s) => (
                              <option key={s} value={s}>
                                {fmt(s, 0)}
                              </option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <input
                            className="num-sm"
                            type="number"
                            min={1}
                            value={b.lots}
                            onChange={(e) =>
                              updateBasketLeg(idx, {
                                lots: Math.max(1, Number(e.target.value) || 1),
                              })
                            }
                          />
                        </td>
                        <td className="mono">
                          {fmtInt(lotSize * Math.max(1, Number(b.lots) || 1))}
                        </td>
                        <td className="mono">{fmt(b.ltp)}</td>
                        <td className="mono muted" style={{ fontSize: "0.75rem" }}>
                          {b.trading_symbol}
                        </td>
                        <td>
                          <button
                            type="button"
                            className="linkish"
                            onClick={() => removeBasket(idx)}
                          >
                            remove
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
