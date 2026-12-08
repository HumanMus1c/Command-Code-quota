const $ = (id) => document.getElementById(id);

const RING_CIRCUMFERENCE = 2 * Math.PI * 52;
const POLL_VISIBLE_MS = 2500;
const POLL_HIDDEN_MS = 15000;
const OPENCODE_POLL_VISIBLE_MS = 2500;
const OPENCODE_POLL_HIDDEN_MS = 15000;
const RESET_REFRESH_COOLDOWN_MS = 30000;
const RECORDS_SYNC_THROTTLE_MS = 4000;
const PAGE_KEY = "ccqPage";
const PAGE_COMMAND_CODE = "commandcode";
const PAGE_OPENCODE = "opencode";
// A loopback read that never answers must settle so the in-flight flags can clear.
// Mutations opt in via timeoutMs; a slow refresh/scan is allowed to finish.
const API_READ_TIMEOUT_MS = 15000;
const MODEL_COLORS = [
  "#7c5cf6",
  "#4f8ef7",
  "#22c55e",
  "#06b6d4",
  "#f59e0b",
  "#ec4899",
  "#8b5cf6",
  "#14b8a6",
  "#ef4444",
  "#6366f1",
];


const FRESH_LABELS = {
  live: "实时更新",
  refreshing: "刷新中",
  stale: "数据过期",
  error: "上游异常",
  empty: "等待同步",
  unconfigured: "未连接",
  offline: "服务无响应",
};

const OPENCODE_STATE_TEXT = {
  running: "运行中",
  stopped: "未启动",
  "no-auth": "缺少凭据",
  disabled: "演示模式",
  offline: "读取失败",
};

const OPENCODE_STATE_LEVEL = {
  running: "ok",
  stopped: "info",
  "no-auth": "warn",
  disabled: "info",
  offline: "error",
};


const app = {
  state: null,
  page: PAGE_COMMAND_CODE,
  pageScroll: { [PAGE_COMMAND_CODE]: 0, [PAGE_OPENCODE]: 0 },
  dashboard: null,
  live: null,
  range: "today",
  modelDim: "tokens",
  trendMetric: "cost",
  records: { page: 1, page_size: 20, total: 0, model: "", rows: [] },
  conversations: { rows: [], projects: [], totals: {}, project: "" },
  history: { range: "30d", data: null, error: "", disabled: new Set(), inFlight: false },
  pollHandle: null,
  countdownTimer: null,
  liveStarted: false,
  service: null,
  serviceBusy: false,
  serviceRestarting: false,
  serviceStarted: false,
  servicePollHandle: null,
  serviceInFlight: null,
  opencode: null,
  opencodeStarted: false,
  opencodePollHandle: null,
  opencodeInFlight: null,
  snapshotFetchedAt: 0,
  serverOffset: 0,
  clockDriftWarned: false,
  sinceMs: 0,
  streamBaselined: false,
  recordsSyncedAt: 0,
  resetRefreshedFor: 0,
  lastResetRefreshAt: 0,
  nextRefreshAt: 0,
  rendered: {},
  recordIds: new Set(),
  recordsSeeded: false,
  usageUrl: "https://commandcode.ai/settings/usage",
};

function bindEvents() {
  $("refresh-button").addEventListener("click", manualRefresh);
  $("theme-button").addEventListener("click", toggleTheme);
  $("settings-button").addEventListener("click", openSettings);
  document.querySelectorAll(".side-tab").forEach((tab) => {
    tab.addEventListener("click", () => setPage(tab.dataset.page));
  });
  $("close-settings").addEventListener("click", closeSettings);
  $("drawer-backdrop").addEventListener("click", closeSettings);
  $("connect-button").addEventListener("click", connectFromOnboarding);
  $("detect-button").addEventListener("click", detectCredential);
  $("chrome-login-button").addEventListener("click", openChromeLogin);
  $("settings-chrome-login").addEventListener("click", openChromeLogin);
  $("detect-key-button").addEventListener("click", detectCredential);
  $("save-key-button").addEventListener("click", saveKeyFromSettings);
  $("clear-key-button").addEventListener("click", clearCredential);
  $("quit-button").addEventListener("click", quitApp);
  $("service-refresh").addEventListener("click", () => refreshServiceStatus());
  $("opencode-refresh").addEventListener("click", () => refreshOpenCode(false));
  $("mod-install").addEventListener("click", () => modAction("install"));
  $("mod-uninstall").addEventListener("click", () => modAction("uninstall"));
  $("backend-restart").addEventListener("click", restartBackend);
  $("open-usage-button").addEventListener("click", openOfficialUsage);
  $("toggle-key").addEventListener("click", () => togglePassword("api-key", "toggle-key"));
  $("settings-toggle-key").addEventListener("click", () =>
    togglePassword("settings-key", "settings-toggle-key")
  );

  $("api-key").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      connectFromOnboarding();
    }
  });
  $("settings-key").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      saveKeyFromSettings();
    }
  });

  document.querySelectorAll("#range-pills button").forEach((button) => {
    button.addEventListener("click", () => {
      app.range = button.dataset.range || "today";
      document.querySelectorAll("#range-pills button").forEach((item) => {
        item.classList.toggle("active", item === button);
      });
      app.records.page = 1;
      loadDashboard();
      loadRecords();
      loadConversations();
    });
  });

  document.querySelectorAll("#model-dim button").forEach((button) => {
    button.addEventListener("click", () => {
      app.modelDim = button.dataset.dim || "tokens";
      document.querySelectorAll("#model-dim button").forEach((item) => {
        item.classList.toggle("active", item === button);
      });
      renderModels();
    });
  });

  document.querySelectorAll("#trend-metric button").forEach((button) => {
    button.addEventListener("click", () => {
      app.trendMetric = button.dataset.metric || "cost";
      document.querySelectorAll("#trend-metric button").forEach((item) => {
        item.classList.toggle("active", item === button);
      });
      renderTrend();
    });
  });

  $("records-prev").addEventListener("click", () => {
    if (app.records.page > 1) {
      app.records.page -= 1;
      loadRecords();
    }
  });
  $("records-next").addEventListener("click", () => {
    const pages = Math.max(1, Math.ceil(app.records.total / app.records.page_size));
    if (app.records.page < pages) {
      app.records.page += 1;
      loadRecords();
    }
  });
  $("records-new").addEventListener("click", () => {
    app.records.page = 1;
    $("record-model-filter").value = "";
    app.records.model = "";
    loadRecords();
  });
  $("record-model-filter").addEventListener("change", () => {
    app.records.model = $("record-model-filter").value;
    app.records.page = 1;
    loadRecords();
  });
  $("conversation-project-filter").addEventListener("change", () => {
    app.conversations.project = $("conversation-project-filter").value || "";
    loadConversations();
  });
  $("conversations-rescan").addEventListener("click", () => {
    rescanConversations($("conversations-rescan"));
  });
  document.querySelectorAll("#history-range button").forEach((button) => {
    button.addEventListener("click", () => {
      app.history.range = button.dataset.range || "30d";
      document.querySelectorAll("#history-range button").forEach((item) => {
        item.classList.toggle("active", item === button);
      });
      loadHistory();
    });
  });

  document.querySelectorAll("#refresh-segment button").forEach((button) => {
    button.addEventListener("click", () =>
      updateSetting("refresh_seconds", Number(button.dataset.value))
    );
  });

  $("retention-select").addEventListener("change", () => {
    updateSetting("history_retention_days", Number($("retention-select").value));
  });

  document.querySelectorAll("#currency-segment button").forEach((button) => {
    button.addEventListener("click", () =>
      updateSetting("currency", button.dataset.value)
    );
  });

  document.querySelectorAll("#theme-segment button").forEach((button) => {
    button.addEventListener("click", () => setThemeMode(button.dataset.themeMode || "system"));
  });

  const rateInput = $("rate-input");
  rateInput.addEventListener("change", () => saveCurrencyRate(rateInput.value));
  rateInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      rateInput.blur();
    }
  });

  document.addEventListener("visibilitychange", () => {
    // 回到前台立刻补一帧，不等下一个轮询周期
    if (!document.hidden) {
      scheduleLivePoll(0);
      scheduleServicePoll(0);
      scheduleOpenCodePoll(0);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeSettings();
    }
  });
}

async function api(path, options = {}) {
  const { timeoutMs, signal, headers, allowNotOk = false, ...init } = options;
  const method = String(init.method || "GET").toUpperCase();
  const limit = timeoutMs === undefined
    ? (method === "GET" ? API_READ_TIMEOUT_MS : 0)
    : Number(timeoutMs);
  if (signal) {
    init.signal = signal;
  } else if (limit > 0) {
    init.signal = AbortSignal.timeout(limit);
  }
  const ownTimeout = !signal && limit > 0;
  const timedOut = (error) =>
    ownTimeout && error && (error.name === "TimeoutError" || error.name === "AbortError");
  let response;
  try {
    response = await fetch(path, {
      cache: "no-store",
      headers: { "Content-Type": "application/json", ...(headers || {}) },
      ...init,
    });
  } catch (error) {
    if (timedOut(error)) {
      throw new Error("本地服务响应超时");
    }
    throw error;
  }
  let text;
  try {
    text = await response.text();
  } catch (error) {
    if (timedOut(error)) {
      throw new Error("本地服务响应超时");
    }
    throw error;
  }
  let payload;
  try {
    payload = JSON.parse(text);
  } catch {
    throw new Error(`服务返回了无法解析的数据（HTTP ${response.status}）`);
  }
  if (!payload || typeof payload !== "object") {
    throw new Error(`服务返回了无法解析的数据（HTTP ${response.status}）`);
  }
  // /api/opencode uses ok:false for "not running / disabled", which is a state
  // the readout has to render, not a transport failure.
  if (!response.ok || (payload.ok === false && !allowNotOk)) {
    throw new Error(payload.error || `请求失败（HTTP ${response.status}）`);
  }
  return payload;
}

function savedPage() {
  try {
    if (window.localStorage.getItem(PAGE_KEY) === PAGE_OPENCODE) {
      return PAGE_OPENCODE;
    }
  } catch (error) {
    // A locked-down WebView profile can refuse storage; one session still works.
  }
  return PAGE_COMMAND_CODE;
}

function setPage(page, options = {}) {
  const target = page === PAGE_OPENCODE ? PAGE_OPENCODE : PAGE_COMMAND_CODE;
  if (app.page !== target) {
    app.pageScroll[app.page] = window.scrollY || 0;
  }
  app.page = target;
  document.body.dataset.page = target;
  document.querySelectorAll(".side-tab").forEach((tab) => {
    const active = tab.dataset.page === target;
    if (tab.classList.contains("active") !== active) {
      tab.classList.toggle("active", active);
    }
    const current = active ? "page" : "false";
    if (tab.getAttribute("aria-current") !== current) {
      tab.setAttribute("aria-current", current);
    }
  });
  try {
    window.localStorage.setItem(PAGE_KEY, target);
  } catch (error) {
    // Same as savedPage(): the tab still switches, it just is not remembered.
  }
  window.scrollTo(0, app.pageScroll[target] || 0);
  if (options.kick !== false) {
    if (target === PAGE_OPENCODE) {
      scheduleOpenCodePoll(0);
    } else {
      scheduleServicePoll(0);
      scheduleLivePoll(0);
    }
  }
}

