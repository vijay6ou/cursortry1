const BASE = "";
const TOKEN_KEY = "apex_fo_token";

export function getAuthToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

export function setAuthToken(token) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

export function clearAuthToken() {
  setAuthToken("");
}

/** Rich API error — keeps status/path/body for Activity troubleshooting. */
export class ApiError extends Error {
  constructor(message, { status, path, method, body } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.path = path;
    this.method = method;
    this.body = body;
  }

  toActivityDetails() {
    return {
      error: this.message,
      http_status: this.status,
      endpoint: this.path,
      method: this.method,
      response_body: this.body,
    };
  }
}

async function req(path, options = {}) {
  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {}),
  };
  const token = getAuthToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const method = (options.method || "GET").toUpperCase();

  const res = await fetch(`${BASE}${path}`, {
    ...options,
    headers,
    credentials: "include",
  });
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith("/api/auth/")) {
      clearAuthToken();
      window.dispatchEvent(new CustomEvent("apex-fo-auth-lost"));
    }
    let msg = res.statusText;
    let body = null;
    try {
      body = await res.json();
      msg = body.detail || body.message || JSON.stringify(body);
    } catch {
      try {
        body = await res.text();
        if (body) msg = String(body).slice(0, 500);
      } catch {
        /* keep statusText */
      }
    }
    throw new ApiError(typeof msg === "string" ? msg : JSON.stringify(msg), {
      status: res.status,
      path,
      method,
      body,
    });
  }
  if (res.status === 204) return null;
  return res.json();
}

