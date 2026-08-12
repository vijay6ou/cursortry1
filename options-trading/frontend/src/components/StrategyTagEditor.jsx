import React, { useMemo, useState } from "react";

/** Schema-aligned blank defaults so editor never shows empty uncontrolled fields. */
export const STRATEGY_DEFAULTS_TEMPLATE = {
  product: "NRML",
  buy_trades_first: true,
  tgt_sl_on_per_lot: true,
  move_sl_to_cost: true,
  positional: false,
  implied_future: true,
  allow_far_strikes: true,
  premium_greek_legs: true,
  leg_sl_at_broker: false,
  trail_sl_only_after_move_to_cost: false,
  legs_execution: "Parallel",
  on_leg_fail: "ExitPlacedLegs",
  default_lots: 1,
  strike_selection: "Relative",
  underlying: "Spot",
  price_type: "LTP",
  start_time: "09:20:00",
  end_time: "15:20:00",
  sqoff_time: "15:25:00",
  entry_order_type: "MARKET",
  exit_order_type: "MARKET",
  execution_mode: "Manual",
  target_type: "Premium",
  target_value: "65%",
  sl_type: "Premium",
  sl_value: "125%",
  on_target: "SqOff_Current_Portfolio",
  on_sl: "SqOff_Current_Portfolio",
  leg_wait_and_trade: "",
  combined_target_type: "None",
  combined_target_value: "",
  combined_on_target: "None",
  combined_sl_type: "None",
  combined_sl_value: "",
  combined_on_sl: "None",
  combined_wait_and_trade: "",
  force_other_legs_on_wt: false,
  delay_between_legs_seconds: 0,
  execute_legs_delay_seconds: 0,
  trail_wait_and_trade: false,
  dynamic_hedge_enabled: false,
  hedge_min_distance: 10,
  hedge_max_distance: 40,
  hedge_max_premium: 5,
  hedge_unsatisfied_action: "StopPortfolio",
  hedge_prefer_side: "OTM",
  range_breakout_enabled: false,
  reexecute_count: 3,
  order_slicing: "NotReqd",
  straddle_width_multiplier: "",
  on_target_action_on: "OnTarget_N_Trailing_Both",
  on_sl_action_on: "OnSL_N_Trailing_Both",
  portfolio_reexec_safety_seconds: 5,
  leg_reexec_safety_seconds: 3,
  leg_tgt_monitoring: "Realtime",
  leg_sl_monitoring: "Realtime",
  combined_monitoring: "Realtime",
  exit_sell_trades_first: true,
  on_complete_reexecute: false,
};

const FLAG_FIELDS = [
  ["buy_trades_first", "Buy Trades First"],
  ["tgt_sl_on_per_lot", "Tgt / SL Per Lot"],
  ["move_sl_to_cost", "Move SL to Cost"],
  ["positional", "Positional Portfolio"],
  ["implied_future", "Implied / Synthetic Futures"],
  ["allow_far_strikes", "Allow Far Strikes"],
  ["premium_greek_legs", "Premium / Greek Legs"],
  ["leg_sl_at_broker", "Leg SL at Broker (SIM only — ignored in LIVE / engine SL)"],
  ["trail_sl_only_after_move_to_cost", "Trail SL after Move to Cost"],
  ["force_other_legs_on_wt", "Force other legs on W&T"],
  ["trail_wait_and_trade", "Trail Wait & Trade"],
  ["range_breakout_enabled", "Range Breakout"],
  ["exit_sell_trades_first", "Exit Sell Trades First"],
  ["on_complete_reexecute", "On Complete ReExecute"],
];

function opts(enums, key, fallback) {
  const list = enums?.[key];
  return Array.isArray(list) && list.length ? list : fallback;
}

function Select({ value, onChange, options, allowEmpty = false }) {
  const list = options || [];
  return (
    <select value={value ?? ""} onChange={(e) => onChange(e.target.value)}>
      {allowEmpty && <option value="">—</option>}
      {list.map((o) => (
        <option key={o} value={o}>
          {o}
        </option>
      ))}
    </select>
  );
}

function Field({ label, children, hint }) {
  return (
    <div className="field">
      <label>{label}</label>
      {children}
      {hint && <span className="field-hint">{hint}</span>}
    </div>
  );
}

