import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";

const LIVE_PHRASE = "I_UNDERSTAND_LIVE_ORDERS";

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
  return `${leg.trading_symbol}|${leg.transaction}`;
}

export default function OptionChainPanel({ underlyings, isLive = false, onNotify }) {
  const [symbol, setSymbol] = useState("NIFTY");
  const [expiry, setExpiry] = useState("");
  const [expiries, setExpiries] = useState([]);
  const [chain, setChain] = useState(null);
  const [lots, setLots] = useState(1);
  const [product, setProduct] = useState("NRML");
  const [cols, setCols] = useState(() =>
    Object.fromEntries(COL_DEFS.map((c) => [c.key, c.defaultOn]))
  );
  const [basket, setBasket] = useState([]); // {trading_symbol, transaction, option_type, strike, exchange_instrument_id, ltp}
  const [busy, setBusy] = useState(false);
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
    if (!expiry) return;
    let dead = false;
    const load = () =>
      api
        .chain(symbol, expiry)
        .then((c) => {
          if (!dead) setChain(c);
        })
        .catch(() => {});
    load();
    const id = setInterval(load, 1500);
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

  const atm = chain?.atm;
  const spot = chain?.spot;
  const lotSize = chain?.lot_size || 1;

  const toggleCol = (key) => setCols((c) => ({ ...c, [key]: !c[key] }));

  const upsertBasket = (sideObj, optionType, transaction) => {
    if (!sideObj?.trading_symbol) return;
    const entry = {
      trading_symbol: sideObj.trading_symbol,
      transaction,
      option_type: optionType,
      strike: sideObj.strike,
      exchange_instrument_id: sideObj.exchange_instrument_id || null,
      ltp: sideObj.ltp,
      lots: 1,
    };
    setBasket((prev) => {
      const sameSym = prev.filter((p) => p.trading_symbol !== entry.trading_symbol);
      const existing = prev.find(
        (p) => p.trading_symbol === entry.trading_symbol && p.transaction === transaction
      );
      // toggle off if same side already selected
      if (existing) return sameSym;
      // replace opposite side on same symbol
      return [...sameSym, entry];
    });
  };

  const removeBasket = (trading_symbol) => {
    setBasket((prev) => prev.filter((p) => p.trading_symbol !== trading_symbol));
  };

  const isSelected = (tsym, txn) =>
    basket.some((b) => b.trading_symbol === tsym && b.transaction === txn);

  const placeLegs = async (legs, { instant = false } = {}) => {
    if (!legs.length || !expiry) return;
    setBusy(true);
    setFlash(null);
    try {
      const body = {
        symbol,
        expiry,
        lot_multiplier: Math.max(1, Number(lots) || 1),
        product,
        legs: legs.map((l) => ({
          trading_symbol: l.trading_symbol,
          transaction: l.transaction,
          option_type: l.option_type,
          strike: l.strike,
          lots: l.lots || 1,
          exchange_instrument_id: l.exchange_instrument_id || undefined,
        })),
        confirm: isLive ? LIVE_PHRASE : undefined,
      };
      const res = await api.quickTrade(body);
      const msg = `Placed ${res.count} leg(s) · lot×${res.lot_multiplier} · qty/leg ${
        (res.lot_size || lotSize) * Math.max(1, Number(lots) || 1)
      }`;
      setFlash({ ok: res.ok, text: msg });
      onNotify?.({ ok: res.ok, text: msg });
      if (!instant) setBasket([]);
    } catch (e) {
      const text = e.message || String(e);
      setFlash({ ok: false, text });
      onNotify?.({ ok: false, text });
    } finally {
      setBusy(false);
    }
  };

  const placeBasket = () => placeLegs(basket);
  const placeOne = (sideObj, optionType, transaction) => {
    if (!sideObj) return;
    placeLegs(
      [
        {
          trading_symbol: sideObj.trading_symbol,
          transaction,
          option_type: optionType,
          strike: sideObj.strike,
          exchange_instrument_id: sideObj.exchange_instrument_id,
          lots: 1,
          ltp: sideObj.ltp,
        },
      ],
      { instant: true }
    );
  };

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
          </label>
          <select value={product} onChange={(e) => setProduct(e.target.value)}>
            <option value="NRML">NRML</option>
            <option value="MIS">MIS</option>
          </select>
          {chain && (
            <span className="pill chain-spot-pill">
              Spot <strong>{fmt(spot)}</strong>
              <span className="muted"> · ATM {fmt(atm, 0)}</span>
              <span className="muted"> · lot {lotSize}</span>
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
                          className={`bs buy ${
                            isSelected(r.CE?.trading_symbol, "BUY") ? "sel" : ""
                          }`}
                          disabled={busy || !r.CE}
                          title="Add CE BUY to basket (Alt+click = place now)"
                          onClick={(e) =>
                            e.altKey
                              ? placeOne(r.CE, "CE", "BUY")
                              : upsertBasket(r.CE, "CE", "BUY")
                          }
                        >
                          B
                        </button>
                        <button
                          type="button"
                          className={`bs sell ${
                            isSelected(r.CE?.trading_symbol, "SELL") ? "sel" : ""
                          }`}
                          disabled={busy || !r.CE}
                          title="Add CE SELL to basket (Alt+click = place now)"
                          onClick={(e) =>
                            e.altKey
                              ? placeOne(r.CE, "CE", "SELL")
                              : upsertBasket(r.CE, "CE", "SELL")
                          }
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
                          className={`bs buy ${
                            isSelected(r.PE?.trading_symbol, "BUY") ? "sel" : ""
                          }`}
                          disabled={busy || !r.PE}
                          title="Add PE BUY to basket (Alt+click = place now)"
                          onClick={(e) =>
                            e.altKey
                              ? placeOne(r.PE, "PE", "BUY")
                              : upsertBasket(r.PE, "PE", "BUY")
                          }
                        >
                          B
                        </button>
                        <button
                          type="button"
                          className={`bs sell ${
                            isSelected(r.PE?.trading_symbol, "SELL") ? "sel" : ""
                          }`}
                          disabled={busy || !r.PE}
                          title="Add PE SELL to basket (Alt+click = place now)"
                          onClick={(e) =>
                            e.altKey
                              ? placeOne(r.PE, "PE", "SELL")
                              : upsertBasket(r.PE, "PE", "SELL")
                          }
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

        <div className="chain-basket">
          <div className="chain-basket-head">
            <strong>Basket</strong>
            <span className="muted">
              {basket.length
                ? `${basket.length} leg(s) · lots ×${lots} · qty/leg ${
                    lotSize * Math.max(1, Number(lots) || 1)
                  }`
                : "Click B/S to add · Alt+click to place instantly"}
            </span>
            <div className="actions-row">
              <button type="button" className="ghost" disabled={!basket.length} onClick={() => setBasket([])}>
                Clear
              </button>
              <button
                type="button"
                className="primary"
                disabled={busy || !basket.length}
                onClick={placeBasket}
              >
                {busy ? "Placing…" : `Place ${basket.length || ""} leg${basket.length === 1 ? "" : "s"}`}
              </button>
            </div>
          </div>
          {basket.length > 0 && (
            <ul className="chain-basket-list">
              {basket.map((b) => (
                <li key={legKey(b)}>
                  <span className={b.transaction === "BUY" ? "pnl-pos" : "pnl-neg"}>
                    {b.transaction}
                  </span>{" "}
                  <strong>
                    {b.option_type} {fmt(b.strike, 0)}
                  </strong>{" "}
                  <span className="muted mono">@{fmt(b.ltp)}</span>
                  <button type="button" className="linkish" onClick={() => removeBasket(b.trading_symbol)}>
                    remove
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
