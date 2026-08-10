import React, { useState } from "react";
import { PCT_CHIPS } from "./TableTools";
import HelpTip from "./HelpTip";

const REL_STRIKES = [
  "ATM",
  "ATM+1",
  "ATM+2",
  "ATM-1",
  "ATM-2",
  "ITM1",
  "ITM2",
  "ITM3",
  "OTM1",
  "OTM2",
  "OTM3",
];

const blankAddLeg = () => ({
  transaction: "SELL",
  option_type: "CE",
  lots: 1,
  relative_strike: "ATM",
  strike: "",
  idle: false,
});

/**
 * Controls for a saved/running portfolio: re-execute, per-leg add/exit qty, add/delete legs.
 */
export default function RunningAdjust({
  selected,
  selectedId,
  busy,
  isLive,
  livePhrase,
  fmt,
  pnlClass,
  act,
  api,
}) {
  const [addLeg, setAddLeg] = useState(blankAddLeg);
  const [enterNow, setEnterNow] = useState(true);
  const [customQty, setCustomQty] = useState("1");

  if (!selected || !selectedId) return null;

  const status = selected.status;
  const running = ["Active", "Executing", "Monitoring"].includes(status);
  const canReexec = ["SquaredOff", "Completed", "Failed", "Disabled", "Active", "Executing", "Monitoring"].includes(
    status
  );

  const confirm = isLive ? livePhrase : undefined;

  const portfolioCtx = () => ({
    portfolio_id: selectedId,
    portfolio_name: selected.config?.name,
    symbol: selected.config?.symbol,
    status: selected.status,
    pnl: selected.pnl,
    legs_before: (selected.legs || []).map((l) => ({
      leg_id: l.config?.id,
      transaction: l.config?.transaction,
      option_type: l.config?.option_type,
      strike: l.resolved_strike ?? l.config?.strike ?? l.config?.relative_strike,
      lots: l.config?.lots,
      filled_qty: l.filled_qty,
      status: l.status,
      avg_entry_price: l.avg_entry_price,
      trading_symbol: l.trading_symbol,
      pnl: l.pnl,
    })),
  });

  const partLeg = (legId, pct, action) => {
    const leg = (selected.legs || []).find((l) => l.config?.id === legId);
    act(
      () =>
        api.part({
          portfolio_id: selectedId,
          leg_id: legId,
          value: pct,
          action,
        }),
      `Leg ${legId} ${action} ${pct}`,
      {
        kind: "adjust",
        details: {
          ...portfolioCtx(),
          action,
          value: pct,
          leg_id: legId,
          trading_symbol: leg?.trading_symbol,
          side: leg?.config?.transaction,
          option_type: leg?.config?.option_type,
          strike: leg?.resolved_strike ?? leg?.config?.strike,
          open_qty: leg?.filled_qty,
        },
      }
    );
  };

  const submitAddLeg = () => {
    const leg = {
      transaction: addLeg.transaction,
      option_type: addLeg.option_type,
      lots: Number(addLeg.lots) || 1,
      idle: !!addLeg.idle,
      relative_strike: addLeg.strike ? null : addLeg.relative_strike || "ATM",
      strike: addLeg.strike ? Number(addLeg.strike) : null,
      target_type: "Premium",
      target_value: "65%",
      sl_type: "Premium",
      sl_value: "125%",
      on_target: "SqOff_Current_Portfolio",
      on_sl: "SqOff_Current_Portfolio",
    };
    act(
      () => api.addPortfolioLeg(selectedId, leg, enterNow && running, confirm),
      `Added leg · ${leg.transaction} ${leg.option_type}`,
      {
        kind: "adjust",
        details: {
          ...portfolioCtx(),
          action: "add_leg",
          enter_now: enterNow && running,
          new_leg: leg,
        },
      }
    ).then(() => setAddLeg(blankAddLeg()));
  };

  return (
    <div className="running-adjust">
      <div className="running-adjust-head">
        <strong>Running Adjust</strong>
        <HelpTip
          title="Running Adjust"
          how="Change qty / legs on a live book without rewriting the template. ±% chips add or exit only that slice; Tgt/SL re-baseline to the adjusted fills. Every adjust is logged in Activity with before/after legs."
        />
        <span className="muted">
          Adjust qty / legs — changes only touch the adjusted amount, and Tgt/SL
          re-baseline to the adjusted book (Save Adjust to confirm)
        </span>
      </div>

      <div className="actions-row" style={{ alignItems: "center" }}>
        <HelpTip
          title="Re-execute"
          how="Clones this portfolio into a fresh copy and punches the copy. The current book (fills/PnL) stays untouched — use when you want another entry, not when adjusting this one."
        >
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !canReexec}
            onClick={() =>
              act(
                () => api.reexecute(selectedId, confirm),
                isLive ? "LIVE re-execute (fresh copy)" : "Re-executed (fresh copy)",
                {
                  kind: "execute",
                  details: { ...portfolioCtx(), action: "reexecute", live: !!isLive },
                }
              )
            }
          >
            Re-execute
          </button>
        </HelpTip>
        <HelpTip
          title="Save Adjust"
          how="Commits part-entered/exited quantities into leg lots so Target/SL and value math use the new book. Usually auto-runs after ±% — click if you want to force a re-baseline."
        >
          <button
            type="button"
            className="btn"
            disabled={busy}
            onClick={() =>
              act(() => api.syncQty(selectedId), "Adjusted qty saved — Tgt/SL on new values", {
                kind: "adjust",
                details: { ...portfolioCtx(), action: "sync_qty" },
              })
            }
          >
            Save Adjust
          </button>
        </HelpTip>
        <span className="pct-label">All legs</span>
        {PCT_CHIPS.map((pct) => (
          <button
            key={`all-add-${pct}`}
            type="button"
            className="pct-chip add"
            disabled={busy}
            onClick={() =>
              act(
                () =>
                  api.part({
                    portfolio_id: selectedId,
                    value: pct,
                    action: "entry",
                  }),
                `Add qty ${pct}`,
                {
                  kind: "adjust",
                  details: { ...portfolioCtx(), action: "entry", value: pct, scope: "all_legs" },
                }
              )
            }
          >
            +{pct}
          </button>
        ))}
        {PCT_CHIPS.map((pct) => (
          <button
            key={`all-ex-${pct}`}
            type="button"
            className="pct-chip danger"
            disabled={busy}
            onClick={() =>
              act(
                () =>
                  api.part({
                    portfolio_id: selectedId,
                    value: pct,
                    action: "exit",
                  }),
                `Exit qty ${pct}`,
                {
                  kind: "adjust",
                  details: { ...portfolioCtx(), action: "exit", value: pct, scope: "all_legs" },
                }
              )
            }
          >
            −{pct}
          </button>
        ))}
        <input
          style={{ width: 72 }}
          value={customQty}
          onChange={(e) => setCustomQty(e.target.value)}
          placeholder="1 / 50%"
          title="Lots or percent"
        />
        <button
          type="button"
          className="btn"
          disabled={busy || !customQty}
          onClick={() =>
            act(
              () =>
                api.part({
                  portfolio_id: selectedId,
                  value: customQty,
                  action: "entry",
                }),
              `Add ${customQty}`,
              {
                kind: "adjust",
                details: {
                  ...portfolioCtx(),
                  action: "entry",
                  value: customQty,
                  scope: "all_legs",
                },
              }
            )
          }
        >
          Add qty
        </button>
        <button
          type="button"
          className="btn"
          disabled={busy || !customQty}
          onClick={() =>
            act(
              () =>
                api.part({
                  portfolio_id: selectedId,
                  value: customQty,
                  action: "exit",
                }),
              `Exit ${customQty}`,
              {
                kind: "adjust",
                details: {
                  ...portfolioCtx(),
                  action: "exit",
                  value: customQty,
                  scope: "all_legs",
                },
              }
            )
          }
        >
          Exit qty
        </button>
      </div>

      <div className="table-wrap">
        <table className="dense-table">
          <thead>
            <tr>
              <th>Leg</th>
              <th>Side</th>
              <th>Strike</th>
              <th>Lots</th>
              <th>Filled</th>
              <th>LTP</th>
              <th>Avg</th>
              <th>Status</th>
              <th>PnL</th>
              <th>Add qty</th>
              <th>Exit qty</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {(selected.legs || []).map((l) => {
              const id = l.config?.id;
              const openish = ["Open", "Partial", "Pending", "Idle"].includes(l.status);
              const exitish = ["Open", "Partial"].includes(l.status);
              return (
                <tr key={id}>
                  <td className="mono">{id}</td>
                  <td>
                    {l.config?.transaction} {l.config?.option_type}
                  </td>
                  <td className="mono">
                    {l.resolved_strike ?? l.config?.strike ?? l.config?.relative_strike ?? "—"}
                  </td>
                  <td className="mono">{l.config?.lots ?? "—"}</td>
                  <td className="mono">{l.filled_qty ?? 0}</td>
                  <td className="mono">{fmt(l.ltp)}</td>
                  <td className="mono">{fmt(l.avg_entry_price)}</td>
                  <td>
                    <span className={`badge ${l.status}`}>{l.status}</span>
                  </td>
                  <td className={`mono ${pnlClass(l.pnl)}`}>{fmt(l.pnl)}</td>
                  <td>
                    <div className="actions-row">
                      {PCT_CHIPS.map((pct) => (
                        <button
                          key={`a-${id}-${pct}`}
                          type="button"
                          className="pct-chip add"
                          disabled={busy || !openish}
                          onClick={() => partLeg(id, pct, "entry")}
                        >
                          {pct}
                        </button>
                      ))}
                    </div>
                  </td>
                  <td>
                    <div className="actions-row">
                      {PCT_CHIPS.map((pct) => (
                        <button
                          key={`x-${id}-${pct}`}
                          type="button"
                          className="pct-chip danger"
                          disabled={busy || !exitish}
                          onClick={() => partLeg(id, pct, "exit")}
                        >
                          {pct}
                        </button>
                      ))}
                    </div>
                  </td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-ghost"
                      disabled={busy}
                      title="Exit open qty then remove leg from portfolio"
                      onClick={() =>
                        act(
                          () => api.deletePortfolioLeg(selectedId, id, true, confirm),
                          `Deleted leg ${id}`,
                          {
                            kind: "adjust",
                            details: {
                              ...portfolioCtx(),
                              action: "delete_leg",
                              leg_id: id,
                              trading_symbol: l.trading_symbol,
                              side: l.config?.transaction,
                              option_type: l.config?.option_type,
                              strike: l.resolved_strike ?? l.config?.strike,
                              open_qty: l.filled_qty,
                            },
                          }
                        )
                      }
                    >
                      Del
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="add-leg-bar">
        <span className="pct-label">Add leg</span>
        <select
          value={addLeg.transaction}
          onChange={(e) => setAddLeg((a) => ({ ...a, transaction: e.target.value }))}
        >
          <option value="BUY">BUY</option>
          <option value="SELL">SELL</option>
        </select>
        <select
          value={addLeg.option_type}
          onChange={(e) => setAddLeg((a) => ({ ...a, option_type: e.target.value }))}
        >
          <option value="CE">CE</option>
          <option value="PE">PE</option>
        </select>
        <select
          value={addLeg.relative_strike}
          onChange={(e) => setAddLeg((a) => ({ ...a, relative_strike: e.target.value, strike: "" }))}
          disabled={!!addLeg.strike}
        >
          {REL_STRIKES.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        <input
          style={{ width: 88 }}
          placeholder="Strike"
          value={addLeg.strike}
          onChange={(e) => setAddLeg((a) => ({ ...a, strike: e.target.value }))}
          title="Absolute strike (overrides relative)"
        />
        <input
          style={{ width: 56 }}
          type="number"
          min={1}
          value={addLeg.lots}
          onChange={(e) => setAddLeg((a) => ({ ...a, lots: e.target.value }))}
          title="Lots"
        />
        <label className="chk">
          <input
            type="checkbox"
            checked={enterNow}
            onChange={(e) => setEnterNow(e.target.checked)}
          />
          Enter now
        </label>
        <button type="button" className="btn btn-primary" disabled={busy} onClick={submitAddLeg}>
          Add leg
        </button>
      </div>
    </div>
  );
}