export const api = {
  authStatus: () => req("/api/auth/status"),
  login: (pin) =>
    req("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ pin }),
    }),
  logout: () => req("/api/auth/logout", { method: "POST" }),
  underlyings: (exchange) =>
    req(`/api/market/underlyings${exchange ? `?exchange=${exchange}` : ""}`),
  expiries: (symbol) => req(`/api/market/expiries/${symbol}`),
  strikes: (symbol, depth = 20) =>
    req(`/api/market/strikes/${symbol}?depth=${depth}`),
  chain: (symbol, expiry) =>
    req(`/api/market/chain/${symbol}${expiry ? `?expiry=${expiry}` : ""}`),
  snapshot: (symbol) => req(`/api/market/snapshot/${symbol}`),
  bump: (symbol, points) =>
    req("/api/market/bump", {
      method: "POST",
      body: JSON.stringify({ symbol, points }),
    }),
  sim: (body) =>
    req("/api/market/sim", { method: "POST", body: JSON.stringify(body) }),
  templates: () => req("/api/strategies/templates"),
  tags: () => req("/api/strategies/tags"),
  saveTag: (tag) =>
    req("/api/strategies/tags", { method: "POST", body: JSON.stringify(tag) }),
  deleteTag: (tag) =>
    req(`/api/strategies/tags/${encodeURIComponent(tag)}`, { method: "DELETE" }),
  strategySqOff: (tag) =>
    req(`/api/strategies/${encodeURIComponent(tag)}/squareoff`, {
      method: "POST",
    }),
  applyTagDefaults: (tag) =>
    req(`/api/strategies/${encodeURIComponent(tag)}/apply-defaults`, {
      method: "POST",
    }),
  clonePortfolio: (id, body = {}) =>
    req(`/api/portfolios/${id}/clone`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  users: () => req("/api/users"),
  userSqOff: (id) => req(`/api/users/${id}/squareoff`, { method: "POST" }),
  portfolios: () => req("/api/portfolios"),
  portfolio: (id) => req(`/api/portfolios/${id}`),
  createPortfolio: (config) =>
    req("/api/portfolios", { method: "POST", body: JSON.stringify(config) }),
  updatePortfolio: (id, config) =>
    req(`/api/portfolios/${id}`, {
      method: "PUT",
      body: JSON.stringify(config),
    }),
  deletePortfolio: (id) =>
    req(`/api/portfolios/${id}`, { method: "DELETE" }),
  enable: (id) => req(`/api/portfolios/${id}/enable`, { method: "POST" }),
  disable: (id) => req(`/api/portfolios/${id}/disable`, { method: "POST" }),
  execute: (id) =>
    req(`/api/portfolios/${id}/execute`, {
      method: "POST",
      body: JSON.stringify({}),
    }),
  squareOff: (id) =>
    req(`/api/portfolios/${id}/squareoff`, { method: "POST" }),
  complete: (id) =>
    req(`/api/portfolios/${id}/complete`, { method: "POST" }),
  reset: (id) => req(`/api/portfolios/${id}/reset`, { method: "POST" }),
  applyStrategy: (id, strategy) =>
    req(`/api/portfolios/${id}/apply-strategy`, {
      method: "POST",
      body: JSON.stringify({ strategy }),
    }),
  part: (body) =>
    req("/api/portfolios/part", { method: "POST", body: JSON.stringify(body) }),
  reexecute: (id) =>
    req(`/api/portfolios/${id}/reexecute`, {
      method: "POST",
      body: JSON.stringify({}),
    }),
  addPortfolioLeg: (id, leg, enter = true) =>
    req(`/api/portfolios/${id}/legs`, {
      method: "POST",
      body: JSON.stringify({ leg, enter }),
    }),
  deletePortfolioLeg: (id, legId, exitFirst = true) => {
    const q = new URLSearchParams({
      exit_first: exitFirst ? "true" : "false",
    });
    return req(`/api/portfolios/${id}/legs/${legId}?${q}`, { method: "DELETE" });
  },
  portfolioStorage: () => req("/api/portfolios/_meta/storage"),
  syncQty: (id) => req(`/api/portfolios/${id}/sync-qty`, { method: "POST" }),
  pnlToday: () => req("/api/pnl/today"),
  dashboardWorkspace: () => req("/api/dashboard/workspace"),
  saveDashboardWorkspace: (workspace) =>
    req("/api/dashboard/workspace", {
      method: "PUT",
      body: JSON.stringify(workspace),
    }),
  dashboardHistory: (day, details = true, limit = 1440, minute) => {
    const q = new URLSearchParams({
      details: details ? "true" : "false",
      limit: String(limit),
    });
    if (day) q.set("day", day);
    if (minute) q.set("minute", minute);
    return req(`/api/dashboard/history?${q}`);
  },
  dashboardRecovery: () => req("/api/dashboard/recovery"),
  activityToday: (limit = 5000) =>
    req(`/api/activity/today?limit=${encodeURIComponent(limit)}`),
  postActivity: (entry) =>
    req("/api/activity", { method: "POST", body: JSON.stringify(entry) }),
  postActivityBatch: (entries) =>
    req("/api/activity/batch", {
      method: "POST",
      body: JSON.stringify({ entries }),
    }),
  clearActivityToday: () => req("/api/activity/today", { method: "DELETE" }),
  orders: (pid) =>
    req(`/api/orders${pid ? `?portfolio_id=${pid}` : ""}`),
  cancelOrder: (id) => req(`/api/orders/${id}/cancel`, { method: "POST" }),
  orderMarket: (id) => req(`/api/orders/${id}/market`, { method: "POST" }),
  quickTrade: (body) =>
    req("/api/orders/quick", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  positions: (pid) =>
    req(`/api/positions${pid ? `?portfolio_id=${pid}` : ""}`),
  enums: () => req("/api/meta/enums"),
  brokerStatus: () => req("/api/broker/status"),
  setMode: (mode) =>
    req("/api/broker/mode", {
      method: "POST",
      body: JSON.stringify({ mode }),
    }),
  brokerLogin: () => req("/api/broker/login", { method: "POST" }),
  brokerLogout: () => req("/api/broker/logout", { method: "POST" }),
  brokerStop: (force = false) =>
    req(`/api/broker/stop?force=${force ? "true" : "false"}`, { method: "POST" }),
  systemShutdown: (force = false) =>
    req(`/api/system/shutdown?force=${force ? "true" : "false"}`, {
      method: "POST",
    }),
  brokerBalance: () => req("/api/broker/balance"),
  brokerDayPnl: () => req("/api/broker/day-pnl"),
  systemVersion: () => req("/api/system/version"),
  refreshMaster: () => req("/api/broker/refresh-master", { method: "POST" }),
  brokerPing: (repair = true) =>
    req(`/api/broker/ping?repair=${repair ? "true" : "false"}`),
  brokerDesk: () => req("/api/broker/desk"),
  accountFlat: () => req("/api/broker/account-flat", { method: "POST" }),
  clearLossKill: () => req("/api/broker/loss-kill/clear", { method: "POST" }),
  positionAction: (body) =>
    req("/api/positions/action", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  executeLive: (id) =>
    req(`/api/portfolios/${id}/execute-live`, {
      method: "POST",
      body: JSON.stringify({}),
    }),
  resumeRecovery: (id) =>
    req(`/api/portfolios/${id}/resume-recovery`, { method: "POST" }),
  brokerReconcile: () => req("/api/broker/reconcile", { method: "POST" }),
};