async function init() {
  bindTheme();
  bindEvents();
  // The service card is also the place to install the carrier, and that must work
  // before (or without) an account: start it outside the credential-gated flow.
  startServiceLoop();
  // OpenCode's ledger is on this disk and does not depend on Command Code at all.
  startOpenCodeLoop();
  try {
    const state = await api("/api/state");
    handleState(state);
  } catch (error) {
    showToast(error.message, "error");
    setLiveState("offline", "服务无响应");
  }
  // Outside handleState() on purpose: the per-conversation table is computed from the
  // transcripts on this disk, so it has an answer even when no account is connected -
  // and #dashboard is hidden in exactly that case.
  loadConversations();
  renderHistory();
  loadHistory();
  // The backend rebuilds the ledger on its own 45-second scan throttle; a quiet
  // refetch on the same rhythm keeps the section current without a second cursor.
  window.setInterval(() => loadHistory({ quiet: true }), 45_000);
  app.countdownTimer = window.setInterval(tickClock, 1000);
  tickClock();
}

function handleState(state) {
  app.state = state;
  const meta = state.meta || {};
  noteServerClock(meta.server_time);
  app.nextRefreshAt = Number(meta.next_refresh_at || 0);
  app.snapshotFetchedAt = Number((state.snapshot || {}).fetched_at || 0);
  const configured = Boolean(state.configured);
  $("onboarding").hidden = configured;
  $("dashboard").hidden = !configured;

  renderSettings(state.settings || {});
  renderConnectionBadge(configured);
  renderBrowserSessionBadge();
  if (!configured) {
    setLiveState("unconfigured", "未连接");
    return;
  }

  $("demo-badge").hidden = !meta.demo;
  renderDashboard(state);
  if (meta.refreshing) {
    setLiveState("refreshing", "刷新中");
  } else if (meta.last_error) {
    setLiveState("error", "上游异常");
  } else {
    setLiveState("live", "实时更新");
  }
  loadDashboard();
  loadRecords();
  startLiveLoop();
}

function nextDelay() {
  return document.hidden ? POLL_HIDDEN_MS : POLL_VISIBLE_MS;
}

function startLiveLoop() {
  if (app.liveStarted || !app.state?.configured) {
    return;
  }
  app.liveStarted = true;
  scheduleLivePoll(400);
}

function scheduleLivePoll(delay) {
  if (!app.state?.configured) {
    return;
  }
  if (app.pollHandle) {
    window.clearTimeout(app.pollHandle);
  }
  app.pollHandle = window.setTimeout(pollLive, Math.max(0, delay));
}

let liveInFlight = null;

function pollLive() {
  if (liveInFlight) {
    // 已有请求在飞, 只重排下次时机, 不叠请求
    scheduleLivePoll(nextDelay());
    return;
  }
  liveInFlight = runLivePoll().finally(() => {
    liveInFlight = null;
  });
  scheduleLivePoll(nextDelay());
}

async function runLivePoll() {
  if (!app.state?.configured) {
    return;
  }
  const params = new URLSearchParams({ since: String(app.sinceMs || 0) });
  try {
    const live = await api(`/api/live?${params.toString()}`);
    applyLivePayload(live);
  } catch (error) {
    setLiveState("offline", "服务无响应");
  }
}

function applyLivePayload(live) {
  app.live = live;
  noteServerClock(live.server_time);
  const fresh = live.fresh || {};
  app.nextRefreshAt = 0;
  renderFreshness(fresh);
  applyStream(live.stream);
  // 上游快照确实换了才付一次 /api/state 的代价, 平时只走轻量的 /api/live
  const fetchedAt = Number(fresh.fetched_at || 0);
  if (fetchedAt && fetchedAt !== app.snapshotFetchedAt) {
    app.snapshotFetchedAt = fetchedAt;
    refreshState(true);
  }
}

function noteServerClock(serverTime) {
  const server = Number(serverTime);
  if (!Number.isFinite(server) || server <= 0) {
    return;
  }
  app.serverOffset = server - Date.now();
  if (!app.clockDriftWarned && Math.abs(app.serverOffset) > 300_000) {
    app.clockDriftWarned = true;
    showToast(
      `本机时钟与服务端相差 ${formatSpan(Math.abs(app.serverOffset))}，倒计时已按服务端时间校正。`,
      "warning"
    );
  }
}

function nowMs() {
  return Date.now() + app.serverOffset;
}

function tickClock() {
  updateCountdowns();
  updateFreshAge();
  maybeRefreshOnReset();
}

async function refreshState(silent = false) {
  try {
    const state = await api("/api/state");
    handleState(state);
  } catch (error) {
    setLiveState("offline", "服务无响应");
    if (!silent) {
      showToast(error.message, "error");
    }
  }
}

async function manualRefresh() {
  const button = $("refresh-button");
  setButtonLoading(button, true);
  setLiveState("refreshing", "刷新中");
  try {
    const state = await api("/api/refresh", { method: "POST", body: "{}" });
    handleState(state);
    scheduleLivePoll(300);
    showToast("额度与记录已刷新");
  } catch (error) {
    setLiveState("error", "刷新失败");
    showToast(error.message, "error");
    await refreshState(true);
  } finally {
    setButtonLoading(button, false);
  }
}

