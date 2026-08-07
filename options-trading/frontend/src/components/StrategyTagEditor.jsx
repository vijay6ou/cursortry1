import React, { useState } from "react";

const FLAG_FIELDS = [
  ["buy_trades_first", "Buy Trades First", true],
  ["tgt_sl_on_per_lot", "Tgt / SL Per Lot", true],
  ["move_sl_to_cost", "Move SL to Cost", true],
  ["positional", "Positional Portfolio", false],
  ["implied_future", "Implied / Synthetic Futures", true],
  ["allow_far_strikes", "Allow Far Strikes", true],
  ["premium_greek_legs", "Premium / Greek Legs", true],
  ["leg_sl_at_broker", "Leg SL at Broker", false],
  ["trail_sl_only_after_move_to_cost", "Trail SL after Move to Cost", false],
  ["force_other_legs_on_wt", "Force other legs on W&T", false],
  ["range_breakout_enabled", "Range Breakout", false],
  ["dynamic_hedge_enabled", "Dynamic Hedge", false],
  ["trail_wait_and_trade", "Trail Wait & Trade", false],
  ["exit_sell_trades_first", "Exit Sell Trades First", true],
  ["on_complete_reexecute", "On Complete ReExecute", false],
];

/**
 * Full strategy-tag settings editor — source of truth for portfolio builder inheritance.
 */
