import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "./api/client";
import LegsDenseGrid from "./components/LegsDenseGrid";
import { TagInheritanceSummary } from "./components/StrategyTagEditor";
import PositionsPanel from "./components/PositionsPanel";
import OptionChainPanel from "./components/OptionChainPanel";
import ActivityLog from "./components/ActivityLog";
import NetPnlChart, { inPnlSession, nowIstParts, recordPnlSample } from "./components/NetPnlChart";
import RunningAdjust from "./components/RunningAdjust";
import { OrdersPanel, PortfoliosPanel, TagsPanel } from "./components/FilterableTables";
import HelpTip from "./components/HelpTip";
import DashboardMemory from "./components/DashboardMemory";

const PNL_SAMPLES_KEY = "apex_fo_pnl_samples";
const ACTIVITY_KEY = "apex_fo_activity";
const ACTIVITY_CAP = 5000;
const TAB_KEY = "apex_fo_tab";
const DRAFT_KEY = "apex_fo_builder_draft";
const SELECTED_KEY = "apex_fo_selected_pid";

function loadActivity() {
  try {
    const a = JSON.parse(localStorage.getItem(ACTIVITY_KEY) || "[]");
    return Array.isArray(a) ? a.slice(0, ACTIVITY_CAP) : [];
  } catch {
    return [];
  }
}

/** Deep-ish clone that drops huge/circular junk for activity details. */
function sanitizeDetails(details, depth = 0) {
  if (details == null) return {};
  if (depth > 6) return String(details);
  if (Array.isArray(details)) {
    return details.slice(0, 80).map((x) => sanitizeDetails(x, depth + 1));
  }
  if (typeof details !== "object") return details;
  const out = {};
  for (const [k, v] of Object.entries(details)) {
    if (v == null || v === "") continue;
    if (typeof v === "function") continue;
    try {
      out[k] = sanitizeDetails(v, depth + 1);
    } catch {
      out[k] = String(v);
    }
  }
  return out;
}

function legDetailFromRuntime(leg) {
  const cfg = leg?.config || {};
  return {
    leg_id: cfg.id ?? leg?.leg_id,
    transaction: cfg.transaction ?? leg?.transaction,
    option_type: cfg.option_type ?? leg?.option_type,
    strike: leg?.resolved_strike ?? cfg.strike ?? cfg.relative_strike,
    expiry: cfg.expiry,
    trading_symbol: leg?.trading_symbol || cfg.trading_symbol,
    lots: cfg.lots,
    product: cfg.product,
    status: leg?.status,
    filled_qty: leg?.filled_qty,
    qty: leg?.filled_qty ?? leg?.qty,
    avg_entry_price: leg?.avg_entry_price,
    avg_exit_price: leg?.avg_exit_price,
    avg_price: leg?.avg_entry_price ?? leg?.avg_price,
    ltp: leg?.ltp,
    pnl: leg?.pnl,
    unrealized_pnl: leg?.unrealized_pnl,
    realized_pnl: leg?.realized_pnl,
    entry_order_id: leg?.entry_order_id,
    exit_order_id: leg?.exit_order_id,
    message: leg?.message,
    notes: Array.isArray(leg?.notes) ? leg.notes.slice(-5) : undefined,
  };
}

/** Pull complete info from any API response into activity details. */
function extractActionDetails(res) {
  if (res == null) return {};
  if (typeof res !== "object") return { result: String(res) };
  const d = {};
  if (res.config) {
    d.portfolio_id = res.config.id;
    d.portfolio_name = res.config.name;
    d.symbol = res.config.symbol;
    d.exchange = res.config.exchange;
    d.strategy_tag = res.config.strategy_tag;
    d.default_lots = res.config.default_lots;
  }
  if (res.status != null) d.status = res.status;
  if (res.pnl != null) d.pnl = res.pnl;
  if (res.value_per_lot != null) d.value_per_lot = res.value_per_lot;
  if (res.value_all_lots != null) d.value_all_lots = res.value_all_lots;
  if (res.entry_combined_premium != null) d.entry_combined_premium = res.entry_combined_premium;
  if (Array.isArray(res.legs)) d.legs = res.legs.map(legDetailFromRuntime);
  if (Array.isArray(res.orders)) d.orders = res.orders;
  if (res.order) d.order = res.order;
  if (res.action) d.action = res.action;
  if (res.qty != null) d.qty = res.qty;
  if (res.lot_size != null) d.lot_size = res.lot_size;
  if (res.side) d.side = res.side;
  if (res.rolled_to) d.rolled_to = res.rolled_to;
  if (res.roll_mode) d.roll_mode = res.roll_mode;
  if (res.plan) d.plan = res.plan;
  if (res.slices) d.slices = res.slices;
  if (res.exit) d.exit = res.exit;
  if (res.entry) d.entry = res.entry;
  if (res.message) d.message = res.message;
  if (res.ok != null) d.ok = res.ok;
  if (res.trading_mode) d.mode = res.trading_mode;
  if (Array.isArray(res.messages)) d.messages_tail = res.messages.slice(-8);
  if (res.count != null) d.count = res.count;
  // Keep a compact leftover dump for anything unknown
  const known = new Set([
    "config",
    "legs",
    "orders",
    "order",
    "messages",
    "status",
    "pnl",
    "value_per_lot",
    "value_all_lots",
    "entry_combined_premium",
    "action",
    "qty",
    "lot_size",
    "side",
    "rolled_to",
    "roll_mode",
    "plan",
    "slices",
    "exit",
    "entry",
    "message",
    "ok",
    "trading_mode",
    "count",
    "data",
    "status",
  ]);
  for (const [k, v] of Object.entries(res)) {
    if (known.has(k) || v == null) continue;
    if (typeof v === "object" && !Array.isArray(v) && Object.keys(v).length > 12) continue;
    if (d[k] == null) d[k] = v;
  }
  return d;
}

function mergeActivity(local, server) {
  const seen = new Set();
  const out = [];
  for (const e of [...(local || []), ...(server || [])]) {
    const id = String(e?.id || "");
    if (!id || seen.has(id)) continue;
    seen.add(id);
    out.push(e);
  }
  out.sort((a, b) => (Number(b.ts_ms) || 0) - (Number(a.ts_ms) || 0));
  return out.slice(0, ACTIVITY_CAP);
}

/** Detect soft failures that still return HTTP 200 (SIM execute → Failed, rejected legs). */
function analyzeResult(res) {
  if (res == null || typeof res !== "object") {
    return { failed: false, reason: null, rejected: [], messages: [] };
  }
  const status = res.status;
  const legs = Array.isArray(res.legs) ? res.legs : [];
  const rejected = legs.filter((l) => {
    const s = String(l.status || "").toLowerCase();
    return s === "rejected" || s === "failed";
  });
  const messages = Array.isArray(res.messages) ? res.messages.filter(Boolean) : [];
  const softFailed = status === "Failed" || res.ok === false;
  const partialReject =
    rejected.length > 0 && status !== "Failed" && res.ok !== false;
  // Prefer latest engine message, then rejected-leg notes, then explicit fields
  let reason = messages.length ? messages[messages.length - 1] : null;
  if (!reason && rejected.length) {
    const n = rejected[0]?.notes;
    reason = Array.isArray(n) && n.length ? n[n.length - 1] : rejected[0]?.message || null;
  }
  if (!reason) reason = res.message || res.detail || null;
  if ((softFailed || partialReject) && !reason) {
    reason =
      rejected.length > 0
        ? `${rejected.length} leg(s) rejected`
        : status
          ? `Portfolio status ${status}`
          : "Operation failed";
  }
  return {
    failed: softFailed,
    softFailed,
    partialReject,
    reason,
    rejected,
    messages,
    status,
  };
}

function errorToDetails(e) {
  if (e instanceof ApiError) return e.toActivityDetails();
  if (e && typeof e === "object") {
    return {
      error: String(e.message || e),
      name: e.name,
      stack: typeof e.stack === "string" ? e.stack.split("\n").slice(0, 4) : undefined,
    };
  }
  return { error: String(e) };
}

function loadDraftConfig() {
  try {
    const raw = localStorage.getItem(DRAFT_KEY);
    if (!raw) return null;
    const cfg = JSON.parse(raw);
    return cfg && typeof cfg === "object" && Array.isArray(cfg.legs) ? cfg : null;
  } catch {
    return null;
  }
}

/** Merge tick arrays, dedupe on ~2s buckets, keep chronological order. */
function mergePnlSamples(a, b) {
  const seen = new Set();
  const out = [];
  [...(a || []), ...(b || [])]
    .filter((s) => Number.isFinite(s?.t) && Number.isFinite(s?.pnl))
    .sort((x, y) => x.t - y.t)
    .forEach((s) => {
      const k = Math.round(s.t / 2000);
      if (seen.has(k)) return;
      seen.add(k);
      out.push(s);
    });
  return out.slice(-6000);
}

function fmtLogTs(d = new Date()) {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(d);
}

