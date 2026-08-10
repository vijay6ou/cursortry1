import React from "react";

/**
 * Stoxxo-style dense multi-leg configuration grid.
 * One row per leg with inline B/S, CE/PE, strike, Tgt/SL %, trail, actions.
 */
export default function LegsDenseGrid({
  legs,
  enums,
  lotSize = 1,
  updateLeg,
  removeLeg,
  addLeg,
}) {
  const strikeOpts = enums?.relative_strikes || [
    "ATM",
    "ITM1",
    "ITM2",
    "ITM3",
    "ITM4",
    "ITM5",
    "OTM1",
    "OTM2",
    "OTM3",
    "OTM4",
    "OTM5",
  ];
  const tgtTypes = enums?.target_sl_types || [
    "None",
    "Premium",
    "AbsolutePremium",
    "Underlying",
    "CombinedProfit",
    "CombinedLoss",
  ];
  const onActions = enums?.on_actions || [
    "None",
    "SqOff_Current_Portfolio",
    "ReExecute",
    "ReEntry",
    "Keep_Leg_Running",
  ];

  return (
    <div className="legs-dense">
      <div className="legs-dense-bar">
        <button type="button" className="btn btn-primary" onClick={addLeg}>
          + Add Leg
        </button>
        <span className="muted mono">{legs.length} legs</span>
        <span className="hint-inline">
          Premium Tgt/SL % = profit/loss vs entry (SELL Tgt 65% exits at 35% of premium; SL 125% at
          225%). On Target / On SL run after the leg exits — use SqOff_Current_Portfolio only when
          the whole book should close.
        </span>
      </div>
      <div className="table-wrap dense-scroll">
        <table className="dense-table legs-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>Idle</th>
              <th>B/S</th>
              <th>CE/PE</th>
              <th>Lots</th>
              <th>Qty</th>
              <th>Strike</th>
              <th>W&amp;T</th>
              <th>Hedge</th>
              <th>Tgt Type</th>
              <th>Tgt</th>
              <th>Trail Tgt</th>
              <th>SL Type</th>
              <th>SL</th>
              <th>Trail SL</th>
              <th>SL Wait</th>
              <th>On Target</th>
              <th>→Leg</th>
              <th>On SL</th>
              <th>→Leg</th>
              <th>Start</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {legs.map((leg, idx) => (
              <tr key={leg.id} className={leg.idle ? "row-idle" : ""}>
                <td className="mono">#{leg.id}</td>
                <td>
                  <input
                    type="checkbox"
                    checked={!!leg.idle}
                    onChange={(e) => updateLeg(idx, "idle", e.target.checked)}
                    title="Idle — waits for Execute_Leg"
                  />
                </td>
                <td>
                  <select
                    className={`side-select ${leg.transaction}`}
                    value={leg.transaction}
                    onChange={(e) => updateLeg(idx, "transaction", e.target.value)}
                  >
                    <option>BUY</option>
                    <option>SELL</option>
                  </select>
                </td>
                <td>
                  <select
                    value={leg.option_type}
                    onChange={(e) => updateLeg(idx, "option_type", e.target.value)}
                  >
                    <option>CE</option>
                    <option>PE</option>
                    <option>FUT</option>
                  </select>
                </td>
                <td>
                  <input
                    className="num-sm"
                    type="number"
                    min={1}
                    value={leg.lots}
                    onChange={(e) => updateLeg(idx, "lots", Number(e.target.value))}
                    title={`Lots (qty = lots × ${lotSize})`}
                  />
                </td>
                <td className="mono muted" title={`lot size ${lotSize}`}>
                  {(Number(leg.lots) || 1) * (Number(lotSize) || 1)}
                </td>
                <td>
                  <select
                    value={leg.relative_strike || "ATM"}
                    onChange={(e) => updateLeg(idx, "relative_strike", e.target.value)}
                    title="Move close (ATM/ITM) or far (OTM) from ATM"
                  >
                    {strikeOpts.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </td>
                <td>
                  <input
                    className="num-md"
                    placeholder="-1%"
                    value={leg.wait_and_trade || ""}
                    onChange={(e) => updateLeg(idx, "wait_and_trade", e.target.value || null)}
                  />
                </td>
                <td>
                  <input
                    type="checkbox"
                    checked={!!leg.hedge_required}
                    onChange={(e) => updateLeg(idx, "hedge_required", e.target.checked)}
                  />
                </td>
                <td>
                  <select
                    value={leg.target_type}
                    onChange={(e) => updateLeg(idx, "target_type", e.target.value)}
                  >
                    {tgtTypes.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </td>
                <td>
                  <input
                    className="num-md tgt-val"
                    placeholder="65%"
                    value={leg.target_value || ""}
                    onChange={(e) => updateLeg(idx, "target_value", e.target.value || null)}
                  />
                </td>
                <td>
                  <input
                    className="num-sm"
                    type="number"
                    placeholder="0"
                    value={leg.profit_lock?.trail_by ?? ""}
                    onChange={(e) =>
                      updateLeg(idx, "profit_lock", {
                        ...(leg.profit_lock || {}),
                        trail_by: e.target.value === "" ? null : Number(e.target.value),
                      })
                    }
                  />
                </td>
                <td>
                  <select
                    value={leg.sl_type}
                    onChange={(e) => updateLeg(idx, "sl_type", e.target.value)}
                  >
                    {tgtTypes.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </td>
                <td>
                  <input
                    className="num-md sl-val"
                    placeholder="125%"
                    value={leg.sl_value || ""}
                    onChange={(e) => updateLeg(idx, "sl_value", e.target.value || null)}
                  />
                </td>
                <td>
                  <input
                    className="num-md"
                    placeholder="3%"
                    value={leg.sl_trail?.trail_sl_by || ""}
                    onChange={(e) =>
                      updateLeg(idx, "sl_trail", {
                        ...(leg.sl_trail || {}),
                        trail_sl_by: e.target.value || null,
                      })
                    }
                  />
                </td>
                <td>
                  <input
                    className="num-sm"
                    type="number"
                    value={leg.sl_wait_seconds ?? ""}
                    onChange={(e) =>
                      updateLeg(
                        idx,
                        "sl_wait_seconds",
                        e.target.value === "" ? null : Number(e.target.value)
                      )
                    }
                  />
                </td>
                <td>
                  <select
                    value={leg.on_target}
                    onChange={(e) => updateLeg(idx, "on_target", e.target.value)}
                  >
                    {onActions.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </td>
                <td>
                  <select
                    className="num-sm"
                    value={leg.on_target_leg_id ?? ""}
                    disabled={
                      !(leg.on_target === "SqOff_Leg" || leg.on_target === "Execute_Leg")
                    }
                    onChange={(e) =>
                      updateLeg(
                        idx,
                        "on_target_leg_id",
                        e.target.value === "" ? null : Number(e.target.value)
                      )
                    }
                  >
                    <option value="">—</option>
                    {legs
                      .filter((l) => l.id !== leg.id)
                      .map((l) => (
                        <option key={l.id} value={l.id}>
                          #{l.id}
                        </option>
                      ))}
                  </select>
                </td>
                <td>
                  <select
                    value={leg.on_sl}
                    onChange={(e) => updateLeg(idx, "on_sl", e.target.value)}
                  >
                    {onActions.map((s) => (
                      <option key={s}>{s}</option>
                    ))}
                  </select>
                </td>
                <td>
                  <select
                    className="num-sm"
                    value={leg.on_sl_leg_id ?? ""}
                    disabled={!(leg.on_sl === "SqOff_Leg" || leg.on_sl === "Execute_Leg")}
                    onChange={(e) =>
                      updateLeg(
                        idx,
                        "on_sl_leg_id",
                        e.target.value === "" ? null : Number(e.target.value)
                      )
                    }
                  >
                    <option value="">—</option>
                    {legs
                      .filter((l) => l.id !== leg.id)
                      .map((l) => (
                        <option key={l.id} value={l.id}>
                          #{l.id}
                        </option>
                      ))}
                  </select>
                </td>
                <td>
                  <input
                    className="num-md"
                    placeholder="00:00:00"
                    value={leg.start_time || ""}
                    onChange={(e) => updateLeg(idx, "start_time", e.target.value || null)}
                  />
                </td>
                <td>
                  <button
                    type="button"
                    className="btn-icon danger"
                    title="Remove leg"
                    onClick={() => removeLeg(idx)}
                  >
                    ✕
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