export default function StrategyTagEditor({ draft, setDraft, onSave, onCancel, tagName }) {
  const [tab, setTab] = useState("flags");
  const set = (key, value) => setDraft((d) => ({ ...d, [key]: value }));

  return (
    <div className="group-defaults-editor">
      <h3>Strategy settings · {tagName}</h3>
      <p className="hint" style={{ marginTop: 0 }}>
        These apply to every portfolio under this tag. Builder inherits them; override only when needed.
      </p>
      <div className="drawer-tabs">
        {[
          ["flags", "Flags"],
          ["exec", "Execution"],
          ["legs", "Leg Tgt / SL"],
          ["combined", "Combined Tgt / SL"],
          ["extra", "Extra / Hedge"],
          ["other", "ReExec / Monitor"],
        ].map(([id, label]) => (
          <button
            key={id}
            type="button"
            className={tab === id ? "active" : ""}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "flags" && (
        <div className="grid-form">
          {FLAG_FIELDS.map(([key, label]) => (
            <div key={key} className="field checkbox">
              <label>
                <input
                  type="checkbox"
                  checked={!!draft[key]}
                  onChange={(e) => set(key, e.target.checked)}
                />{" "}
                {label}
              </label>
            </div>
          ))}
        </div>
      )}

      {tab === "exec" && (
        <div className="grid-form">
          <Field label="Product">
            <select value={draft.product || "MIS"} onChange={(e) => set("product", e.target.value)}>
              <option>MIS</option>
              <option>NRML</option>
            </select>
          </Field>
          <Field label="Default Lots">
            <input
              type="number"
              min={1}
              value={draft.default_lots ?? 1}
              onChange={(e) => set("default_lots", Number(e.target.value))}
            />
          </Field>
          <Field label="Execution Mode">
            <select
              value={draft.execution_mode || "Manual"}
              onChange={(e) => set("execution_mode", e.target.value)}
            >
              <option>Manual</option>
              <option>StartTime</option>
              <option>Premium</option>
              <option>Underlying</option>
            </select>
          </Field>
          <Field label="Legs Execution">
            <select
              value={draft.legs_execution || "Parallel"}
              onChange={(e) => set("legs_execution", e.target.value)}
            >
              <option>Parallel</option>
              <option>Sequential</option>
            </select>
          </Field>
          <Field label="On Leg Fail">
            <select
              value={draft.on_leg_fail || "ExitPlacedLegs"}
              onChange={(e) => set("on_leg_fail", e.target.value)}
            >
              <option>ExitPlacedLegs</option>
              <option>KeepPlacedLegs</option>
              <option>StopPortfolio</option>
            </select>
          </Field>
          <Field label="Entry Order">
            <select
              value={draft.entry_order_type || "MARKET"}
              onChange={(e) => set("entry_order_type", e.target.value)}
            >
              <option>MARKET</option>
              <option>LIMIT</option>
            </select>
          </Field>
          <Field label="Exit Order">
            <select
              value={draft.exit_order_type || "MARKET"}
              onChange={(e) => set("exit_order_type", e.target.value)}
            >
              <option>MARKET</option>
              <option>LIMIT</option>
            </select>
          </Field>
          <Field label="Strike Selection">
            <select
              value={draft.strike_selection || "Relative"}
              onChange={(e) => set("strike_selection", e.target.value)}
            >
              <option>Relative</option>
              <option>Absolute</option>
            </select>
          </Field>
          <Field label="Underlying">
            <select
              value={draft.underlying || "Spot"}
              onChange={(e) => set("underlying", e.target.value)}
            >
              <option>Spot</option>
              <option>Future</option>
            </select>
          </Field>
          <Field label="Price Type">
            <select
              value={draft.price_type || "LTP"}
              onChange={(e) => set("price_type", e.target.value)}
            >
              <option>LTP</option>
              <option>BidAsk</option>
              <option>BidAskAvg</option>
            </select>
          </Field>
          <Field label="Start Time">
            <input
              value={draft.start_time || "09:20:00"}
              onChange={(e) => set("start_time", e.target.value)}
            />
          </Field>
          <Field label="End Time">
            <input
              value={draft.end_time || "15:20:00"}
              onChange={(e) => set("end_time", e.target.value)}
            />
          </Field>
          <Field label="SqOff Time">
            <input
              value={draft.sqoff_time || "15:25:00"}
              onChange={(e) => set("sqoff_time", e.target.value)}
            />
          </Field>
        </div>
      )}

      {tab === "legs" && (
        <div className="grid-form">
          <Field label="Leg Target Type">
            <select
              value={draft.target_type || "Premium"}
              onChange={(e) => set("target_type", e.target.value)}
            >
              <option>None</option>
              <option>Premium</option>
              <option>Premium%</option>
              <option>UnderlyingPoints</option>
            </select>
          </Field>
          <Field label="Leg Target Value">
            <input
              placeholder="65%"
              value={draft.target_value ?? ""}
              onChange={(e) => set("target_value", e.target.value)}
            />
          </Field>
          <Field label="Leg SL Type">
            <select value={draft.sl_type || "Premium"} onChange={(e) => set("sl_type", e.target.value)}>
              <option>None</option>
              <option>Premium</option>
              <option>Premium%</option>
              <option>UnderlyingPoints</option>
            </select>
          </Field>
          <Field label="Leg SL Value">
            <input
              placeholder="125%"
              value={draft.sl_value ?? ""}
              onChange={(e) => set("sl_value", e.target.value)}
            />
          </Field>
          <Field label="On Target">
            <input
              value={draft.on_target || "SqOff_Current_Portfolio"}
              onChange={(e) => set("on_target", e.target.value)}
            />
          </Field>
          <Field label="On SL">
            <input value={draft.on_sl || "SqOff_Current_Portfolio"} onChange={(e) => set("on_sl", e.target.value)} />
          </Field>
        </div>
      )}

      {tab === "combined" && (
        <div className="grid-form">
          <Field label="Combined Target Type">
            <input
              value={draft.combined_target_type || "None"}
              onChange={(e) => set("combined_target_type", e.target.value)}
            />
          </Field>
          <Field label="Combined Target Value">
            <input
              value={draft.combined_target_value ?? ""}
              onChange={(e) => set("combined_target_value", e.target.value || null)}
            />
          </Field>
          <Field label="Combined On Target">
            <input
              value={draft.combined_on_target || "None"}
              onChange={(e) => set("combined_on_target", e.target.value)}
            />
          </Field>
          <Field label="Combined SL Type">
            <input
              value={draft.combined_sl_type || "None"}
              onChange={(e) => set("combined_sl_type", e.target.value)}
            />
          </Field>
          <Field label="Combined SL Value">
            <input
              value={draft.combined_sl_value ?? ""}
              onChange={(e) => set("combined_sl_value", e.target.value || null)}
            />
          </Field>
          <Field label="Combined On SL">
            <input
              value={draft.combined_on_sl || "None"}
              onChange={(e) => set("combined_on_sl", e.target.value)}
            />
          </Field>
        </div>
      )}

      {tab === "extra" && (
        <div className="grid-form">
          <Field label="Combined W&T">
            <input
              placeholder="-1% or blank"
              value={draft.combined_wait_and_trade ?? ""}
              onChange={(e) => set("combined_wait_and_trade", e.target.value || null)}
            />
          </Field>
          <Field label="Straddle Width Mult">
            <input
              type="number"
              step="0.1"
              value={draft.straddle_width_multiplier ?? ""}
              onChange={(e) =>
                set(
                  "straddle_width_multiplier",
                  e.target.value === "" ? null : Number(e.target.value)
                )
              }
            />
          </Field>
          <Field label="Delay Between Legs (s)">
            <input
              type="number"
              step="0.1"
              value={draft.delay_between_legs_seconds ?? 0}
              onChange={(e) => set("delay_between_legs_seconds", Number(e.target.value))}
            />
          </Field>
        </div>
      )}

      {tab === "other" && (
        <div className="grid-form">
          <Field label="ReExecute Count">
            <input
              type="number"
              min={0}
              value={draft.reexecute_count ?? 3}
              onChange={(e) => set("reexecute_count", Number(e.target.value))}
            />
          </Field>
          <Field label="Order Slicing">
            <select
              value={draft.order_slicing || "NotReqd"}
              onChange={(e) => set("order_slicing", e.target.value)}
            >
              <option>NotReqd</option>
              <option>ByLots</option>
              <option>ByQty</option>
            </select>
          </Field>
          <Field label="On Target Action On">
            <input
              value={draft.on_target_action_on || ""}
              onChange={(e) => set("on_target_action_on", e.target.value)}
            />
          </Field>
          <Field label="On SL Action On">
            <input
              value={draft.on_sl_action_on || ""}
              onChange={(e) => set("on_sl_action_on", e.target.value)}
            />
          </Field>
          <Field label="Portfolio ReExec Safety (s)">
            <input
              type="number"
              value={draft.portfolio_reexec_safety_seconds ?? 5}
              onChange={(e) => set("portfolio_reexec_safety_seconds", Number(e.target.value))}
            />
          </Field>
          <Field label="Leg ReExec Safety (s)">
            <input
              type="number"
              value={draft.leg_reexec_safety_seconds ?? 3}
              onChange={(e) => set("leg_reexec_safety_seconds", Number(e.target.value))}
            />
          </Field>
          <Field label="Leg Tgt Monitoring">
            <select
              value={draft.leg_tgt_monitoring || "Realtime"}
              onChange={(e) => set("leg_tgt_monitoring", e.target.value)}
            >
              <option>Realtime</option>
              <option>MinuteClose</option>
            </select>
          </Field>
          <Field label="Leg SL Monitoring">
            <select
              value={draft.leg_sl_monitoring || "Realtime"}
              onChange={(e) => set("leg_sl_monitoring", e.target.value)}
            >
              <option>Realtime</option>
              <option>MinuteClose</option>
            </select>
          </Field>
          <Field label="Combined Monitoring">
            <select
              value={draft.combined_monitoring || "Realtime"}
              onChange={(e) => set("combined_monitoring", e.target.value)}
            >
              <option>Realtime</option>
              <option>MinuteClose</option>
            </select>
          </Field>
        </div>
      )}

      <div className="actions-row" style={{ marginTop: 12 }}>
        <button type="button" className="btn btn-primary" onClick={onSave}>
          Save Strategy Settings
        </button>
        <button type="button" className="btn" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}

function Field({ label, children }) {
  return (
    <div className="field">
      <label>{label}</label>
      {children}
    </div>
  );
}

/** Compact chip summary of inherited tag settings for the builder. */
export function TagInheritanceSummary({ tag, onEditTag }) {
  if (!tag) {
    return (
      <div className="tag-inherit">
        <span className="muted">No strategy tag selected</span>
      </div>
    );
  }
  const d = tag.defaults || {};
  const flags = [
    d.buy_trades_first && "BuyFirst",
    d.tgt_sl_on_per_lot && "PerLot",
    d.move_sl_to_cost && "SL→Cost",
    d.positional && "Positional",
    d.implied_future && "ImplFut",
    d.allow_far_strikes && "FarStrikes",
    d.premium_greek_legs && "GreekLegs",
    d.leg_sl_at_broker === false ? "NoBrokerSL" : d.leg_sl_at_broker && "BrokerSL",
  ].filter(Boolean);

  return (
    <div className="tag-inherit">
      <div className="tag-inherit-head">
        <strong>From strategy · {tag.name}</strong>
        {onEditTag && (
          <button type="button" className="btn btn-ghost" onClick={onEditTag}>
            Edit in Strategy Tags →
          </button>
        )}
      </div>
      <div className="tag-chips">
        <span className="tag-chip">{d.product || "MIS"}</span>
        <span className="tag-chip">
          Tgt {d.target_value || "—"} / SL {d.sl_value || "—"}
        </span>
        <span className="tag-chip">{d.execution_mode || "Manual"}</span>
        <span className="tag-chip">
          {d.start_time || "09:20"}→{d.sqoff_time || "15:25"}
        </span>
        <span className="tag-chip">ReExec ×{d.reexecute_count ?? "—"}</span>
        {flags.map((f) => (
          <span key={f} className="tag-chip flag">
            {f}
          </span>
        ))}
      </div>
    </div>
  );
}