function loadPnlSamples() {
  try {
    const raw = localStorage.getItem(PNL_SAMPLES_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    const today = nowIstParts().date;
    return Array.isArray(arr) ? arr.filter((s) => s.date === today) : [];
  } catch {
    return [];
  }
}

function savePnlSamples(samples) {
  try {
    localStorage.setItem(PNL_SAMPLES_KEY, JSON.stringify(samples.slice(-5000)));
  } catch {
    /* ignore */
  }
}

function rmsNetPnl(balance) {
  try {
    const rms = balance?.BalanceList?.[0]?.limitObject?.RMSSubLimits;
    if (!rms) return null;
    const unreal = Number(rms.UnrealizedMTM ?? rms.unrealizedMTM ?? 0);
    const real = Number(rms.RealizedMTM ?? rms.realizedMTM ?? 0);
    if (Number.isFinite(unreal) || Number.isFinite(real)) return (unreal || 0) + (real || 0);
    const mtm = Number(rms.MTM ?? rms.mtm);
    return Number.isFinite(mtm) ? mtm : null;
  } catch {
    return null;
  }
}
const emptyLeg = (id = 1) => ({
  id,
  idle: false,
  transaction: "SELL",
  option_type: "CE",
  lots: 1,
  strike: null,
  relative_strike: "ATM",
  expiry: null,
  hedge_required: false,
  wait_and_trade: null,
  target_type: "Premium",
  target_value: "65%",
  sl_type: "Premium",
  sl_value: "125%",
  profit_lock: {},
  sl_trail: {},
  sl_wait_seconds: null,
  on_target: "SqOff_Current_Portfolio",
  on_sl: "SqOff_Current_Portfolio",
  on_target_leg_id: null,
  on_sl_leg_id: null,
  target_portfolio_name: null,
  sl_portfolio_name: null,
  start_time: null,
  spread_limit: null,
  greek_selector: { enabled: false, value_type: "Premium", max_depth: 5, side: "BOTH" },
  breakout_not_required: false,
});

const defaultConfig = () => ({
  name: "Short Straddle",
  exchange: "NSEFO",
  symbol: "NIFTY",
  expiry: null,
  default_lots: 1,
  predefined_strategy: "Short Straddle",
  strike_selection: "Relative",
  underlying: "Spot",
  price_type: "LTP",
  strike_step: null,
  move_sl_to_cost: false,
  positional: false,
  buy_trades_first: true,
  allow_far_strikes: false,
  implied_future: false,
  trail_sl_only_after_move_to_cost: false,
  leg_sl_at_broker: false,
  tgt_sl_on_per_lot: true,
  premium_greek_legs: false,
  product: "NRML",
  strategy_tag: "DEFAULT",
  on_leg_fail: "ExitPlacedLegs",
  legs_execution: "Parallel",
  qty_by_exposure: null,
  max_lots: null,
  premium_gap: null,
  run_on_days: ["Mon", "Tue", "Wed", "Thu", "Fri"],
  start_time: "09:20:00",
  end_time: "15:20:00",
  sqoff_time: "15:25:00",
  legs: [emptyLeg(1), { ...emptyLeg(2), option_type: "PE" }],
  entry: {
    execution_mode: "Manual",
    entry_price: null,
    underlying_level: null,
    order_type: "MARKET",
    limit_price_adjust: null,
    wait_seconds: null,
    on_wait_action: "ConvertToMarket",
  },
  exit: {
    order_type: "MARKET",
    limit_price_adjust: null,
    wait_seconds: null,
    exit_sell_trades_first: true,
    stop_if_no_positions: false,
    on_complete_reexecute: false,
  },
  range_breakout: {
    enabled: false,
    opposite_side_sl: false,
    range_end_time: null,
    range_buffer: null,
    breakout_not_req_legs: [],
  },
  dynamic_hedge: {
    enabled: false,
    min_hedge_distance: 10,
    max_hedge_distance: 40,
    max_premium: 5,
    unsatisfied_action: "StopPortfolio",
  },
  extra: {
    combined_wait_and_trade: null,
    force_other_legs_on_wt: false,
    all_ce_max_loss: null,
    all_pe_max_loss: null,
  },
  combined_target: {
    target_type: "None",
    target_value: null,
    on_target: "None",
    profit_protection: {},
  },
  combined_sl: {
    sl_type: "None",
    sl_value: null,
    sl_wait_seconds: null,
    sqoff_only_loss_making: false,
    on_sl: "None",
    sl_trail: {},
  },
  other: {
    trail_wait_and_trade: false,
    execute_legs_delay_seconds: 0,
    execute_portfolio_delay_seconds: 0,
    straddle_width_multiplier: null,
    delay_between_legs_seconds: 0,
    on_target_action_on: "OnTarget_N_Trailing_Both",
    on_sl_action_on: "OnSL_N_Trailing_Both",
    reexecute_count: 3,
    portfolio_reexec_safety_seconds: 5,
    leg_reexec_safety_seconds: 3,
    cancel_other_side_on_one_activated: false,
    order_slicing: "NotReqd",
    lots_per_order: 1,
    slicing_wait_seconds: 0.1,
    reentry: {
      monitoring_type: "Realtime",
      min_delay_seconds: 0,
      at_original_avg: true,
      order_type: "MARKET",
      trigger_on: "None",
      no_reentry_if_moved_sl_to_cost: true,
    },
    leg_tgt_monitoring: "Realtime",
    leg_sl_monitoring: "Realtime",
    combined_monitoring: "Realtime",
  },
  enabled: true,
});

function configFingerprint(value) {
  if (!value) return "";
  const copy = structuredClone(value);
  delete copy.id;
  delete copy.created_at;
  delete copy.updated_at;
  return JSON.stringify(copy);
}

function fmt(n, d = 2) {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  return Number(n).toLocaleString("en-IN", {
    minimumFractionDigits: d,
    maximumFractionDigits: d,
  });
}

function pnlClass(n) {
  if (n > 0) return "pnl-pos";
  if (n < 0) return "pnl-neg";
  return "";
}

/** Desk confirm for destructive / LIVE capital actions. */
function confirmDesk(message) {
  try {
    return window.confirm(message);
  } catch {
    return false;
  }
}

function Field({ label, children, className = "", hint, helpTitle, helpHow, helpSteps }) {
  return (
    <div className={`field ${className}`}>
      <label className="help-label">
        <span>{label}</span>
        {(helpHow || helpSteps || hint) && (
          <HelpTip
            title={helpTitle || label}
            how={helpHow || hint}
            steps={helpSteps}
          />
        )}
      </label>
      {children}
      {hint && !helpHow && !helpSteps && <div className="field-hint">{hint}</div>}
    </div>
  );
}

export default function App({ onLock }) {
  const [tab, setTab] = useState(() => {
    try {
      return localStorage.getItem(TAB_KEY) || "builder";
    } catch {
      return "builder";
    }
  });
  const [underlyings, setUnderlyings] = useState([]);
  const [templates, setTemplates] = useState([]);
  const [enums, setEnums] = useState(null);
  const [portfolios, setPortfolios] = useState([]);
  const [orders, setOrders] = useState([]);
  const [positions, setPositions] = useState([]);
  const [balance, setBalance] = useState(null);
  const [conn, setConn] = useState(null);
  const [posDraft, setPosDraft] = useState({}); // trading_symbol -> {value}
  const [tags, setTags] = useState([]);
  const [config, setConfig] = useState(() => loadDraftConfig() || defaultConfig());
  const [expiries, setExpiries] = useState([]);
  const [selectedId, setSelectedId] = useState(() => {
    try {
      return localStorage.getItem(SELECTED_KEY) || null;
    } catch {
      return null;
    }
  });
  const [msg, setMsg] = useState(null);
  const [err, setErr] = useState(null);
  const [failToasts, setFailToasts] = useState([]);
  const [activityLog, setActivityLog] = useState(() => loadActivity());
  const [pnlSamples, setPnlSamples] = useState(() => loadPnlSamples());

  // —— dashboard memory: everything survives refresh/deploy ——
  useEffect(() => {
    try {
      localStorage.setItem(TAB_KEY, tab);
    } catch {}
  }, [tab]);
  useEffect(() => {
    try {
      localStorage.setItem(ACTIVITY_KEY, JSON.stringify(activityLog.slice(0, ACTIVITY_CAP)));
    } catch {}
  }, [activityLog]);
  useEffect(() => {
    try {
      localStorage.setItem(DRAFT_KEY, JSON.stringify(config));
    } catch {}
  }, [config]);
  useEffect(() => {
    try {
      if (selectedId) localStorage.setItem(SELECTED_KEY, selectedId);
      else localStorage.removeItem(SELECTED_KEY);
    } catch {}
  }, [selectedId]);
  const [editorTab, setEditorTab] = useState("entry");
  const [showOverrides, setShowOverrides] = useState(false);
  const [busy, setBusy] = useState(false);
  const [simPaused, setSimPaused] = useState(false);
  const [broker, setBroker] = useState(null);
  const [dayPnl, setDayPnl] = useState(null);
  const [deployInfo, setDeployInfo] = useState(null);
  const [workspaceHydrated, setWorkspaceHydrated] = useState(false);
  const [workspaceSaveState, setWorkspaceSaveState] = useState("loading");

  // Server workspace is the deployment-safe copy. Local storage remains a fast
  // offline fallback while the API boots.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [workspace, sim] = await Promise.all([
          api.dashboardWorkspace(),
          api.sim({}),
        ]);
        if (cancelled) return;
        if (workspace?.draft && Array.isArray(workspace.draft.legs)) {
          setConfig(workspace.draft);
        }
        if (workspace?.tab) setTab(workspace.tab);
        if (workspace?.selected_id !== undefined) {
          setSelectedId(workspace.selected_id || null);
        }
        if (workspace?.editor_tab) setEditorTab(workspace.editor_tab);
        if (typeof workspace?.show_overrides === "boolean") {
          setShowOverrides(workspace.show_overrides);
        }
        setSimPaused(Boolean(sim?.paused));
      } catch {
        // Keep the local fallback; normal API status handling covers outages.
      } finally {
        if (!cancelled) {
          setWorkspaceHydrated(true);
          setWorkspaceSaveState("ready");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!workspaceHydrated) return undefined;
    const id = setTimeout(() => {
      setWorkspaceSaveState("saving");
      api
        .saveDashboardWorkspace({
          version: 1,
          saved_at: new Date().toISOString(),
          tab,
          selected_id: selectedId,
          editor_tab: editorTab,
          show_overrides: showOverrides,
          draft: config,
        })
        .then(() => setWorkspaceSaveState("saved"))
        .catch(() => setWorkspaceSaveState("error"));
    }, 600);
    return () => clearTimeout(id);
  }, [
    workspaceHydrated,
    tab,
    selectedId,
    editorTab,
    showOverrides,
    config,
  ]);

  const selected = useMemo(
    () => portfolios.find((p) => p.config.id === selectedId) || null,
    [portfolios, selectedId]
  );
  const hasUnsavedChanges = useMemo(
    () => !!selected && configFingerprint(config) !== configFingerprint(selected.config),
    [config, selected]
  );

  const logEvent = useCallback((level, text, details = {}, kind = "event") => {
    const entry = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      ts: fmtLogTs(),
      ts_ms: Date.now(),
      level: level || "info",
      kind,
      text: String(text || ""),
      details: sanitizeDetails(details || {}),
      source: "client",
    };
    setActivityLog((prev) => [entry, ...prev].slice(0, ACTIVITY_CAP));
    // Server memory — survives refresh / deploy / other devices
    api.postActivity(entry).catch(() => {});
    return entry;
  }, []);

  const flash = (text, isErr = false, details = {}, kind = "flash") => {
    if (isErr) {
      pushFailToast(text, details);
      return;
    }
    setMsg(text);
    setErr(null);
    if (text) logEvent("ok", text, details || {}, kind);
    setTimeout(() => {
      setMsg(null);
      setErr(null);
    }, 2500);
  };

  const pushFailToast = (text, details = {}) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const msgText = String(text || "Order failed");
    const reason =
      details?.failure_reason ||
      details?.error ||
      details?.summary ||
      (Array.isArray(details?.messages) ? details.messages.slice(-1)[0] : null);
    setFailToasts((t) => [
      ...t.slice(-7),
      { id, text: msgText, reason: reason && String(reason) !== msgText ? String(reason) : null },
    ]);
    logEvent(
      "err",
      msgText,
      {
        ...sanitizeDetails(details || {}),
        failure_reason: reason || details?.error || msgText,
        phase: details?.phase || "error",
      },
      "fail"
    );
    setTimeout(() => {
      setFailToasts((t) => t.filter((x) => x.id !== id));
    }, 6200);
  };

  const softBooks = useCallback(() => {
    api.orders().then(setOrders).catch(() => {});
    api.positions().then(setPositions).catch(() => {});
    api
      .brokerBalance()
      .then((bal) => setBalance(bal?.balance || null))
      .catch(() => {});
  }, []);

  const refresh = useCallback(async () => {
    try {
      const [p, o, pos, b] = await Promise.all([
        api.portfolios(),
        api.orders(),
        api.positions(),
        api.brokerStatus(),
      ]);
      setPortfolios(p);
      setOrders(o);
      setPositions(pos);
      setBroker(b);
      if (b?.is_live && b?.jainam?.interactive_logged_in) {
        try {
          setDayPnl(await api.brokerDayPnl());
        } catch {
          /* ignore */
        }
      }
    } catch (e) {
      /* ignore transient */
    }
  }, []);

  const refreshBalance = useCallback(async () => {
    try {
      const b = broker;
      if (b?.is_live && b?.jainam?.interactive_logged_in) {
        const bal = await api.brokerBalance();
        setBalance(bal?.balance || null);
        try {
          setDayPnl(await api.brokerDayPnl());
        } catch {
          /* keep previous */
        }
      }
    } catch {
      /* keep previous balance */
    }
  }, [broker]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const v = await api.systemVersion();
        if (!cancelled) setDeployInfo(v);
      } catch {
        /* ignore */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const refreshTags = useCallback(async () => {
    try {
      setTags(await api.tags());
    } catch {}
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const [u, tmpl, en] = await Promise.all([
          api.underlyings(),
          api.templates(),
          api.enums(),
        ]);
        setUnderlyings(u);
        setTemplates(tmpl);
        setEnums(en);
        const ex = await api.expiries("NIFTY");
        setExpiries(ex);
        // Don't clobber a restored draft's expiry
        setConfig((c) => (c.expiry ? c : { ...c, expiry: ex[0] }));
        await refreshTags();
        await refresh();
      } catch (e) {
        flash(e.message, true);
      }
    })();
  }, [refresh, refreshTags]);

  useEffect(() => {
    const id = setInterval(refresh, 4000);
    return () => clearInterval(id);
  }, [refresh]);

  // Balance (margin + RMS fallback) — Net PnL itself ticks from /positions
  useEffect(() => {
    const id = setInterval(refreshBalance, 10000);
    return () => clearInterval(id);
  }, [refreshBalance]);

  useEffect(() => {
    const id = setInterval(refreshTags, 15000);
    return () => clearInterval(id);
  }, [refreshTags]);

  // Real broker heartbeat. Backend only auto-repairs on auth death — not TLS hiccups.
  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      try {
        const p = await api.brokerPing(true);
        if (!cancelled) setConn(p);
      } catch (e) {
        if (!cancelled)
          setConn({
            ok: false,
            connection_state: broker?.is_live ? "DISCONNECTED" : "SIM",
            connection: {
              state: broker?.is_live ? "DISCONNECTED" : "SIM",
              detail: e.message || "Ping failed",
            },
          });
      }
    };
    tick();
    const id = setInterval(tick, 12000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [broker?.is_live]);

  useEffect(() => {
    const id = setInterval(async () => {
      try {
        setUnderlyings(await api.underlyings());
      } catch {}
    }, 2000);
    return () => clearInterval(id);
  }, []);

  const set = (path, value) => {
    setConfig((prev) => {
      const next = structuredClone(prev);
      const parts = path.split(".");
      let cur = next;
      for (let i = 0; i < parts.length - 1; i++) cur = cur[parts[i]];
      cur[parts[parts.length - 1]] = value;
      return next;
    });
  };

  const onSymbolChange = async (symbol) => {
    const meta = underlyings.find((u) => u.symbol === symbol);
    setConfig((c) => ({
      ...c,
      symbol,
      exchange: meta?.exchange || c.exchange,
    }));
    const ex = await api.expiries(symbol);
    setExpiries(ex);
    setConfig((c) => ({ ...c, expiry: ex[0], symbol, exchange: meta?.exchange || c.exchange }));
  };

  const applyGroupDefaultsLocal = (cfg, tagList) => {
    const tag = (tagList || []).find((t) => t.name === cfg.strategy_tag);
    const d = tag?.defaults;
    if (!d) return cfg;
    const next = structuredClone(cfg);
    const topKeys = [
      "product",
      "buy_trades_first",
      "tgt_sl_on_per_lot",
      "move_sl_to_cost",
      "positional",
      "allow_far_strikes",
      "implied_future",
      "premium_greek_legs",
      "leg_sl_at_broker",
      "trail_sl_only_after_move_to_cost",
      "legs_execution",
      "on_leg_fail",
      "default_lots",
      "start_time",
      "end_time",
      "sqoff_time",
      "strike_selection",
      "underlying",
      "price_type",
    ];
    for (const k of topKeys) {
      if (d[k] != null) next[k] = d[k];
    }
    next.entry = {
      ...next.entry,
      ...(d.entry_order_type != null ? { order_type: d.entry_order_type } : {}),
      ...(d.execution_mode != null ? { execution_mode: d.execution_mode } : {}),
    };
    next.exit = {
      ...next.exit,
      ...(d.exit_order_type != null ? { order_type: d.exit_order_type } : {}),
      ...(d.exit_sell_trades_first != null
        ? { exit_sell_trades_first: d.exit_sell_trades_first }
        : {}),
      ...(d.on_complete_reexecute != null
        ? { on_complete_reexecute: d.on_complete_reexecute }
        : {}),
    };
    next.combined_target = {
      ...next.combined_target,
      ...(d.combined_target_type != null ? { target_type: d.combined_target_type } : {}),
      ...(d.combined_target_value != null ? { target_value: d.combined_target_value } : {}),
      ...(d.combined_on_target != null ? { on_target: d.combined_on_target } : {}),
    };
    next.combined_sl = {
      ...next.combined_sl,
      ...(d.combined_sl_type != null ? { sl_type: d.combined_sl_type } : {}),
      ...(d.combined_sl_value != null ? { sl_value: d.combined_sl_value } : {}),
      ...(d.combined_on_sl != null ? { on_sl: d.combined_on_sl } : {}),
    };
    next.extra = {
      ...next.extra,
      ...(d.combined_wait_and_trade != null
        ? { combined_wait_and_trade: d.combined_wait_and_trade }
        : {}),
      ...(d.force_other_legs_on_wt != null
        ? { force_other_legs_on_wt: d.force_other_legs_on_wt }
        : {}),
    };
    next.range_breakout = {
      ...next.range_breakout,
      ...(d.range_breakout_enabled != null ? { enabled: d.range_breakout_enabled } : {}),
    };
    next.dynamic_hedge = {
      ...next.dynamic_hedge,
      ...(d.dynamic_hedge_enabled != null ? { enabled: d.dynamic_hedge_enabled } : {}),
      ...(d.hedge_min_distance != null ? { min_hedge_distance: d.hedge_min_distance } : {}),
      ...(d.hedge_max_distance != null ? { max_hedge_distance: d.hedge_max_distance } : {}),
      ...(d.hedge_max_premium != null ? { max_premium: d.hedge_max_premium } : {}),
      ...(d.hedge_unsatisfied_action != null
        ? { unsatisfied_action: d.hedge_unsatisfied_action }
        : {}),
    };
    if (d.execute_legs_delay_seconds != null) {
      next.other = { ...next.other, execute_legs_delay_seconds: d.execute_legs_delay_seconds };
    }
    const otherPatch = {};
    for (const k of [
      "reexecute_count",
      "order_slicing",
      "trail_wait_and_trade",
      "straddle_width_multiplier",
      "delay_between_legs_seconds",
      "on_target_action_on",
      "on_sl_action_on",
      "portfolio_reexec_safety_seconds",
      "leg_reexec_safety_seconds",
      "leg_tgt_monitoring",
      "leg_sl_monitoring",
      "combined_monitoring",
    ]) {
      if (d[k] != null) otherPatch[k] = d[k];
    }
    next.other = { ...next.other, ...otherPatch };
    next.legs = (next.legs || []).map((leg) => ({
      ...leg,
      lots: d.default_lots != null ? d.default_lots : leg.lots,
      target_type: d.target_type != null ? d.target_type : leg.target_type,
      target_value: d.target_value != null ? d.target_value : leg.target_value,
      sl_type: d.sl_type != null ? d.sl_type : leg.sl_type,
      sl_value: d.sl_value != null ? d.sl_value : leg.sl_value,
      on_target: d.on_target != null ? d.on_target : leg.on_target,
      on_sl: d.on_sl != null ? d.on_sl : leg.on_sl,
      wait_and_trade:
        d.leg_wait_and_trade != null && !leg.hedge_required
          ? d.leg_wait_and_trade || null
          : leg.wait_and_trade,
    }));
    return next;
  };

  const applyTemplate = (name) => {
    const t = templates.find((x) => x.name === name);
    if (!t) return;
    setConfig((c) => {
      const next = {
        ...c,
        predefined_strategy: name,
        name: name,
        legs: t.legs.map((l, i) => ({
          ...emptyLeg(i + 1),
          ...l,
          lots: c.default_lots,
          expiry: c.expiry,
        })),
      };
      return applyGroupDefaultsLocal(next, tags);
    });
  };

  const onStrategyTagChange = (tagName) => {
    setConfig((c) => applyGroupDefaultsLocal({ ...c, strategy_tag: tagName }, tags));
  };

  const addLeg = () => {
    setConfig((c) => ({
      ...c,
      legs: [...c.legs, emptyLeg(c.legs.length + 1)],
    }));
  };

  const updateLeg = (idx, key, value) => {
    setConfig((c) => {
      const legs = c.legs.map((l, i) => (i === idx ? { ...l, [key]: value } : l));
      return { ...c, legs };
    });
  };

  const removeLeg = (idx) => {
    setConfig((c) => ({
      ...c,
      legs: c.legs.filter((_, i) => i !== idx).map((l, i) => ({ ...l, id: i + 1 })),
    }));
  };

  const savePortfolio = async () => {
    setBusy(true);
    try {
      const payload = structuredClone(config);
      // Ensure expiry — required for a usable portfolio
      if (!payload.expiry) {
        const ex = await api.expiries(payload.symbol);
        if (!ex?.length) throw new Error("No expiry available for " + payload.symbol);
        payload.expiry = ex[0];
        setConfig((c) => ({ ...c, expiry: ex[0] }));
      }
      payload.legs = payload.legs.map((l, i) => ({
        ...l,
        id: i + 1,
        expiry: l.expiry || payload.expiry,
        lots: l.lots || payload.default_lots,
        wait_and_trade: l.wait_and_trade || null,
        target_value: l.target_value || null,
        sl_value: l.sl_value || null,
      }));
      delete payload.id;

      let rt;
      const running =
        selected &&
        ["Active", "Executing", "Monitoring"].includes(selected.status);
      if (running) {
        throw new Error(
          "Portfolio is running — use Running Adjust (add/exit qty, add/delete legs) or SqOff first. Template Save is blocked while live."
        );
      }
      const canUpdate = !!(selectedId && selected);

      if (canUpdate) {
        try {
          rt = await api.updatePortfolio(selectedId, { ...payload, id: selectedId });
        } catch (e) {
          // Stale selectedId after API restart — create fresh
          const msg = String(e.message || e);
          if (/not found|404/i.test(msg)) {
            rt = await api.createPortfolio(payload);
            setSelectedId(rt.config.id);
          } else {
            throw e;
          }
        }
      } else {
        rt = await api.createPortfolio(payload);
        setSelectedId(rt.config.id);
      }
      setConfig(structuredClone(rt.config));
      flash(
        `Saved ${rt.config.name}`,
        false,
        {
          portfolio_id: rt.config.id,
          portfolio_name: rt.config.name,
          symbol: rt.config.symbol,
          exchange: rt.config.exchange,
          expiry: rt.config.expiry,
          default_lots: rt.config.default_lots,
          strategy_tag: rt.config.strategy_tag,
          status: rt.status,
          legs: (rt.legs || []).map(legDetailFromRuntime),
          leg_count: (rt.config.legs || []).length,
          config_legs: (rt.config.legs || []).map((l) => ({
            id: l.id,
            transaction: l.transaction,
            option_type: l.option_type,
            strike: l.strike ?? l.relative_strike,
            lots: l.lots,
            idle: l.idle,
            target_value: l.target_value,
            sl_value: l.sl_value,
          })),
          net_pnl: totalPnl,
        },
        "save"
      );
      await refresh();
    } catch (e) {
      flash(e.message || String(e), true, { error: String(e.message || e) });
    } finally {
      setBusy(false);
    }
  };

  const loadPortfolio = (p) => {
    setSelectedId(p.config.id);
    setConfig(structuredClone(p.config));
    setTab("builder");
    logEvent(
      "info",
      `Loaded portfolio · ${p.config?.name || p.config?.id}`,
      {
        portfolio_id: p.config?.id,
        portfolio_name: p.config?.name,
        symbol: p.config?.symbol,
        status: p.status,
        legs: (p.legs || []).map(legDetailFromRuntime),
        pnl: p.pnl,
        net_pnl: totalPnl,
      },
      "builder"
    );
  };

  const act = (fn, okMsg, opts = {}) => {
    const { block = false, kind = "event", details = {} } = opts || {};
    const base = sanitizeDetails({
      ...details,
      net_pnl: totalPnl,
      mode: broker?.trading_mode,
      selected_id: selectedId,
    });
    if (okMsg) logEvent("info", `→ ${okMsg}`, { ...base, phase: "start" }, kind);
    if (block) setBusy(true);
    return Promise.resolve()
      .then(() => fn())
      .then((res) => {
        const extracted = extractActionDetails(res);
        const analysis = analyzeResult(res);
        const payload = {
          ...base,
          ...extracted,
          messages: analysis.messages.length ? analysis.messages : extracted.messages_tail,
          messages_tail: analysis.messages.length
            ? analysis.messages.slice(-8)
            : extracted.messages_tail,
          rejected_legs: analysis.rejected.map(legDetailFromRuntime),
          failure_reason: analysis.reason,
          result_status: analysis.status || extracted.status,
          net_pnl: totalPnl,
        };

        // Soft fails (SIM schedule/gap/leg reject) return HTTP 200 + status Failed
        if (analysis.failed || analysis.softFailed) {
          const failText = analysis.reason
            ? `${okMsg || "Action"} failed · ${analysis.reason}`
            : `${okMsg || "Action"} failed`;
          pushFailToast(failText, {
            ...payload,
            phase: "soft_fail",
            summary: analysis.reason,
            error: analysis.reason,
          });
          softBooks();
          refresh();
          return res;
        }

        if (analysis.partialReject) {
          logEvent(
            "err",
            `Partial reject · ${analysis.reason || `${analysis.rejected.length} leg(s)`}`,
            {
              ...payload,
              phase: "partial_reject",
              summary: analysis.reason,
              error: analysis.reason,
            },
            "fail"
          );
        }

        if (okMsg) {
          setMsg(okMsg);
          setErr(null);
          logEvent("ok", okMsg, { ...payload, phase: "done" }, kind);
          setTimeout(() => {
            setMsg((m) => (m === okMsg ? null : m));
          }, 2200);
        }
        softBooks();
        refresh();
        return res;
      })
      .catch((e) => {
        const errBits = errorToDetails(e);
        pushFailToast(e.message || String(e), {
          ...base,
          ...errBits,
          phase: "error",
          failure_reason: errBits.error,
        });
      })
      .finally(() => {
        if (block) setBusy(false);
      });
  };

  const executePortfolio = (id, name = id) => {
    const live = !!broker?.is_live;
    return act(
      () => (live ? api.executeLive(id) : api.execute(id)),
      live ? `LIVE execute · ${name}` : `Executed · ${name}`,
      {
        kind: "execute",
        details: { portfolio_id: id, portfolio_name: name, live },
      }
    );
  };

  const positionsPnl = useMemo(
    () => positions.reduce((s, p) => s + (Number(p.pnl) || 0), 0),
    [positions]
  );
  const balancePnl = useMemo(() => rmsNetPnl(balance), [balance]);
  const dayBookPnl = Number(dayPnl?.net_pnl);
  // Priority: live position MTM → day-book matched fills → RMS (often stale/zero on Jainam)
  const totalPnl = useMemo(() => {
    if (positions.length > 0 && Number.isFinite(positionsPnl) && Math.abs(positionsPnl) > 1e-9) {
      return positionsPnl;
    }
    if (Number.isFinite(dayBookPnl)) return dayBookPnl;
    if (positions.length > 0) return positionsPnl;
    if (balancePnl != null) return balancePnl;
    return 0;
  }, [positions.length, positionsPnl, dayBookPnl, balancePnl]);
  const unrealizedSum = useMemo(
    () =>
      positions.length
        ? positions.reduce((s, p) => s + (Number(p.unrealized_pnl) || 0), 0)
        : Number(dayPnl?.unrealized_pnl) || 0,
    [positions, dayPnl]
  );
  const realizedSum = useMemo(
    () =>
      positions.length
        ? positions.reduce((s, p) => s + (Number(p.realized_pnl) || 0), 0)
        : Number(dayPnl?.realized_pnl) || Number(dayPnl?.net_pnl) || 0,
    [positions, dayPnl]
  );

  // Record each live broker Net PnL / MTM reading (tick-by-tick, no averaging)
  useEffect(() => {
    if (!inPnlSession()) return;
    setPnlSamples((prev) => {
      const next = recordPnlSample(prev, totalPnl);
      savePnlSamples(next);
      return next;
    });
  }, [totalPnl, positions, balance]);

  // Hydrate the MTM chart from the server-recorded ticks (real memory —
  // survives refresh, other devices, and deploys)
  const hydratePnl = useCallback(async () => {
    try {
      const r = await api.pnlToday();
      const day = r?.date;
      const server = (r?.samples || [])
        .map((s) => ({
          t: Number(s.ts) || Date.parse(s.t),
          pnl: Number(s.pnl),
          date: day,
          minute: Number(s.minute),
        }))
        .filter((s) => Number.isFinite(s.t) && Number.isFinite(s.pnl));
      if (!server.length) return;
      setPnlSamples((prev) => {
        const next = mergePnlSamples(prev, server);
        savePnlSamples(next);
        return next;
      });
    } catch {
      /* server history optional */
    }
  }, []);

  // Hydrate Activity from server (engine book changes + client punches)
  const hydrateActivity = useCallback(async () => {
    try {
      const r = await api.activityToday(ACTIVITY_CAP);
      const server = Array.isArray(r?.entries) ? r.entries : [];
      if (!server.length) return;
      setActivityLog((prev) => {
        const next = mergeActivity(prev, server);
        try {
          localStorage.setItem(ACTIVITY_KEY, JSON.stringify(next));
        } catch {}
        return next;
      });
    } catch {
      /* server activity optional until first deploy */
    }
  }, []);

  useEffect(() => {
    hydratePnl();
    hydrateActivity();
    const id = setInterval(() => {
      hydratePnl();
      hydrateActivity();
    }, 15000);
    return () => clearInterval(id);
  }, [hydratePnl, hydrateActivity]);

  const spotU = underlyings.find((u) => u.symbol === config.symbol);
  const valuePerLot = selected?.value_per_lot ?? null;
  const valueAllLots =
    selected?.value_all_lots ??
    (valuePerLot != null ? valuePerLot * (config.default_lots || 1) : null);
  const receivePremium =
    valueAllLots == null ? null : Math.max(0, -Number(valueAllLots || 0));
  const connState = conn?.connection_state || conn?.connection?.state || (broker?.is_live ? "…" : "SIM");
  const connDetail = conn?.connection?.detail || broker?.warning || "";
  const riskMode = conn?.risk_mode || conn?.desk?.risk_mode || (connState === "LIVE" || connState === "SIM" ? "ARMED" : "FROZEN");
  const deskFrozen = Boolean(conn?.frozen ?? conn?.desk?.frozen ?? riskMode === "FROZEN");
  const persistFrozen = Boolean(conn?.persist_frozen ?? conn?.desk?.persist_frozen);
  const persistError = conn?.persist_error || conn?.desk?.persist_error || "";
  const lossKill = conn?.loss_kill || conn?.desk?.loss_kill || {};
  const lossKillActive = Boolean(lossKill.active);
  const slMode = conn?.sl_mode || conn?.desk?.sl_mode || (broker?.is_live ? "engine_only" : "sim");
  const lastRepair = conn?.desk?.last_repair_at || conn?.last_repair_at;
  const snapAge = conn?.desk?.snapshot_age_sec;
  const connClass =
    connState === "LIVE"
      ? "conn-live"
      : connState === "SIM"
        ? "conn-sim"
        : connState === "DEGRADED"
          ? "conn-degraded"
          : "conn-dead";

  useEffect(() => {
    const mode = broker?.is_live ? "LIVE" : "SIM";
    document.documentElement.dataset.tradingMode = mode;
    document.title =
      mode === "LIVE"
        ? "LIVE · Apex FO — Options Strategy Execution"
        : "SIM · Apex FO — Options Strategy Execution";
  }, [broker?.is_live]);

  const runPosAction = (p, action, valueOverride, extra = {}) => {
    const value =
      valueOverride ||
      posDraft[p.trading_symbol]?.value ||
      (action === "squareoff" || action === "roll" ? "100%" : "50%");
    const body = {
      action,
      trading_symbol: p.trading_symbol,
      portfolio_id: p.portfolio_id,
      leg_id: p.leg_id || null,
      value,
      exchange: p.exchange,
      exchange_instrument_id: p.exchange_instrument_id,
      transaction: p.transaction,
      product: p.product,
      option_type: p.option_type,
      strike: p.strike,
      expiry: p.expiry,
      roll_mode: extra.roll_mode || "closer_atm",
      steps: extra.steps || 1,
    };
    logEvent(
      "info",
      `→ ${action.toUpperCase()} ${value} · ${p.trading_symbol}`,
      {
        action,
        value,
        trading_symbol: p.trading_symbol,
        side: p.transaction,
        option_type: p.option_type,
        strike: p.strike,
        product: p.product,
        open_qty: p.qty,
        roll_mode: extra.roll_mode,
        steps: extra.steps,
        net_pnl: totalPnl,
      },
      "position"
    );

    return api
      .positionAction(body)
      .then((res) => {
        if (res && res.ok === false) {
          const reason =
            res.order?.message ||
            res.message ||
            res.detail ||
            `${action} rejected for ${p.trading_symbol}`;
          pushFailToast(`${action.toUpperCase()} failed · ${p.trading_symbol}: ${reason}`, {
            action,
            trading_symbol: p.trading_symbol,
            value,
            order: res.order,
            error: reason,
          });
        } else {
          const o = res?.order || {};
          logEvent(
            "ok",
            `${action.toUpperCase()} filled · ${p.trading_symbol}`,
            {
              action: res?.action || action,
              side: res?.side || o.transaction,
              qty: res?.qty ?? o.qty,
              lot_size: res?.lot_size,
              value,
              trading_symbol: p.trading_symbol,
              rolled_to: res?.rolled_to,
              roll_mode: res?.roll_mode || extra.roll_mode,
              steps: extra.steps,
              order: o,
              exit: res?.exit,
              entry: res?.entry,
              plan: res?.plan,
              slices: res?.slices,
              net_pnl: totalPnl,
              summary: [
                res?.side || o.transaction,
                `qty ${res?.qty ?? o.qty ?? "?"}`,
                o.status,
                o.avg_price ? `avg ${o.avg_price}` : null,
                res?.rolled_to ? `→ ${res.rolled_to}` : null,
              ]
                .filter(Boolean)
                .join(" · "),
            },
            "position"
          );
        }
        softBooks();
        return res;
      })
      .catch((e) => {
        pushFailToast(
          `${action.toUpperCase()} failed · ${p.trading_symbol}: ${e.message || e}`,
          {
            action,
            trading_symbol: p.trading_symbol,
            value,
            ...errorToDetails(e),
            side: p.transaction,
            option_type: p.option_type,
            strike: p.strike,
            open_qty: p.qty,
            portfolio_id: p.portfolio_id,
            failure_reason: String(e.message || e),
          }
        );
        softBooks();
        throw e;
      });
  };

  return (
    <div className={`app ${broker?.is_live ? "app-live" : "app-sim"}`}>
      <div className="fail-toast-stack" aria-live="polite">
        {failToasts.map((t) => (
          <div key={t.id} className="fail-toast">
            <strong>Failed</strong>
            <span>{t.text}</span>
            {t.reason && <span className="fail-toast-reason mono">{t.reason}</span>}
            <button
              type="button"
              className="fail-toast-x"
              onClick={() => setFailToasts((all) => all.filter((x) => x.id !== t.id))}
            >
              ×
            </button>
          </div>
        ))}
      </div>
      <div className="top-freeze">
      <div
        className={`mode-banner ${broker?.is_live ? "mode-banner-live" : "mode-banner-sim"}`}
        role="status"
        aria-live="polite"
      >
        <span>
          <strong>{broker?.is_live ? "LIVE DESK" : "SIMULATOR DESK"}</strong>
          {broker?.is_live
            ? " · real money via Jainam — keep Feed LIVE before punching"
            : " · paper book — no broker orders"}
        </span>
        <span className="deploy-meta mono" title={(deployInfo?.history || []).map((h) => `${h.deployed_at || ""} ${h.commit || ""} ${h.message || ""}`).join("\n")}>
          {deployInfo?.commit ? (
            <>
              build <strong>{deployInfo.commit}</strong>
              {deployInfo.deployed_at
                ? ` · ${new Date(deployInfo.deployed_at).toLocaleString("en-IN", { hour12: false })}`
                : ""}
              {deployInfo.history?.length ? ` · ${deployInfo.history.length} deploys` : ""}
            </>
          ) : (
            "build …"
          )}
        </span>
      </div>
      <div
        className={`desk-health ${
          persistFrozen || lossKillActive || deskFrozen
            ? "desk-health-frozen"
            : "desk-health-armed"
        }`}
        role="status"
        title={
          persistError ||
          lossKill.reason ||
          conn?.desk?.last_freeze_reason ||
          connDetail ||
          ""
        }
      >
        <span>
          Risk <strong className="mono">{riskMode}</strong>
        </span>
        <span>
          Feed <strong className="mono">{connState}</strong>
          {conn?.ping_ms != null ? ` · ${Math.round(conn.ping_ms)}ms` : ""}
        </span>
        <span>
          Keepalive{" "}
          <strong className="mono">
            {conn?.desk?.keepalive_running ? "ON" : "—"}
          </strong>
        </span>
        <span>
          Repair{" "}
          <strong className="mono">
            {lastRepair
              ? new Date(lastRepair).toLocaleTimeString("en-IN", { hour12: false })
              : "none"}
            {conn?.desk?.repair_count ? ` · ×${conn.desk.repair_count}` : ""}
          </strong>
        </span>
        <span>
          Snapshot{" "}
          <strong className="mono">
            {snapAge != null ? `${Math.round(snapAge)}s` : "—"}
          </strong>
        </span>
        {persistFrozen && (
          <span title={persistError || "Checkpoint write failed"}>
            Persist <strong className="mono">FROZEN</strong>
          </span>
        )}
        {lossKillActive && (
          <span title={lossKill.reason || "Max-loss kill switch"}>
            Kill <strong className="mono">TRIPPED</strong>
          </span>
        )}
        {broker?.is_live && (
          <span title="Protective SL is monitored by the engine — Jainam exchange SL is not placed">
            SL <strong className="mono">ENGINE</strong>
          </span>
        )}
      </div>
      {broker?.is_live && (
        <div className="live-sl-banner" role="status">
          LIVE stop-loss is <strong>engine-only</strong> (ticks → market exit). Jainam
          exchange SL is not placed. Set User/Strategy max-loss for the kill switch.
        </div>
      )}
      <header className="topbar">
        <div className="brand">
          <h1>
            Apex <em>FO</em>
          </h1>
          <p>Multi-leg options execution for NSE FO &amp; BSE FO</p>
        </div>
        <div className="top-actions">
          <span
            className={`pill ${broker?.is_live ? "pill-mode-live" : "pill-mode-sim"}`}
            title={
              broker?.is_live
                ? "LIVE mode — orders go to Jainam"
                : "SIMULATOR mode — paper fills only"
            }
          >
            Mode <strong>{broker?.trading_mode || "…"}</strong>
          </span>
          <span className={`pill conn-pill ${connClass}`} title={connDetail}>
            Feed{" "}
            <strong className="mono tabular">
              {String(connState).padEnd(4, "\u00a0")}
              {conn?.ping_ms != null
                ? ` · ${String(Math.round(conn.ping_ms)).padStart(3, "\u00a0")}ms`
                : " · —\u00a0\u00a0ms"}
              {conn?.connection?.last_tick_age_sec != null
                ? ` · ${String(Math.round(Number(conn.connection.last_tick_age_sec))).padStart(2, "\u00a0")}s`
                : ""}
            </strong>
          </span>
          <span className="pill tabular">
            Orders <strong>{String(orders.length).padStart(2, "\u00a0")}</strong>
          </span>
          <span className="pill tabular">
            Pos <strong>{String(positions.length).padStart(2, "\u00a0")}</strong>
          </span>
          <span
            className={`pill memory-save ${workspaceSaveState === "error" ? "pnl-neg" : ""}`}
            title={
              workspaceSaveState === "error"
                ? "Dashboard draft could not reach durable server memory"
                : "Builder and navigation draft are stored in durable server workspace"
            }
          >
            Workspace <strong>{workspaceSaveState.toUpperCase()}</strong>
          </span>
          <span
            className={`pill tabular ${pnlClass(totalPnl)}`}
            title={`Net PnL source: ${
              positions.length && Math.abs(positionsPnl) > 1e-9
                ? "broker positions"
                : dayPnl?.source || (balancePnl != null ? "RMS" : "none")
            } · U ${fmt(unrealizedSum)} / R ${fmt(realizedSum)}${
              balancePnl != null ? ` · RMS ${fmt(balancePnl)}` : ""
            }`}
          >
            Net PnL <strong className="mono">{fmt(totalPnl)}</strong>
          </span>
          <span className="pill pill-margin tabular">
            Margin{" "}
            <strong className="mono">
              {balance?.BalanceList?.[0]?.limitObject?.RMSSubLimits
                ? fmt(
                    Number(
                      balance.BalanceList[0].limitObject.RMSSubLimits.netMarginAvailable || 0
                    )
                  )
                : "—"}
            </strong>
          </span>
          <HelpTip
            title="Lock dashboard"
            how="Locks the desk behind the PIN gate and clears the dashboard session token. It does not logout Jainam or switch mode — use Stop LIVE for that."
          >
            <button className="btn" type="button" onClick={() => onLock?.()}>
              Lock
            </button>
          </HelpTip>
          <HelpTip
            title="Go LIVE + Login"
            how="Switches TRADING_MODE to LIVE, logs into Jainam interactive + market data, and arms the live feed. Real money orders after this."
            steps={[
              "Requires JAINAM_* keys in .env",
              "Feed pill must become LIVE before punching",
              "Every order is recorded in Activity with full detail",
            ]}
          >
            <button
              className="btn btn-warn"
              onClick={() =>
                act(
                  async () => {
                    await api.setMode("LIVE");
                    const login = await api.brokerLogin();
                    const ex = await api.expiries(config.symbol || "NIFTY");
                    setExpiries(ex);
                    if (ex?.length) setConfig((c) => ({ ...c, expiry: ex[0] }));
                    const p = await api.brokerPing(true);
                    setConn(p);
                    await refresh();
                    return login;
                  },
                  "LIVE login + feed armed",
                  { kind: "mode", details: { mode: "LIVE", action: "login" } }
                )
              }
            >
              Go LIVE + Login
            </button>
          </HelpTip>
          {broker?.is_live && (
            <HelpTip
              title="Stop LIVE"
              how="Flattens open engine books (or parks residuals as RecoveryRequired), logs out Jainam, then switches to Simulator. Soft stop refuses if broker risk remains; Force parks without SIM-managing LIVE legs."
              steps={[
                "Attempts square-off of open books",
                "Refuses if NetWise/engine residual unless you Force",
                "Mode pill becomes SIM — never fake-manages LIVE risk",
              ]}
            >
              <button
                className="btn btn-danger"
                onClick={() => {
                  if (
                    !confirmDesk(
                      "Stop LIVE?\n\nWill flatten open books, verify residual risk, then logout Jainam and switch to Simulator."
                    )
                  ) {
                    return;
                  }
                  act(
                    async () => {
                      try {
                        const r = await api.brokerStop(false);
                        const p = await api.brokerPing(false).catch(() => null);
                        if (p) setConn(p);
                        await refresh();
                        return r;
                      } catch (e) {
                        const msg = String(e?.message || e || "");
                        if (
                          msg.includes("residual") ||
                          msg.includes("409") ||
                          msg.includes("Refuse")
                        ) {
                          if (
                            !confirmDesk(
                              `${msg}\n\nForce Stop LIVE anyway?\nOpen books will be parked as RecoveryRequired — SIM will NOT manage them.`
                            )
                          ) {
                            throw e;
                          }
                          const r = await api.brokerStop(true);
                          const p = await api.brokerPing(false).catch(() => null);
                          if (p) setConn(p);
                          await refresh();
                          return r;
                        }
                        throw e;
                      }
                    },
                    "LIVE stopped — back on Simulator",
                    { kind: "mode", details: { mode: "SIM", action: "stop" } }
                  );
                }}
              >
                Stop LIVE
              </button>
            </HelpTip>
          )}
          {broker?.is_live && (
            <HelpTip
              title="Account Flat"
              how="Emergency flatten: squares every open engine book, then squares every non-zero Jainam NetWise position (orphans / chain included). Does not logout or switch to SIM."
            >
              <button
                className="btn btn-danger"
                type="button"
                onClick={() => {
                  if (
                    !confirmDesk(
                      "ACCOUNT FLAT?\n\nExits ALL engine books and ALL Jainam NetWise positions (including orphans/chain). Mode stays LIVE."
                    )
                  ) {
                    return;
                  }
                  act(
                    () => api.accountFlat(),
                    "Account flat requested",
                    { kind: "account_flat", details: { action: "account-flat" } }
                  );
                }}
              >
                Account Flat
              </button>
            </HelpTip>
          )}
          {lossKillActive && (
            <HelpTip
              title="Clear max-loss kill"
              how="After a User/Strategy max-loss trip, new entries stay blocked until you clear the kill switch."
            >
              <button
                className="btn btn-warn"
                type="button"
                onClick={() => {
                  if (
                    !confirmDesk(
                      `Clear max-loss kill switch?\n\n${lossKill.reason || "Kill is active."}`
                    )
                  ) {
                    return;
                  }
                  act(
                    async () => {
                      const r = await api.clearLossKill();
                      const p = await api.brokerPing(false).catch(() => null);
                      if (p) setConn(p);
                      return r;
                    },
                    "Kill switch cleared",
                    { kind: "loss_kill", details: { action: "clear" } }
                  );
                }}
              >
                Clear Kill
              </button>
            </HelpTip>
          )}
          {!broker?.is_live && (
            <HelpTip
              title="Use Simulator"
              how="Paper-trading mode. Portfolios, chain punches and adjusts fill against the SIM book — no broker orders. Failures (schedule, gap, leg reject) still land in Activity with the reason."
            >
              <button
                className="btn"
                onClick={() =>
                  act(() => api.setMode("SIM"), "Back to Simulator", {
                    kind: "mode",
                    details: { mode: "SIM" },
                  })
                }
              >
                Use Simulator
              </button>
            </HelpTip>
          )}
          <HelpTip
            title="Halt API"
            how="Flattens/parks LIVE risk like Stop LIVE, then stops the backend process. Prefer Stop LIVE for a soft disarm. systemd Restart may bring the API back."
          >
            <button
              className="btn btn-danger"
              type="button"
              onClick={() => {
                if (
                  !confirmDesk(
                    "Halt the API process?\n\nFlattens LIVE risk first, then stops the process (systemd may auto-restart)."
                  )
                ) {
                  return;
                }
                act(
                  async () => {
                    try {
                      const r = await api.systemShutdown(false);
                      setTimeout(() => onLock?.(), 500);
                      return r;
                    } catch (e) {
                      const msg = String(e?.message || e || "");
                      if (
                        msg.includes("residual") ||
                        msg.includes("409") ||
                        msg.includes("Refuse") ||
                        msg.includes("Halt refused")
                      ) {
                        if (
                          !confirmDesk(
                            `${msg}\n\nForce Halt anyway? Residual books park as RecoveryRequired.`
                          )
                        ) {
                          throw e;
                        }
                        const r = await api.systemShutdown(true);
                        setTimeout(() => onLock?.(), 500);
                        return r;
                      }
                      throw e;
                    }
                  },
                  "API halt requested",
                  { kind: "system", details: { action: "shutdown" } }
                );
              }}
            >
              Halt API
            </button>
          </HelpTip>
          {!broker?.is_live && (
            <HelpTip
              title="Pause / Resume simulator feed"
              how="Pauses only the SIM price feed so spots freeze. It never affects LIVE market data and does not cancel open orders."
            >
              <button
                className="btn"
                onClick={() =>
                  act(
                    async () => {
                      const r = await api.sim({ paused: !simPaused });
                      setSimPaused(r.paused);
                      return r;
                    },
                    simPaused ? "Simulator feed resumed" : "Simulator feed paused",
                    { kind: "feed", details: { paused: !simPaused } }
                  )
                }
              >
                {simPaused ? "Resume SIM Feed" : "Pause SIM Feed"}
              </button>
            </HelpTip>
          )}
          {!broker?.is_live && (
            <HelpTip
              title="SIM User SqOff"
              how="Emergency square-off for the SIMULATOR user only — exits every open SIM portfolio book. Hidden in LIVE so it cannot be mistaken for a live flatten."
            >
              <button
                className="btn btn-danger"
                onClick={() => {
                  if (!confirmDesk("Square off ALL Simulator portfolios?")) return;
                  act(() => api.userSqOff("SIMULATOR"), "User square-off done", {
                    kind: "sqoff",
                    details: { user_id: "SIMULATOR" },
                  });
                }}
              >
                SIM User SqOff
              </button>
            </HelpTip>
          )}
          {broker?.is_live && (
            <HelpTip
              title="Reconcile LIVE books"
              how="Re-check restored engine legs against Jainam NetWise. Mismatches stay parked as RecoveryRequired until you Resume."
            >
              <button
                className="btn"
                onClick={() =>
                  act(
                    async () => {
                      const r = await api.brokerReconcile();
                      await refresh();
                      return r;
                    },
                    "LIVE reconcile finished",
                    { kind: "broker", details: { action: "reconcile" } }
                  )
                }
              >
                Reconcile
              </button>
            </HelpTip>
          )}
        </div>
      </header>

      <div className="ticker">
        {underlyings.slice(0, 6).map((u) => (
          <div className="tick" key={u.symbol}>
            <div className="sym">
              <span>{u.symbol}</span>
              <span className={`badge ${u.exchange}`}>{u.exchange}</span>
            </div>
            <div className="px">{fmt(u.spot)}</div>
            <div className="chg">
              Fut {fmt(u.future)} · Lot {u.lot_size} · Qty/lot {u.lot_size}
              {!broker?.is_live && (
                <div className="actions-row" style={{ marginTop: 6 }}>
                  <button
                    className="btn btn-ghost"
                    style={{ padding: "4px 8px", fontSize: 12 }}
                    onClick={() => api.bump(u.symbol, -10).then(() => api.underlyings().then(setUnderlyings))}
                  >
                    −10
                  </button>
                  <button
                    className="btn btn-ghost"
                    style={{ padding: "4px 8px", fontSize: 12 }}
                    onClick={() => api.bump(u.symbol, 10).then(() => api.underlyings().then(setUnderlyings))}
                  >
                    +10
                  </button>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>

      <div className={`msg-slot ${(msg || err) ? "has-msg" : ""} ${(err || (connDetail && connState !== "LIVE" && connState !== "SIM")) ? "error" : ""}`}>
        {(msg || err) && <div className={`msg ${err ? "error" : ""}`}>{err || msg}</div>}
        {(connDetail || broker?.warning) && connState !== "LIVE" && connState !== "SIM" && !(msg || err) && (
          <div className={`msg ${connState === "DEGRADED" ? "" : "error"}`}>
            {connDetail || broker?.warning}
          </div>
        )}
      </div>

      <nav className="tabs">
        {[
          ["builder", "Portfolio Builder"],
          ["book", "Portfolios"],
          ["orders", "Order Book"],
          ["positions", "Positions"],
          ["strategies", "Strategy Tags"],
          ["chain", "Option Chain"],
          ["activity", "Activity"],
          ["memory", "Memory"],
        ].map(([id, label]) => (
          <button
            key={id}
            className={`tab ${tab === id ? "active" : ""}`}
            onClick={() => setTab(id)}
          >
            {label}
            {id === "activity" && activityLog.length > 0 ? (
              <span className="tab-count">{activityLog.length}</span>
            ) : null}
          </button>
        ))}
      </nav>
      </div>

      {tab === "builder" && (
        <div className="grid-2 builder-layout">
          <div className="panel builder-editor">
            <div className="panel-head">
              <h2>Options Portfolio Execution</h2>
              <div className="actions-row">
                <button
                  className="btn"
                  disabled={busy}
                  onClick={() => {
                    setSelectedId(null);
                    setConfig(defaultConfig());
                  }}
                >
                  New
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy}
                  onClick={() => savePortfolio()}
                >
                  Save Portfolio
                </button>
              </div>
            </div>
            <div className="stoxxo-metrics">
              <div className="metric">
                <span className="metric-lbl">Index</span>
                <span className="metric-val mono">
                  {config.symbol}: {fmt(spotU?.spot)}
                </span>
              </div>
              <div className="metric">
                <span className="metric-lbl">Lot Size</span>
                <span className="metric-val mono">{spotU?.lot_size ?? "—"}</span>
              </div>
              <div className="metric">
                <span className="metric-lbl">Default Qty</span>
                <span className="metric-val mono">
                  {spotU?.lot_size
                    ? (spotU.lot_size * (config.default_lots || 1)).toLocaleString("en-IN")
                    : "—"}
                </span>
              </div>
              <div className="metric">
                <span className="metric-lbl">Receive Premium</span>
                <span className="metric-val mono">{fmt(receivePremium)}</span>
              </div>
              <div className="metric">
                <span className="metric-lbl">VALUE ALL LOTS</span>
                <span className={`metric-val mono ${pnlClass(valueAllLots)}`}>{fmt(valueAllLots)}</span>
              </div>
              <div className="metric">
                <span className="metric-lbl">VALUE PER LOT</span>
                <span className={`metric-val mono ${pnlClass(valuePerLot)}`}>{fmt(valuePerLot)}</span>
              </div>
            </div>
            <div className="panel-body stack">
              <div className="grid-form">
                <Field label="Name">
                  <input value={config.name} onChange={(e) => set("name", e.target.value)} />
                </Field>
                <Field label="Symbol">
                  <select value={config.symbol} onChange={(e) => onSymbolChange(e.target.value)}>
                    {underlyings.map((u) => (
                      <option key={u.symbol} value={u.symbol}>
                        {u.symbol} ({u.exchange})
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Expiry">
                  <select value={config.expiry || ""} onChange={(e) => set("expiry", e.target.value)}>
                    {expiries.map((x) => (
                      <option key={x} value={x}>
                        {x}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field
                  label={
                    <>
                      Lots{" "}
                      <span className="qty-hint">
                        (qty{" "}
                        {spotU?.lot_size
                          ? (spotU.lot_size * (config.default_lots || 1)).toLocaleString("en-IN")
                          : "—"})
                      </span>
                    </>
                  }
                >
                  <input
                    type="number"
                    min={1}
                    value={config.default_lots}
                    onChange={(e) => set("default_lots", Number(e.target.value))}
                  />
                </Field>
                <Field label="Strategy Tag">
                  <select
                    value={config.strategy_tag}
                    onChange={(e) => onStrategyTagChange(e.target.value)}
                  >
                    {tags.map((t) => (
                      <option key={t.name}>{t.name}</option>
                    ))}
                  </select>
                </Field>
                <Field label="Predefined Strategy">
                  <select
                    value={config.predefined_strategy}
                    onChange={(e) => applyTemplate(e.target.value)}
                  >
                    {(enums?.predefined_strategies || []).map((s) => (
                      <option key={s} value={s}>
                        {s}
                      </option>
                    ))}
                  </select>
                </Field>
              </div>

              <TagInheritanceSummary
                tag={tags.find((t) => t.name === config.strategy_tag)}
                onEditTag={() => setTab("strategies")}
              />

              <LegsDenseGrid
                legs={config.legs}
                enums={enums}
                lotSize={spotU?.lot_size || 1}
                updateLeg={updateLeg}
                removeLeg={removeLeg}
                addLeg={addLeg}
              />

              <div className="actions-row" style={{ marginTop: 8 }}>
                <button
                  type="button"
                  className={`btn ${showOverrides ? "btn-primary" : ""}`}
                  onClick={() => setShowOverrides((v) => !v)}
                >
                  {showOverrides ? "Hide overrides" : "Customize overrides (optional)"}
                </button>
                <span className="hint-inline">
                  Flags, execution, tgt/SL, hedge & monitoring come from the strategy tag above.
                </span>
              </div>

              {showOverrides && (
                <div className="overrides-panel">
              <div className="drawer-tabs">
                {[
                  ["entry", "Execution Parameters"],
                  ["target", "Target / Stoploss"],
                  ["extra", "Range / Hedge / Extra"],
                  ["other", "Other / ReExecute / Monitoring"],
                  ["flags", "Flags (override)"],
                ].map(([id, label]) => (
                  <button
                    key={id}
                    className={editorTab === id ? "active" : ""}
                    onClick={() => setEditorTab(id)}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {editorTab === "entry" && (
                <div className="grid-form">
                  <Field label="Entry Price / Level">
                    <input
                      type="number"
                      value={config.entry.entry_price ?? ""}
                      onChange={(e) =>
                        set(
                          "entry.entry_price",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label="Entry Order Type">
                    <select
                      value={config.entry.order_type}
                      onChange={(e) => set("entry.order_type", e.target.value)}
                    >
                      {(enums?.order_types || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Limit Price Adjust">
                    <input
                      placeholder="1% or 2"
                      value={config.entry.limit_price_adjust || ""}
                      onChange={(e) => set("entry.limit_price_adjust", e.target.value || null)}
                    />
                  </Field>
                  <Field label="Legs Execution">
                    <select
                      value={config.legs_execution}
                      onChange={(e) => set("legs_execution", e.target.value)}
                    >
                      {(enums?.legs_execution || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Start Time">
                    <input
                      type="time"
                      step="1"
                      value={(config.start_time || "").slice(0, 8)}
                      onChange={(e) => set("start_time", e.target.value + (e.target.value.length === 5 ? ":00" : ""))}
                    />
                  </Field>
                  <Field label="End Time">
                    <input
                      type="time"
                      step="1"
                      value={(config.end_time || "").slice(0, 8)}
                      onChange={(e) => set("end_time", e.target.value + (e.target.value.length === 5 ? ":00" : ""))}
                    />
                  </Field>
                  <Field label="SqOff Time">
                    <input
                      type="time"
                      step="1"
                      value={(config.sqoff_time || "").slice(0, 8)}
                      onChange={(e) => set("sqoff_time", e.target.value + (e.target.value.length === 5 ? ":00" : ""))}
                    />
                  </Field>
                  <Field label="Premium Gap">
                    <input
                      placeholder="10% or 15"
                      value={config.premium_gap || ""}
                      onChange={(e) => set("premium_gap", e.target.value || null)}
                    />
                  </Field>
                  <Field label="Qty by Exposure">
                    <input
                      type="number"
                      value={config.qty_by_exposure ?? ""}
                      onChange={(e) =>
                        set(
                          "qty_by_exposure",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label="Max Lots" hint="Caps exposure sizing">
                    <input
                      type="number"
                      value={config.max_lots ?? ""}
                      onChange={(e) =>
                        set("max_lots", e.target.value === "" ? null : Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="Exit Order Type">
                    <select
                      value={config.exit.order_type}
                      onChange={(e) => set("exit.order_type", e.target.value)}
                    >
                      {(enums?.order_types || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.exit.exit_sell_trades_first}
                        onChange={(e) => set("exit.exit_sell_trades_first", e.target.checked)}
                      />
                      Exit Sell Trades First
                    </label>
                  </Field>
                </div>
              )}

              {editorTab === "target" && (
                <div className="grid-form">
                  <Field label="Combined Target Type">
                    <select
                      value={config.combined_target.target_type}
                      onChange={(e) => set("combined_target.target_type", e.target.value)}
                    >
                      {(enums?.target_sl_types || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Target Value">
                    <input
                      value={config.combined_target.target_value || ""}
                      onChange={(e) =>
                        set("combined_target.target_value", e.target.value || null)
                      }
                    />
                  </Field>
                  <Field label="On Target">
                    <select
                      value={config.combined_target.on_target}
                      onChange={(e) => set("combined_target.on_target", e.target.value)}
                    >
                      {(enums?.on_actions || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Lock Profit At (If reaches)">
                    <input
                      type="number"
                      placeholder="if profit reaches"
                      value={config.combined_target.profit_protection?.if_profit_reaches ?? ""}
                      onChange={(e) =>
                        set("combined_target.profit_protection", {
                          ...config.combined_target.profit_protection,
                          if_profit_reaches:
                            e.target.value === "" ? null : Number(e.target.value),
                        })
                      }
                    />
                  </Field>
                  <Field label="Combined SL Type">
                    <select
                      value={config.combined_sl.sl_type}
                      onChange={(e) => set("combined_sl.sl_type", e.target.value)}
                    >
                      {(enums?.target_sl_types || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="SL Value">
                    <input
                      value={config.combined_sl.sl_value || ""}
                      onChange={(e) => set("combined_sl.sl_value", e.target.value || null)}
                    />
                  </Field>
                  <Field label="On SL">
                    <select
                      value={config.combined_sl.on_sl}
                      onChange={(e) => set("combined_sl.on_sl", e.target.value)}
                    >
                      {(enums?.on_actions || []).map((s) => (
                        <option key={s}>{s}</option>
                      ))}
                    </select>
                  </Field>
                  <Field label="SL Wait Seconds">
                    <input
                      type="number"
                      value={config.combined_sl.sl_wait_seconds ?? ""}
                      onChange={(e) =>
                        set(
                          "combined_sl.sl_wait_seconds",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.combined_sl.sqoff_only_loss_making}
                        onChange={(e) =>
                          set("combined_sl.sqoff_only_loss_making", e.target.checked)
                        }
                      />
                      SqOff Only Loss-Making Legs
                    </label>
                  </Field>
                </div>
              )}

              {editorTab === "extra" && (
                <div className="grid-form">
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.range_breakout.enabled}
                        onChange={(e) => set("range_breakout.enabled", e.target.checked)}
                      />
                      Range Breakout
                    </label>
                  </Field>
                  <Field label="Range End Time">
                    <input
                      type="time"
                      value={(config.range_breakout.range_end_time || "").slice(0, 5)}
                      onChange={(e) =>
                        set("range_breakout.range_end_time", e.target.value + ":00")
                      }
                    />
                  </Field>
                  <Field label="Range Buffer">
                    <input
                      value={config.range_breakout.range_buffer || ""}
                      onChange={(e) =>
                        set("range_breakout.range_buffer", e.target.value || null)
                      }
                    />
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.range_breakout.opposite_side_sl}
                        onChange={(e) =>
                          set("range_breakout.opposite_side_sl", e.target.checked)
                        }
                      />
                      Opposite Side SL
                    </label>
                  </Field>
                  <Field label="Combined Wait & Trade">
                    <input
                      placeholder="10% or -5"
                      value={config.extra.combined_wait_and_trade || ""}
                      onChange={(e) =>
                        set("extra.combined_wait_and_trade", e.target.value || null)
                      }
                    />
                  </Field>
                  <Field label="CE Max Loss">
                    <input
                      type="number"
                      value={config.extra.all_ce_max_loss ?? ""}
                      onChange={(e) =>
                        set(
                          "extra.all_ce_max_loss",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label="PE Max Loss">
                    <input
                      type="number"
                      value={config.extra.all_pe_max_loss ?? ""}
                      onChange={(e) =>
                        set(
                          "extra.all_pe_max_loss",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.dynamic_hedge.enabled}
                        onChange={(e) => set("dynamic_hedge.enabled", e.target.checked)}
                      />
                      Dynamic Hedge
                    </label>
                  </Field>
                  <Field label="Min Hedge Distance">
                    <input
                      type="number"
                      value={config.dynamic_hedge.min_hedge_distance}
                      onChange={(e) =>
                        set("dynamic_hedge.min_hedge_distance", Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="Max Hedge Distance">
                    <input
                      type="number"
                      value={config.dynamic_hedge.max_hedge_distance}
                      onChange={(e) =>
                        set("dynamic_hedge.max_hedge_distance", Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="Max Hedge Premium">
                    <input
                      type="number"
                      value={config.dynamic_hedge.max_premium}
                      onChange={(e) =>
                        set("dynamic_hedge.max_premium", Number(e.target.value))
                      }
                    />
                  </Field>
                </div>
              )}

              {editorTab === "other" && (
                <div className="grid-form">
                  <Field label="Straddle Width Multiplier">
                    <input
                      type="number"
                      step="0.1"
                      value={config.other.straddle_width_multiplier ?? ""}
                      onChange={(e) =>
                        set(
                          "other.straddle_width_multiplier",
                          e.target.value === "" ? null : Number(e.target.value)
                        )
                      }
                    />
                  </Field>
                  <Field label="Delay Between Legs (s)">
                    <input
                      type="number"
                      step="0.1"
                      value={config.other.delay_between_legs_seconds}
                      onChange={(e) =>
                        set("other.delay_between_legs_seconds", Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="ReExecute Count">
                    <input
                      type="number"
                      value={config.other.reexecute_count}
                      onChange={(e) => set("other.reexecute_count", Number(e.target.value))}
                    />
                  </Field>
                  <Field label="Portfolio ReExec Safety (s)">
                    <input
                      type="number"
                      value={config.other.portfolio_reexec_safety_seconds}
                      onChange={(e) =>
                        set("other.portfolio_reexec_safety_seconds", Number(e.target.value))
                      }
                    />
                  </Field>
                  <Field label="Order Slicing">
                    <select
                      value={config.other.order_slicing}
                      onChange={(e) => set("other.order_slicing", e.target.value)}
                    >
                      <option>NotReqd</option>
                      <option>TimeSliced</option>
                      <option>ExecutionMode</option>
                    </select>
                  </Field>
                  <Field label="Lots Per Order" hint="Slicing size in lots (qty = lots × lot size)">
                    <input
                      type="number"
                      value={config.other.lots_per_order}
                      onChange={(e) => set("other.lots_per_order", Number(e.target.value))}
                    />
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.other.trail_wait_and_trade}
                        onChange={(e) => set("other.trail_wait_and_trade", e.target.checked)}
                      />
                      Trail Wait &amp; Trade
                    </label>
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.other.cancel_other_side_on_one_activated}
                        onChange={(e) =>
                          set("other.cancel_other_side_on_one_activated", e.target.checked)
                        }
                      />
                      Cancel Other Side When One Activates
                    </label>
                  </Field>
                  <Field label=" " className="checkbox">
                    <label>
                      <input
                        type="checkbox"
                        checked={config.exit.on_complete_reexecute}
                        onChange={(e) => set("exit.on_complete_reexecute", e.target.checked)}
                      />
                      On Complete ReExecute Portfolio
                    </label>
                  </Field>
                  <Field label="ReEntry Trigger">
                    <select
                      value={config.other.reentry.trigger_on}
                      onChange={(e) =>
                        set("other.reentry", {
                          ...config.other.reentry,
                          trigger_on: e.target.value,
                        })
                      }
                    >
                      <option>None</option>
                      <option>SLPrice</option>
                      <option>EntryPrice</option>
                    </select>
                  </Field>
                </div>
              )}

              {editorTab === "flags" && (
                <div className="grid-form">
                  {[
                    ["buy_trades_first", "Buy Trades First"],
                    ["tgt_sl_on_per_lot", "Tgt/SL Per Lot"],
                    ["move_sl_to_cost", "Move SL to Cost"],
                    ["positional", "Positional Portfolio"],
                    ["implied_future", "Implied Future"],
                    ["allow_far_strikes", "Allow Far Strikes"],
                    ["premium_greek_legs", "Premium / Greek Legs"],
                    [
                      "leg_sl_at_broker",
                      broker?.is_live
                        ? "Leg SL at Broker (SIM only — LIVE uses engine SL)"
                        : "Leg SL at Broker (SIM stub)",
                    ],
                    ["trail_sl_only_after_move_to_cost", "Trail SL after Move to Cost"],
                  ].map(([key, label]) => (
                    <Field key={key} label=" " className="checkbox">
                      <label>
                        <input
                          type="checkbox"
                          checked={!!config[key]}
                          disabled={key === "leg_sl_at_broker" && !!broker?.is_live}
                          onChange={(e) => set(key, e.target.checked)}
                        />
                        {label}
                      </label>
                    </Field>
                  ))}
                  <p className="hint">
                    Prefer editing these on the Strategy Tag. Overrides here apply only to this portfolio.
                  </p>
                </div>
              )}
                </div>
              )}
            </div>
          </div>

          <div className="stack builder-preview-col">
            <div className="panel">
              <div className="panel-head">
                <h2>Live Preview</h2>
                {selectedId && <span className="badge">{selectedId}</span>}
              </div>
              <div className="panel-body stack">
                <div className="grid-3">
                  <div>
                    <div className="chg">Exchange</div>
                    <div className={`badge ${config.exchange}`}>{config.exchange}</div>
                  </div>
                  <div>
                    <div className="chg">Legs</div>
                    <div className="mono">{config.legs.length}</div>
                  </div>
                  <div>
                    <div className="chg">Mode</div>
                    <div className="mono">{config.entry.execution_mode}</div>
                  </div>
                </div>
                {selected && (
                  <>
                    <div className="grid-3">
                      <div>
                        <div className="chg">Status</div>
                        <span className={`badge ${selected.status}`}>{selected.status}</span>
                      </div>
                      <div>
                        <div className="chg">Value / Lot</div>
                        <div className="mono">{fmt(selected.value_per_lot)}</div>
                      </div>
                      <div>
                        <div className="chg">PnL</div>
                        <div className={`mono ${pnlClass(selected.pnl)}`}>{fmt(selected.pnl)}</div>
                      </div>
                      <div>
                        <div className="chg">Delta</div>
                        <div className="mono">{fmt(selected.delta, 3)}</div>
                      </div>
                      <div>
                        <div className="chg">Theta</div>
                        <div className="mono">{fmt(selected.theta, 3)}</div>
                      </div>
                      <div>
                        <div className="chg">Underlying</div>
                        <div className="mono">{fmt(selected.underlying_price)}</div>
                      </div>
                    </div>
                    {selected.messages?.length > 0 && (
                      <div
                        className={`banner ${
                          selected.status === "SquaredOff" || selected.status === "Failed"
                            ? "err"
                            : selected.status === "Active"
                              ? "ok"
                              : ""
                        }`}
                        style={{ marginTop: 4 }}
                      >
                        <strong>{selected.status}</strong>
                        {" — "}
                        {selected.messages.slice(-5).join(" · ")}
                      </div>
                    )}
                    <div className="actions-row">
                      <HelpTip
                        title={broker?.is_live ? "Execute LIVE" : "Execute (Simulator)"}
                        how={
                          broker?.is_live
                            ? "Sends real multi-leg orders to Jainam. Feed must be LIVE. Every fill/reject reason is stored in Activity."
                            : "Runs the portfolio against the SIM book. If status becomes Failed (schedule, gap, leg reject), Activity records the exact reason — open the Activity tab."
                        }
                        steps={[
                          "Save the portfolio first",
                          "SIM: respects Start/End/SqOff times and gap filters",
                          "Failures show a toast + REASON line in Activity",
                        ]}
                      >
                        <button
                          className="btn btn-primary"
                          title={
                            hasUnsavedChanges
                              ? "Save the draft before executing; execution always uses server-saved settings."
                              : broker?.is_live
                                ? "Execute LIVE"
                                : "Execute in Simulator"
                          }
                          disabled={
                            busy ||
                            hasUnsavedChanges ||
                            (broker?.is_live && connState !== "LIVE")
                          }
                          onClick={() =>
                            executePortfolio(selectedId, selected?.config?.name || selectedId)
                          }
                        >
                          {broker?.is_live ? "Execute LIVE" : "Execute"}
                        </button>
                      </HelpTip>
                      {broker?.is_live && connState !== "LIVE" && (
                        <span className="msg error" style={{ margin: 0, padding: "6px 10px" }}>
                          Feed not LIVE — {connDetail || "login / ping first"}
                        </span>
                      )}
                      {selected?.config?.entry?.execution_mode !== "Manual" && (
                        <button
                          className="btn"
                          disabled={busy}
                          title="Arm this automatic portfolio and wait for its configured entry condition."
                          onClick={() =>
                            act(() => api.enable(selectedId), "Auto entry armed", {
                              kind: "portfolio",
                              details: {
                                portfolio_id: selectedId,
                                portfolio_name: selected?.config?.name,
                                action: "enable",
                              },
                            })
                          }
                        >
                          Arm Auto Entry
                        </button>
                      )}
                      <button
                        className="btn btn-danger"
                        disabled={busy}
                        onClick={() => {
                          if (
                            !confirmDesk(
                              `Square off portfolio "${selected?.config?.name || selectedId}"?`
                            )
                          ) {
                            return;
                          }
                          act(() => api.squareOff(selectedId), "Squared off", {
                            kind: "sqoff",
                            details: {
                              portfolio_id: selectedId,
                              portfolio_name: selected?.config?.name,
                              action: "squareoff",
                              legs: (selected?.legs || []).map(legDetailFromRuntime),
                            },
                          });
                        }}
                      >
                        SqOff
                      </button>
                      {selected?.status === "RecoveryRequired" && (
                        <button
                          className="btn btn-warn"
                          disabled={busy || (broker?.is_live && connState !== "LIVE")}
                          title="Resume auto tgt/SL after reviewing broker vs engine mismatch"
                          onClick={() => {
                            if (
                              !confirmDesk(
                                "Resume monitoring for this RecoveryRequired portfolio?\n\nOnly confirm after you verified Jainam positions."
                              )
                            ) {
                              return;
                            }
                            act(
                              () => api.resumeRecovery(selectedId),
                              "Recovery resumed",
                              {
                                kind: "portfolio",
                                details: {
                                  portfolio_id: selectedId,
                                  action: "resume_recovery",
                                },
                              }
                            );
                          }}
                        >
                          Resume Recovery
                        </button>
                      )}
                      <button
                        className="btn"
                        disabled={busy}
                        onClick={() => {
                          if (
                            !confirmDesk(
                              "Mark completed?\n\nThis stops monitoring. In LIVE it is blocked while open risk remains."
                            )
                          ) {
                            return;
                          }
                          act(() => api.complete(selectedId), "Marked completed", {
                            kind: "portfolio",
                            details: {
                              portfolio_id: selectedId,
                              portfolio_name: selected?.config?.name,
                              action: "complete",
                            },
                          });
                        }}
                      >
                        Complete
                      </button>
                      <button
                        className="btn"
                        disabled={busy}
                        onClick={() =>
                          act(() => api.reset(selectedId), "Reset", {
                            kind: "portfolio",
                            details: {
                              portfolio_id: selectedId,
                              portfolio_name: selected?.config?.name,
                              action: "reset",
                            },
                          })
                        }
                      >
                        Reset
                      </button>
                    </div>
                    <RunningAdjust
                      selected={selected}
                      selectedId={selectedId}
                      busy={busy}
                      isLive={!!broker?.is_live}
                      fmt={fmt}
                      pnlClass={pnlClass}
                      act={act}
                      api={api}
                    />
                  </>
                )}
                {!selected && (
                  <p style={{ color: "var(--muted)", margin: 0 }}>
                    Save a portfolio, then Execute from here. Prefer Simulator while learning settings.
                  </p>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {tab === "book" && (
        <PortfoliosPanel
          portfolios={portfolios}
          underlyings={underlyings}
          fmt={fmt}
          pnlClass={pnlClass}
          act={act}
          executePortfolio={executePortfolio}
          isLive={!!broker?.is_live}
          connLive={connState === "LIVE"}
          busy={busy}
          dirtyPortfolioId={hasUnsavedChanges ? selectedId : null}
          loadPortfolio={loadPortfolio}
          refresh={refresh}
          api={api}
        />
      )}

      {tab === "orders" && (
        <OrdersPanel orders={orders} fmt={fmt} act={act} api={api} />
      )}

      {tab === "positions" && (
        <div className="stack">
          <div className="panel">
            <div className="panel-head">
              <h2>Net PnL</h2>
              <span className={`mono tabular ${pnlClass(totalPnl)}`}>
                {fmt(totalPnl)}
                <span className="muted" style={{ marginLeft: 10, fontWeight: 500 }}>
                  U {fmt(unrealizedSum)} · R {fmt(realizedSum)}
                  {balancePnl != null ? " · RMS" : ""}
                </span>
              </span>
            </div>
            <div className="panel-body">
              <NetPnlChart samples={pnlSamples} fmt={fmt} />
            </div>
          </div>
          <PositionsPanel
            positions={positions}
            totalPnl={totalPnl}
            fmt={fmt}
            pnlClass={pnlClass}
            runPosAction={runPosAction}
            busy={busy}
            brokerLive={!!broker?.is_live}
            connLive={connState === "LIVE"}
            posDraft={posDraft}
            setPosDraft={setPosDraft}
            underlyings={underlyings}
          />
        </div>
      )}

      {tab === "strategies" && (
        <TagsPanel
          tags={tags}
          fmt={fmt}
          pnlClass={pnlClass}
          act={act}
          api={api}
          refresh={refreshTags}
          enums={enums}
        />
      )}

      {tab === "chain" && (
        <OptionChainPanel
          underlyings={underlyings}
          isLive={!!broker?.is_live}
          connLive={connState === "LIVE"}
          onNotify={({ ok, text, res, legs }) => {
            const orders = res?.orders || [];
            const details = {
              ...extractActionDetails(res),
              summary: text,
              net_pnl: totalPnl,
              mode: broker?.trading_mode,
              lot_size: res?.lot_size,
              count: res?.count ?? orders.length,
              symbol: res?.symbol,
              product: res?.product,
              legs: (legs || orders).map((o) => ({
                transaction: o.transaction,
                option_type: o.option_type,
                strike: o.strike,
                expiry: o.expiry,
                trading_symbol: o.trading_symbol,
                lots: o.lots,
                qty: o.qty ?? (o.lots && res?.lot_size ? o.lots * res.lot_size : undefined),
                product: o.product || res?.product,
                status: o.status,
                avg_price: o.avg_price,
                filled_qty: o.filled_qty,
                message: o.message,
                order_id: o.id,
                exchange_instrument_id: o.exchange_instrument_id,
              })),
              orders: orders.map((o) => ({
                id: o.id,
                transaction: o.transaction,
                trading_symbol: o.trading_symbol,
                qty: o.qty,
                filled_qty: o.filled_qty,
                status: o.status,
                avg_price: o.avg_price,
                message: o.message,
                product: o.product,
              })),
            };
            if (ok) {
              logEvent(
                "ok",
                text || `Placed ${orders.length || res?.count || 0} leg(s)`,
                details,
                "chain"
              );
              softBooks();
            } else {
              pushFailToast(text, details);
              softBooks();
            }
          }}
        />
      )}

      {tab === "activity" && (
        <div className="stack">
          <div className="panel">
            <div className="panel-head">
              <h2>Net PnL · Session</h2>
              <span className={`mono tabular ${pnlClass(totalPnl)}`}>{fmt(totalPnl)}</span>
            </div>
            <div className="panel-body">
              <NetPnlChart samples={pnlSamples} fmt={fmt} />
            </div>
          </div>
          <ActivityLog
            entries={activityLog}
            onClear={() => {
              setActivityLog([]);
              try {
                localStorage.removeItem(ACTIVITY_KEY);
              } catch {}
              api.clearActivityToday().catch(() => {});
            }}
            fmt={fmt}
          />
        </div>
      )}

      {tab === "memory" && <DashboardMemory api={api} fmt={fmt} />}
    </div>
  );
}