function PctChips({ value, onPick, presets, label = "Quick" }) {
  return (
    <div className="pct-row" style={{ marginTop: 4 }}>
      <span className="pct-label">{label}</span>
      {(presets || []).map((p) => (
        <button
          key={p}
          type="button"
          className={`pct-chip ${value === p ? "active" : ""}`}
          onClick={() => onPick(p)}
        >
          {p || "Off"}
        </button>
      ))}
    </div>
  );
}

/**
 * Full strategy-tag settings editor — every field uses real dropdowns / presets.
 */
export default function StrategyTagEditor({ draft, setDraft, onSave, onCancel, tagName, enums }) {
  const [tab, setTab] = useState("flags");
  const set = (key, value) => setDraft((d) => ({ ...d, [key]: value }));
  const v = (key, fallback = "") => {
    const x = draft[key];
    return x === null || x === undefined ? fallback : x;
  };

  const tgtTypes = opts(enums, "target_sl_types", ["None", "Premium", "AbsolutePremium", "Underlying"]);
  const onActions = opts(enums, "on_actions", ["None", "SqOff_Current_Portfolio", "ReExecute", "ReEntry"]);
  const products = opts(enums, "products", ["NRML", "MIS"]);
  const execModes = opts(enums, "execution_modes", ["Manual", "StartTime", "CombinedPremium", "UnderlyingLevel"]);
  const orderTypes = opts(enums, "order_types", ["MARKET", "LIMIT", "SL_LIMIT"]);
  const legsExec = opts(enums, "legs_execution", ["Parallel", "Sequential"]);
  const onFail = opts(enums, "on_leg_fail", ["ExitPlacedLegs", "KeepPlacedLegs"]);
  const strikeSel = opts(enums, "strike_selection", ["Relative", "Normal", "Both"]);
  const underlyings = opts(enums, "underlying_types", ["Spot", "Future"]);
  const priceTypes = opts(enums, "price_types", ["LTP", "BidAsk", "BidAskAvg"]);
  const slicing = opts(enums, "order_slicing", ["NotReqd", "TimeSliced", "ExecutionMode"]);
  const mon = opts(enums, "monitoring_types", ["Realtime", "MinuteClose", "Interval"]);
  const onTgtAct = opts(enums, "on_target_action_on", [
    "OnTarget_Only",
    "OnTarget_Trailing_Only",
    "OnTarget_N_Trailing_Both",
  ]);
  const onSlAct = opts(enums, "on_sl_action_on", ["OnSL_Only", "OnSL_Trailing_Only", "OnSL_N_Trailing_Both"]);
  const greekSides = opts(enums, "greek_sides", ["OTM", "ITM", "BOTH"]);
  const hedgeAct = opts(enums, "hedge_unsatisfied", ["StopPortfolio", "ContinueWithoutHedge"]);
  const tgtPresets = opts(enums, "tgt_pct_presets", ["25%", "50%", "65%", "75%", "100%"]);
  const slPresets = opts(enums, "sl_pct_presets", ["50%", "75%", "100%", "125%", "150%"]);
  const wtPresets = opts(enums, "wt_presets", ["", "-0.5%", "-1%", "-2%", "1", "2"]);
  const distPresets = opts(enums, "hedge_distance_presets", [10, 20, 30, 40]);
  const premPresets = opts(enums, "hedge_premium_presets", [2, 5, 10, 15]);

  const tabs = useMemo(
    () => [
      ["flags", "Flags"],
      ["exec", "Execution"],
      ["legs", "Leg Tgt / SL"],
      ["combined", "Combined"],
      ["hedge", "Hedge"],
      ["timing", "W&T / Delay"],
      ["other", "ReExec / Monitor"],
    ],
    []
  );

  return (
    <div className="group-defaults-editor">
      <h3>Strategy settings · {tagName}</h3>
      <p className="hint" style={{ marginTop: 0 }}>
        Defaults for every portfolio under this tag. Product defaults to <strong>NRML</strong>. Hedge =
        BUY far OTM with low premium.
      </p>
      <div className="drawer-tabs">
        {tabs.map(([id, label]) => (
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
          <Field label="Product" hint="Prefer NRML for FO">
            <Select value={v("product", "NRML")} onChange={(x) => set("product", x)} options={products} />
          </Field>
          <Field label="Default Lots" hint="Qty = lots × underlying lot size">
            <input
              type="number"
              min={1}
              value={v("default_lots", 1)}
              onChange={(e) => set("default_lots", Number(e.target.value))}
            />
          </Field>
          <Field label="Execution Mode">
            <Select
              value={v("execution_mode", "Manual")}
              onChange={(x) => set("execution_mode", x)}
              options={execModes}
            />
          </Field>
          <Field label="Legs Execution">
            <Select
              value={v("legs_execution", "Parallel")}
              onChange={(x) => set("legs_execution", x)}
              options={legsExec}
            />
          </Field>
          <Field label="On Leg Fail">
            <Select
              value={v("on_leg_fail", "ExitPlacedLegs")}
              onChange={(x) => set("on_leg_fail", x)}
              options={onFail}
            />
          </Field>
          <Field label="Entry Order">
            <Select
              value={v("entry_order_type", "MARKET")}
              onChange={(x) => set("entry_order_type", x)}
              options={orderTypes}
            />
          </Field>
          <Field label="Exit Order">
            <Select
              value={v("exit_order_type", "MARKET")}
              onChange={(x) => set("exit_order_type", x)}
              options={orderTypes}
            />
          </Field>
          <Field label="Strike Selection">
            <Select
              value={v("strike_selection", "Relative")}
              onChange={(x) => set("strike_selection", x)}
              options={strikeSel}
            />
          </Field>
          <Field label="Underlying">
            <Select
              value={v("underlying", "Spot")}
              onChange={(x) => set("underlying", x)}
              options={underlyings}
            />
          </Field>
          <Field label="Price Type">
            <Select
              value={v("price_type", "LTP")}
              onChange={(x) => set("price_type", x)}
              options={priceTypes}
            />
          </Field>
          <Field label="Start Time">
            <input value={v("start_time", "09:20:00")} onChange={(e) => set("start_time", e.target.value)} />
          </Field>
          <Field label="End Time">
            <input value={v("end_time", "15:20:00")} onChange={(e) => set("end_time", e.target.value)} />
          </Field>
          <Field label="SqOff Time">
            <input value={v("sqoff_time", "15:25:00")} onChange={(e) => set("sqoff_time", e.target.value)} />
          </Field>
        </div>
      )}

      {tab === "legs" && (
        <div className="grid-form">
          <Field label="Leg Target Type">
            <Select
              value={v("target_type", "Premium")}
              onChange={(x) => set("target_type", x)}
              options={tgtTypes}
            />
          </Field>
          <Field label="Leg Target Value">
            <input
              list="tgt-presets"
              value={v("target_value", "65%")}
              onChange={(e) => set("target_value", e.target.value)}
              placeholder="65%"
            />
            <datalist id="tgt-presets">
              {tgtPresets.map((p) => (
                <option key={p} value={p} />
              ))}
            </datalist>
            <PctChips
              value={v("target_value")}
              onPick={(p) => set("target_value", p)}
              presets={tgtPresets}
            />
          </Field>
          <Field label="Leg SL Type">
            <Select value={v("sl_type", "Premium")} onChange={(x) => set("sl_type", x)} options={tgtTypes} />
          </Field>
          <Field label="Leg SL Value">
            <input
              list="sl-presets"
              value={v("sl_value", "125%")}
              onChange={(e) => set("sl_value", e.target.value)}
              placeholder="125%"
            />
            <datalist id="sl-presets">
              {slPresets.map((p) => (
                <option key={p} value={p} />
              ))}
            </datalist>
            <PctChips value={v("sl_value")} onPick={(p) => set("sl_value", p)} presets={slPresets} />
          </Field>
          <Field label="On Target Action">
            <Select
              value={v("on_target", "SqOff_Current_Portfolio")}
              onChange={(x) => set("on_target", x)}
              options={onActions}
            />
          </Field>
          <Field label="On SL Action">
            <Select
              value={v("on_sl", "SqOff_Current_Portfolio")}
              onChange={(x) => set("on_sl", x)}
              options={onActions}
            />
          </Field>
        </div>
      )}

      {tab === "combined" && (
        <div className="grid-form">
          <Field label="Combined Target Type">
            <Select
              value={v("combined_target_type", "None")}
              onChange={(x) => set("combined_target_type", x)}
              options={tgtTypes}
            />
          </Field>
          <Field label="Combined Target Value">
            <input
              list="ctgt-presets"
              value={v("combined_target_value", "")}
              onChange={(e) => set("combined_target_value", e.target.value || null)}
              placeholder="e.g. 2000 or 50%"
            />
            <datalist id="ctgt-presets">
              {tgtPresets.map((p) => (
                <option key={p} value={p} />
              ))}
            </datalist>
            <PctChips
              value={v("combined_target_value")}
              onPick={(p) => set("combined_target_value", p)}
              presets={tgtPresets}
            />
          </Field>
          <Field label="Combined On Target">
            <Select
              value={v("combined_on_target", "None")}
              onChange={(x) => set("combined_on_target", x)}
              options={onActions}
            />
          </Field>
          <Field label="Combined SL Type">
            <Select
              value={v("combined_sl_type", "None")}
              onChange={(x) => set("combined_sl_type", x)}
              options={tgtTypes}
            />
          </Field>
          <Field label="Combined SL Value">
            <input
              list="csl-presets"
              value={v("combined_sl_value", "")}
              onChange={(e) => set("combined_sl_value", e.target.value || null)}
              placeholder="e.g. 3000 or 125%"
            />
            <datalist id="csl-presets">
              {slPresets.map((p) => (
                <option key={p} value={p} />
              ))}
            </datalist>
            <PctChips
              value={v("combined_sl_value")}
              onPick={(p) => set("combined_sl_value", p)}
              presets={slPresets}
            />
          </Field>
          <Field label="Combined On SL">
            <Select
              value={v("combined_on_sl", "None")}
              onChange={(x) => set("combined_on_sl", x)}
              options={onActions}
            />
          </Field>
        </div>
      )}

      {tab === "hedge" && (
        <div>
          <div className="field checkbox" style={{ marginBottom: 12 }}>
            <label>
              <input
                type="checkbox"
                checked={!!draft.dynamic_hedge_enabled}
                onChange={(e) => set("dynamic_hedge_enabled", e.target.checked)}
              />{" "}
              Enable Dynamic Hedge (BUY far from ATM · low premium)
            </label>
          </div>
          <p className="hint">
            When enabled, engine seeks a BUY hedge between min–max strike distance from ATM with
            premium ≤ max. Prefer OTM for cheap protection.
          </p>
          <div className="grid-form">
            <Field label="Min distance (strikes from ATM)">
              <input
                type="number"
                min={1}
                value={v("hedge_min_distance", 10)}
                onChange={(e) => set("hedge_min_distance", Number(e.target.value))}
                disabled={!draft.dynamic_hedge_enabled}
              />
              <PctChips
                value={String(v("hedge_min_distance"))}
                onPick={(p) => set("hedge_min_distance", Number(p))}
                presets={distPresets.map(String)}
                label="Dist"
              />
            </Field>
            <Field label="Max distance (strikes from ATM)">
              <input
                type="number"
                min={1}
                value={v("hedge_max_distance", 40)}
                onChange={(e) => set("hedge_max_distance", Number(e.target.value))}
                disabled={!draft.dynamic_hedge_enabled}
              />
              <PctChips
                value={String(v("hedge_max_distance"))}
                onPick={(p) => set("hedge_max_distance", Number(p))}
                presets={distPresets.map(String)}
                label="Dist"
              />
            </Field>
            <Field label="Max premium">
              <input
                type="number"
                min={0.05}
                step={0.5}
                value={v("hedge_max_premium", 5)}
                onChange={(e) => set("hedge_max_premium", Number(e.target.value))}
                disabled={!draft.dynamic_hedge_enabled}
              />
              <PctChips
                value={String(v("hedge_max_premium"))}
                onPick={(p) => set("hedge_max_premium", Number(p))}
                presets={premPresets.map(String)}
                label="Px"
              />
            </Field>
            <Field label="Prefer side">
              <Select
                value={v("hedge_prefer_side", "OTM")}
                onChange={(x) => set("hedge_prefer_side", x)}
                options={greekSides}
              />
            </Field>
            <Field label="If hedge not found">
              <Select
                value={v("hedge_unsatisfied_action", "StopPortfolio")}
                onChange={(x) => set("hedge_unsatisfied_action", x)}
                options={hedgeAct}
              />
            </Field>
          </div>
        </div>
      )}

      {tab === "timing" && (
        <div className="grid-form">
          <Field label="Leg Wait & Trade" hint="Applied to non-hedge legs · % or points">
            <Select
              value={v("leg_wait_and_trade", "")}
              onChange={(x) => set("leg_wait_and_trade", x)}
              options={wtPresets}
              allowEmpty
            />
            <PctChips
              value={v("leg_wait_and_trade", "")}
              onPick={(p) => set("leg_wait_and_trade", p)}
              presets={wtPresets}
              label="W&T"
            />
          </Field>
          <Field label="Combined Wait & Trade">
            <Select
              value={v("combined_wait_and_trade", "")}
              onChange={(x) => set("combined_wait_and_trade", x || null)}
              options={wtPresets}
              allowEmpty
            />
            <PctChips
              value={v("combined_wait_and_trade", "")}
              onPick={(p) => set("combined_wait_and_trade", p || null)}
              presets={wtPresets}
              label="W&T"
            />
          </Field>
          <Field label="Delay between legs (sec)">
            <input
              type="number"
              min={0}
              step={0.1}
              value={v("delay_between_legs_seconds", 0)}
              onChange={(e) => set("delay_between_legs_seconds", Number(e.target.value))}
            />
            <PctChips
              value={String(v("delay_between_legs_seconds", 0))}
              onPick={(p) => set("delay_between_legs_seconds", Number(p))}
              presets={["0", "0.5", "1", "2", "3", "5"]}
              label="Sec"
            />
          </Field>
          <Field label="Execute legs delay (sec)">
            <input
              type="number"
              min={0}
              step={0.1}
              value={v("execute_legs_delay_seconds", 0)}
              onChange={(e) => set("execute_legs_delay_seconds", Number(e.target.value))}
            />
          </Field>
          <Field label="Straddle width multiplier">
            <input
              type="number"
              step={0.1}
              value={v("straddle_width_multiplier", "")}
              onChange={(e) =>
                set("straddle_width_multiplier", e.target.value === "" ? null : Number(e.target.value))
              }
              placeholder="e.g. 0.5"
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
              value={v("reexecute_count", 3)}
              onChange={(e) => set("reexecute_count", Number(e.target.value))}
            />
          </Field>
          <Field label="Order Slicing">
            <Select
              value={v("order_slicing", "NotReqd")}
              onChange={(x) => set("order_slicing", x)}
              options={slicing}
            />
          </Field>
          <Field label="On Target Action On">
            <Select
              value={v("on_target_action_on", "OnTarget_N_Trailing_Both")}
              onChange={(x) => set("on_target_action_on", x)}
              options={onTgtAct}
            />
          </Field>
          <Field label="On SL Action On">
            <Select
              value={v("on_sl_action_on", "OnSL_N_Trailing_Both")}
              onChange={(x) => set("on_sl_action_on", x)}
              options={onSlAct}
            />
          </Field>
          <Field label="Portfolio ReExec Safety (s)">
            <input
              type="number"
              value={v("portfolio_reexec_safety_seconds", 5)}
              onChange={(e) => set("portfolio_reexec_safety_seconds", Number(e.target.value))}
            />
          </Field>
          <Field label="Leg ReExec Safety (s)">
            <input
              type="number"
              value={v("leg_reexec_safety_seconds", 3)}
              onChange={(e) => set("leg_reexec_safety_seconds", Number(e.target.value))}
            />
          </Field>
          <Field label="Leg Tgt Monitoring">
            <Select
              value={v("leg_tgt_monitoring", "Realtime")}
              onChange={(x) => set("leg_tgt_monitoring", x)}
              options={mon}
            />
          </Field>
          <Field label="Leg SL Monitoring">
            <Select
              value={v("leg_sl_monitoring", "Realtime")}
              onChange={(x) => set("leg_sl_monitoring", x)}
              options={mon}
            />
          </Field>
          <Field label="Combined Monitoring">
            <Select
              value={v("combined_monitoring", "Realtime")}
              onChange={(x) => set("combined_monitoring", x)}
              options={mon}
            />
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

/** Compact chip summary of inherited tag settings for the builder. */
export function TagInheritanceSummary({ tag, onEditTag }) {
  if (!tag) {
    return (
      <div className="tag-inherit">
        <span className="muted">No strategy tag selected</span>
      </div>
    );
  }
  const d = { ...STRATEGY_DEFAULTS_TEMPLATE, ...(tag.defaults || {}) };
  const flags = [
    d.buy_trades_first && "BuyFirst",
    d.tgt_sl_on_per_lot && "PerLot",
    d.move_sl_to_cost && "SL→Cost",
    d.positional && "Positional",
    d.implied_future && "ImplFut",
    d.allow_far_strikes && "FarStrikes",
    d.dynamic_hedge_enabled && `Hedge ${d.hedge_min_distance}-${d.hedge_max_distance}≤${d.hedge_max_premium}`,
    d.leg_wait_and_trade && `W&T ${d.leg_wait_and_trade}`,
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
        <span className="tag-chip">{d.product || "NRML"}</span>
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