async function loadDashboard() {
  if (!app.state?.configured) {
    return;
  }
  try {
    app.dashboard = await api(`/api/dashboard?range=${encodeURIComponent(app.range)}`);
    renderKpis();
    renderModels();
    renderTrend();
    renderBounds();
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function loadRecords() {
  if (!app.state?.configured) {
    return;
  }
  const params = new URLSearchParams({
    page: String(app.records.page),
    page_size: String(app.records.page_size),
    range: app.range,
  });
  if (app.records.model) {
    params.set("model", app.records.model);
  }
  try {
    const payload = await api(`/api/usage/records?${params.toString()}`);
    app.records.rows = payload.records || [];
    app.records.total = payload.total || 0;
    // 表格内容已与这一刻的水位线对齐, 新记录计数从这里重新开始
    app.recordsSyncedAt = nowMs();
    const watermark = Number(app.live?.stream?.watermark_ms || 0);
    if (watermark) {
      app.sinceMs = Math.max(app.sinceMs, watermark);
    }
    $("records-new").hidden = true;
    renderRecordFilter(payload.models || []);
    renderRecords();
  } catch (error) {
    showToast(error.message, "error");
  }
}

// 历史用量与按对话表同源（本机转录），同样不经过登录态门。它只读 usage_ledger，
// 与上方仪表盘的计费数据永不合并，所以这里连 `app.state.configured` 都不看。
async function loadHistory(options = {}) {
  if (app.history.inFlight || (options.quiet && document.hidden)) {
    return;
  }
  app.history.inFlight = true;
  try {
    const payload = await api(
      `/api/usage/history?range=${encodeURIComponent(app.history.range)}`
    );
    app.history.data = payload;
    app.history.error = "";
    renderHistory();
  } catch (error) {
    app.history.error = error.message;
    renderHistory();
    if (!options.quiet) {
      showToast(error.message, "error");
    }
  } finally {
    app.history.inFlight = false;
  }
}

function historyColor(index) {
  const safe = Number.isInteger(index) && index >= 0 ? index : 0;
  return MODEL_COLORS[safe % MODEL_COLORS.length];
}

function renderHistory() {
  const data = app.history.data;
  const error = app.history.error;
  const disabled = [...app.history.disabled].sort();
  if (
    !contentChanged("history", [
      app.history.range,
      data,
      error,
      disabled,
      activeCurrency(),
      usdToCnyRate(),
    ])
  ) {
    return;
  }

  const svg = $("history-chart");
  const legend = $("history-legend");
  const empty = $("history-empty");
  const emptyTitle = $("history-empty-title");
  const emptyNote = $("history-empty-note");
  svg.replaceChildren();
  legend.replaceChildren();

  if (!data) {
    empty.hidden = false;
    emptyTitle.textContent = error ? "读不到本机用量" : "正在读取本机转录…";
    emptyNote.textContent = error || "第一次扫描通常只需要一秒。";
    $("history-note").textContent = "--";
    ["history-requests", "history-tokens", "history-cache", "history-cost"].forEach((id) => {
      $(id).textContent = "--";
    });
    $("history-requests-sub").textContent = "--";
    $("history-tokens-sub").textContent = "输入 -- / 输出 --";
    $("history-cache-sub").textContent = "命中 -- / 未命中 --";
    $("history-cost-sub").textContent = "平均 -- / 次";
    return;
  }

  const totals = data.totals || {};
  const unknown = data.unknown || {};
  const requests = numberOrNull(totals.requests) || 0;
  const tokensIn = numberOrNull(totals.tokens_in) || 0;
  const tokensOut = numberOrNull(totals.tokens_out) || 0;
  const cacheRead = numberOrNull(totals.cache_read) || 0;
  const cacheWrite = numberOrNull(totals.cache_write) || 0;
  const cost = numberOrNull(totals.cost_usd) || 0;
  const cacheDenom = cacheRead + tokensIn;
  const hitRate = cacheDenom ? (cacheRead / cacheDenom) * 100 : null;

  $("history-requests").textContent = formatInteger(requests);
  $("history-requests-sub").textContent = unknown.requests
    ? `另有 ${formatInteger(unknown.requests)} 条无时间戳`
    : `本机 ${formatInteger(data.conversations || 0)} 个对话`;
  $("history-tokens").textContent = formatCompact(tokensIn + tokensOut);
  $("history-tokens-sub").textContent =
    `输入 ${formatCompact(tokensIn)} / 输出 ${formatCompact(tokensOut)}`;
  $("history-cache").textContent = formatCompact(cacheRead);
  $("history-cache-sub").textContent =
    hitRate === null
      ? `写 ${formatCompact(cacheWrite)} · 命中率不可用`
      : `写 ${formatCompact(cacheWrite)} · 命中率 ${hitRate.toFixed(1)}%`;
  $("history-cost").textContent = formatMoney(cost);
  $("history-cost-sub").textContent = requests
    ? `平均 ${formatMoney(cost / requests)} / 次`
    : "转录自带费用口径";

  const remaining = numberOrNull(data.ledger_backfill_remaining) || 0;
  const scannedAt = numberOrNull(data.scanned_at);
  const noteParts = [`${formatInteger((data.days || []).length)} 天有记录`];
  if (scannedAt) {
    noteParts.push(`最近读取 ${formatAgo(Date.now() - scannedAt)}`);
  }
  if (remaining > 0) {
    noteParts.push(`补齐中，剩 ${formatInteger(remaining)} 个对话`);
  }
  $("history-note").textContent = noteParts.join(" · ");

  const days = (Array.isArray(data.days) ? data.days : []).filter((day) => day && day.day);
  const models = (Array.isArray(data.models) ? data.models : []).filter(
    (model) => typeof model === "string"
  );
  if (!days.length) {
    empty.hidden = false;
    if (remaining > 0) {
      emptyTitle.textContent = `正在补齐历史（剩余 ${formatInteger(remaining)} 个对话）`;
      emptyNote.textContent = "补齐完成后会自动出现按天图表。";
    } else if (!requests) {
      emptyTitle.textContent = data.conversations
        ? "所选范围内没有记录"
        : "还没有可读的会话转录";
      emptyNote.textContent = data.conversations
        ? "换一个更长的区间试试。"
        : "本机转录出现后会自动计算；不需要登录。";
    } else if (unknown.requests) {
      emptyTitle.textContent = "只有无时间戳的记录";
      emptyNote.textContent = "它们已计入上方总量，但无法画进按天柱状图。";
    } else {
      emptyTitle.textContent = "按天数据不可用";
      emptyNote.textContent = "总量有记录，但这次返回没有可画的日桶；稍后重试。";
    }
    return;
  }

  empty.hidden = true;
  drawHistoryChart(svg, days, models, disabled);
  renderHistoryLegend(legend, days, models, disabled);
}

function drawHistoryChart(svg, days, models, disabled) {
  const width = 900;
  const height = 240;
  const pad = { left: 58, right: 20, top: 16, bottom: 34 };
  const plotWidth = width - pad.left - pad.right;
  const plotHeight = height - pad.top - pad.bottom;
  const active = models.filter((model) => !disabled.includes(model));
  const valueOf = (day) =>
    active.reduce((sum, model) => sum + (numberOrNull(day.models?.[model]?.total) || 0), 0);
  const maxValue = Math.max(...days.map(valueOf), 0.000001);
  const slot = plotWidth / Math.max(days.length, 1);
  const barWidth = Math.max(2, Math.min(28, slot * 0.62));

  for (let step = 0; step <= 4; step += 1) {
    const value = (maxValue / 4) * step;
    const lineY = pad.top + (1 - value / maxValue) * plotHeight;
    svg.append(
      svgNode("line", {
        x1: pad.left,
        x2: width - pad.right,
        y1: lineY,
        y2: lineY,
        stroke: "var(--border)",
        "stroke-width": 1,
      })
    );
    const label = svgNode("text", {
      x: pad.left - 10,
      y: lineY + 4,
      fill: "var(--text-3)",
      "font-size": 10,
      "font-family": "var(--font-mono)",
      "text-anchor": "end",
    });
    label.textContent = formatCompact(value);
    svg.append(label);
  }

  days.forEach((day, index) => {
    const center = pad.left + slot * (index + 0.5);
    let bottom = pad.top + plotHeight;
    active.forEach((model) => {
      const value = numberOrNull(day.models?.[model]?.total) || 0;
      if (value <= 0) {
        return;
      }
      const segment = (value / maxValue) * plotHeight;
      bottom -= segment;
      const rect = svgNode("rect", {
        x: (center - barWidth / 2).toFixed(2),
        y: bottom.toFixed(2),
        width: barWidth.toFixed(2),
        height: Math.max(0.5, segment).toFixed(2),
        fill: historyColor(models.indexOf(model)),
        rx: 1,
      });
      const title = svgNode("title");
      title.textContent = `${day.day} · ${model || "未知模型"}：${formatCompact(value)}`;
      rect.append(title);
      svg.append(rect);
    });
  });

  const tickCount = Math.min(6, days.length);
  for (let index = 0; index < tickCount; index += 1) {
    const dayIndex =
      tickCount === 1 ? 0 : Math.round((index / (tickCount - 1)) * (days.length - 1));
    const label = svgNode("text", {
      x: (pad.left + slot * (dayIndex + 0.5)).toFixed(2),
      y: height - 10,
      fill: "var(--text-3)",
      "font-size": 10,
      "font-family": "var(--font-mono)",
      "text-anchor": index === 0 ? "start" : index === tickCount - 1 ? "end" : "middle",
    });
    label.textContent = String(days[dayIndex].day || "").slice(5);
    svg.append(label);
  }

  const shown = days.reduce((sum, day) => sum + valueOf(day), 0);
  svg.setAttribute(
    "aria-label",
    `本机每日用量堆叠图：${days.length} 天，共 ${formatCompact(shown)} TOKEN`
  );
}

function renderHistoryLegend(legend, days, models, disabled) {
  const totalsByModel = new Map(models.map((model) => [model, 0]));
  days.forEach((day) => {
    models.forEach((model) => {
      totalsByModel.set(
        model,
        (totalsByModel.get(model) || 0) + (numberOrNull(day.models?.[model]?.total) || 0)
      );
    });
  });
  models.forEach((model, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.setAttribute("aria-pressed", String(!disabled.includes(model)));
    const dot = document.createElement("i");
    dot.style.background = historyColor(index);
    const label = document.createElement("span");
    label.textContent = model || "未知模型";
    const value = document.createElement("em");
    value.textContent = formatCompact(totalsByModel.get(model) || 0);
    button.append(dot, label, value);
    button.addEventListener("click", () => {
      if (app.history.disabled.has(model)) {
        app.history.disabled.delete(model);
      } else {
        app.history.disabled.add(model);
      }
      renderHistory();
    });
    legend.append(button);
  });
}

// 按对话的用量由本机重算宿主的会话转录得到，与登录态无关，所以这里刻意不加
// `app.state.configured` 门：没连上账户时，这张表恰恰是唯一还能给出答案的地方。
async function loadConversations() {
  const params = new URLSearchParams({ range: app.range, limit: "60" });
  if (app.conversations.project) {
    params.set("project", app.conversations.project);
  }
  try {
    const payload = await api(`/api/conversations?${params.toString()}`);
    app.conversations.rows = payload.conversations || [];
    app.conversations.projects = payload.projects || [];
    app.conversations.totals = payload.totals || {};
    renderConversationFilter(app.conversations.projects);
    renderConversations();
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function rescanConversations(button) {
  button.disabled = true;
  try {
    const result = await api("/api/conversations/scan", { method: "POST", body: "{}" });
    await loadConversations();
    await loadHistory({ quiet: true });
    if (result.ok) {
      showToast(`已重算 ${formatInteger(result.sessions || 0)} 个对话`, "success");
    } else {
      showToast(result.error || "转录不可读", "error");
    }
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    button.disabled = false;
  }
}

function renderConversationFilter(projects) {
  const select = $("conversation-project-filter");
  const current = app.conversations.project;
  select.replaceChildren();
  const all = document.createElement("option");
  all.value = "";
  all.textContent = "全部项目";
  select.append(all);
  projects.forEach((slug) => {
    const option = document.createElement("option");
    option.value = slug;
    option.textContent = slug;
    select.append(option);
  });
  select.value = projects.includes(current) ? current : "";
  app.conversations.project = select.value;
}

function renderConversations() {
  const rows = app.conversations.rows || [];
  const totals = app.conversations.totals || {};
  if (!contentChanged("conversations", [app.range, app.conversations.project, rows, totals])) {
    return;
  }
  $("conversations-count").textContent =
    `${formatInteger(totals.conversations || 0)} 个对话 · ` +
    `${formatCompact(totals.requests || 0)} 次请求 · ` +
    `${formatMoney(totals.cost_usd || 0)}`;
  const body = $("conversations-body");
  body.replaceChildren();
  if (!rows.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 8;
    cell.className = "empty-cell";
    cell.textContent = "当前范围内没有可重算的对话转录";
    row.append(cell);
    body.append(row);
    return;
  }
  rows.forEach((item) => {
    const row = document.createElement("tr");
    const cells = [
      { text: item.project_slug || "--", className: "model-cell" },
      { text: item.model || "--", className: "model-cell" },
      { text: formatInteger(item.requests || 0), className: "num" },
      { text: formatCompact(item.tokens_in || 0), className: "num" },
      { text: formatCompact(item.tokens_out || 0), className: "num" },
      { text: formatMoney(item.cost_usd || 0), className: "num strong" },
      { text: formatDuration(item.busy_ms || 0), className: "num muted" },
      { text: formatDateTime(item.last_ms || 0), className: "" },
    ];
    cells.forEach((entry) => {
      const cell = document.createElement("td");
      cell.className = entry.className;
      cell.textContent = entry.text;
      if (entry.className.includes("model-cell")) {
        cell.title = entry.text;
      }
      row.append(cell);
    });
    body.append(row);
  });
}

async function connectFromOnboarding() {  const key = $("api-key").value.trim();
  const remember = $("remember-key").checked;
  const button = $("connect-button");
  if (!key) {
    showToast("请先填写 API Key，或先在设置里开启可选的浏览器会话。", "warning");
    $("api-key").focus();
    return;
  }
  setButtonLoading(button, true);
  $("connect-note").textContent = "正在验证 Key 并读取账户数据...";
  try {
    const state = await api("/api/credentials", {
      method: "POST",
      body: JSON.stringify({ api_key: key, remember }),
    });
    $("api-key").value = "";
    handleState(state);
    showToast("Command Code 账户已连接");
  } catch (error) {
    $("connect-note").textContent = error.message;
    showToast(error.message, "error");
  } finally {
    setButtonLoading(button, false);
  }
}

async function detectCredential() {
  const buttons = [$("detect-button"), $("detect-key-button")];
  buttons.forEach((button) => setButtonLoading(button, true));
  try {
    const state = await api("/api/credentials/detect", { method: "POST", body: "{}" });
    handleState(state);
    showToast("已检测到可用本机凭据");
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    buttons.forEach((button) => setButtonLoading(button, false));
  }
}

async function openChromeLogin() {
  try {
    await api("/api/open-login", { method: "POST", body: "{}" });
    $("connect-note").textContent =
      "已打开浏览器登录页；它只用于账户级逐请求明细，完成后刷新面板即可。";
    const badge = $("browser-session-badge");
    if (badge) {
      badge.textContent = "等待登录";
    }
    showToast("已打开浏览器登录页（可选）");
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function saveKeyFromSettings() {
  const key = $("settings-key").value.trim();
  const button = $("save-key-button");
  if (!key) {
    showToast("请输入新的 API Key。", "warning");
    $("settings-key").focus();
    return;
  }
  setButtonLoading(button, true);
  try {
    const state = await api("/api/credentials", {
      method: "POST",
      body: JSON.stringify({ api_key: key, remember: true }),
    });
    $("settings-key").value = "";
    handleState(state);
    showToast("API Key 已验证并保存");
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    setButtonLoading(button, false);
  }
}

async function clearCredential() {
  if (!window.confirm("清除本机保存的登录状态与当前连接？")) {
    return;
  }
  const button = $("clear-key-button");
  setButtonLoading(button, true);
  try {
    const state = await api("/api/credentials", { method: "DELETE" });
    handleState(state);
    closeSettings();
    $("api-key").value = "";
    showToast("登录状态已清除");
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    setButtonLoading(button, false);
  }
}

async function updateSetting(key, value) {
  try {
    const settings = await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({ [key]: value }),
    });
    if (app.state) {
      app.state.settings = settings;
    }
    renderSettings(settings);
    if (key === "currency" || key === "usd_to_cny") {
      refreshCostViews();
    }
    showToast("设置已保存");
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function saveCurrencyRate(raw) {
  const rate = Number(raw);
  if (!Number.isFinite(rate) || rate < 0.1 || rate > 20) {
    showToast("请输入 0.1 到 20 之间的汇率", "error");
    renderSettings(app.state?.settings || {});
    return;
  }
  await updateSetting("usd_to_cny", rate);
}

function refreshCostViews() {
  // The local history is currency-aware and must repaint even when no account is
  // connected, so it sits outside the billing guard below.
  renderHistory();
  if (!app.state?.configured) {
    return;
  }
  renderKpis();
  renderModels();
  renderTrend();
  loadRecords();
}

function renderDashboard(state) {
  const snapshot = state.snapshot || {};
  const windows = snapshot.windows || {};
  const account = snapshot.account || {};
  const plan = snapshot.plan || {};
  const meta = state.meta || {};

  $("account-title").textContent = account.name || "Command Code";
  $("plan-badge").textContent = plan.name || "未知套餐";
  $("account-subtitle").textContent = account.user_name
    ? `@${account.user_name} · ${plan.status || "active"}`
    : plan.status || "Command Code account";
  app.usageUrl = snapshot.studio_url || app.usageUrl;

  renderWindow("five", windows.five_hour || {});
  renderWindow("week", windows.weekly || {});
  renderWindow("month", windows.monthly || {});
  renderAccountDetails(snapshot, state);
  renderAlerts(meta, snapshot.alerts || []);
  tickClock();
}

function renderWindow(prefix, windowData) {
  const kind =
    prefix === "five" ? "five_hour" : prefix === "week" ? "weekly" : "monthly";
  const card = document.querySelector(`.quota-card[data-kind="${kind}"]`);
  const ring = $(`${prefix}-ring`);
  const percent = numberOrNull(windowData.remaining_pct);
  const available = windowData.available !== false && percent !== null;

  card.classList.toggle("unavailable", !available);
  if (available) {
    const offset = RING_CIRCUMFERENCE * (1 - Math.max(0, Math.min(100, percent)) / 100);
    ring.style.strokeDashoffset = String(offset);
    $(`${prefix}-percent`).textContent = `${percent.toFixed(1)}%`;
  } else {
    ring.style.strokeDashoffset = String(RING_CIRCUMFERENCE);
    $(`${prefix}-percent`).textContent = "--";
  }

  const tone = quotaTone(windowData);
  card.dataset.tone = tone;
  $(`${prefix}-state`).textContent = quotaStateText(windowData);

  if (available) {
    $(`${prefix}-used`).textContent = `${formatCredits(windowData.used)} / ${formatCredits(
      windowData.cap
    )} credits`;
  } else {
    $(`${prefix}-used`).textContent = windowData.note || "暂不可用";
  }

  const reset = $(`${prefix}-reset`);
  reset.dataset.resetAt = String(windowData.reset_at || 0);
  reset.textContent = windowData.reset_at ? countdownText(windowData.reset_at) : "重置时间未知";
}

function quotaTone(windowData) {
  if (windowData.exceeded) {
    return "danger";
  }
  const percent = numberOrNull(windowData.remaining_pct);
  if (percent === null || windowData.available === false) {
    return "unknown";
  }
  if (percent >= 60) {
    return "good";
  }
  if (percent >= 30) {
    return "warn";
  }
  return "danger";
}

function quotaStateText(windowData) {
  if (windowData.exceeded) {
    return "已用尽";
  }
  if (windowData.available === false || numberOrNull(windowData.remaining_pct) === null) {
    return "未提供";
  }
  const tone = quotaTone(windowData);
  if (tone === "good") {
    return "额度充足";
  }
  if (tone === "warn") {
    return "注意消耗";
  }
  return "额度偏低";
}

function renderKpis() {
  const totals = app.dashboard?.totals || {};
  const snapshot = app.state?.snapshot || {};
  const credits = snapshot.credits || {};
  if (!contentChanged("kpis", [totals, credits, activeCurrency(), usdToCnyRate()])) {
    return;
  }
  const cost = numberOrNull(totals.cost_total) || 0;
  const requests = numberOrNull(totals.requests) || 0;
  const tokensIn = numberOrNull(totals.tokens_in) || 0;
  const tokensOut = numberOrNull(totals.tokens_out) || 0;
  const cacheCost = numberOrNull(totals.cost_cache) || 0;
  const cacheRead = numberOrNull(totals.cache_read) || 0;
  const cacheWrite = numberOrNull(totals.cache_write) || 0;
  const cacheMiss = numberOrNull(totals.cache_miss) || 0;
  const hitRate = numberOrNull(totals.hit_rate);
  const average = numberOrNull(totals.average_cost) || 0;
  const monthly = numberOrNull(credits.monthly_remaining);
  const extra = (numberOrNull(credits.purchased) || 0) + (numberOrNull(credits.free) || 0);
  const upstreamOnly = totals.source === "upstream";

  $("metric-cost").textContent = formatMoney(cost);
  $("metric-cost-sub").textContent = upstreamOnly
    ? `平均 ${formatMoney(average)} / 次 · 本计费周期`
    : `平均 ${formatMoney(average)} / 次`;
  $("metric-requests").textContent = formatInteger(requests);
  const detail = numberOrNull(totals.detail_records) || 0;
  $("metric-requests-sub").textContent = upstreamOnly
    ? `本计费周期上游汇总 · 成功 ${formatInteger(totals.completed || 0)}`
    : totals.source === "aggregate"
      ? `本地明细样本 ${formatInteger(detail)} 条`
      : `完成 ${formatInteger(totals.completed || 0)} / 失败 ${formatInteger(
          totals.failed || 0
        )}`;
  $("metric-tokens").textContent = formatCompact(tokensIn + tokensOut);
  $("metric-tokens-sub").textContent = `输入 ${formatCompact(tokensIn)} / 输出 ${formatCompact(
    tokensOut
  )}`;
  $("metric-hitrate").textContent = hitRate === null ? "--" : `${hitRate.toFixed(1)}%`;
  $("metric-hitrate-sub").textContent = `命中 ${formatCompact(cacheRead)} / 未命中 ${formatCompact(
    cacheMiss
  )}`;
  $("metric-cache").textContent = formatCompact(cacheRead);
  $("metric-cache-sub").textContent = `写 ${formatCompact(cacheWrite)} · 缓存费用 ${formatMoney(
    cacheCost
  )}`;
  $("metric-monthly").textContent = monthly === null ? "--" : formatCredits(monthly);
  $("metric-extra").textContent =
    extra > 0 ? `${formatCredits(extra)} 额外 credits` : "credits";
}

function renderModels() {
  const models = app.dashboard?.models || [];
  const dim = app.modelDim;
  if (!contentChanged("models", [models, dim, activeCurrency(), usdToCnyRate()])) {
    return;
  }
  const svg = $("model-donut");
  const list = $("model-list");
  const valueOf = (item) => {
    if (dim === "cost") return numberOrNull(item.cost_total) || 0;
    if (dim === "requests") return numberOrNull(item.requests) || 0;
    return numberOrNull(item.tokens_total) || 0;
  };
  const labelOf = () => (dim === "cost" ? "总费用" : dim === "requests" ? "总请求" : "总 TOKEN");

  const ranked = models
    .map((item) => ({ ...item, value: valueOf(item) }))
    .filter((item) => item.value > 0)
    .sort((a, b) => b.value - a.value);
  const total = ranked.reduce((sum, item) => sum + item.value, 0);

  svg.replaceChildren();
  list.replaceChildren();
  $("donut-total").textContent = formatDonutTotal(total, dim);
  $("donut-label").textContent = labelOf();

  if (!ranked.length) {
    const empty = svgNode("circle", {
      cx: 90,
      cy: 90,
      r: 62,
      fill: "none",
      stroke: "var(--surface-3)",
      "stroke-width": 18,
    });
    svg.append(empty);
    const note = document.createElement("li");
    note.className = "model-empty";
    note.textContent = "当前范围还没有记录";
    list.append(note);
    return;
  }

  const radius = 62;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;
  ranked.slice(0, 10).forEach((item, index) => {
    const ratio = item.value / total;
    const color = MODEL_COLORS[index % MODEL_COLORS.length];
    const arc = svgNode("circle", {
      cx: 90,
      cy: 90,
      r: radius,
      fill: "none",
      stroke: color,
      "stroke-width": 18,
      "stroke-dasharray": `${(ratio * circumference).toFixed(2)} ${circumference.toFixed(2)}`,
      "stroke-dashoffset": (-offset * circumference).toFixed(2),
      transform: "rotate(-90 90 90)",
    });
    const title = svgNode("title");
    title.textContent = `${item.model}：${formatModelValue(item.value, dim)}（${(
      ratio * 100
    ).toFixed(1)}%）`;
    arc.append(title);
    svg.append(arc);
    offset += ratio;
  });

  ranked.slice(0, 8).forEach((item, index) => {
    const row = document.createElement("li");
    row.className = "model-item";
    const dot = document.createElement("i");
    dot.style.background = MODEL_COLORS[index % MODEL_COLORS.length];
    const name = document.createElement("span");
    name.className = "model-name";
    name.textContent = item.model;
    name.title = item.model;
    const meta = document.createElement("span");
    meta.className = "model-meta";
    const hit = numberOrNull(item.hit_rate);
    meta.textContent = `${formatInteger(item.requests)} 次 · 命中率 ${
      hit === null ? "--" : `${hit.toFixed(1)}%`
    } · ${formatMoney(item.cost_total)}`;
    const value = document.createElement("strong");
    value.textContent = formatModelValue(item.value, dim);
    row.append(dot, name, meta, value);
    list.append(row);
  });
}

function renderTrend() {
  const points = (app.dashboard?.daily || []).filter((point) => point.day);
  if (
    !contentChanged("trend", [
      app.range,
      points,
      app.trendMetric,
      activeCurrency(),
      usdToCnyRate(),
    ])
  ) {
    return;
  }
  const svg = $("trend-chart");
  const empty = $("chart-empty");
  svg.replaceChildren();
  if (!points.length) {
    empty.hidden = false;
    return;
  }
  empty.hidden = true;

  const metric = app.trendMetric;
  const field =
    metric === "requests" ? "requests" : metric === "tokens" ? "tokens_total" : "cost_total";
  const color = metric === "requests" ? "#4f8ef7" : metric === "tokens" ? "#7c5cf6" : "#f59e0b";
  const width = 900;
  const height = 240;
  const pad = { left: 58, right: 20, top: 16, bottom: 34 };
  const plotWidth = width - pad.left - pad.right;
  const plotHeight = height - pad.top - pad.bottom;
  const maxValue = Math.max(...points.map((point) => numberOrNull(point[field]) || 0), 0.000001);

  const x = (index) =>
    pad.left + (points.length === 1 ? plotWidth / 2 : (index / (points.length - 1)) * plotWidth);
  const y = (value) => pad.top + (1 - Math.max(0, value) / maxValue) * plotHeight;

  for (let step = 0; step <= 4; step += 1) {
    const value = (maxValue / 4) * step;
    const lineY = y(value);
    svg.append(
      svgNode("line", {
        x1: pad.left,
        x2: width - pad.right,
        y1: lineY,
        y2: lineY,
        stroke: "var(--border)",
        "stroke-width": 1,
      })
    );
    const label = svgNode("text", {
      x: pad.left - 10,
      y: lineY + 4,
      fill: "var(--text-3)",
      "font-size": 10,
      "font-family": "var(--font-mono)",
      "text-anchor": "end",
    });
    label.textContent = formatAxisValue(value, metric);
    svg.append(label);
  }

  const path = svgNode("path", {
    d: points
      .map((point, index) => {
        const value = numberOrNull(point[field]) || 0;
        return `${index === 0 ? "M" : "L"}${x(index).toFixed(2)},${y(value).toFixed(2)}`;
      })
      .join(" "),
    fill: "none",
    stroke: color,
    "stroke-width": 2.5,
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
  });
  svg.append(path);

  const areaPath = `${path.getAttribute("d")} L${x(points.length - 1).toFixed(2)},${(
    pad.top + plotHeight
  ).toFixed(2)} L${x(0).toFixed(2)},${(pad.top + plotHeight).toFixed(2)} Z`;
  svg.insertBefore(
    svgNode("path", {
      d: areaPath,
      fill: color,
      opacity: 0.08,
    }),
    path
  );

  points.forEach((point, index) => {
    const value = numberOrNull(point[field]) || 0;
    const dot = svgNode("circle", {
      cx: x(index),
      cy: y(value),
      r: points.length > 40 ? 2 : 3.5,
      fill: color,
      stroke: "var(--surface)",
      "stroke-width": 1.5,
    });
    const title = svgNode("title");
    title.textContent = `${point.day}：${formatAxisValue(value, metric)}`;
    dot.append(title);
    svg.append(dot);
  });

  const tickCount = Math.min(6, points.length);
  for (let index = 0; index < tickCount; index += 1) {
    const pointIndex =
      tickCount === 1 ? 0 : Math.round((index / (tickCount - 1)) * (points.length - 1));
    const point = points[pointIndex];
    const label = svgNode("text", {
      x: x(pointIndex),
      y: height - 10,
      fill: "var(--text-3)",
      "font-size": 10,
      "font-family": "var(--font-mono)",
      "text-anchor": index === 0 ? "start" : index === tickCount - 1 ? "end" : "middle",
    });
    label.textContent = String(point.day || "").slice(5);
    svg.append(label);
  }
}

function renderBounds() {
  const bounds = app.dashboard?.bounds || {};
  const cacheBounds = app.dashboard?.cache_bounds || {};
  if (
    !contentChanged("bounds", [bounds, cacheBounds, app.dashboard?.has_buckets])
  ) {
    return;
  }
  const count = numberOrNull(bounds.count) || 0;
  const cacheCount = numberOrNull(cacheBounds.count) || 0;
  const hasBuckets = Boolean(app.dashboard?.has_buckets);
  const oldest = numberOrNull(bounds.oldest_ms);
  const note = $("range-note");
  if (!count) {
    note.textContent = "还没有本地记录，同步一次后开始积累";
    return;
  }
  const parts = [
    oldest
      ? `本地已积累 ${formatInteger(count)} 条记录，最早 ${formatDate(oldest)}`
      : `本地已积累 ${formatInteger(count)} 条记录`,
  ];
  if (cacheCount) {
    parts.push(`缓存采样覆盖 ${formatDateTime(cacheBounds.oldest_ms)} 起`);
  } else {
    parts.push("缓存指标待首次同步");
  }
  if (hasBuckets) {
    parts.push("汇总指标来自上游聚合");
  }
  note.textContent = parts.join(" · ");
}

function contentChanged(key, value) {
  const signature = JSON.stringify(value);
  if (app.rendered[key] === signature) {
    return false;
  }
  app.rendered[key] = signature;
  return true;
}

function renderRecordFilter(models) {
  if (!contentChanged("recordFilter", models)) {
    return;
  }
  const select = $("record-model-filter");
  const current = app.records.model;
  select.replaceChildren();
  const all = document.createElement("option");
  all.value = "";
  all.textContent = "全部模型";
  select.append(all);
  models.forEach((model) => {
    const option = document.createElement("option");
    option.value = model;
    option.textContent = model;
    select.append(option);
  });
  select.value = models.includes(current) ? current : "";
  app.records.model = select.value;
}

function buildRecordRow(record) {
  const row = document.createElement("tr");
  row.dataset.id = String(record.id || "");
  const cells = [
    { text: formatDateTime(record.created_ms), className: "" },
    { text: record.model || "--", className: "model-cell" },
    { text: formatCompact(record.tokens_in), className: "num" },
    { text: formatCompact(record.tokens_out), className: "num" },
    { text: formatMoney(record.cost_cache), className: "num muted" },
    { text: formatMoney(record.cost_total), className: "num strong" },
    { text: formatDuration(record.duration_ms), className: "num muted" },
  ];
  cells.forEach((item) => {
    const cell = document.createElement("td");
    cell.className = item.className;
    cell.textContent = item.text;
    if (item.className.includes("model-cell")) {
      cell.title = item.text;
    }
    row.append(cell);
  });
  return row;
}

function renderRecords() {
  const rows = app.records.rows || [];
  if (
    !contentChanged("records", [
      app.records.page,
      app.records.page_size,
      app.records.total,
      app.range,
      rows,
    ])
  ) {
    return;
  }
  const pages = Math.max(1, Math.ceil(app.records.total / app.records.page_size));
  $("records-count").textContent = `共 ${formatInteger(app.records.total)} 条`;
  $("records-pager").textContent = `第 ${app.records.page} / ${pages} 页`;
  $("records-prev").disabled = app.records.page <= 1;
  $("records-next").disabled = app.records.page >= pages;

  const body = $("records-body");
  const ids = rows.map((item) => String(item.id || ""));
  // 首屏是历史样本而不是"刚到达", 不点亮高亮
  const fresh = app.recordsSeeded
    ? new Set(ids.filter((id) => id && !app.recordIds.has(id)))
    : new Set();
  app.recordsSeeded = true;
  app.recordIds = new Set(ids);

  body.replaceChildren();
  if (!rows.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 7;
    cell.className = "empty-cell";
    cell.textContent = "当前范围还没有记录";
    row.append(cell);
    body.append(row);
    return;
  }

  rows.forEach((record) => {
    const row = buildRecordRow(record);
    if (fresh.has(String(record.id || ""))) {
      row.dataset.fresh = "new";
    }
    body.append(row);
  });
}

function renderAccountDetails(snapshot, state) {
  const account = snapshot.account || {};
  const plan = snapshot.plan || {};
  const meta = state.meta || {};
  $("detail-user").textContent = account.user_name || account.name || "--";
  $("detail-plan").textContent = `${plan.name || "--"}${
    plan.monthly_credits ? ` · ${formatCredits(plan.monthly_credits)} cr/月` : ""
  }`;
  $("detail-status").textContent = statusText(plan.status);
  $("detail-period").textContent = plan.current_period_end
    ? formatDate(plan.current_period_end)
    : "--";
  $("detail-source").textContent = meta.key_source || "--";
  $("detail-key").textContent = meta.masked_key || account.masked_key || "--";
  const synced = numberOrNull(meta.usage_synced_count) || 0;
  $("detail-records").textContent = meta.usage_error
    ? "同步异常"
    : `${formatInteger(synced)} 条`;
}

function renderAlerts(meta, alerts) {
  const stack = $("alert-stack");
  const items = [...alerts];
  if (meta.last_error) {
    items.unshift({ level: "warning", message: `上次刷新失败：${meta.last_error}` });
  }
  if (meta.usage_error && !meta.last_error) {
    items.unshift({ level: "warning", message: `使用记录同步失败：${meta.usage_error}` });
  }
  if (!items.length) {
    stack.hidden = true;
    stack.replaceChildren();
    return;
  }
  stack.hidden = false;
  stack.replaceChildren(
    ...items.map((item) => {
      const node = document.createElement("div");
      node.className = "alert";
      node.dataset.level = item.level || "info";
      const text = document.createElement("span");
      text.textContent = item.message || "";
      node.append(text);
      return node;
    })
  );
}

function renderFreshness(fresh) {
  const state = String(fresh.state || "live");
  setLiveState(state, FRESH_LABELS[state] || "实时更新");
  const dashboard = $("dashboard");
  if (dashboard) {
    dashboard.dataset.fresh = state;
  }
  updateFreshAge();
}

function updateFreshAge() {
  const fresh = app.live?.fresh || {};
  const fetchedAt = Number(fresh.fetched_at || app.state?.snapshot?.fetched_at || 0);
  if (!fetchedAt) {
    $("last-updated").textContent = "--";
    $("refresh-age").textContent = "--";
    return;
  }
  $("last-updated").textContent = formatDateTime(fetchedAt);
  $("refresh-age").textContent = formatAgo(Math.max(0, nowMs() - fetchedAt));
}

function applyStream(stream) {
  if (!stream) {
    return;
  }
  const watermark = Number(stream.watermark_ms || 0);
  if (!app.streamBaselined) {
    // 首帧只对齐水位线, 不把已有历史当成"刚到达"闪一遍
    app.streamBaselined = true;
    if (watermark) {
      app.sinceMs = watermark;
    }
    $("records-new").hidden = true;
    return;
  }
  const pending = Number(stream.new_count || 0);
  const pill = $("records-new");
  if (pending <= 0) {
    pill.hidden = true;
    return;
  }
  pill.hidden = false;
  pill.textContent = `${formatInteger(pending)} 条新记录`;
  // 只在用户正看着最新一页时把新记录补进表格, 不去动他翻到的页码或筛选
  const canAppend = app.records.page === 1 && !app.records.model;
  if (canAppend && nowMs() - app.recordsSyncedAt >= RECORDS_SYNC_THROTTLE_MS) {
    app.sinceMs = Math.max(app.sinceMs, watermark);
    loadRecords();
  }
}
















function formatAgo(ms) {
  const value = numberOrNull(ms);
  if (value === null || value < 0) {
    return "--";
  }
  return value < 12_000 ? "刚刚" : `${formatAge(ms)}前`;
}

function formatAge(ms) {
  const value = numberOrNull(ms);
  if (value === null || value < 0) {
    return "--";
  }
  if (value < 12_000) {
    return "刚刚";
  }
  if (value < 60_000) {
    return `${Math.round(value / 1000)} 秒`;
  }
  if (value < 3_600_000) {
    return `${Math.round(value / 60_000)} 分钟`;
  }
  return `${(value / 3_600_000).toFixed(1)} 小时`;
}

function formatSpan(ms) {
  const value = Math.abs(numberOrNull(ms) || 0);
  if (value < 1000) {
    return "不足 1 秒";
  }
  if (value < 60_000) {
    return `${Math.round(value / 1000)} 秒`;
  }
  if (value < 3_600_000) {
    return `${Math.round(value / 60_000)} 分钟`;
  }
  const hours = Math.floor(value / 3_600_000);
  const minutes = Math.round((value % 3_600_000) / 60_000);
  return minutes ? `${hours} 小时 ${minutes} 分` : `${hours} 小时`;
}

function renderSettings(settings) {
  const refreshSeconds = Number(settings.refresh_seconds || 60);
  document.querySelectorAll("#refresh-segment button").forEach((button) => {
    button.classList.toggle("active", Number(button.dataset.value) === refreshSeconds);
  });
  const retention = String(settings.history_retention_days || 30);
  const select = $("retention-select");
  if ([...select.options].some((option) => option.value === retention)) {
    select.value = retention;
  }
  const currency = String(settings.currency || "USD").toUpperCase();
  document.querySelectorAll("#currency-segment button").forEach((button) => {
    button.classList.toggle("active", button.dataset.value === currency);
  });
  const rateField = $("rate-field");
  rateField.hidden = currency !== "CNY";
  const rateInput = $("rate-input");
  if (document.activeElement !== rateInput) {
    const rate = Number(settings.usd_to_cny);
    rateInput.value = Number.isFinite(rate) && rate > 0 ? String(rate) : "7.2";
  }
  if (app.state?.meta?.data_dir) {
    $("settings-datadir").textContent = app.state.meta.data_dir;
  }
  const themeMode = String(settings.theme_mode || "system");
  if (currentThemeMode() !== themeMode) {
    applyThemeMode(themeMode, { persist: false });
  } else {
    renderThemeControls(themeMode);
  }
}

function renderConnectionBadge(configured) {
  const badge = $("settings-connection");
  if (app.state?.meta?.demo) {
    badge.textContent = "DEMO";
    return;
  }
  badge.textContent = configured ? "已连接" : "未连接";
}

function renderBrowserSessionBadge() {
  const badge = $("browser-session-badge");
  if (!badge) {
    return;
  }
  badge.textContent = app.state?.meta?.browser_session_active ? "已连接" : "未连接（可选）";
}

function updateCountdowns() {
  const now = nowMs();
  document.querySelectorAll("[data-reset-at]").forEach((node) => {
    const resetAt = Number(node.dataset.resetAt || 0);
    node.textContent = resetAt ? countdownText(resetAt) : "重置时间未知";
    node.classList.toggle("is-passed", Boolean(resetAt) && resetAt <= now);
  });
}

function passedResets() {
  const now = nowMs();
  let newest = 0;
  document.querySelectorAll("[data-reset-at]").forEach((node) => {
    const resetAt = Number(node.dataset.resetAt || 0);
    if (resetAt > app.resetRefreshedFor && resetAt <= now) {
      newest = Math.max(newest, resetAt);
    }
  });
  return newest;
}

function maybeRefreshOnReset() {
  const passed = passedResets();
  if (!passed || !app.state?.configured) {
    return;
  }
  if (nowMs() - app.lastResetRefreshAt < RESET_REFRESH_COOLDOWN_MS) {
    return;
  }
  app.lastResetRefreshAt = nowMs();
  app.resetRefreshedFor = passed;
  forceRefreshSilently();
}

async function forceRefreshSilently() {
  try {
    const state = await api("/api/refresh", { method: "POST", body: "{}" });
    handleState(state);
    scheduleLivePoll(300);
  } catch {
    // 重置瞬间上游仍可能返回旧窗口, 状态交由下一帧 /api/live 如实标出
  }
}

const SERVICE_STATE_TEXT = {
  ok: "正常",
  info: "正常",
  warn: "注意",
  error: "异常",
  offline: "不可达",
};
const SERVICE_POLL_VISIBLE_MS = 15000;
const SERVICE_POLL_HIDDEN_MS = 60000;

function openSettings() {
  renderBrowserSessionBadge();
  $("drawer-backdrop").hidden = false;
  $("settings-drawer").classList.add("open");
  $("settings-drawer").setAttribute("aria-hidden", "false");
}

function closeSettings() {
  $("drawer-backdrop").hidden = true;
  $("settings-drawer").classList.remove("open");
  $("settings-drawer").setAttribute("aria-hidden", "true");
}

function openCredentialSettings() {
  openSettings();
  window.setTimeout(() => $("settings-key").focus(), 120);
}

/* The service card is the operator's terminal now: it polls whether or not the settings
 * drawer is open, because "the plugin is missing" has to be visible before an account is
 * connected. The slower cadence while the page is hidden keeps a background tab from
 * waking this Python process for nothing. */
function startOpenCodeLoop() {
  if (app.opencodeStarted) {
    return;
  }
  app.opencodeStarted = true;
  scheduleOpenCodePoll(300);
}

function opencodeDelay() {
  return document.hidden ? OPENCODE_POLL_HIDDEN_MS : OPENCODE_POLL_VISIBLE_MS;
}

function scheduleOpenCodePoll(delay) {
  if (app.opencodePollHandle) {
    window.clearTimeout(app.opencodePollHandle);
  }
  app.opencodePollHandle = window.setTimeout(pollOpenCode, Math.max(0, delay));
}

function pollOpenCode() {
  if (app.opencodeInFlight) {
    scheduleOpenCodePoll(opencodeDelay());
    return;
  }
  app.opencodeInFlight = refreshOpenCode(true).finally(() => {
    app.opencodeInFlight = null;
  });
  scheduleOpenCodePoll(opencodeDelay());
}

async function refreshOpenCode(quiet) {
  try {
    const snapshot = await api("/api/opencode", { allowNotOk: true });
    renderOpenCode(snapshot);
  } catch (error) {
    renderOpenCodeOffline(error);
    if (!quiet) {
      showToast(error.message, "error");
    }
  }
}

function opencodeTokens(tokens) {
  const value = tokens && typeof tokens === "object" ? tokens : {};
  const cache = value.cache && typeof value.cache === "object" ? value.cache : {};
  const input = Number(value.input) || 0;
  const output = Number(value.output) || 0;
  const reasoning = Number(value.reasoning) || 0;
  const read = Number(cache.read) || 0;
  const write = Number(cache.write) || 0;
  return { input, output, reasoning, read, write, gross: input + output + reasoning + read + write };
}

function renderOpenCode(snapshot) {
  app.opencode = snapshot;
  const state = String(snapshot.state || "stopped");
  const status = snapshot.status || {};
  const ledger = snapshot.ledger || null;
  const tokens = opencodeTokens(ledger && ledger.tokens);
  const servers = Array.isArray(status.servers) ? status.servers : [];
  const server = servers[0] || {};
  const badge = $("opencode-state");
  badge.dataset.level = OPENCODE_STATE_LEVEL[state] || "info";
  badge.textContent = OPENCODE_STATE_TEXT[state] || "未知";
  setSideStatus("opencode", state, OPENCODE_STATE_TEXT[state] || "未知");

  const errors = Array.isArray(status.errors) ? status.errors : [];
  const lastError = errors.length ? errors[errors.length - 1].message : "";
  if (state === "running") {
    if (!ledger) {
      $("opencode-summary").textContent =
        `已连接 OpenCode ${server.version ? `v${server.version}` : ""} · 正在读取账本…`;
    } else {
      const ledgerAge = ` · 账本 ${formatAgo(ledger.age_ms || 0)}`;
      $("opencode-summary").textContent =
        `已连接 OpenCode ${server.version ? `v${server.version}` : ""} · ` +
        `${opencodeInteger(ledger.sessions)} 会话 / ${opencodeInteger(ledger.prompts)} 轮` +
        ledgerAge;
    }
  } else if (state === "stopped") {
    $("opencode-summary").textContent =
      "未连接到 opencode-cli；启动 OpenCode 后会自动绑定。若已启动，检查 service.json 口令。";
  } else if (state === "no-auth") {
    $("opencode-summary").textContent =
      "找到 OpenCode 进程，但读不到 ~/.config/opencode/service.json 里的口令。";
  } else if (state === "disabled") {
    $("opencode-summary").textContent = "演示实例不读取本机 OpenCode 数据。";
  } else {
    $("opencode-summary").textContent = "OpenCode 监控当前不可用。";
  }

  $("opencode-version").textContent = server.version ? `v${server.version}` : "--";
  $("opencode-endpoint").textContent = server.port
    ? `127.0.0.1:${server.port}${server.pid ? ` · ${server.pid}` : ""}`
    : "--";
  $("opencode-sse").textContent = status.sse ? "已连接" : servers.length ? "重连中" : "--";
  $("opencode-ledger-age").textContent = ledger ? formatAgo(ledger.age_ms || 0) : "--";

  $("opencode-sessions").textContent = opencodeInteger(ledger && ledger.sessions);
  $("opencode-sessions-sub").textContent = `活跃 ${opencodeInteger(ledger && ledger.activeDays)} 天`;
  $("opencode-prompts").textContent = opencodeInteger(ledger && ledger.prompts);
  $("opencode-prompts-sub").textContent = `子代理 ${opencodeInteger(ledger && ledger.subagents)}`;
  $("opencode-steps").textContent = opencodeInteger(ledger && ledger.steps);
  $("opencode-steps-sub").textContent = `今日 ${opencodeInteger(ledger && ledger.today_steps)}`;
  $("opencode-cost").textContent = ledger ? formatMoney(ledger.cost) : "--";
  $("opencode-cost-sub").textContent = `连续 ${opencodeInteger(ledger && ledger.streak)} 天`;
  $("opencode-tokens").textContent = ledger ? formatCompact(tokens.gross) : "--";
  $("opencode-tokens-sub").textContent =
    `入 ${formatCompact(tokens.input)} / 出 ${formatCompact(tokens.output)} / 思考 ${formatCompact(tokens.reasoning)}`;
  const hit = tokens.gross > 0 ? tokens.read / tokens.gross : null;
  $("opencode-hit").textContent = hit === null ? "--" : `${Math.round(hit * 100)}%`;
  $("opencode-hit-sub").textContent =
    `读 ${formatCompact(tokens.read)} / 写 ${formatCompact(tokens.write)}`;

  renderOpenCodeTurn(snapshot.turns || []);
  renderOpenCodeActivity(ledger ? ledger.activity : []);
  renderOpenCodeSessions(snapshot.sessions || []);

  let note = "只读本机 OpenCode 的台账与事件流；不写配置、不改宿主。会话数据由 OpenCode 自己持久化。";
  if (lastError) {
    note = `最近一次读取错误：${lastError}（目标 ${server.base || "本机"}）。`;
  }
  $("opencode-note").textContent = note;
}

function opencodeInteger(value) {
  const number = Number(value);
  return Number.isFinite(number) ? Math.round(number).toLocaleString("zh-CN") : "--";
}

function renderOpenCodeTurn(turns) {
  const badge = $("opencode-turn-state");
  const turn = turns.find((item) => item.running) || turns[0] || null;
  if (!turn) {
    badge.textContent = "无活动";
    badge.dataset.level = "info";
    ["session", "model", "tps", "ttft", "steps", "tokens", "seconds", "cost"].forEach((key) => {
      $(`opencode-turn-${key}`).textContent = "--";
    });
    return;
  }
  const view = turn.turn || {};
  badge.textContent = turn.running ? "运行中" : "已结束";
  badge.dataset.level = turn.running ? "ok" : "info";
  $("opencode-turn-session").textContent = turn.title || String(turn.id || "").slice(0, 18) || "--";
  $("opencode-turn-model").textContent =
    `${turn.model || "--"}${turn.agent ? ` · ${turn.agent}` : ""}`;
  $("opencode-turn-tps").textContent =
    Number.isFinite(view.tps) && view.tps > 0 ? view.tps.toFixed(0) : "--";
  $("opencode-turn-ttft").textContent =
    Number.isFinite(view.ttft_ms) && view.ttft_ms > 0
      ? `${(view.ttft_ms / 1000).toFixed(2)}s`
      : "--";
  $("opencode-turn-steps").textContent = view.steps ? String(view.steps) : "--";
  $("opencode-turn-tokens").textContent = view.generated ? formatCompact(view.generated) : "--";
  $("opencode-turn-seconds").textContent =
    Number.isFinite(view.request_seconds) && view.request_seconds > 0
      ? `${view.request_seconds.toFixed(1)}s`
      : "--";
  $("opencode-turn-cost").textContent = Number.isFinite(view.cost) ? formatMoney(view.cost) : "--";
}

function renderOpenCodeActivity(rows) {
  const wrap = $("opencode-activity");
  const list = (Array.isArray(rows) ? rows : []).slice(-14);
  if (!list.length) {
    wrap.replaceChildren();
    $("opencode-activity-note").textContent = "暂无活动";
    return;
  }
  const max = Math.max(1, ...list.map((row) => Number(row.steps) || 0));
  const today = new Date().toISOString().slice(0, 10);
  $("opencode-activity-note").textContent = `${list.length} 天`;
  wrap.replaceChildren(
    ...list.map((row) => {
      const steps = Number(row.steps) || 0;
      const item = document.createElement("div");
      item.className = "activity-bar";
      item.classList.toggle("today", row.date === today);
      item.title = `${row.date}：${steps} 步`;
      const bar = document.createElement("span");
      bar.style.height = `${Math.max(4, Math.round((steps / max) * 100))}%`;
      const label = document.createElement("small");
      label.textContent = String(row.date || "").slice(5);
      item.append(bar, label);
      return item;
    })
  );
}

function renderOpenCodeSessions(rows) {
  const body = $("opencode-session-body");
  if (!rows.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "muted";
    td.textContent = "还没有可显示的 OpenCode 会话。";
    tr.append(td);
    body.replaceChildren(tr);
    return;
  }
  body.replaceChildren(
    ...rows.map((row) => {
      const tr = document.createElement("tr");
      const title = document.createElement("td");
      title.className = "strong";
      title.textContent = row.title || String(row.id || "").slice(0, 18) || "--";
      title.title = row.id || "";
      const model = document.createElement("td");
      model.className = "muted";
      model.textContent = row.model || "--";
      const tokens = opencodeTokens(row.tokens);
      const tokenCell = document.createElement("td");
      tokenCell.className = "num";
      tokenCell.textContent = formatCompact(tokens.gross);
      const cost = document.createElement("td");
      cost.className = "num";
      cost.textContent = formatMoney(row.cost);
      const updated = document.createElement("td");
      updated.className = "muted";
      const age = row.updated ? Date.now() - Number(row.updated) : null;
      updated.textContent = age === null ? "--" : formatAgo(Math.max(0, age));
      const status = document.createElement("td");
      status.textContent = row.running ? "运行中" : "空闲";
      tr.append(title, model, tokenCell, cost, updated, status);
      return tr;
    })
  );
}

function renderOpenCodeOffline(error) {
  app.opencode = null;
  const message = error?.message || "请求失败";
  const badge = $("opencode-state");
  badge.dataset.level = "error";
  badge.textContent = OPENCODE_STATE_TEXT.offline;
  setSideStatus("opencode", "offline", OPENCODE_STATE_TEXT.offline);
  $("opencode-summary").textContent = `读不到本地服务：${message}。`;
  ["version", "endpoint", "sse", "ledger-age"].forEach((key) => {
    $(`opencode-${key}`).textContent = "--";
  });
  ["sessions", "prompts", "steps", "cost", "tokens", "hit"].forEach((key) => {
    $(`opencode-${key}`).textContent = "--";
  });
  ["sessions-sub", "prompts-sub", "steps-sub", "cost-sub", "tokens-sub", "hit-sub"].forEach((key) => {
    $(`opencode-${key}`).textContent = "--";
  });
  renderOpenCodeTurn([]);
  renderOpenCodeActivity([]);
  renderOpenCodeSessions([]);
  $("opencode-note").textContent = "后端不可达时 OpenCode 指标也不可读；服务恢复后会自动继续。";
}

function startServiceLoop() {
  if (app.serviceStarted) {
    return;
  }
  app.serviceStarted = true;
  scheduleServicePoll(250);
}

function scheduleServicePoll(delay) {
  if (app.servicePollHandle) {
    window.clearTimeout(app.servicePollHandle);
  }
  app.servicePollHandle = window.setTimeout(pollService, Math.max(0, delay));
}

function serviceDelay() {
  return document.hidden ? SERVICE_POLL_HIDDEN_MS : SERVICE_POLL_VISIBLE_MS;
}

function pollService() {
  if (app.serviceRestarting) {
    // The restart helper owns the next minute; polling the old instance only produces
    // a flash of "unreachable" between the stop and the new process binding.
    scheduleServicePoll(2000);
    return;
  }
  if (app.serviceInFlight) {
    scheduleServicePoll(serviceDelay());
    return;
  }
  app.serviceInFlight = refreshServiceStatus(true).finally(() => {
    app.serviceInFlight = null;
  });
  scheduleServicePoll(serviceDelay());
}

async function refreshServiceStatus(silent = false) {
  if (app.serviceRestarting) {
    return;
  }
  try {
    const status = await api("/api/backend");
    renderService(status);
  } catch (error) {
    renderServiceOffline(error);
    if (!silent) {
      showToast(error.message, "error");
    }
  }
}

function setServiceBadge(level, text) {
  const badge = $("service-state");
  badge.dataset.level = level;
  badge.textContent = text;
}

function formatUptime(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "--";
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  if (days) return `${days} 天 ${hours % 24} 小时`;
  if (hours) return `${hours} 小时 ${minutes % 60} 分`;
  if (minutes) return `${minutes} 分 ${seconds % 60} 秒`;
  return `${seconds} 秒`;
}

function formatAgeMs(ms) {
  const value = Number(ms);
  if (!Number.isFinite(value) || value < 0) {
    return "--";
  }
  const seconds = Math.round(value / 1000);
  if (seconds < 60) return `${seconds} 秒`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分钟`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} 小时`;
  return `${Math.floor(seconds / 86400)} 天`;
}

function renderService(status) {
  app.service = status;
  const health = status.health || {};
  const level = String(health.state || "ok");
  setServiceBadge(level, SERVICE_STATE_TEXT[level] || "未知");
  const firstIssue = (health.checks || []).find(
    (check) => check.level === "warn" || check.level === "error"
  );
  $("service-summary").textContent = firstIssue
    ? `${firstIssue.title}：${firstIssue.detail}`
    : `服务运行正常 · 已运行 ${formatUptime(status.uptime_seconds)} · 上游与插件都没有待处理项。`;

  const refresh = status.refresh || {};
  const mod = status.mod || {};
  const carrier = status.carrier || {};
  $("service-backend").textContent =
    `PID ${status.pid ?? "--"} · ${status.mode === "demo" ? "演示" : "真实"} · ` +
    formatUptime(status.uptime_seconds);
  const upstreamAge = refresh.age_ms == null ? "" : ` · ${formatAgeMs(refresh.age_ms)}前`;
  $("service-upstream").textContent =
    `${FRESH_LABELS[refresh.state] || refresh.state || "--"}${upstreamAge}`;
  const native = mod.native === true;
  const pluginVersion = native ? (mod.mod_version || mod.widget_version) : mod.widget_version;
  $("service-plugin").textContent = mod.installed
    ? `v${pluginVersion || "?"}${mod.reason === "drift" ? " · 待更新" : ""}`
    : mod.ok === false
      ? "目录冲突"
      : "未安装";
  $("service-plugin").title = mod.path || "";
  $("service-carrier").textContent = carrier.present
    ? carrier.fresh && carrier.alive && carrier.push
      ? `心跳 ${carrier.age_seconds ?? "?"} 秒`
      : `沉默 ${carrier.age_seconds ?? "?"} 秒`
    : "无";

  renderHealth(health.checks || []);
  $("backend-log").textContent = (status.log_tail || []).join("\n") || "（暂无日志）";
  renderServiceNote(status);
  updateServiceButtons();
}

function renderServiceOffline(error) {
  app.service = null;
  const message = error?.message || "请求失败";
  setServiceBadge("offline", SERVICE_STATE_TEXT.offline);
  $("service-summary").textContent =
    `读不到后端：${message}。如果是刚重启，几秒后会自动恢复。`;
  ["service-backend", "service-upstream", "service-plugin", "service-carrier"].forEach((id) => {
    $(id).textContent = "--";
  });
  renderHealth([
    { id: "backend", level: "error", title: "后端服务", detail: message },
  ]);
  $("service-note").textContent =
    "后端不可达时安装、卸载和重启都不可用；请重新双击 CommandCodeQuota.exe。";
  $("backend-log").textContent = "（读不到日志）";
  updateServiceButtons();
}

function renderHealth(checks) {
  const list = $("health-list");
  if (!checks.length) {
    list.replaceChildren();
    return;
  }
  list.replaceChildren(
    ...checks.map((check) => {
      const item = document.createElement("li");
      item.className = "health-item";
      item.dataset.level = String(check.level || "info");
      const dot = document.createElement("span");
      dot.className = "health-dot";
      const copy = document.createElement("div");
      copy.className = "health-copy";
      const title = document.createElement("strong");
      title.textContent = check.title || check.id || "";
      const detail = document.createElement("span");
      detail.textContent = check.detail || "";
      copy.append(title, detail);
      item.append(dot, copy);
      const action = checkAction(check.action);
      if (action) {
        item.append(action);
      }
      return item;
    })
  );
}

function checkAction(name) {
  switch (name) {
    case "connect":
      return makeHealthAction("连接账户", openCredentialSettings);
    case "install":
      return makeHealthAction("安装插件", () => modAction("install"));
    case "reload":
      return makeHealthAction("重载插件", () => modAction("install"));
    case "restart":
      return makeHealthAction("重启后端", restartBackend);
    default:
      return null;
  }
}

function makeHealthAction(label, handler) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "alert-action";
  button.textContent = label;
  button.addEventListener("click", handler);
  return button;
}

function renderServiceNote(status) {
  const mod = status.mod || {};
  const restart = (status.controls || {}).restart || {};
  let note = mod.installed
    ? "「重载插件」只重写磁盘上的插件文件，不热替换已经加载旧版 mod 的对话；请重启宿主，或在每个已打开的对话里执行 /mods reload ccq-gauge。卸载只删除磁盘文件，已挂载的读数条随宿主重启或重载消失。"
    : "安装后重启宿主，或在已打开的对话里执行 /mods reload ccq-gauge；之后打开对话即显示读数条，不需要调试端口。";
  if (mod.installed && mod.reason === "drift") {
    note = "已安装的插件与源码不一致；点「重载插件」后重启宿主，或在每个已打开的对话里执行 /mods reload ccq-gauge，才会换新读数条。";
  }
  if (!restart.supported && restart.reason && status.mode !== "demo") {
    note += ` 重启不可用：${restart.reason}。`;
  }
  $("service-note").textContent = note;
}

function updateServiceButtons() {
  const busy = app.serviceBusy || app.serviceRestarting;
  const status = app.service;
  const online = Boolean(status);
  const controls = (status && status.controls) || {};
  const mod = (status && status.mod) || {};
  $("service-refresh").disabled = busy;
  $("mod-install").disabled = busy || !online;
  $("mod-uninstall").disabled = busy || !online || !(controls.uninstall || {}).supported;
  $("backend-restart").disabled = busy || !online || !(controls.restart || {}).supported;
  $("quit-button").disabled = busy || !online;
  if (!busy) {
    $("mod-install").textContent = mod.installed ? "重载插件" : "安装插件";
  }
  $("backend-restart").title = !online
    ? "后端不可达"
    : (controls.restart || {}).supported
      ? "重启本地后端"
      : (controls.restart || {}).reason || "当前实例不支持从面板重启";
}

async function modAction(action) {
  if (app.serviceBusy || app.serviceRestarting || !app.service) {
    return;
  }
  if (action === "uninstall") {
    const confirmed = window.confirm(
      "卸载原生插件？\n\n" +
        "只会删除 ~/.commandcode/mods/ccq-gauge/ 里本插件写入的文件，不会动你自己的其他 mod。\n" +
        "宿主里已经加载的读数条会在宿主重启、重载或新建对话后消失。"
    );
    if (!confirmed) {
      return;
    }
  }
  app.serviceBusy = true;
  updateServiceButtons();
  const button = action === "install" ? $("mod-install") : $("mod-uninstall");
  const original = button.textContent;
  button.textContent = "处理中…";
  try {
    const result = await api(`/api/mod/${action}`, {
      method: "POST",
      body: JSON.stringify({ confirm: true }),
    });
    if (action === "install") {
      const verb = result.action === "updated" ? "重载" : "安装";
      const version = result.mod_version || result.widget_version || "?";
      showToast(`插件已${verb}到 v${version}；重启宿主，或在已打开的对话里执行 /mods reload ccq-gauge 后生效。`);
    } else if (result.reason === "not-installed") {
      showToast("磁盘上没有本插件，无需卸载。");
    } else {
      showToast("插件已从磁盘删除；已挂载的读数条会随宿主重启或新建对话消失。");
    }
    if (result.status) {
      renderService(result.status);
    } else {
      await refreshServiceStatus(true);
    }
  } catch (error) {
    showToast(error.message, "error");
    await refreshServiceStatus(true);
  } finally {
    app.serviceBusy = false;
    button.textContent = original;
    updateServiceButtons();
  }
}

async function restartBackend() {
  if (app.serviceBusy || app.serviceRestarting || !app.service) {
    return;
  }
  const confirmed = window.confirm(
    "重启本地后端？\n\n" +
      "页面会短暂失去刷新，后端回来后自动重新加载；正在进行的请求会被中断。\n" +
      "重启走 open-panel.ps1 -Restart：先等旧进程退出，再起一份无窗口的新实例。"
  );
  if (!confirmed) {
    return;
  }
  app.serviceBusy = true;
  app.serviceRestarting = true;
  updateServiceButtons();
  setServiceBadge("info", "重启中");
  $("service-summary").textContent = "正在等新实例接管端口…";
  try {
    await api("/api/backend/restart", {
      method: "POST",
      body: JSON.stringify({ confirm: true }),
    });
    showToast("后端正在重启，等待它回来…");
    await waitForRestart();
  } catch (error) {
    app.serviceBusy = false;
    app.serviceRestarting = false;
    updateServiceButtons();
    showToast(error.message, "error");
    await refreshServiceStatus(true);
  }
}

async function waitForRestart() {
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    await new Promise((resolve) => window.setTimeout(resolve, 2000));
    try {
      await api("/api/backend");
      showToast("后端已重启，正在重新加载页面…");
      window.setTimeout(() => window.location.reload(), 600);
      return;
    } catch {
      // Not back yet: the helper is still waiting for the old PID to disappear.
    }
  }
  app.serviceBusy = false;
  app.serviceRestarting = false;
  updateServiceButtons();
  showToast(
    "后端在 45 秒内没有回来；请双击 CommandCodeQuota.exe，或查看数据目录里的 restart.log。",
    "error"
  );
  scheduleServicePoll(5000);
}

function togglePassword(inputId, buttonId) {
  const input = $(inputId);
  const showing = input.type === "text";
  input.type = showing ? "password" : "text";
  $(buttonId).textContent = showing ? "显示" : "隐藏";
}

async function openOfficialUsage() {
  try {
    const result = await api("/api/open-usage", { method: "POST", body: "{}" });
    if (result.url) {
      window.open(result.url, "_blank", "noopener");
    }
  } catch (error) {
    showToast(error.message, "error");
  }
}

async function quitApp() {
  if (!window.confirm("退出 Command Code Quota 和本地服务？")) {
    return;
  }
  try {
    await api("/api/quit", { method: "POST", body: "{}" });
  } catch {
    // The server may close before the response is fully read.
  }
  window.setTimeout(() => window.close(), 200);
}

const SIDE_DOT_STATE = {
  live: "ok",
  refreshing: "busy",
  loading: "busy",
  stale: "warn",
  empty: "idle",
  error: "err",
  offline: "err",
  unconfigured: "err",
  running: "ok",
  stopped: "warn",
  "no-auth": "warn",
  disabled: "idle",
  ok: "ok",
  busy: "busy",
  warn: "warn",
  err: "err",
  idle: "idle",
};

function setSideStatus(prefix, state, label) {
  const dot = $(`${prefix}-dot`);
  if (dot) {
    const next = SIDE_DOT_STATE[state] || "idle";
    if (dot.dataset.state !== next) {
      dot.dataset.state = next;
    }
  }
  const hint = $(`${prefix}-side-hint`);
  if (hint && hint.textContent !== label) {
    hint.textContent = label;
  }
}

function setLiveState(state, label) {
  const chip = $("live-chip");
  chip.dataset.state = state;
  $("live-label").textContent = label;
  setSideStatus("cc", state, label);
}

function setButtonLoading(button, loading) {
  button.disabled = loading;
  button.classList.toggle("loading", loading);
}

function showToast(message, level = "success") {
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.dataset.level = level;
  toast.textContent = message;
  $("toast-stack").append(toast);
  window.setTimeout(() => {
    toast.style.opacity = "0";
    toast.style.transform = "translateY(6px)";
    window.setTimeout(() => toast.remove(), 180);
  }, level === "error" ? 5200 : 3000);
}

function themeMedia() {
  try {
    return window.matchMedia("(prefers-color-scheme: dark)");
  } catch (error) {
    return null;
  }
}

const THEME_LABELS = { system: "跟随系统", light: "浅色", dark: "深色" };

function currentThemeMode() {
  const mode = document.documentElement.dataset.themeMode;
  return mode === "light" || mode === "dark" ? mode : "system";
}

function updateThemeMeta(dark) {
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    meta.setAttribute("content", dark ? "#14121a" : "#7c5cf6");
  }
}

function renderThemeControls(mode) {
  document.querySelectorAll("#theme-segment button").forEach((button) => {
    const active = button.dataset.themeMode === mode;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
  const button = $("theme-button");
  if (button) {
    button.title = `主题：${THEME_LABELS[mode] || THEME_LABELS.system}（点击切换明暗）`;
    button.setAttribute("aria-label", button.title);
  }
}

function applyThemeMode(mode, { persist = true } = {}) {
  const next = mode === "light" || mode === "dark" ? mode : "system";
  const media = themeMedia();
  const dark = next === "dark" || (next === "system" && Boolean(media && media.matches));
  const root = document.documentElement;
  root.dataset.theme = dark ? "dark" : "light";
  root.dataset.themeMode = next;
  root.style.colorScheme = dark ? "dark" : "light";
  updateThemeMeta(dark);
  renderThemeControls(next);
  if (persist) {
    // The service persists it so the panel can pick the same theme before create_window.
    updateSetting("theme_mode", next);
  }
}

function setThemeMode(mode) {
  applyThemeMode(mode);
}

function bindTheme() {
  const media = themeMedia();
  if (media && media.addEventListener) {
    media.addEventListener("change", () => {
      // A manual choice stays put; only "跟随系统" follows Windows.
      if (currentThemeMode() === "system") {
        applyThemeMode("system", { persist: false });
      }
    });
  }
  renderThemeControls(currentThemeMode());
  updateThemeMeta(document.documentElement.dataset.theme === "dark");
}

function toggleTheme() {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyThemeMode(next);
}

function numberOrNull(value) {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function formatCredits(value) {
  const number = numberOrNull(value);
  if (number === null) {
    return "--";
  }
  if (Math.abs(number) >= 1000) {
    return number.toLocaleString("zh-CN", { maximumFractionDigits: 1 });
  }
  if (Math.abs(number) >= 10) {
    return number.toFixed(1).replace(/\.0$/, "");
  }
  return number.toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
}

function activeCurrency() {
  return String(app.state?.settings?.currency || "USD").toUpperCase() === "CNY"
    ? "CNY"
    : "USD";
}

function usdToCnyRate() {
  const rate = Number(app.state?.settings?.usd_to_cny);
  return Number.isFinite(rate) && rate > 0 ? rate : 7.2;
}

function formatAmount(number) {
  return Math.abs(number) >= 1 ? number.toFixed(2) : number.toFixed(4);
}

function formatMoney(value) {
  const number = numberOrNull(value);
  if (number === null) {
    return "--";
  }
  if (activeCurrency() === "CNY") {
    return `¥${formatAmount(number * usdToCnyRate())}`;
  }
  return `$${formatAmount(number)}`;
}

function formatInteger(value) {
  const number = numberOrNull(value) || 0;
  return Math.round(number).toLocaleString("zh-CN");
}

function formatCompact(value) {
  const number = numberOrNull(value) || 0;
  const abs = Math.abs(number);
  if (abs >= 1_000_000_000) {
    return `${(number / 1_000_000_000).toFixed(2)}B`;
  }
  if (abs >= 1_000_000) {
    return `${(number / 1_000_000).toFixed(2)}M`;
  }
  if (abs >= 1_000) {
    return `${(number / 1_000).toFixed(1)}K`;
  }
  return String(Math.round(number));
}

function formatDonutTotal(value, dim) {
  if (dim === "cost") {
    return formatMoney(value);
  }
  return formatCompact(value);
}

function formatModelValue(value, dim) {
  if (dim === "cost") {
    return formatMoney(value);
  }
  if (dim === "requests") {
    return `${formatInteger(value)} 次`;
  }
  return formatCompact(value);
}

function formatAxisValue(value, metric) {
  if (metric === "cost") {
    return formatMoney(value);
  }
  return formatCompact(value);
}

function formatDuration(ms) {
  const number = numberOrNull(ms) || 0;
  if (number <= 0) {
    return "--";
  }
  if (number < 1000) {
    return `${Math.round(number)}ms`;
  }
  if (number < 60_000) {
    return `${(number / 1000).toFixed(1)}s`;
  }
  return `${Math.floor(number / 60_000)}m${Math.round((number % 60_000) / 1000)}s`;
}

function formatDateTime(value) {
  const date = new Date(Number(value));
  if (Number.isNaN(date.getTime())) {
    return "--";
  }
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function formatDate(value) {
  const date = new Date(Number(value));
  if (Number.isNaN(date.getTime())) {
    return "--";
  }
  return date.toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
}

function countdownText(timestamp) {
  const diff = Number(timestamp) - nowMs();
  if (!Number.isFinite(diff) || diff <= 0) {
    return "等待重置";
  }
  const totalSeconds = Math.max(1, Math.floor(diff / 1000));
  if (totalSeconds < 60) {
    return `${totalSeconds} 秒后重置`;
  }
  const totalMinutes = Math.floor(totalSeconds / 60);
  const days = Math.floor(totalMinutes / 1440);
  const hours = Math.floor((totalMinutes % 1440) / 60);
  const minutes = totalMinutes % 60;
  if (days > 0) {
    return `${days}天 ${hours}小时后重置`;
  }
  if (hours > 0) {
    return `${hours}小时 ${minutes}分后重置`;
  }
  return `${minutes}分 ${totalSeconds % 60}秒后重置`;
}

function statusText(status) {
  const normalized = String(status || "").toLowerCase();
  const labels = {
    active: "有效",
    trialing: "试用中",
    past_due: "已逾期",
    canceled: "已取消",
    cancelled: "已取消",
    incomplete: "不完整",
  };
  return labels[normalized] || status || "--";
}

function svgNode(tag, attributes = {}) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attributes)) {
    node.setAttribute(key, String(value));
  }
  return node;
}

// app.js is the last element in <body>, so the sidebar and both pages exist here:
// syncing the saved tab now keeps the first frame from showing the wrong page.
if (document.body) {
  setPage(savedPage(), { kick: false });
}
document.addEventListener("DOMContentLoaded", init);
