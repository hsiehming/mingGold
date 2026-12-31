/* MingGold dashboard — vanilla JS + Apache ECharts */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const numberFormat2 = new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  const numberFormat0 = new Intl.NumberFormat("zh-CN", {
    maximumFractionDigits: 0,
  });

  const COLORS = {
    up: "#ff6262",
    down: "#2fd0a2",
    gold: "#e6b45c",
    goldBright: "#f8d590",
    silver: "#dce6f2",
    blue: "#69a8ff",
    violet: "#b391ff",
    text: "#c3ccd8",
    muted: "#6f7b8c",
    grid: "rgba(255,255,255,.055)",
    axis: "rgba(255,255,255,.1)",
    forecastBand: "rgba(230,180,92,.105)",
  };

  const RANGE_BARS = { "1M": 24, "3M": 66, "6M": 132, "1Y": 252, "3Y": 756, ALL: Infinity };
  const SOURCE_LABEL = {
    sina: "SINA · 实时",
    "gold-api": "GOLD-API",
    eastmoney: "EASTMONEY",
    cache: "本地缓存",
  };
  const NEWS_SOURCE_LABEL = {
    sina: "新浪财经",
    sina_live: "新浪财经",
    eastmoney_search: "东方财富",
    eastmoney_live: "东财快讯",
  };

  const VIEW_TITLES = {
    dashboard: "行情终端",
    news: "金市情报",
    trace: "预测追溯",
    simulation: "模拟交易",
    algorithm: "算法中心",
    ai: "AI 智囊",
    logs: "运行日志",
  };

  const LOG_TAB_LABELS = { operations: "使用日志", errors: "错误记录" };
  const LOG_CATEGORIES = {
    operations: ["启动", "行情", "资讯", "研判", "维护", "模拟", "AI", "配置", "系统"],
    errors: ["网络", "数据库", "AI", "算法", "数据", "前端", "系统"],
  };
  const LOG_TRIGGER_LABELS = { auto: "自动", manual: "手动", startup: "启动" };
  const LOG_OPERATION_STATUS_LABELS = { success: "成功", failed: "失败", skipped: "跳过" };
  const LOG_ERROR_STATUS_LABELS = { open: "未处理", fixed: "已修复", ignored: "已忽略" };
  const LOG_LEVEL_LABELS = { warning: "警告", error: "错误", critical: "严重" };
  const LOG_OPERATION_STATUS_OPTIONS = [
    ["all", "全部结果"],
    ["success", "成功"],
    ["failed", "失败"],
    ["skipped", "跳过"],
  ];
  const LOG_ERROR_STATUS_OPTIONS = [
    ["all", "全部状态"],
    ["open", "未处理"],
    ["fixed", "已修复"],
    ["ignored", "已忽略"],
  ];
  const LOG_LEVEL_OPTIONS = [
    ["all", "全部级别"],
    ["warning", "警告"],
    ["error", "错误"],
    ["critical", "严重"],
  ];

  const state = {
    view: "dashboard",
    data: null,
    chart: null,
    range: "3M",
    mode: "line",
    showMA: true,
    showBoll: true,
    newsFilter: "all",
    newsData: null,
    newsPage: 1,
    newsPages: 1,
    newsLoading: false,
    loading: false,
    refreshing: false,
    lastError: "",
    lastServiceError: "",
    nextSyncAt: null,
    serverOffset: 0,
    loadedOnce: false,
    retryTimer: 0,
    algorithm: null,
    algorithmLoading: false,
    algorithmDirty: false,
    traceType: "all",
    selectedTraceRun: null,
    traceRuns: [],
    traceTotal: 0,
    tracePage: 1,
    tracePages: 1,
    traceInitialized: false,
    traceLoading: false,
    simUsers: [],
    simUsersPage: 1,
    simUsersPages: 1,
    simUsersTotal: 0,
    simSelectedUserId: null,
    simDetail: null,
    simTradePage: 1,
    simLoading: false,
    simUsersLoading: false,
    simDetailLoading: false,
    simChart: null,
    simLastMarket: null,
    aiSettings: null,
    aiConfigured: false,
    aiConversationId: null,
    aiMessages: [],
    aiConversations: [],
    aiConversationPage: 1,
    aiConversationPages: 1,
    aiConversationTotal: 0,
    aiSending: false,
    aiConversationLoading: false,
    aiInitialized: false,
    logTab: "operations",
    logFilters: {
      operations: { days: "7", category: "all", status: "all", level: "all", keyword: "" },
      errors: { days: "30", category: "all", status: "all", level: "all", keyword: "" },
    },
    logPager: {
      operations: { page: 1, pages: 1, total: 0 },
      errors: { page: 1, pages: 1, total: 0 },
    },
    logItems: [],
    logSummary: null,
    logInitialized: false,
    logSelectedError: null,
    logErrorDetail: null,
  };

  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ---------------------------------------------------------------- helpers
  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function num(value, fallback = 0) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  }

  function maybeNum(value) {
    if (value === null || value === undefined || value === "") return null;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }

  function fmt(value, digits = 2) {
    const parsed = maybeNum(value);
    if (parsed === null) return "--";
    return digits === 0 ? numberFormat0.format(parsed) : parsed.toFixed(digits);
  }

  function fmtSigned(value, digits = 1) {
    const parsed = maybeNum(value);
    if (parsed === null) return "--";
    return `${parsed > 0 ? "+" : ""}${parsed.toFixed(digits)}`;
  }

  function fmtCompact(value) {
    const parsed = maybeNum(value);
    if (parsed === null) return "--";
    if (Math.abs(parsed) >= 100000000) return `${(parsed / 100000000).toFixed(1)}亿`;
    if (Math.abs(parsed) >= 10000) return `${(parsed / 10000).toFixed(1)}万`;
    if (Math.abs(parsed) >= 1000) return numberFormat0.format(parsed);
    return parsed.toFixed(0);
  }

  function parseDate(value) {
    if (!value) return null;
    if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value;
    const text = String(value).trim();
    let parsed = new Date(text.replace(" ", "T"));
    if (Number.isNaN(parsed.getTime())) parsed = new Date(text.replace(/-/g, "/"));
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }

  function formatHM(value) {
    const date = parseDate(value);
    if (!date) return "--";
    return date.toLocaleTimeString("zh-CN", { hour12: false, hour: "2-digit", minute: "2-digit" });
  }

  function formatMD(value) {
    const date = parseDate(value);
    if (!date) return "--";
    return `${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
  }

  function formatDateTime(value) {
    const date = parseDate(value);
    if (!date) return "--";
    return `${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")} ${formatHM(date)}`;
  }

  function formatDate(value) {
    const date = parseDate(value);
    if (!date) return "--";
    return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
  }

  function formatFullTime(value) {
    const date = parseDate(value);
    if (!date) return "--";
    const pad = (number) => String(number).padStart(2, "0");
    return `${formatDate(date)} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  }

  function toneFromScore(value) {
    const score = num(value);
    if (score > 5) return "positive";
    if (score < -5) return "negative";
    return "neutral";
  }

  function applyTone(element, tone) {
    if (!element) return;
    element.classList.remove("is-positive", "is-negative", "is-neutral");
    if (tone) element.classList.add(`is-${tone}`);
  }

  function setText(id, value) {
    const element = $(id);
    if (element) element.textContent = value === null || value === undefined ? "--" : String(value);
  }

  function setClass(element, className, active) {
    if (element) element.classList.toggle(className, Boolean(active));
  }

  function createElement(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function safeHttpUrl(value) {
    if (!value) return "";
    try {
      const parsed = new URL(String(value), window.location.origin);
      return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : "";
    } catch (_error) {
      return "";
    }
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  function scheduleReload(delay) {
    if (state.retryTimer) return;
    state.retryTimer = window.setTimeout(() => {
      state.retryTimer = 0;
      loadDashboard(false);
    }, delay);
  }

  function debounce(fn, wait) {
    let timer = 0;
    return function debounced(...args) {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => fn.apply(this, args), wait);
    };
  }

  // ------------------------------------------------------------------ toast
  function toast(message, type = "info", duration = 4200) {
    const stack = $("toastStack");
    if (!stack) return;
    const node = createElement("div", `toast${type !== "info" ? ` is-${type}` : ""}`, message);
    stack.appendChild(node);
    while (stack.children.length > 4) stack.firstElementChild.remove();
    window.setTimeout(() => {
      node.classList.add("is-leaving");
      window.setTimeout(() => node.remove(), 230);
    }, duration);
  }

  // ------------------------------------------------------------------ clock
  function updateClock() {
    const formatter = new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Shanghai",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
    setText("clockTime", formatter.format(new Date()));
  }

  function updateCountdown() {
    if (!state.nextSyncAt) {
      setText("nextSync", "--:--");
      return;
    }
    const diff = Math.max(0, state.nextSyncAt.getTime() - (Date.now() + state.serverOffset));
    if (diff <= 1000) {
      setText("nextSync", "即将采集");
      return;
    }
    const totalSeconds = Math.floor(diff / 1000);
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = totalSeconds % 60;
    const text = hours > 0
      ? `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
      : `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
    setText("nextSync", text);
  }

  // ------------------------------------------------------------------- init
  function init() {
    installClientErrorReporting();
    updateClock();
    window.setInterval(updateClock, 1000);
    window.setInterval(updateCountdown, 1000);
    bindEvents();
    initChart();
    const initialView = VIEW_TITLES[location.hash.replace("#", "")]
      ? location.hash.replace("#", "")
      : "dashboard";
    switchView(initialView, false, true);
    loadDashboard(true);
    window.setInterval(() => {
      if (document.hidden || state.refreshing) return;
      if (state.view === "dashboard") loadDashboard(false);
      if (state.view === "news") loadNewsPage(state.newsPage, state.newsFilter, false);
      if (state.view === "trace" || state.view === "algorithm") loadAlgorithm();
      if (state.view === "simulation") refreshSimulationView(false);
      if (state.view === "logs") loadLogs();
    }, 60000);
  }

  function switchView(view, updateHash = true, refresh = true) {
    if (!VIEW_TITLES[view]) view = "dashboard";
    state.view = view;
    document.querySelectorAll("[data-view-panel]").forEach((panel) => {
      const active = panel.dataset.viewPanel === view;
      panel.hidden = !active;
      panel.classList.toggle("is-active", active);
    });
    document.querySelectorAll(".topnav__link").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.view === view);
      if (button.dataset.view === view) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    });
    document.title = `${VIEW_TITLES[view]} · 明金 MingGold`;
    if (updateHash && location.hash !== `#${view}`) {
      history.replaceState(null, "", `#${view}`);
    }
    if (refresh) {
      if (view === "dashboard") {
        loadDashboard(false);
      } else if (view === "news") {
        loadNewsPage(state.newsPage, state.newsFilter, false);
      } else if (view === "trace") {
        loadAlgorithm();
      } else if (view === "algorithm") {
        loadAlgorithm();
      } else if (view === "simulation") {
        refreshSimulationView(true);
      } else if (view === "ai") {
        loadAIPage();
      } else if (view === "logs") {
        if (!state.logInitialized) selectLogTab(state.logTab, false);
        loadLogs();
      }
    }
    if (updateHash) window.scrollTo({ top: 0, behavior: "auto" });
    window.requestAnimationFrame(() => {
      if (view === "dashboard") {
        state.chart?.resize();
        if (state.data?.chart?.dates?.length) renderChart();
      }
      if (view === "simulation") {
        state.simChart?.resize();
      }
    });
  }

  function bindEvents() {
    $("refreshBtn")?.addEventListener("click", triggerRefresh);

    document.querySelectorAll(".topnav__link[data-view]").forEach((button) => {
      button.addEventListener("click", () => switchView(button.dataset.view));
    });
    window.addEventListener("hashchange", () => {
      const hashView = location.hash.replace("#", "");
      if (VIEW_TITLES[hashView] && hashView !== state.view) switchView(hashView, false, true);
    });

    $("rangeTabs")?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-range]");
      if (!button) return;
      state.range = button.dataset.range;
      $("rangeTabs").querySelectorAll("button").forEach((item) => {
        item.classList.toggle("is-active", item === button);
      });
      renderChart();
    });

    $("modeTabs")?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-mode]");
      if (!button) return;
      state.mode = button.dataset.mode;
      $("modeTabs").querySelectorAll("button").forEach((item) => {
        item.classList.toggle("is-active", item === button);
      });
      renderChart();
    });

    document.querySelectorAll(".chip-toggle[data-overlay]").forEach((button) => {
      button.addEventListener("click", () => {
        const overlay = button.dataset.overlay;
        if (overlay === "ma") state.showMA = !state.showMA;
        if (overlay === "boll") state.showBoll = !state.showBoll;
        button.classList.toggle("is-active", overlay === "ma" ? state.showMA : state.showBoll);
        renderChart();
      });
    });

    $("newsFilters")?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-filter]");
      if (!button) return;
      state.newsFilter = button.dataset.filter;
      $("newsFilters").querySelectorAll("button").forEach((item) => {
        item.classList.toggle("is-active", item === button);
      });
      loadNewsPage(1, state.newsFilter);
    });

    $("traceTypeTabs")?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-trace-type]");
      if (!button) return;
      state.traceType = button.dataset.traceType;
      $("traceTypeTabs").querySelectorAll("button").forEach((item) => {
        item.classList.toggle("is-active", item === button);
      });
      closeTraceDetail();
      loadTracePage(1);
    });

    $("traceRows")?.addEventListener("click", (event) => {
      const row = event.target.closest("tr[data-run-id]");
      if (!row) return;
      loadTraceDetail(Number(row.dataset.runId));
    });

    $("traceDetailClose")?.addEventListener("click", closeTraceDetail);
    $("algoSaveBtn")?.addEventListener("click", saveAlgorithmParams);
    $("simCreateForm")?.addEventListener("submit", createSimulationUser);
    $("simUserList")?.addEventListener("click", handleSimUserClick);
    $("simRunBtn")?.addEventListener("click", runSimulationUser);
    $("simCloseBtn")?.addEventListener("click", closeSimulationUser);
    $("aiSettingsForm")?.addEventListener("submit", saveAISettings);
    $("aiTestBtn")?.addEventListener("click", testAIConnection);
    $("aiAuthMode")?.addEventListener("change", handleAIAuthModeChange);
    $("aiChatForm")?.addEventListener("submit", sendAIMessage);
    $("aiInput")?.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        $("aiChatForm")?.requestSubmit();
      }
    });
    $("aiNewChatBtn")?.addEventListener("click", startNewAIChat);
    $("aiDeleteChatBtn")?.addEventListener("click", deleteAIConversation);
    $("aiConversationList")?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-conversation-id]");
      if (!button) return;
      openAIConversation(Number(button.dataset.conversationId));
    });
    $("aiMessages")?.addEventListener("click", (event) => {
      const prompt = event.target.closest("button[data-ai-prompt]");
      if (prompt) {
        const input = $("aiInput");
        if (input) {
          input.value = prompt.dataset.aiPrompt || "";
          input.focus();
        }
        return;
      }
      const apply = event.target.closest("button[data-ai-apply]");
      if (apply) {
        applyAISuggestion(Number(apply.dataset.aiApply));
        return;
      }
      const dismiss = event.target.closest("button[data-ai-dismiss]");
      if (dismiss) dismissAISuggestion(Number(dismiss.dataset.aiDismiss));
    });

    $("logTabs")?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-log-tab]");
      if (!button || button.dataset.logTab === state.logTab) return;
      selectLogTab(button.dataset.logTab);
    });
    for (const [id, key] of [
      ["logDays", "days"],
      ["logCategory", "category"],
      ["logLevel", "level"],
      ["logStatus", "status"],
    ]) {
      $(id)?.addEventListener("change", () => {
        const select = $(id);
        if (!select) return;
        state.logFilters[state.logTab][key] = select.value;
        loadLogList(1);
      });
    }
    $("logKeyword")?.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      applyLogKeyword();
    });
    $("logApplyBtn")?.addEventListener("click", applyLogKeyword);
    $("logRefreshBtn")?.addEventListener("click", () => loadLogs());
    $("logRows")?.addEventListener("click", (event) => {
      const row = event.target.closest("tr[data-error-id]");
      if (!row) return;
      loadLogErrorDetail(Number(row.dataset.errorId));
    });
    $("logDetailClose")?.addEventListener("click", closeLogDetail);
    $("logErrorDetail")?.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-error-status]");
      if (button) updateLogErrorStatus(button.dataset.errorStatus);
    });
    $("logNoteSaveBtn")?.addEventListener("click", () => {
      updateLogErrorStatus(state.logErrorDetail?.status || "open");
    });
    document.querySelectorAll("[data-log-export]").forEach((button) => {
      button.addEventListener("click", () => exportLogs(button.dataset.logExport));
    });
  }

  // ------------------------------------------------------------------ fetch
  async function loadDashboard(initial) {
    if (state.loading) return;
    state.loading = true;
    try {
      const response = await fetch("/api/overview", { cache: "no-store" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || `HTTP ${response.status}`);
      const data = body.data;
      state.data = data;
      state.loadedOnce = true;
      state.lastError = "";
      const serverTime = parseDate(data.server_time);
      const nextSync = parseDate(data.status?.next_price_sync);
      state.nextSyncAt = nextSync;
      state.serverOffset = serverTime ? Date.now() - serverTime.getTime() : 0;
      renderAll();
      hideChartLoading();
      if (!data.chart?.dates?.length) {
        // 首次启动时后台还在回填历史，使用短轮询尽快展示
        scheduleReload(4000);
      }
      if (data.status?.last_error && data.status.last_error !== state.lastServiceError) {
        state.lastServiceError = data.status.last_error;
        toast(`采集提示：${data.status.last_error}`, "error", 6000);
      }
      if (!data.status?.last_error) state.lastServiceError = "";
    } catch (error) {
      console.error("加载看板失败", error);
      if (!state.data) {
        setText("footerStatus", "服务连接失败");
        setText("footerUpdated", "请检查 Python 服务与 MySQL");
        const loadingText = document.querySelector("#chartLoading p");
        if (loadingText) loadingText.textContent = "暂时无法连接数据服务，稍后自动重试…";
      }
      if (initial && !state.lastError) toast("无法读取本地行情服务，请确认 app.py 已启动。", "error", 6000);
      state.lastError = String(error.message || error);
      if (!state.data) scheduleReload(8000);
    } finally {
      state.loading = false;
    }
  }

  async function triggerRefresh() {
    if (state.refreshing) return;
    state.refreshing = true;
    const button = $("refreshBtn");
    button?.classList.add("is-loading");
    const label = button?.querySelector("span");
    if (label) label.textContent = "刷新中";
    try {
      const response = await fetch("/api/refresh", { method: "POST" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "刷新请求失败");
      toast(body.accepted ? "已开始抓取行情与情报，通常需要 5–15 秒。" : "已有刷新任务在执行。", "info", 3200);
      await waitForRefresh();
      await loadDashboard(false);
      state.traceInitialized = false;
      if (state.view === "news") {
        await loadNewsPage(state.newsPage, state.newsFilter, false);
      } else if (state.view === "trace" || state.view === "algorithm") {
        await loadAlgorithm();
      } else if (state.view === "simulation") {
        await refreshSimulationView(true);
      }
      if (state.data?.status?.last_error) {
        toast("刷新完成，但部分数据源暂时不可用。", "error", 4800);
      } else {
        toast("数据已更新。", "success", 2600);
      }
    } catch (error) {
      console.error(error);
      toast("刷新失败，请查看服务日志。", "error", 4800);
    } finally {
      state.refreshing = false;
      button?.classList.remove("is-loading");
      if (label) label.textContent = "刷新数据";
    }
  }

  async function waitForRefresh() {
    const started = Date.now();
    let attempts = 0;
    while (Date.now() - started < 45000) {
      await sleep(1700);
      attempts += 1;
      try {
        const response = await fetch("/api/status", { cache: "no-store" });
        const body = await response.json();
        if (!response.ok || !body.ok) continue;
        if (!body.data.refreshing && attempts >= 2) return;
        if (!body.data.refreshing && Date.now() - started > 5500) return;
      } catch (_error) {
        if (attempts >= 3) return;
      }
    }
  }

  // -------------------------------------------------------- algorithm ledger
  async function loadAlgorithm() {
    if (state.algorithmLoading) return;
    state.algorithmLoading = true;
    try {
      const response = await fetch("/api/algorithm", { cache: "no-store" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || `HTTP ${response.status}`);
      state.algorithm = body.data;
      renderAlgorithm();
      if (!state.traceInitialized) {
        state.traceInitialized = true;
        await loadTracePage(1);
      } else {
        renderTrace();
      }
    } catch (error) {
      console.error("加载算法中心失败", error);
    } finally {
      state.algorithmLoading = false;
    }
  }

  async function loadTracePage(page = 1) {
    if (state.traceLoading) return;
    state.traceLoading = true;
    const pageSize = 20;
    try {
      const params = new URLSearchParams({
        run_type: state.traceType,
        limit: String(pageSize),
        offset: String((Math.max(1, page) - 1) * pageSize),
      });
      const response = await fetch(`/api/forecast/history?${params.toString()}`, {
        cache: "no-store",
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "加载预测历史失败");
      const payload = body.data;
      state.traceRuns = Array.isArray(payload.items) ? payload.items : [];
      state.traceTotal = Number(payload.total || state.traceRuns.length);
      state.tracePages = Math.max(1, Math.ceil(state.traceTotal / pageSize));
      state.tracePage = Math.max(1, Math.min(Number(page), state.tracePages));
      renderTrace();
    } catch (error) {
      console.error(error);
      state.traceInitialized = false;
      toast(`预测追溯加载失败：${error.message}`, "error", 4800);
    } finally {
      state.traceLoading = false;
    }
  }

  function metricClass(value, goodHigh, warnHigh) {
    const number = maybeNum(value);
    if (number === null) return "";
    if (goodHigh !== null && number >= goodHigh) return "is-good";
    if (warnHigh !== null && number >= warnHigh) return "is-warn";
    return "is-bad";
  }

  function renderAlgorithm() {
    const payload = state.algorithm;
    if (!payload) return;
    const active = payload.active || {};
    const performance = payload.performance || {};
    setText("algoVersionChip", active.version ? `v${active.version}` : "--");
    setText("algoCoverage", performance.coverage_pct === null || performance.coverage_pct === undefined ? "--" : `${fmt(performance.coverage_pct, 1)}%`);
    setText("algoDirection", performance.direction_accuracy_pct === null || performance.direction_accuracy_pct === undefined ? "--" : `${fmt(performance.direction_accuracy_pct, 1)}%`);
    setText("algoMape", performance.mape_pct === null || performance.mape_pct === undefined ? "--" : `${fmt(performance.mape_pct, 2)}%`);
    setText("algoSamples", performance.n ?? "--");
    // 算法指标使用好=绿色、差=红色，与行情红涨绿跌区分
    for (const [id, good, warn] of [
      ["algoCoverage", 80, 70],
      ["algoDirection", 60, 45],
    ]) {
      const node = $(id);
      if (!node) continue;
      node.classList.remove("is-good", "is-warn", "is-bad");
      const value = id === "algoCoverage" ? maybeNum(performance.coverage_pct) : maybeNum(performance.direction_accuracy_pct);
      if (value !== null) node.classList.add(value >= good ? "is-good" : value >= warn ? "is-warn" : "is-bad");
    }
    const mapeNode = $("algoMape");
    if (mapeNode) {
      mapeNode.classList.remove("is-good", "is-warn", "is-bad", "is-positive", "is-negative", "is-neutral");
      const value = maybeNum(performance.mape_pct);
      if (value !== null) mapeNode.classList.add(value <= 2 ? "is-good" : value <= 4 ? "is-warn" : "is-bad");
    }

    const sourceLabel = { initial: "初始参数", learned: "自动学习", manual: "手工调整", portfolio: "组合复盘", ai: "AI 对话" };
    setText("algoSource", sourceLabel[active.source] || active.source || "--");
    setText("algoReason", active.change_reason || "暂无参数调整记录。");
    setText(
      "algoReasonMeta",
      active.created_at
        ? `当前 v${active.version} · ${formatDateTime(active.created_at)} · 最近学习 ${payload.last_learning_date || "尚无"}`
        : "--"
    );
    setText("algoVersionCount", payload.counts?.versions ? `${payload.counts.versions} 个版本` : "--");
    renderReasonProfile(performance);
    renderAlgorithmParams(active, payload.param_meta || []);
    renderAlgorithmVersions(payload.versions || []);
  }

  function renderReasonProfile(performance) {
    const container = $("algoReasonProfile");
    if (!container) return;
    container.replaceChildren();
    const counts = performance.reason_counts || {};
    const entries = Object.entries(counts)
      .filter(([, count]) => num(count) > 0)
      .sort((a, b) => num(b[1]) - num(a[1]));
    const total = entries.reduce((sum, [, count]) => sum + num(count), 0);
    setText("algoProfileHint", total ? `${total} 个验证点` : "暂无验证数据");
    entries.slice(0, 4).forEach(([reason, count]) => {
      const item = createElement("div", "algo-reason-item");
      const label = createElement("span", "algo-reason-item__label", reason);
      label.title = reason;
      item.appendChild(label);
      item.appendChild(
        createElement(
          "span",
          "algo-reason-item__value",
          `${num(count)} · ${total ? ((num(count) / total) * 100).toFixed(1) : "0.0"}%`
        )
      );
      const bar = createElement("div", "algo-reason-bar");
      const fill = document.createElement("i");
      fill.style.width = `${total ? (num(count) / total) * 100 : 0}%`;
      bar.appendChild(fill);
      item.appendChild(bar);
      container.appendChild(item);
    });
    if (!entries.length) container.appendChild(createElement("div", "table-empty", "暂无异常归因数据"));
  }

  function renderAlgorithmParams(active, metadata) {
    const container = $("algoParams");
    if (!container || state.algorithmDirty) return;
    container.replaceChildren();
    const params = active.params || {};
    const visible = metadata.filter((item) => item.visible);
    for (const meta of visible) {
      const key = meta.key;
      const rawValue = maybeNum(params[key]);
      if (rawValue === null) continue;
      const scale = meta.display_scale || 1;
      const unit = meta.display_unit || "";
      const digits = scale !== 1
        ? (Math.abs(rawValue * scale) >= 1 ? 2 : 4)
        : (String(meta.step).split(".")[1] || "").length;
      const row = createElement("div", "algo-param");
      const head = createElement("div", "algo-param__head");
      head.appendChild(createElement("span", "", meta.label));
      const valueNode = createElement("b", "", `${fmt(rawValue * scale, Math.max(0, digits))}${unit}`);
      head.appendChild(valueNode);
      row.appendChild(head);
      const input = document.createElement("input");
      input.type = "range";
      input.min = String(meta.min);
      input.max = String(meta.max);
      input.step = String(meta.step);
      input.value = String(rawValue);
      input.dataset.param = key;
      input.dataset.scale = String(scale);
      input.dataset.unit = unit;
      input.dataset.digits = String(Math.max(0, digits));
      input.addEventListener("input", () => {
        state.algorithmDirty = true;
        const current = Number(input.value) * scale;
        valueNode.textContent = `${fmt(current, Math.max(0, digits))}${unit}`;
        setText("algoSaveStatus", "参数已修改，保存后会生成新的算法版本。");
      });
      row.appendChild(input);
      const bounds = `${fmt(meta.min * scale, Math.max(0, digits))}${unit} – ${fmt(meta.max * scale, Math.max(0, digits))}${unit}`;
      row.appendChild(createElement("small", "", `${meta.description}（${bounds}）`));
      container.appendChild(row);
    }
  }

  function renderAlgorithmVersions(versions) {
    const container = $("algoVersionList");
    if (!container) return;
    container.replaceChildren();
    const sourceLabel = { initial: "初始参数", learned: "自动学习", manual: "手工调整", portfolio: "组合复盘", ai: "AI 对话" };
    versions.slice(0, 6).forEach((version) => {
      const item = createElement("div", "version-item");
      item.appendChild(createElement("span", "version-item__tag", `v${version.version}`));
      item.appendChild(createElement("span", "version-item__source", sourceLabel[version.source] || version.source || ""));
      item.appendChild(createElement("span", "version-item__time", formatDateTime(version.created_at)));
      item.appendChild(createElement("p", "", version.change_reason || "无变更说明"));
      container.appendChild(item);
    });
    if (!versions.length) container.appendChild(createElement("div", "table-empty", "暂无版本记录"));
  }

  async function saveAlgorithmParams() {
    if (!state.algorithm || state.refreshing) return;
    const button = $("algoSaveBtn");
    const inputs = Array.from(document.querySelectorAll("#algoParams input[data-param]"));
    if (!inputs.length) return;
    const params = {};
    inputs.forEach((input) => {
      params[input.dataset.param] = Number(input.value);
    });
    button.disabled = true;
    const original = button.textContent;
    button.textContent = "正在重算预测…";
    setText("algoSaveStatus", "正在保存参数并重算预测…");
    try {
      const response = await fetch("/api/algorithm/params", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ params }),
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "保存失败");
      state.algorithmDirty = false;
      setText(
        "algoSaveStatus",
        body.data.changed
          ? `已生成算法版本 v${body.data.active.version}，当前预测已重算。`
          : "参数没有变化，未创建新版本。"
      );
      toast(
        body.data.changed ? `算法已升级至 v${body.data.active.version}，预测已重算。` : "参数未变化。",
        "success",
        4200
      );
      state.traceInitialized = false;
      await Promise.all([loadAlgorithm(), loadDashboard(false)]);
    } catch (error) {
      console.error(error);
      setText("algoSaveStatus", `保存失败：${error.message}`);
      toast(`参数保存失败：${error.message}`, "error", 5200);
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  function traceTypeLabel(type) {
    return type === "backtest" ? "历史回测" : "实盘留档";
  }

  function renderTrace() {
    const payload = state.algorithm;
    if (!payload) return;
    const performance = payload.performance || {};
    const filtered = state.traceRuns;
    setText("traceRunCount", payload.counts?.forecast_runs ?? "--");
    setText("traceEvalCount", payload.counts?.evaluations ?? "--");
    setText("traceCoverage", performance.coverage_pct === null || performance.coverage_pct === undefined ? "--" : `${fmt(performance.coverage_pct, 1)}%`);
    setText("traceDirection", performance.direction_accuracy_pct === null || performance.direction_accuracy_pct === undefined ? "--" : `${fmt(performance.direction_accuracy_pct, 1)}%`);
    setText(
      "traceHint",
      `${state.traceTotal || 0} 个批次 · 每自然日留存最新实盘预测 · 到期后自动与实际收盘对比`
    );
    setText(
      "tracePageInfo",
      state.traceTotal
        ? `第 ${state.tracePage} / ${state.tracePages} 页 · 共 ${state.traceTotal} 个批次`
        : "暂无留档批次"
    );
    renderPager("tracePager", state.tracePage, state.tracePages, state.traceTotal, (nextPage) => {
      loadTracePage(nextPage);
    });
    const tbody = $("traceRows");
    if (!tbody) return;
    tbody.replaceChildren();
    if (!filtered.length) {
      const tr = createElement("tr");
      const td = createElement("td", "table-empty", "暂无符合条件的预测批次");
      td.colSpan = 7;
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    filtered.forEach((run) => {
      const tr = document.createElement("tr");
      tr.dataset.runId = String(run.id);
      tr.className = "is-clickable";
      if (state.selectedTraceRun === run.id) tr.classList.add("is-selected");
      const dateTd = document.createElement("td");
      dateTd.appendChild(createElement("span", "trace-date", formatDate(run.run_date)));
      tr.appendChild(dateTd);

      const typeTd = document.createElement("td");
      typeTd.appendChild(
        createElement(
          "span",
          `trace-type is-${run.run_type === "backtest" ? "backtest" : "live"}`,
          traceTypeLabel(run.run_type)
        )
      );
      tr.appendChild(typeTd);

      const priceTd = document.createElement("td");
      const priceWrap = createElement("span", "trace-price");
      priceWrap.appendChild(createElement("span", "", fmt(run.base_price, 2)));
      priceWrap.appendChild(createElement("i", "", "→"));
      priceWrap.appendChild(createElement("span", "", fmt(run.target_price, 2)));
      const change = maybeNum(run.change_pct);
      if (change !== null) {
        priceWrap.appendChild(
          createElement(
            "span",
            `trace-change ${change >= 0 ? "is-up" : "is-down"}`,
            `${fmtSigned(change, 2)}%`
          )
        );
      }
      priceTd.appendChild(priceWrap);
      tr.appendChild(priceTd);

      const status = !run.eval_count ? "is-pending" : run.eval_count >= 15 ? "is-done" : "is-partial";
      const statusText = !run.eval_count ? "待验证" : run.eval_count >= 15 ? "已完成" : "验证中";
      const verifiedTd = createElement("td", "trace-verified");
      verifiedTd.appendChild(createElement("span", "trace-metric", `${run.eval_count || 0}/15`));
      verifiedTd.appendChild(createElement("span", `trace-status ${status}`, statusText));
      tr.appendChild(verifiedTd);
      const mape = createElement("td", `trace-metric ${run.eval_count && run.mape_pct <= 2 ? "is-good" : run.eval_count && run.mape_pct <= 4 ? "is-warn" : run.eval_count ? "is-bad" : ""}`, run.eval_count ? `${fmt(run.mape_pct, 2)}%` : "--");
      tr.appendChild(mape);
      const coverage = createElement("td", `trace-metric ${run.eval_count ? run.coverage_pct >= 75 ? "is-good" : run.coverage_pct >= 60 ? "is-warn" : "is-bad" : ""}`, run.eval_count ? `${fmt(run.coverage_pct, 1)}%` : "--");
      tr.appendChild(coverage);
      const direction = createElement("td", `trace-metric ${run.eval_count ? run.direction_accuracy_pct >= 60 ? "is-good" : run.direction_accuracy_pct >= 45 ? "is-warn" : "is-bad" : ""}`, run.eval_count ? `${fmt(run.direction_accuracy_pct, 1)}%` : "--");
      tr.appendChild(direction);
      tbody.appendChild(tr);
    });
  }

  async function loadTraceDetail(runId) {
    const detail = $("traceDetail");
    const body = $("traceDetailRows");
    if (!detail || !body) return;
    state.selectedTraceRun = runId;
    $("traceRows")?.querySelectorAll("tr[data-run-id]").forEach((row) => {
      row.classList.toggle("is-selected", Number(row.dataset.runId) === runId);
    });
    detail.hidden = false;
    body.replaceChildren();
    const loadingRow = createElement("tr");
    const loadingCell = createElement("td", "table-empty", "正在载入预测明细…");
    loadingCell.colSpan = 8;
    loadingRow.appendChild(loadingCell);
    body.appendChild(loadingRow);
    try {
      const response = await fetch(`/api/forecast/runs/${runId}`, { cache: "no-store" });
      const payload = await response.json();
      if (!response.ok || !payload.ok) throw new Error(payload.error || "加载失败");
      const run = payload.data;
      setText(
        "traceDetailTitle",
        `${formatDate(run.run_date)} · ${traceTypeLabel(run.run_type)} · v${run.model_version}`
      );
      body.replaceChildren();
      run.points.forEach((point) => {
        const tr = document.createElement("tr");
        tr.appendChild(createElement("td", "trace-date", formatDate(point.target_date)));
        tr.appendChild(createElement("td", "", `第 ${point.day_index} 日`));
        tr.appendChild(createElement("td", "trace-metric", fmt(point.predicted_price, 2)));
        tr.appendChild(
          createElement("td", "trace-metric", `${fmt(point.lower_bound, 2)} – ${fmt(point.upper_bound, 2)}`)
        );
        const actualCell = createElement("td", "trace-metric", point.actual_price === null || point.actual_price === undefined ? "待验证" : fmt(point.actual_price, 2));
        if (point.actual_date && formatDate(point.actual_date) !== formatDate(point.target_date)) {
          actualCell.title = `实际交易日顺延至 ${formatDate(point.actual_date)}`;
        }
        tr.appendChild(actualCell);
        const errorValue = maybeNum(point.error_pct);
        const errorCell = createElement(
          "td",
          `trace-metric ${errorValue === null ? "" : errorValue >= 0 ? "is-up" : "is-down"}`,
          errorValue === null ? "--" : `${fmtSigned(errorValue, 2)}%`
        );
        tr.appendChild(errorCell);
        const result = point.actual_price === null || point.actual_price === undefined
          ? "待验证"
          : point.within_interval
            ? "区间内"
            : "区间外";
        const resultTd = document.createElement("td");
        resultTd.appendChild(
          createElement(
            "span",
            `trace-result ${result === "待验证" ? "is-pending" : result === "区间内" ? "is-hit" : "is-miss"}`,
            result
          )
        );
        tr.appendChild(resultTd);
        const reasonCell = createElement("td", "reason-cell", point.error_reason || (result === "待验证" ? "等待实际行情" : ""));
        reasonCell.title = point.error_reason || "";
        tr.appendChild(reasonCell);
        body.appendChild(tr);
      });
    } catch (error) {
      console.error(error);
      body.replaceChildren();
      const tr = createElement("tr");
      const td = createElement("td", "table-empty", `载入明细失败：${error.message}`);
      td.colSpan = 8;
      tr.appendChild(td);
      body.appendChild(tr);
    }
  }

  function closeTraceDetail() {
    const detail = $("traceDetail");
    if (detail) detail.hidden = true;
    state.selectedTraceRun = null;
    $("traceRows")?.querySelectorAll("tr[data-run-id]").forEach((row) => row.classList.remove("is-selected"));
  }

  // ------------------------------------------------------- simulation desk
  const moneyFormat = new Intl.NumberFormat("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  function fmtMoney(value) {
    const number = maybeNum(value);
    return number === null ? "--" : moneyFormat.format(number);
  }

  async function refreshSimulationView(showError = true) {
    if (state.simSelectedUserId) {
      await Promise.all([
        loadSimUsers(state.simUsersPage, showError),
        loadSimulationDetail(state.simSelectedUserId, state.simTradePage, showError),
      ]);
    } else {
      await loadSimUsers(state.simUsersPage, showError);
    }
  }

  async function loadSimUsers(page = 1, showError = true) {
    if (state.simUsersLoading) return;
    state.simUsersLoading = true;
    try {
      const response = await fetch(
        `/api/simulation/users?page=${encodeURIComponent(page)}&page_size=6`,
        { cache: "no-store" }
      );
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "模拟账户加载失败");
      const payload = body.data;
      state.simUsers = payload.items || [];
      state.simUsersPage = Number(payload.page || 1);
      state.simUsersPages = Number(payload.pages || 1);
      state.simUsersTotal = Number(payload.total || 0);
      state.simLastMarket = payload.market || null;
      renderSimulationUsers();
    } catch (error) {
      console.error(error);
      if (showError) toast(`模拟账户加载失败：${error.message}`, "error", 4800);
    } finally {
      state.simUsersLoading = false;
    }
  }

  function renderSimulationUsers() {
    const market = state.simLastMarket || {};
    setText("simMarketPrice", market.price ? `¥${fmt(market.price, 2)}` : "--");
    setText("simMarketDate", market.price_date ? `行情日期 ${formatDate(market.price_date)}` : "--");
    const signal = $("simMarketSignal");
    if (signal) {
      const score = maybeNum(market.composite_score);
      const stance = market.stance || "等待行情";
      signal.textContent = `${stance}${score === null ? "" : ` · ${fmtSigned(score, 1)}`}`;
      signal.style.color = score === null ? "var(--muted)" : score > 5 ? "var(--up)" : score < -5 ? "var(--down)" : "var(--gold)";
    }
    setText("simUserCount", `${state.simUsersTotal} 个账户`);
    const strategy = market.strategy;
    if (strategy) {
      setText(
        "simStrategy",
        `算法 v${market.algorithm_version || "--"} · 基础仓位 ${fmt(strategy.base_allocation_pct, 1)}% · `
          + `最大仓位 ${fmt(strategy.max_allocation_pct, 0)}% · 信号阈值 ${fmt(strategy.signal_threshold, 1)} · `
          + `调仓阈值 ${fmt(strategy.rebalance_threshold_pct, 1)}%`
      );
    }
    const list = $("simUserList");
    if (!list) return;
    list.replaceChildren();
    if (!state.simUsers.length) {
      list.appendChild(createElement("div", "table-empty", "暂无模拟账户，请在右侧创建第一个账户。"));
    } else {
      state.simUsers.forEach((user) => {
        const card = document.createElement("button");
        card.type = "button";
        card.className = "sim-user-card";
        card.dataset.userId = String(user.id);
        if (state.simSelectedUserId === user.id) card.classList.add("is-selected");
        const head = createElement("div", "sim-user-card__head");
        head.appendChild(createElement("b", "", user.name));
        head.appendChild(
          createElement(
            "span",
            `sim-badge ${user.status === "active" ? "is-active" : "is-completed"}`,
            user.status === "active" ? "进行中" : "已结算"
          )
        );
        card.appendChild(head);
        const assets = createElement("div", "sim-user-card__assets");
        assets.appendChild(createElement("span", "", "总资产"));
        assets.appendChild(createElement("strong", "", `¥${fmtMoney(user.total_assets)}`));
        card.appendChild(assets);
        const stats = createElement("div", "sim-user-card__stats");
        const returnValue = createElement(
          "div",
          "",
          ""
        );
        returnValue.appendChild(createElement("span", "", "收益"));
        returnValue.appendChild(
          createElement(
            "b",
            user.return_pct > 0 ? "is-positive" : user.return_pct < 0 ? "is-negative" : "",
            `${fmtSigned(user.return_pct, 2)}%`
          )
        );
        stats.appendChild(returnValue);
        const position = createElement("div", "", "");
        position.appendChild(createElement("span", "", "仓位"));
        position.appendChild(createElement("b", "", `${fmt(user.position_pct, 1)}%`));
        stats.appendChild(position);
        const remain = createElement("div", "", "");
        remain.appendChild(createElement("span", "", "剩余"));
        remain.appendChild(createElement("b", "", user.status === "active" ? `${user.days_left} 天` : "已结束"));
        stats.appendChild(remain);
        card.appendChild(stats);
        const foot = createElement("div", "sim-user-card__foot");
        foot.appendChild(
          createElement(
            "span",
            "",
            `${formatDate(user.start_date)} → ${formatDate(user.end_date)} · ${user.investment_days} 天`
          )
        );
        foot.appendChild(createElement("span", "", "查看详情 →"));
        card.appendChild(foot);
        list.appendChild(card);
      });
    }
    renderPager("simUsersPager", state.simUsersPage, state.simUsersPages, state.simUsersTotal, (nextPage) => {
      loadSimUsers(nextPage);
    });
  }

  async function createSimulationUser(event) {
    event.preventDefault();
    const button = $("simCreateBtn");
    const name = $("simName")?.value.trim();
    const initialCash = Number($("simCash")?.value);
    const days = Number($("simDays")?.value);
    if (!name) {
      toast("请填写模拟用户名称。", "error", 3000);
      return;
    }
    button.disabled = true;
    const original = button.textContent;
    button.textContent = "创建中…";
    try {
      const response = await fetch("/api/simulation/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, initial_cash: initialCash, investment_days: days }),
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "创建失败");
      const user = body.data;
      toast(`模拟账户「${user.name}」已创建。`, "success", 3600);
      $("simName").value = "";
      await loadSimUsers(1);
      await openSimulationDetail(user.id, 1);
    } catch (error) {
      console.error(error);
      toast(`创建模拟账户失败：${error.message}`, "error", 4800);
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  function handleSimUserClick(event) {
    const card = event.target.closest(".sim-user-card[data-user-id]");
    if (!card) return;
    openSimulationDetail(Number(card.dataset.userId), 1);
  }

  async function openSimulationDetail(userId, tradePage = 1) {
    state.simSelectedUserId = userId;
    state.simTradePage = tradePage;
    document.querySelectorAll(".sim-user-card").forEach((card) => {
      card.classList.toggle("is-selected", Number(card.dataset.userId) === userId);
    });
    const detail = $("simDetailCard");
    if (detail) detail.hidden = false;
    await loadSimulationDetail(userId, tradePage, true);
    $("simDetailCard")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function loadSimulationDetail(userId, tradePage = 1, showError = true) {
    if (state.simDetailLoading) return;
    state.simDetailLoading = true;
    try {
      const response = await fetch(
        `/api/simulation/users/${userId}?page=${encodeURIComponent(tradePage)}&page_size=10`,
        { cache: "no-store" }
      );
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "账户详情加载失败");
      state.simDetail = body.data;
      state.simTradePage = Number(body.data.trades.page || 1);
      state.simSelectedUserId = userId;
      renderSimulationDetail();
    } catch (error) {
      console.error(error);
      state.simSelectedUserId = null;
      const detail = $("simDetailCard");
      if (detail) detail.hidden = true;
      if (showError) toast(`账户详情加载失败：${error.message}`, "error", 4800);
    } finally {
      state.simDetailLoading = false;
    }
  }

  function setSimStatTone(id, value) {
    const node = $(id);
    if (!node) return;
    node.classList.remove("is-positive", "is-negative");
    const number = maybeNum(value);
    if (number === null) return;
    if (number > 0) node.classList.add("is-positive");
    if (number < 0) node.classList.add("is-negative");
  }

  function renderSimulationDetail() {
    const data = state.simDetail;
    if (!data) return;
    const user = data.user;
    setText("simDetailName", user.name);
    const status = $("simDetailStatus");
    if (status) {
      status.textContent = user.status === "active" ? "进行中" : "已结算";
      status.className = `tag sim-badge ${user.status === "active" ? "is-active" : "is-completed"}`;
    }
    setText(
      "simDetailPeriod",
      `${formatDate(user.start_date)} → ${formatDate(user.end_date)} · 投资周期 ${user.investment_days} 天`
        + ` · 初始资金 ¥${fmtMoney(user.initial_cash)}`
    );
    setText("simTotalAssets", fmtMoney(user.total_assets));
    setText("simCashValue", fmtMoney(user.cash));
    setText("simGoldValue", fmt(user.gold_grams, 4));
    setText("simPosition", `${fmt(user.position_pct, 1)}%`);
    setText("simReturn", `${fmtSigned(user.return_pct, 2)}%`);
    setText("simBenchmark", `${fmtSigned(user.benchmark_pct, 2)}%`);
    setText("simRealized", `${fmtSigned(user.realized_pnl, 2)}`);
    setText("simDaysLeft", user.status === "active" ? String(user.days_left) : "0");
    setSimStatTone("simReturn", user.return_pct);
    setSimStatTone("simBenchmark", user.benchmark_pct);
    setSimStatTone("simRealized", user.realized_pnl);
    setText("simLastDecision", user.last_decision_reason || "等待首次 AI 决策。");
    const runButton = $("simRunBtn");
    const closeButton = $("simCloseBtn");
    if (runButton) runButton.disabled = user.status !== "active";
    if (closeButton) closeButton.disabled = user.status !== "active";
    renderSimulationTrades(data);
    renderSimulationReport(data);
    state.simChart?.resize();
    window.requestAnimationFrame(() => renderSimulationChart(data));
  }

  function renderSimulationTrades(data) {
    const body = $("simTradesBody");
    if (!body) return;
    body.replaceChildren();
    const trades = data.trades?.items || [];
    if (!trades.length) {
      const tr = createElement("tr");
      const td = createElement("td", "table-empty", "暂无交易记录，AI 会在适合调仓的交易日执行。");
      td.colSpan = 8;
      tr.appendChild(td);
      body.appendChild(tr);
    } else {
      trades.forEach((trade) => {
        const tr = document.createElement("tr");
        tr.appendChild(createElement("td", "trace-date", `${formatMD(trade.trade_time)} ${formatHM(trade.trade_time)}`));
        const sideTd = document.createElement("td");
        sideTd.appendChild(
          createElement(
            "span",
            `sim-side ${trade.side === "buy" ? "is-buy" : "is-sell"}`,
            trade.side === "buy" ? "买入" : "卖出"
          )
        );
        tr.appendChild(sideTd);
        tr.appendChild(createElement("td", "trace-metric", fmt(trade.price, 2)));
        tr.appendChild(createElement("td", "trace-metric", fmt(trade.grams, 2)));
        tr.appendChild(createElement("td", "trace-metric", fmtMoney(trade.amount)));
        tr.appendChild(createElement("td", "trace-metric", fmtMoney(trade.fee)));
        const realized = maybeNum(trade.realized_pnl);
        tr.appendChild(
          createElement(
            "td",
            `trace-metric ${realized === null ? "" : realized > 0 ? "is-up" : realized < 0 ? "is-down" : ""}`,
            realized === null ? "--" : fmtSigned(realized, 2)
          )
        );
        const reason = createElement("td", "reason-cell", trade.reason || "");
        reason.title = trade.reason || "";
        tr.appendChild(reason);
        body.appendChild(tr);
      });
    }
    const total = data.trades?.total || 0;
    setText("simTradeSummary", `共 ${total} 笔交易`);
    renderPager(
      "simTradesPager",
      data.trades?.page || 1,
      data.trades?.pages || 1,
      total,
      (nextPage) => loadSimulationDetail(state.simSelectedUserId, nextPage)
    );
  }

  function renderSimulationReport(data) {
    const container = $("simReportContent");
    if (!container) return;
    container.replaceChildren();
    const report = data.report;
    if (!report) {
      container.appendChild(
        createElement(
          "div",
          "sim-report-empty",
          data.user.status === "active"
            ? "投资周期结束后，系统会清算持仓并生成收益、回撤、基准对比和算法调参总结。"
            : "该账户暂无周期总结。"
        )
      );
      return;
    }
    const wrap = createElement("div", "sim-report");
    wrap.appendChild(createElement("p", "sim-report__summary", report.summary || ""));
    wrap.appendChild(createElement("p", "sim-report__review", report.ai_review || ""));
    const learning = createElement("div", "sim-report__learning");
    learning.appendChild(
      createElement(
        "b",
        "",
        `参数调整：${report.parameter_adjustment || "未触发调整"}`
      )
    );
    learning.appendChild(
      createElement(
        "small",
        "",
        ` 算法版本 ${report.algorithm_version_before || "--"} → ${report.algorithm_version_after || "--"}`
      )
    );
    wrap.appendChild(learning);
    wrap.appendChild(
      createElement(
        "div",
        "sim-report__meta",
        `交易 ${report.trade_count} 笔 · 胜率 ${fmt(report.win_rate_pct, 1)}% · `
          + `最大回撤 ${fmt(report.max_drawdown_pct, 2)}% · 手续费 ${fmtMoney(report.total_fees)} 元`
      )
    );
    container.appendChild(wrap);
  }

  function renderSimulationChart(data) {
    const container = $("simEquityChart");
    if (!container || !window.echarts) return;
    if (!state.simChart) {
      state.simChart = echarts.init(container, null, { renderer: "canvas" });
    }
    const snapshots = Array.isArray(data.snapshots) ? data.snapshots : [];
    if (!snapshots.length) {
      state.simChart.clear();
      return;
    }
    const initialCash = maybeNum(data.user.initial_cash) || 0;
    const dates = snapshots.map((row) => String(row.snapshot_date));
    const values = snapshots.map((row) => num(row.total_assets));
    const benchmark = snapshots.map(
      (row) => initialCash * (1 + num(row.benchmark_pct) / 100)
    );
    const option = {
      animation: !reduceMotion,
      animationDuration: 500,
      grid: { left: 72, right: 24, top: 24, bottom: 38 },
      tooltip: {
        trigger: "axis",
        backgroundColor: "rgba(10,14,19,.97)",
        borderColor: "rgba(255,255,255,.12)",
        textStyle: { color: "#dce6f2", fontSize: 16 },
        valueFormatter: (value) => `¥${fmtMoney(value)}`,
      },
      xAxis: {
        type: "category",
        data: dates,
        boundaryGap: false,
        axisLine: { lineStyle: { color: COLORS.axis } },
        axisTick: { show: false },
        axisLabel: {
          color: COLORS.muted,
          fontSize: 14,
          hideOverlap: true,
          formatter: (value) => formatMD(value),
        },
      },
      yAxis: {
        type: "value",
        scale: true,
        axisLabel: {
          color: COLORS.muted,
          fontSize: 14,
          formatter: (value) => fmtCompact(value),
        },
        splitLine: { lineStyle: { color: COLORS.grid } },
      },
      series: [
        {
          name: "账户总资产",
          type: "line",
          data: values,
          showSymbol: false,
          lineStyle: { color: COLORS.gold, width: 1.8 },
          itemStyle: { color: COLORS.gold },
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: "rgba(230,180,92,.16)" },
              { offset: 1, color: "rgba(230,180,92,0)" },
            ]),
          },
        },
        {
          name: "黄金买入持有",
          type: "line",
          data: benchmark,
          showSymbol: false,
          lineStyle: { color: "rgba(105,168,255,.6)", width: 1.2, type: "dashed" },
          itemStyle: { color: COLORS.blue },
        },
      ],
    };
    state.simChart.setOption(option, { notMerge: true });
    state.simChart.resize();
  }

  async function runSimulationUser() {
    const userId = state.simSelectedUserId;
    if (!userId || state.simLoading) return;
    state.simLoading = true;
    const button = $("simRunBtn");
    const original = button?.textContent;
    if (button) {
      button.disabled = true;
      button.textContent = "AI 决策中…";
    }
    try {
      const response = await fetch(`/api/simulation/users/${userId}/run`, {
        method: "POST",
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "AI 决策失败");
      const result = body.data;
      const type = result.decision === "buy" ? "success" : result.decision === "sell" ? "info" : "info";
      toast(result.reason || "AI 决策完成。", type, 4800);
      await Promise.all([
        loadSimUsers(state.simUsersPage),
        loadSimulationDetail(userId, state.simTradePage, false),
      ]);
      if (result.user?.status === "completed") loadAlgorithm();
    } catch (error) {
      console.error(error);
      toast(`模拟交易执行失败：${error.message}`, "error", 4800);
    } finally {
      state.simLoading = false;
      if (button) {
        button.disabled = state.simDetail?.user?.status !== "active";
        button.textContent = original;
      }
    }
  }

  async function closeSimulationUser() {
    const userId = state.simSelectedUserId;
    if (!userId || state.simLoading) return;
    if (!window.confirm("确认立即结算该模拟账户？系统会卖出全部黄金持仓并生成本期总结。")) return;
    state.simLoading = true;
    const button = $("simCloseBtn");
    const original = button?.textContent;
    if (button) {
      button.disabled = true;
      button.textContent = "结算中…";
    }
    try {
      const response = await fetch(`/api/simulation/users/${userId}/close`, {
        method: "POST",
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "结算失败");
      toast("模拟账户已结算，算法已根据本期总结完成复盘。", "success", 4800);
      await Promise.all([
        loadSimUsers(state.simUsersPage),
        loadSimulationDetail(userId, 1, false),
        loadAlgorithm(),
      ]);
    } catch (error) {
      console.error(error);
      toast(`结算失败：${error.message}`, "error", 4800);
    } finally {
      state.simLoading = false;
      if (button) {
        button.disabled = state.simDetail?.user?.status !== "active";
        button.textContent = original;
      }
    }
  }

  // ---------------------------------------------------------- AI copilot
  const AI_TOKEN_PLAN_BASE = "https://qianfan.baidubce.com/v2/tokenplan/personal";
  const AI_TOKEN_PLAN_MODEL = "qianfan-code-latest";
  const AI_V2_BASE = "https://qianfan.baidubce.com/v2";
  const AI_V2_MODEL = "ernie-4.5-8k-preview";
  const AI_AKSK_BASE = "https://aip.baidubce.com/rpc/2.0/ai_custom/v1/wenxinworkshop/chat";
  const AI_AKSK_MODEL = "ernie-4.0-8k";

  async function loadAIPage() {
    try {
      const [settingsResponse, conversationsResponse] = await Promise.all([
        fetch("/api/ai/settings", { cache: "no-store" }),
        fetch(`/api/ai/conversations?page=${state.aiConversationPage}&page_size=8`, {
          cache: "no-store",
        }),
      ]);
      const settingsBody = await settingsResponse.json();
      const conversationsBody = await conversationsResponse.json();
      if (!settingsResponse.ok || !settingsBody.ok) {
        throw new Error(settingsBody.error || "AI 设置加载失败");
      }
      if (!conversationsResponse.ok || !conversationsBody.ok) {
        throw new Error(conversationsBody.error || "AI 会话加载失败");
      }
      state.aiSettings = settingsBody.data;
      state.aiConfigured = Boolean(settingsBody.data.configured);
      renderAISettings();
      applyAIConversationPayload(conversationsBody.data);
      if (!state.aiInitialized) {
        state.aiInitialized = true;
        if (state.aiConfigured && state.aiConversations.length) {
          await openAIConversation(state.aiConversations[0].id);
        } else {
          startNewAIChat();
        }
      } else if (state.aiConversationId) {
        await loadAIConversation(state.aiConversationId);
      }
    } catch (error) {
      console.error("加载 AI 页面失败", error);
      toast(`AI 页面加载失败：${error.message}`, "error", 4800);
    }
  }

  function renderAISettings() {
    const settings = state.aiSettings;
    if (!settings) return;
    state.aiConfigured = Boolean(settings.configured);
    if ($("aiAuthMode")) $("aiAuthMode").value = settings.auth_mode || "api_key";
    if ($("aiBaseUrl")) $("aiBaseUrl").value = settings.base_url || "";
    if ($("aiModel")) $("aiModel").value = settings.model || "";
    if ($("aiTemperature")) $("aiTemperature").value = String(settings.temperature ?? 0.3);
    if ($("aiApiKey")) {
      $("aiApiKey").value = "";
      $("aiApiKey").placeholder = settings.has_api_key
        ? `已保存 ${settings.api_key_masked || "••••"}，留空不修改`
        : "尚未保存";
    }
    if ($("aiSecretKey")) {
      $("aiSecretKey").value = "";
      $("aiSecretKey").placeholder = settings.has_secret_key
        ? `已保存 ${settings.secret_key_masked || "••••"}，留空不修改`
        : "仅 AK/SK 模式需要";
    }
    const secretLabel = $("aiSecretLabel");
    if (secretLabel) secretLabel.hidden = settings.auth_mode !== "ak_sk";
    const status = $("aiConnectionStatus");
    if (status) {
      status.classList.remove("is-configured", "is-connected");
      if (settings.configured) status.classList.add("is-configured");
    }
    setText("aiStatusText", settings.configured ? "已配置" : "未配置");
    setText(
      "aiStatusDetail",
      settings.configured
        ? `${settings.provider_label || "百度千帆"} · ${settings.model || "--"}`
        : "填写千帆 API 参数并保存"
    );
    setText("aiChatFootMeta", `对话保留 ${settings.retention_days || 30} 天`);
    setText("aiChatModel", settings.model || "百度千帆");
    updateAIChatEnabled();
  }

  function handleAIAuthModeChange() {
    const mode = $("aiAuthMode")?.value;
    const secretLabel = $("aiSecretLabel");
    if (secretLabel) secretLabel.hidden = mode !== "ak_sk";
    const baseInput = $("aiBaseUrl");
    const modelInput = $("aiModel");
    if (baseInput) {
      if (!baseInput.value || [AI_V2_BASE, AI_AKSK_BASE, AI_TOKEN_PLAN_BASE].includes(baseInput.value.trim())) {
        baseInput.value = mode === "ak_sk"
          ? AI_AKSK_BASE
          : mode === "token_plan"
            ? AI_TOKEN_PLAN_BASE
            : AI_V2_BASE;
      }
    }
    if (modelInput) {
      if (!modelInput.value || [AI_V2_MODEL, AI_AKSK_MODEL, AI_TOKEN_PLAN_MODEL].includes(modelInput.value.trim())) {
        modelInput.value = mode === "ak_sk"
          ? AI_AKSK_MODEL
          : mode === "token_plan"
            ? AI_TOKEN_PLAN_MODEL
            : AI_V2_MODEL;
      }
    }
  }

  function currentAIConfigForm() {
    const payload = {
      auth_mode: $("aiAuthMode")?.value || "api_key",
      base_url: $("aiBaseUrl")?.value.trim() || "",
      model: $("aiModel")?.value.trim() || "",
      temperature: Number($("aiTemperature")?.value || 0.3),
    };
    const apiKey = $("aiApiKey")?.value.trim();
    const secretKey = $("aiSecretKey")?.value.trim();
    if (apiKey) payload.api_key = apiKey;
    if (secretKey) payload.secret_key = secretKey;
    return payload;
  }

  function updateAIChatEnabled() {
    const active = Boolean(state.aiSettings?.configured);
    const input = $("aiInput");
    const send = $("aiSendBtn");
    if (input) {
      input.disabled = !active || state.aiSending;
      input.placeholder = active
        ? "输入问题，Enter 发送，Shift+Enter 换行…"
        : "请先在右侧保存百度千帆接入配置";
    }
    if (send) send.disabled = !active || state.aiSending;
    $("aiSettingsForm")?.querySelectorAll("input, select, button").forEach((element) => {
      if (element.id === "aiTestBtn" || element.id === "aiSaveSettingsBtn") {
        element.disabled = state.aiSending;
      }
    });
  }

  async function saveAISettings(event) {
    event.preventDefault();
    const button = $("aiSaveSettingsBtn");
    const original = button?.textContent;
    if (button) {
      button.disabled = true;
      button.textContent = "保存中…";
    }
    try {
      const response = await fetch("/api/ai/settings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(currentAIConfigForm()),
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "保存失败");
      state.aiSettings = body.data;
      state.aiConfigured = Boolean(body.data.configured);
      renderAISettings();
      setText(
        "aiTestResult",
        body.data.configured ? "配置已保存，可以进行连通性测试或开始对话。" : "配置已保存，但密钥不完整。"
      );
      const result = $("aiTestResult");
      result?.classList.remove("is-error", "is-loading", "is-success");
      toast("百度千帆接入配置已保存。", "success", 3400);
      updateAIChatEnabled();
    } catch (error) {
      console.error(error);
      setText("aiTestResult", `保存失败：${error.message}`);
      $("aiTestResult")?.classList.add("is-error");
      toast(`AI 配置保存失败：${error.message}`, "error", 4800);
    } finally {
      if (button) {
        button.disabled = false;
        button.textContent = original;
      }
    }
  }

  async function testAIConnection() {
    const button = $("aiTestBtn");
    const resultNode = $("aiTestResult");
    if (!button || !resultNode) return;
    if (!state.aiConfigured && !currentAIConfigForm().api_key) {
      setText("aiTestResult", "请先填写并保存 API Key。");
      resultNode.classList.remove("is-success", "is-loading");
      resultNode.classList.add("is-error");
      return;
    }
    button.disabled = true;
    button.textContent = "测试中…";
    setText("aiTestResult", "正在连接百度千帆…");
    resultNode.classList.remove("is-success", "is-error");
    resultNode.classList.add("is-loading");
    try {
      const response = await fetch("/api/ai/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ config: currentAIConfigForm() }),
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "连接失败");
      setText(
        "aiTestResult",
        `连接成功 · ${body.data.model || "--"} · ${body.data.latency_ms} ms\n${body.data.reply || ""}`
      );
      resultNode.classList.remove("is-error", "is-loading");
      resultNode.classList.add("is-success");
      const status = $("aiConnectionStatus");
      status?.classList.remove("is-configured", "is-connected");
      status?.classList.add("is-connected");
      setText("aiStatusText", "连接成功");
      setText("aiStatusDetail", `${body.data.model || "--"} · ${body.data.latency_ms} ms`);
      toast("百度千帆连接测试成功。", "success", 3600);
    } catch (error) {
      console.error(error);
      setText("aiTestResult", `连接失败：${error.message}`);
      resultNode.classList.remove("is-loading", "is-success");
      resultNode.classList.add("is-error");
      const status = $("aiConnectionStatus");
      status?.classList.remove("is-connected");
      toast(`千帆连接失败：${error.message}`, "error", 6200);
    } finally {
      button.disabled = false;
      button.textContent = "测试连通";
    }
  }

  function applyAIConversationPayload(payload) {
    state.aiConversations = payload.items || [];
    state.aiConversationPage = Number(payload.page || 1);
    state.aiConversationPages = Number(payload.pages || 1);
    state.aiConversationTotal = Number(payload.total || 0);
    renderAIConversationList();
  }

  function renderAIConversationList() {
    setText("aiConversationCount", `${state.aiConversationTotal} 个`);
    const list = $("aiConversationList");
    if (!list) return;
    list.replaceChildren();
    if (!state.aiConversations.length) {
      list.appendChild(createElement("div", "table-empty", "暂无会话"));
    } else {
      state.aiConversations.forEach((conversation) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "ai-history-item";
        button.dataset.conversationId = String(conversation.id);
        if (conversation.id === state.aiConversationId) button.classList.add("is-active");
        button.appendChild(createElement("b", "", conversation.title || "未命名会话"));
        button.appendChild(
          createElement(
            "small",
            "",
            `${formatDateTime(conversation.last_message_at || conversation.updated_at)} · ${conversation.message_count || 0} 条`
          )
        );
        list.appendChild(button);
      });
    }
    renderPager(
      "aiConversationPager",
      state.aiConversationPage,
      state.aiConversationPages,
      state.aiConversationTotal,
      (nextPage) => loadAIConversations(nextPage)
    );
  }

  async function loadAIConversations(page = 1) {
    try {
      const response = await fetch(
        `/api/ai/conversations?page=${encodeURIComponent(page)}&page_size=8`,
        { cache: "no-store" }
      );
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "会话加载失败");
      applyAIConversationPayload(body.data);
    } catch (error) {
      console.error(error);
      toast(`AI 会话加载失败：${error.message}`, "error", 4200);
    }
  }

  async function openAIConversation(conversationId) {
    state.aiConversationId = conversationId;
    await loadAIConversation(conversationId);
    renderAIConversationList();
  }

  async function loadAIConversation(conversationId) {
    if (state.aiConversationLoading) return;
    state.aiConversationLoading = true;
    try {
      const response = await fetch(`/api/ai/conversations/${conversationId}`, {
        cache: "no-store",
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "会话加载失败");
      state.aiConversationId = conversationId;
      state.aiMessages = body.data.messages || [];
      setText("aiChatTitle", body.data.conversation.title || "新对话");
      setText(
        "aiChatMeta",
        `${body.data.conversation.message_count || 0} 条消息 · ${formatDateTime(body.data.conversation.last_message_at || body.data.conversation.updated_at)}`
      );
      setText("aiChatModel", body.data.conversation.model || state.aiSettings?.model || "百度千帆");
      const deleteButton = $("aiDeleteChatBtn");
      if (deleteButton) deleteButton.disabled = false;
      renderAIMessages();
      renderAIConversationList();
    } catch (error) {
      console.error(error);
      toast(`会话加载失败：${error.message}`, "error", 4200);
      if (String(error.message).includes("30 天")) startNewAIChat();
    } finally {
      state.aiConversationLoading = false;
    }
  }

  function buildAIChatEmpty() {
    const empty = createElement("div", "ai-chat-empty");
    empty.appendChild(createElement("b", "", "向明金 AI 提问"));
    empty.appendChild(
      createElement(
        "p",
        "",
        state.aiConfigured
          ? "可以询问当前金价、预测依据和模拟交易规则，也可以直接让 AI 调整算法参数。"
          : "请先在右侧填写百度千帆接入参数并保存，然后开始对话。"
      )
    );
    if (state.aiConfigured) {
      const prompts = createElement("div", "ai-suggestion-prompts");
      [
        ["解释当前黄金预测和主要风险", "解释当前预测"],
        ["查看当前算法参数，并给出适合当前行情的调整建议", "审视算法参数"],
        ["为什么模拟账户今天没有交易？", "解释空仓原因"],
      ].forEach(([prompt, label]) => {
        const button = createElement("button", "", label);
        button.type = "button";
        button.dataset.aiPrompt = prompt;
        prompts.appendChild(button);
      });
      empty.appendChild(prompts);
    }
    return empty;
  }

  function renderAIMessages() {
    const container = $("aiMessages");
    if (!container) return;
    container.replaceChildren();
    if (!state.aiMessages.length) {
      container.appendChild(buildAIChatEmpty());
      return;
    }
    state.aiMessages.forEach((message) => {
      const row = createElement("div", `ai-message ${message.role === "user" ? "is-user" : "is-assistant"}`);
      row.appendChild(createElement("span", "ai-message__avatar", message.role === "user" ? "你" : "AI"));
      const bubble = createElement("div", "ai-bubble");
      const meta = createElement("div", "ai-bubble__meta");
      meta.appendChild(createElement("span", "", message.role === "user" ? "你" : (message.model || "百度千帆")));
      meta.appendChild(createElement("span", "", formatDateTime(message.created_at)));
      bubble.appendChild(meta);
      bubble.appendChild(createElement("p", "ai-bubble__content", message.content || ""));
      const suggestions = message.suggestions;
      if (suggestions && (suggestions.items?.length || suggestions.errors?.length)) {
        const block = createElement("div", "ai-param-suggestion");
        const head = createElement("div", "ai-param-suggestion__head");
        head.appendChild(createElement("b", "", "参数调整建议"));
        head.appendChild(createElement("span", "", message.suggestion_status === "applied" ? "已应用" : message.suggestion_status === "dismissed" ? "已忽略" : "待确认"));
        block.appendChild(head);
        if (suggestions.reason) block.appendChild(createElement("p", "", suggestions.reason));
        (suggestions.items || []).forEach((item) => {
          const change = createElement("div", "ai-param-change");
          change.appendChild(createElement("span", "", item.label || item.key));
          change.appendChild(createElement("b", "", formatAIParamValue(item, item.old)));
          change.appendChild(createElement("span", "ai-arrow", "→"));
          const newValue = createElement("b", "", formatAIParamValue(item, item.new));
          change.appendChild(newValue);
          block.appendChild(change);
        });
        if (suggestions.errors?.length) {
          block.appendChild(createElement("p", "", `校验提示：${suggestions.errors.join("；")}`));
        }
        if (message.suggestion_status === "pending") {
          const actions = createElement("div", "ai-suggestion-actions");
          const apply = createElement("button", "is-primary", "应用参数调整");
          apply.type = "button";
          apply.dataset.aiApply = String(message.id);
          const dismiss = createElement("button", "", "忽略");
          dismiss.type = "button";
          dismiss.dataset.aiDismiss = String(message.id);
          actions.appendChild(apply);
          actions.appendChild(dismiss);
          block.appendChild(actions);
        } else {
          block.appendChild(
            createElement(
              "div",
              "ai-suggestion-status",
              message.suggestion_status === "applied" ? "该建议已应用并生成新算法版本。" : "该建议已忽略。"
            )
          );
        }
        bubble.appendChild(block);
      }
      row.appendChild(bubble);
      container.appendChild(row);
    });
    requestAnimationFrame(() => {
      container.scrollTop = container.scrollHeight;
    });
  }

  function formatAIParamValue(item, value) {
    const number = maybeNum(value);
    if (number === null) return "--";
    const scale = item.display_scale || 1;
    const unit = item.unit || "";
    const display = number * scale;
    const digits = scale !== 1 ? (Math.abs(display) >= 1 ? 2 : 4) : 3;
    return `${fmt(display, digits)}${unit}`;
  }

  function startNewAIChat() {
    state.aiConversationId = null;
    state.aiMessages = [];
    setText("aiChatTitle", "新对话");
    setText("aiChatMeta", `对话与参数建议保留 ${state.aiSettings?.retention_days || 30} 天`);
    setText("aiChatModel", state.aiSettings?.model || "百度千帆");
    const deleteButton = $("aiDeleteChatBtn");
    if (deleteButton) deleteButton.disabled = true;
    renderAIMessages();
    renderAIConversationList();
    $("aiInput")?.focus();
  }

  async function sendAIMessage(event) {
    event.preventDefault();
    if (state.aiSending) return;
    const input = $("aiInput");
    const message = input?.value.trim();
    if (!message) return;
    if (!state.aiConfigured) {
      toast("请先保存百度千帆接入配置。", "error", 4000);
      return;
    }
    state.aiSending = true;
    updateAIChatEnabled();
    const button = $("aiSendBtn");
    if (button) button.textContent = "思考中…";
    state.aiMessages.push({
      id: -1,
      role: "user",
      content: message,
      created_at: new Date().toISOString().slice(0, 19).replace("T", " "),
      suggestions: null,
      suggestion_status: "none",
    });
    const loading = {
      id: -2,
      role: "assistant",
      content: "正在连接百度千帆…",
      created_at: new Date().toISOString().slice(0, 19).replace("T", " "),
      suggestions: null,
      suggestion_status: "none",
    };
    state.aiMessages.push(loading);
    renderAIMessages();
    if (input) input.value = "";
    try {
      const response = await fetch("/api/ai/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          conversation_id: state.aiConversationId,
          message,
        }),
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "AI 对话失败");
      state.aiConversationId = body.data.conversation.id;
      await Promise.all([
        loadAIConversation(state.aiConversationId),
        loadAIConversations(1),
      ]);
      if (body.data.message?.suggestions?.updates) {
        toast("AI 返回了参数调整建议，请确认后应用。", "info", 5000);
      }
    } catch (error) {
      console.error(error);
      toast(`AI 对话失败：${error.message}`, "error", 6200);
      state.aiMessages = state.aiMessages.filter((item) => item.id > 0);
      if (state.aiConversationId) {
        await loadAIConversation(state.aiConversationId);
      } else {
        await loadAIConversations(1);
        if (state.aiConversations.length) {
          await openAIConversation(state.aiConversations[0].id);
        } else {
          renderAIMessages();
        }
      }
    } finally {
      state.aiSending = false;
      if (button) button.textContent = "发送";
      updateAIChatEnabled();
    }
  }

  async function applyAISuggestion(messageId) {
    const conversationId = state.aiConversationId;
    if (!conversationId) return;
    const button = document.querySelector(`button[data-ai-apply="${messageId}"]`);
    if (button) {
      button.disabled = true;
      button.textContent = "应用中…";
    }
    try {
      const response = await fetch(
        `/api/ai/conversations/${conversationId}/suggestions/${messageId}/apply`,
        { method: "POST" }
      );
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "应用失败");
      toast(
        body.data.changed
          ? `AI 参数建议已应用，算法升级至 v${body.data.active.version}。`
          : "AI 建议与当前参数一致，未生成新版本。",
        "success",
        5200
      );
      state.traceInitialized = false;
      await loadAIConversation(conversationId);
    } catch (error) {
      console.error(error);
      toast(`应用 AI 建议失败：${error.message}`, "error", 5200);
      if (button) {
        button.disabled = false;
        button.textContent = "应用参数调整";
      }
    }
  }

  async function dismissAISuggestion(messageId) {
    const conversationId = state.aiConversationId;
    if (!conversationId) return;
    try {
      const response = await fetch(
        `/api/ai/conversations/${conversationId}/suggestions/${messageId}/dismiss`,
        { method: "POST" }
      );
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "操作失败");
      await loadAIConversation(conversationId);
    } catch (error) {
      console.error(error);
      toast(`忽略建议失败：${error.message}`, "error", 4200);
    }
  }

  async function deleteAIConversation() {
    const conversationId = state.aiConversationId;
    if (!conversationId) return;
    if (!window.confirm("确认删除当前 AI 会话？删除后无法恢复。")) return;
    try {
      const response = await fetch(`/api/ai/conversations/${conversationId}`, {
        method: "DELETE",
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "删除失败");
      state.aiConversationId = null;
      startNewAIChat();
      await loadAIConversations(1);
      toast("AI 会话已删除。", "success", 3000);
    } catch (error) {
      console.error(error);
      toast(`删除会话失败：${error.message}`, "error", 4200);
    }
  }

  // --------------------------------------------------------------- rendering
  function renderAll() {
    if (!state.data) return;
    renderQuote();
    renderSignal();
    renderAdvice();
    renderForecast();
    renderFactors();
    renderIndicators();
    renderStatus();
    renderForecastSpark();
    if (state.data.chart?.dates?.length) {
      updateChartLoadingVisibility(false);
      renderChart();
    } else {
      updateChartLoadingVisibility(true);
    }
  }

  function renderQuote() {
    const data = state.data;
    const quote = data.quote || {};
    const price = maybeNum(quote.price);
    const change = maybeNum(quote.change);
    const changePct = maybeNum(quote.change_pct);
    const changeTone = change === null ? "neutral" : change > 0 ? "up" : change < 0 ? "down" : "neutral";

    setText("currentPrice", price === null ? "--" : fmt(price, 2));
    setText("statOpen", fmt(quote.open, 2));
    setText("statHigh", fmt(quote.high, 2));
    setText("statLow", fmt(quote.low, 2));
    setText("statPrev", fmt(quote.prev_close, 2));

    const changeNode = $("priceChange");
    if (changeNode) {
      changeNode.classList.remove("is-up", "is-down");
      if (changeTone === "up") changeNode.classList.add("is-up");
      if (changeTone === "down") changeNode.classList.add("is-down");
      const arrow = changeNode.querySelector(".price-change__arrow");
      if (arrow) arrow.textContent = changeTone === "up" ? "▲" : changeTone === "down" ? "▼" : "—";
      const absNode = changeNode.querySelector(".price-change__abs");
      if (absNode) absNode.textContent = change === null ? "--" : `${change > 0 ? "+" : ""}${fmt(change, 2)}`;
      const pctNode = changeNode.querySelector(".price-change__pct");
      if (pctNode) pctNode.textContent = changePct === null ? "--" : `${fmtSigned(changePct, 2)}%`;
    }

    setText("quoteSource", SOURCE_LABEL[quote.source] || (quote.source ? String(quote.source).toUpperCase() : "等待数据"));
    const timestamp = quote.quote_time || quote.collected_at;
    const quoteTimeText = timestamp ? (formatDate(timestamp) === formatDate(new Date()) ? formatHM(timestamp) : formatDateTime(timestamp)) : "--";
    setText("quoteTime", quoteTimeText);

    const xau = maybeNum(quote.xau_usd_oz);
    setText("xauPrice", xau === null ? "--" : `$${fmt(xau, 2)}`);
    const xauChange = maybeNum(quote.xau_change_pct);
    const xauChangeNode = $("xauChange");
    if (xauChangeNode) {
      if (xauChange === null) {
        xauChangeNode.textContent = "美元 / 盎司";
        applyTone(xauChangeNode, null);
      } else {
        xauChangeNode.textContent = `${fmtSigned(xauChange, 2)}% · 美元/盎司`;
        applyTone(xauChangeNode, xauChange > 0 ? "positive" : xauChange < 0 ? "negative" : "neutral");
      }
    }

    const usdCny = maybeNum(quote.usd_cny);
    setText("usdCny", usdCny === null ? "--" : usdCny.toFixed(4));
    const implied = xau !== null && usdCny !== null ? (xau / 31.1034768) * usdCny : null;
    setText("impliedCny", implied === null ? "--" : fmt(implied, 2));

    const market = data.market || {};
    setText("marketLabel", market.label || "休市");
    setClass($("marketPill"), "is-closed", !market.is_open);
  }

  function renderSignal() {
    const analysis = state.data.analysis || {};
    const version = state.data.forecast?.model_version || state.data.status?.algorithm_version;
    if (version) setText("signalModelChip", `QUANT v${version}`);
    const score = num(analysis.composite_score, 0);
    const tone = toneFromScore(score);
    const stance = $("stance");
    if (stance) {
      stance.textContent = analysis.stance || "--";
      applyTone(stance, tone);
    }
    setText("compositeScore", analysis.composite_score === undefined ? "--" : fmtSigned(analysis.composite_score, 1));
    const marker = $("meterMarker");
    if (marker) marker.style.left = `${clamp(((score + 100) / 200) * 100, 1.5, 98.5)}%`;
    setText("signalSummary", analysis.summary || "正在读取技术、消息与预测信号……");

    const tech = maybeNum(analysis.technical_score);
    const news = maybeNum(analysis.news_score);
    setText("techScore", tech === null ? "--" : fmtSigned(tech, 1));
    setText("newsScore", news === null ? "--" : fmtSigned(news, 1));
    applyTone($("techScore"), tech === null ? "neutral" : toneFromScore(tech));
    applyTone($("newsScore"), news === null ? "neutral" : toneFromScore(news));

    const forecastChange = maybeNum(state.data.forecast?.change_pct);
    setText("forecastSignal", forecastChange === null ? "--" : `${fmtSigned(forecastChange, 2)}%`);
    applyTone($("forecastSignal"), forecastChange === null ? "neutral" : toneFromScore(forecastChange * 8));
  }

  function renderAdvice() {
    const analysis = state.data.analysis || {};
    const stance = $("adviceStance");
    if (stance) {
      stance.textContent = analysis.stance || "--";
      applyTone(stance, toneFromScore(num(analysis.composite_score)));
    }
    setText("adviceTime", analysis.generated_at ? `生成于 ${formatDateTime(analysis.generated_at)}` : "--");
    const disclaimer = state.data.disclaimer || "";
    const recommendation = String(analysis.recommendation || "")
      .replace(disclaimer, "")
      .trim();
    setText("adviceRecommendation", recommendation || "正在生成综合研判建议……");
    setText("adviceModel", analysis.model || "MingGold Quant Ensemble");
    setText("adviceDisclaimer", state.data.disclaimer || "仅供研究学习，不构成投资建议。");

    const highlightList = $("adviceHighlights");
    const riskList = $("adviceRisks");
    if (highlightList) {
      highlightList.replaceChildren();
      (Array.isArray(analysis.highlights) ? analysis.highlights : []).slice(0, 4).forEach((item) => {
        highlightList.appendChild(createElement("li", "", item));
      });
    }
    if (riskList) {
      riskList.replaceChildren();
      const risks = (Array.isArray(analysis.risks) ? analysis.risks : [])
        .filter((item) => !/不构成|免责|仅供研究/.test(item))
        .slice(0, 3);
      risks.forEach((item) => riskList.appendChild(createElement("li", "", item)));
    }
  }

  function renderForecast() {
    const forecast = state.data.forecast;
    if (!forecast) {
      setText("forecastTarget", "--");
      setText("forecastSummary", "预测模型正在等待足够的历史样本……");
      return;
    }
    setText("forecastTarget", fmt(forecast.target_price, 2));
    setText("forecastDate", formatDate(forecast.target_date));
    setText("confidenceValue", `${fmt(forecast.confidence, 0)}%`);
    setText("forecastSummary", forecast.summary || "");
    setText("forecastModel", forecast.model || "MingGold Quant Ensemble");
    setText("forecastGenerated", forecast.generated_at ? `生成于 ${formatDateTime(forecast.generated_at)}` : "");

    const changePct = maybeNum(forecast.change_pct);
    const changeNode = $("forecastChange");
    if (changeNode) {
      changeNode.textContent = changePct === null ? "--" : `${fmtSigned(changePct, 2)}%`;
      applyTone(changeNode, changePct === null ? "neutral" : changePct > 0 ? "up" : changePct < 0 ? "down" : "neutral");
    }

    const low = maybeNum(forecast.range_low);
    const high = maybeNum(forecast.range_high);
    const base = maybeNum(forecast.base_price) ?? maybeNum(state.data.quote?.price);
    const target = maybeNum(forecast.target_price);
    setText("rangeLow", low === null ? "--" : fmt(low, 2));
    setText("rangeHigh", high === null ? "--" : fmt(high, 2));
    setText("rangeText", low === null || high === null ? "--" : `${fmt(low, 2)} – ${fmt(high, 2)}`);

    const spread = low !== null && high !== null ? high - low : 0;
    if (spread > 0) {
      const basePct = clamp(((base - low) / spread) * 100, 0, 100);
      const targetPct = clamp(((target - low) / spread) * 100, 0, 100);
      const baseMarker = $("rangeBaseMarker");
      const targetMarker = $("rangeTargetMarker");
      if (baseMarker) baseMarker.style.left = `${basePct}%`;
      if (targetMarker) targetMarker.style.left = `${targetPct}%`;
      const fill = $("rangeFill");
      if (fill) {
        fill.style.left = `${Math.min(basePct, targetPct)}%`;
        fill.style.width = `${Math.abs(targetPct - basePct)}%`;
        fill.style.background = targetPct >= basePct ? "rgba(255,98,98,.3)" : "rgba(47,208,162,.3)";
      }
    }
  }

  function setFactorBar(value, barId, valueId, displayValue) {
    const normalized = clamp(num(value), -100, 100);
    const width = Math.abs(normalized) / 2;
    const bar = $(barId);
    if (bar) {
      bar.style.width = `${width}%`;
      bar.style.left = `${normalized >= 0 ? 50 : 50 - width}%`;
      bar.classList.remove("is-positive", "is-negative");
      if (normalized > 0.5) bar.classList.add("is-positive");
      if (normalized < -0.5) bar.classList.add("is-negative");
    }
    const valueNode = $(valueId);
    if (valueNode) {
      valueNode.textContent = displayValue ?? fmtSigned(normalized, 1);
      applyTone(valueNode, toneFromScore(normalized));
    }
  }

  function renderFactors() {
    const analysis = state.data.analysis || {};
    const forecast = state.data.forecast || {};
    const tech = num(analysis.technical_score);
    const news = num(analysis.news_score);
    const forecastChange = num(forecast.change_pct);
    const forecastBias = clamp(forecastChange * 5.5, -100, 100);

    setFactorBar(tech, "factorTechBar", "factorTechValue", fmtSigned(tech, 1));
    setFactorBar(news, "factorNewsBar", "factorNewsValue", fmtSigned(news, 1));
    setFactorBar(forecastBias, "factorForecastBar", "factorForecastValue", `${fmtSigned(forecastChange, 2)}%`);

    const sentiment = state.data.news_sentiment || analysis.news_sentiment || {};
    setText(
      "factorNewsNote",
      sentiment.sample_size
        ? `利好 ${sentiment.positive || 0} · 利空 ${sentiment.negative || 0} · ${sentiment.sample_size} 条`
        : "72 小时消息面加权"
    );
    const direction = forecast.direction || "震荡";
    setText("factorForecastNote", `15 个交易日 · ${direction}路径`);
  }

  function renderIndicators() {
    const metrics = state.data.chart?.metrics || {};
    setText("indMa5", fmt(metrics.ma5, 2));
    setText("indMa20", fmt(metrics.ma20, 2));
    setText("indMa50", fmt(metrics.ma50, 2));
    setText("indRsi", fmt(metrics.rsi14, 1));
    setText("indMacd", fmt(metrics.macd_hist, 2));
    setText("indVol", metrics.volatility20 === undefined ? "--" : `${fmt(metrics.volatility20, 1)}%`);
    setText("indRange", `${fmt(metrics.low20, 2)} – ${fmt(metrics.high20, 2)}`);

    const macd = maybeNum(metrics.macd_hist);
    applyTone($("indMacd"), macd === null ? "neutral" : macd > 0 ? "positive" : macd < 0 ? "negative" : "neutral");
    const rsi = maybeNum(metrics.rsi14);
    applyTone($("indRsi"), rsi === null ? "neutral" : rsi >= 70 ? "positive" : rsi <= 30 ? "negative" : "neutral");
  }

  function renderPager(containerId, page, pages, total, onChange) {
    const container = $(containerId);
    if (!container) return;
    container.replaceChildren();
    const current = Math.max(1, Math.min(Number(page) || 1, Math.max(1, Number(pages) || 1)));
    const last = Math.max(1, Number(pages) || 1);
    const addButton = (label, targetPage, options = {}) => {
      const button = createElement("button", "", label);
      button.type = "button";
      if (options.active) button.classList.add("is-active");
      if (options.disabled) button.disabled = true;
      if (!options.disabled && !options.active) {
        button.addEventListener("click", () => onChange(targetPage));
      }
      container.appendChild(button);
    };
    addButton("‹", Math.max(1, current - 1), { disabled: current <= 1 });
    let start = Math.max(1, current - 2);
    let end = Math.min(last, start + 4);
    start = Math.max(1, end - 4);
    for (let value = start; value <= end; value += 1) {
      const button = createElement("button", "", String(value));
      button.type = "button";
      if (value === current) button.classList.add("is-active");
      else button.addEventListener("click", () => onChange(value));
      container.appendChild(button);
    }
    addButton("›", Math.min(last, current + 1), { disabled: current >= last });
    container.appendChild(
      createElement("span", "pager__info", `第 ${current} / ${last} 页 · 共 ${total ?? 0} 条`)
    );
  }

  async function loadNewsPage(page = 1, sentiment = state.newsFilter, showError = true) {
    if (state.newsLoading) return;
    state.newsLoading = true;
    state.newsFilter = sentiment;
    $("newsFilters")?.querySelectorAll("button").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.filter === sentiment);
    });
    try {
      const params = new URLSearchParams({
        page: String(page),
        page_size: "8",
        sentiment,
      });
      const response = await fetch(`/api/news?${params.toString()}`, { cache: "no-store" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "资讯加载失败");
      state.newsData = body.data;
      state.newsPage = Number(body.data.page);
      state.newsPages = Number(body.data.pages);
      renderNews();
    } catch (error) {
      console.error(error);
      if (showError) toast(`资讯加载失败：${error.message}`, "error", 4800);
    } finally {
      state.newsLoading = false;
    }
  }

  function renderNews() {
    const payload = state.newsData;
    if (!payload) return;
    const news = Array.isArray(payload.items) ? payload.items : [];
    const counts = payload.counts || {};
    setText("newsCountAll", counts.all ?? payload.total ?? 0);
    setText("newsCountPos", counts.positive ?? 0);
    setText("newsCountNeg", counts.negative ?? 0);
    const filterLabel = {
      all: "全部资讯",
      positive: "利好资讯",
      negative: "利空资讯",
    };
    const sentiment = state.data?.news_sentiment || {};
    const subtitle = sentiment.sample_size
      ? `${filterLabel[state.newsFilter]} · 近 72 小时综合情绪 ${fmtSigned(sentiment.score, 1)}（${sentiment.label || "中性"}）`
      : `${filterLabel[state.newsFilter]} · 来源：东方财富 / 新浪财经`;
    setText("newsSubtitle", subtitle);
    const list = $("newsList");
    list.replaceChildren();
    news.forEach((item) => list.appendChild(buildNewsRow(item)));
    $("newsEmpty").hidden = news.length > 0;
    renderPager("newsPager", state.newsPage, state.newsPages, payload.total, (nextPage) => {
      loadNewsPage(nextPage, state.newsFilter);
    });
  }

  function buildNewsRow(item) {
    const row = createElement("div", "news-row");
    const time = createElement("div", "news-time");
    time.appendChild(createElement("span", "", formatHM(item.published_at)));
    time.appendChild(createElement("small", "", formatMD(item.published_at)));
    row.appendChild(time);

    const body = createElement("div", "news-body");
    const meta = createElement("div", "news-meta");
    const tone = item.sentiment_label === "利好" ? "positive" : item.sentiment_label === "利空" ? "negative" : "neutral";
    meta.appendChild(createElement("span", `news-sentiment is-${tone}`, item.sentiment_label || "中性"));
    meta.appendChild(createElement("span", "news-source", NEWS_SOURCE_LABEL[item.source] || item.source || "公开资讯"));
    meta.appendChild(createElement("span", "news-relevance", item.relevance === "macro" ? "宏观驱动" : "黄金相关"));
    body.appendChild(meta);

    const url = safeHttpUrl(item.url);
    const title = createElement(url ? "a" : "div", "news-title", item.title || "");
    if (url) {
      title.href = url;
      title.target = "_blank";
      title.rel = "noopener noreferrer";
      title.title = item.title || "";
    }
    body.appendChild(title);
    if (item.summary) body.appendChild(createElement("p", "news-summary", item.summary));
    row.appendChild(body);
    return row;
  }

  function renderStatus() {
    const status = state.data.status || {};
    const quote = state.data.quote || {};
    const last = quote.collected_at || status.last_price_sync;
    setText("footerStatus", status.last_error ? "采集异常" : "行情在线");
    setText("footerUpdated", last ? `更新于 ${formatDateTime(last)}` : "等待首次更新");
    const disclaimer = $("footerDisclaimer");
    if (disclaimer && state.data.disclaimer) disclaimer.textContent = state.data.disclaimer;
    const methodDisclaimer = $("methodDisclaimer");
    if (methodDisclaimer && state.data.disclaimer) methodDisclaimer.textContent = state.data.disclaimer;
    const counts = status.counts || {};
    if (state.view === "dashboard") {
      document.title = `${quote.price ? `${fmt(quote.price, 2)} 元/克 · ` : ""}明金 MingGold · 黄金波动智能终端`;
    }
    if (counts.daily) {
      const footer = $("footerStatus");
      if (footer && !status.last_error) footer.title = `本地库：日线 ${counts.daily} · 小时线 ${counts.hourly} · 快照 ${counts.quotes} · 资讯 ${counts.news}`;
    }
  }

  function renderForecastSpark() {
    const forecast = state.data.forecast;
    const line = $("forecastSparkLine");
    const area = $("forecastSparkArea");
    const band = $("forecastSparkBand");
    const end = $("forecastSparkEnd");
    if (!line || !area || !band || !end) return;
    const points = Array.isArray(forecast?.points) ? forecast.points : [];
    const base = maybeNum(forecast?.base_price) ?? maybeNum(state.data.quote?.price);
    if (!points.length || base === null) {
      line.setAttribute("d", "");
      area.setAttribute("d", "");
      band.setAttribute("d", "");
      end.setAttribute("cx", "0");
      end.setAttribute("cy", "0");
      return;
    }

    const values = [base, ...points.map((point) => num(point.price))];
    const maxValue = Math.max(...values);
    const minValue = Math.min(...values);
    const padding = Math.max((maxValue - minValue) * 0.32, maxValue * 0.004);
    const scaleMax = maxValue + padding;
    const scaleMin = minValue - padding;
    const span = Math.max(scaleMax - scaleMin, 0.01);
    const yTop = 14;
    const yBottom = 68;
    const x = (index) => 5 + (index / Math.max(1, values.length - 1)) * 310;
    const y = (value) => yTop + ((scaleMax - value) / span) * (yBottom - yTop);

    const linePoints = values.map((value, index) => `${x(index).toFixed(2)},${y(value).toFixed(2)}`);
    line.setAttribute("d", `M${linePoints.join(" L")}`);
    area.setAttribute("d", `M${x(0).toFixed(2)},88 L${linePoints.join(" L")} L${x(values.length - 1).toFixed(2)},88 Z`);
    // 置信区间已在主图与数字中表达，此处聚焦路径方向，避免宽区间压低曲线可读性
    band.setAttribute("d", "");

    const lastX = x(values.length - 1);
    const lastY = y(values[values.length - 1]);
    end.setAttribute("cx", lastX.toFixed(2));
    end.setAttribute("cy", lastY.toFixed(2));
    line.style.stroke = COLORS.gold;
  }

  // ---------------------------------------------------------------- logs
  let logRequestSeq = 0;

  function logLoadingRow(message) {
    const tr = createElement("tr");
    const td = createElement("td", "table-empty", message);
    td.colSpan = 7;
    tr.appendChild(td);
    return tr;
  }

  function selectLogTab(tab, reload = true) {
    if (!LOG_TAB_LABELS[tab]) return;
    state.logTab = tab;
    state.logInitialized = true;
    $("logTabs")?.querySelectorAll("button[data-log-tab]").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.logTab === tab);
    });
    if ($("logLevelField")) $("logLevelField").hidden = tab !== "errors";
    closeLogDetail();
    const tbody = $("logRows");
    if (tbody) tbody.replaceChildren(logLoadingRow("正在载入日志…"));
    buildLogFilterOptions();
    syncLogFilterInputs();
    renderLogHeaders();
    state.logPager[tab].page = 1;
    if (reload) loadLogs();
  }

  function buildLogFilterOptions() {
    const tab = state.logTab;
    const filters = state.logFilters[tab];
    const fillOptions = (select, options) => {
      if (!select) return;
      select.replaceChildren();
      options.forEach(([value, label]) => {
        const option = createElement("option", "", label);
        option.value = value;
        select.appendChild(option);
      });
    };
    fillOptions($("logCategory"), [
      ["all", "全部类别"],
      ...LOG_CATEGORIES[tab].map((name) => [name, name]),
    ]);
    fillOptions(
      $("logStatus"),
      tab === "operations" ? LOG_OPERATION_STATUS_OPTIONS : LOG_ERROR_STATUS_OPTIONS
    );
    fillOptions($("logLevel"), LOG_LEVEL_OPTIONS);
    if ($("logCategory")) {
      $("logCategory").value = LOG_CATEGORIES[tab].includes(filters.category)
        ? filters.category
        : "all";
    }
    if ($("logStatus")) $("logStatus").value = filters.status;
    if ($("logLevel")) $("logLevel").value = filters.level;
  }

  function syncLogFilterInputs() {
    const filters = state.logFilters[state.logTab];
    if ($("logDays")) $("logDays").value = filters.days;
    if ($("logKeyword")) $("logKeyword").value = filters.keyword;
  }

  function renderLogHeaders() {
    const head = $("logTableHead");
    if (!head) return;
    const labels = state.logTab === "operations"
      ? ["时间", "类别", "操作", "触发", "结果", "耗时", "详情"]
      : ["最近出现", "级别", "类别", "来源", "错误摘要", "次数", "状态"];
    const row = createElement("tr");
    labels.forEach((label) => row.appendChild(createElement("th", "", label)));
    head.replaceChildren(row);
  }

  function logFilterParams() {
    const filters = state.logFilters[state.logTab];
    const params = { days: filters.days };
    if (filters.category !== "all") params.category = filters.category;
    if (filters.status !== "all") params.status = filters.status;
    if (state.logTab === "errors" && filters.level !== "all") {
      params.level = filters.level;
    }
    if (filters.keyword) params.keyword = filters.keyword;
    return params;
  }

  function applyLogKeyword() {
    const input = $("logKeyword");
    state.logFilters[state.logTab].keyword = input ? input.value.trim().slice(0, 80) : "";
    loadLogList(1);
  }

  async function loadLogs() {
    const pager = state.logPager[state.logTab];
    await Promise.all([loadLogSummary(), loadLogList(pager.page || 1)]);
  }

  async function loadLogSummary() {
    try {
      const response = await fetch("/api/logs/summary", { cache: "no-store" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "日志统计加载失败");
      state.logSummary = body.data;
      renderLogSummary();
    } catch (error) {
      console.error("加载日志统计失败", error);
    }
  }

  function renderLogSummary() {
    const data = state.logSummary;
    if (!data) return;
    setText("logOpToday", data.operations_today ?? "--");
    setText("logFail24h", data.operations_failed_24h ?? "--");
    setText("logOpenErrors", data.errors_open ?? "--");
    setText("logErrorTotal", data.errors_total ?? "--");
    const retention = data.retention || {};
    setText(
      "logHint",
      `v${data.app_version || "--"} · 使用日志保留 ${retention.operations_days ?? "--"} 天 · `
        + `错误档案保留 ${retention.errors_days ?? "--"} 天 · `
        + `最近操作 ${data.last_operation_at ? formatFullTime(data.last_operation_at) : "暂无"} · `
        + `最近错误 ${data.last_error_at ? formatFullTime(data.last_error_at) : "暂无"}`
    );
    const openNode = $("logOpenErrors");
    if (openNode) {
      openNode.classList.toggle("is-bad", Number(data.errors_open) > 0);
    }
  }

  async function loadLogList(page = 1) {
    const tab = state.logTab;
    const seq = ++logRequestSeq;
    const params = new URLSearchParams({
      page: String(page),
      page_size: "20",
      ...logFilterParams(),
    });
    const endpoint = tab === "operations" ? "/api/logs/operations" : "/api/logs/errors";
    try {
      const response = await fetch(`${endpoint}?${params.toString()}`, { cache: "no-store" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "日志加载失败");
      if (seq !== logRequestSeq || tab !== state.logTab) return;
      const payload = body.data;
      state.logItems = Array.isArray(payload.items) ? payload.items : [];
      state.logPager[tab] = {
        page: Number(payload.page) || 1,
        pages: Number(payload.pages) || 1,
        total: Number(payload.total) || 0,
      };
      renderLogs();
    } catch (error) {
      if (seq !== logRequestSeq || tab !== state.logTab) return;
      console.error("加载日志失败", error);
      state.logItems = [];
      renderLogs(`日志加载失败：${error.message}`);
      toast(`日志加载失败：${error.message}`, "error", 4800);
    }
  }

  function cellWith(node) {
    const td = document.createElement("td");
    td.appendChild(node);
    return td;
  }

  function formatDuration(value) {
    const number = maybeNum(value);
    if (number === null) return "—";
    if (number < 1000) return `${Math.round(number)} ms`;
    if (number < 60000) return `${(number / 1000).toFixed(1)} s`;
    return `${Math.floor(number / 60000)} 分 ${Math.round((number % 60000) / 1000)} 秒`;
  }

  function renderLogs(errorMessage) {
    const tab = state.logTab;
    const pager = state.logPager[tab];
    const label = LOG_TAB_LABELS[tab];
    setText(
      "logPageInfo",
      pager.total
        ? `第 ${pager.page} / ${pager.pages} 页 · 共 ${pager.total} 条${label}`
        : `暂无符合条件的${label}`
    );
    renderPager("logPager", pager.page, pager.pages, pager.total, (nextPage) => {
      loadLogList(nextPage);
    });
    const tbody = $("logRows");
    if (!tbody) return;
    tbody.replaceChildren();
    if (errorMessage) {
      tbody.appendChild(logLoadingRow(errorMessage));
      return;
    }
    if (!state.logItems.length) {
      tbody.appendChild(
        logLoadingRow(
          tab === "operations" ? "暂无符合条件的使用日志" : "暂无符合条件的错误记录"
        )
      );
      return;
    }
    if (tab === "operations") {
      state.logItems.forEach((item) => {
        const tr = document.createElement("tr");
        tr.appendChild(cellWith(createElement("span", "log-time", formatFullTime(item.occurred_at))));
        tr.appendChild(cellWith(createElement("span", "log-tag", item.category)));
        tr.appendChild(cellWith(createElement("span", "log-action", item.action)));
        tr.appendChild(
          cellWith(
            createElement(
              "span",
              "log-tag",
              LOG_TRIGGER_LABELS[item.trigger] || item.trigger || "自动"
            )
          )
        );
        const statusClass =
          item.status === "failed" ? "failed" : item.status === "skipped" ? "skipped" : "success";
        tr.appendChild(
          cellWith(
            createElement(
              "span",
              `log-state is-${statusClass}`,
              LOG_OPERATION_STATUS_LABELS[item.status] || item.status
            )
          )
        );
        tr.appendChild(createElement("td", "log-count", formatDuration(item.duration_ms)));
        const detailCell = createElement("td", "log-detail-cell", item.detail || "—");
        detailCell.title = item.detail || "";
        tr.appendChild(detailCell);
        tbody.appendChild(tr);
      });
      return;
    }
    state.logItems.forEach((item) => {
      const tr = document.createElement("tr");
      tr.dataset.errorId = String(item.id);
      tr.className = "is-clickable";
      if (state.logSelectedError === item.id) tr.classList.add("is-selected");
      const timeCell = document.createElement("td");
      const timeNode = createElement("span", "log-time", formatFullTime(item.last_seen_at));
      timeNode.title = `首次出现 ${formatFullTime(item.first_seen_at)}`;
      timeCell.appendChild(timeNode);
      tr.appendChild(timeCell);
      tr.appendChild(
        cellWith(
          createElement(
            "span",
            `log-level is-${item.level}`,
            LOG_LEVEL_LABELS[item.level] || item.level
          )
        )
      );
      tr.appendChild(cellWith(createElement("span", "log-tag", item.category)));
      const sourceCell = createElement("td", "log-source", item.source || "—");
      sourceCell.title = item.source || "";
      tr.appendChild(sourceCell);
      const messageCell = createElement("td", "log-message", item.message || "—");
      messageCell.title = item.message || "";
      tr.appendChild(messageCell);
      tr.appendChild(createElement("td", "log-count", `×${item.occurrences || 1}`));
      tr.appendChild(
        cellWith(
          createElement(
            "span",
            `log-state is-${item.status}`,
            LOG_ERROR_STATUS_LABELS[item.status] || item.status
          )
        )
      );
      tbody.appendChild(tr);
    });
  }

  async function loadLogErrorDetail(errorId) {
    const panel = $("logErrorDetail");
    if (!panel) return;
    state.logSelectedError = errorId;
    panel.hidden = false;
    document.querySelectorAll("#logRows tr[data-error-id]").forEach((row) => {
      row.classList.toggle("is-selected", Number(row.dataset.errorId) === errorId);
    });
    setText("logDetailTitle", `错误 #${errorId} · 正在载入…`);
    const meta = $("logDetailMeta");
    if (meta) meta.replaceChildren();
    setText("logDetailMessage", "正在载入错误详情…");
    if ($("logDetailTraceBlock")) $("logDetailTraceBlock").hidden = true;
    if ($("logDetailContextBlock")) $("logDetailContextBlock").hidden = true;
    if ($("logDetailNote")) $("logDetailNote").value = "";
    try {
      const response = await fetch(`/api/logs/errors/${errorId}`, { cache: "no-store" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "载入错误详情失败");
      state.logErrorDetail = body.data;
      renderLogErrorDetail();
    } catch (error) {
      console.error("载入错误详情失败", error);
      setText("logDetailTitle", `错误 #${errorId}`);
      setText("logDetailMessage", `载入失败：${error.message}`);
      toast(`载入错误详情失败：${error.message}`, "error", 4200);
    }
  }

  function renderLogErrorDetail() {
    const detail = state.logErrorDetail;
    if (!detail) return;
    setText("logDetailTitle", `#${detail.id} · ${detail.message || "错误详情"}`);
    const meta = $("logDetailMeta");
    if (meta) {
      meta.replaceChildren();
      const entries = [
        ["首次出现", formatFullTime(detail.first_seen_at)],
        ["最近出现", formatFullTime(detail.last_seen_at)],
        ["累计次数", `${detail.occurrences || 0} 次`],
        ["级别", LOG_LEVEL_LABELS[detail.level] || detail.level],
        ["类别", detail.category || "—"],
        ["来源", detail.source || "—"],
        ["异常类型", detail.exception_type || "—"],
        ["处理状态", LOG_ERROR_STATUS_LABELS[detail.status] || detail.status || "—"],
        ["软件版本", detail.app_version ? `v${detail.app_version}` : "—"],
      ];
      entries.forEach(([label, value]) => {
        const item = createElement("div");
        item.appendChild(createElement("span", "", label));
        const valueNode = createElement("b", "", value);
        valueNode.title = value;
        item.appendChild(valueNode);
        meta.appendChild(item);
      });
    }
    setText("logDetailMessage", detail.message || "—");
    const traceBlock = $("logDetailTraceBlock");
    const traceNode = $("logDetailTrace");
    if (traceBlock && traceNode) {
      if (detail.traceback) {
        traceBlock.hidden = false;
        traceNode.textContent = detail.traceback;
      } else {
        traceBlock.hidden = true;
        traceNode.textContent = "";
      }
    }
    const contextBlock = $("logDetailContextBlock");
    const contextNode = $("logDetailContext");
    if (contextBlock && contextNode) {
      if (detail.context && Object.keys(detail.context).length) {
        contextBlock.hidden = false;
        contextNode.textContent = JSON.stringify(detail.context, null, 2);
      } else {
        contextBlock.hidden = true;
        contextNode.textContent = "";
      }
    }
    if ($("logDetailNote")) $("logDetailNote").value = detail.note || "";
    document.querySelectorAll("#logRows tr[data-error-id]").forEach((row) => {
      row.classList.toggle("is-selected", Number(row.dataset.errorId) === detail.id);
    });
  }

  function closeLogDetail() {
    const panel = $("logErrorDetail");
    if (panel) panel.hidden = true;
    state.logSelectedError = null;
    state.logErrorDetail = null;
    document.querySelectorAll("#logRows tr[data-error-id]").forEach((row) => {
      row.classList.remove("is-selected");
    });
  }

  async function updateLogErrorStatus(status) {
    const errorId = state.logSelectedError;
    if (!errorId) return;
    const button = document.querySelector(`#logErrorDetail button[data-error-status="${status}"]`);
    if (button) button.disabled = true;
    const noteInput = $("logDetailNote");
    const note = noteInput ? noteInput.value.trim() : "";
    try {
      const response = await fetch(`/api/logs/errors/${errorId}/status`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status, note }),
      });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error || "更新失败");
      state.logErrorDetail = body.data;
      renderLogErrorDetail();
      toast(
        `错误 #${errorId} 已标记为「${LOG_ERROR_STATUS_LABELS[status] || status}」`,
        "success",
        3600
      );
      await loadLogs();
    } catch (error) {
      console.error("更新错误状态失败", error);
      toast(`更新失败：${error.message}`, "error", 4200);
    } finally {
      if (button) button.disabled = false;
    }
  }

  function exportLogs(format) {
    if (!["csv", "json", "md"].includes(format)) return;
    const params = new URLSearchParams(logFilterParams());
    params.set("kind", state.logTab);
    params.set("format", format);
    const link = document.createElement("a");
    link.href = `/api/logs/export?${params.toString()}`;
    link.download = "";
    document.body.appendChild(link);
    link.click();
    link.remove();
    toast(
      `正在导出${state.logTab === "operations" ? "使用日志" : "错误档案"}（${format.toUpperCase()}）`,
      "success",
      4200
    );
  }

  // 前端脚本异常自动上报到错误档案：限制条数并按 60 秒去重，避免循环刷库
  function installClientErrorReporting() {
    if (window.__minggoldErrorReporter) return;
    window.__minggoldErrorReporter = true;
    let sent = 0;
    const recent = new Map();
    const send = (kind, message, stack, extra) => {
      try {
        if (sent >= 20) return;
        const text = String(message || "未知脚本错误").slice(0, 500);
        const trace = String(stack || "").slice(0, 4000);
        const key = `${kind}|${text}|${trace.slice(0, 160)}`;
        const now = Date.now();
        if (now - (recent.get(key) || 0) < 60000) return;
        recent.set(key, now);
        sent += 1;
        fetch("/api/logs/client-errors", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            kind,
            message: text,
            stack: trace,
            url: window.location.href,
            ...extra,
          }),
          keepalive: true,
        }).catch(() => {});
      } catch (_error) {
        // 上报失败不能影响页面
      }
    };
    window.addEventListener("error", (event) => {
      // 仅记录脚本异常，忽略图片等资源加载失败
      if (event?.target && event.target !== window && event.target !== document) return;
      send("error", event?.message, event?.error?.stack, {
        line: event?.lineno,
        column: event?.colno,
      });
    });
    window.addEventListener("unhandledrejection", (event) => {
      const reason = event?.reason;
      send(
        "unhandledrejection",
        reason?.message || String(reason || "未处理的 Promise 异常"),
        reason?.stack,
        {}
      );
    });
  }

  // ------------------------------------------------------------------ chart
  function initChart() {
    const container = $("mainChart");
    if (!container || typeof echarts === "undefined") return;
    state.chart = echarts.init(container, null, { renderer: "canvas" });
    const resize = debounce(() => {
      state.chart?.resize();
      state.simChart?.resize();
    }, 100);
    if (window.ResizeObserver) new ResizeObserver(resize).observe(container);
    window.addEventListener("resize", resize);
  }

  function hideChartLoading() {
    $("chartLoading")?.classList.add("is-hidden");
  }

  function updateChartLoadingVisibility(show) {
    const loading = $("chartLoading");
    if (!loading) return;
    loading.classList.toggle("is-hidden", !show);
    $("chartEmpty").hidden = !(!state.data?.chart?.dates?.length);
  }

  function sliceSeries(values, start) {
    return Array.isArray(values) ? values.slice(start) : [];
  }

  function buildChartModel() {
    const chart = state.data?.chart;
    if (!chart || !Array.isArray(chart.dates) || !chart.dates.length) return null;
    const n = chart.dates.length;
    const rangeCount = RANGE_BARS[state.range] ?? 66;
    const start = Number.isFinite(rangeCount) ? Math.max(0, n - rangeCount) : 0;
    const dates = chart.dates.slice(start).map((date) => String(date));
    const candles = chart.candles.slice(start);
    const closes = sliceSeries(chart.close, start);
    const volumes = chart.volumes.slice(start);
    const indicators = chart.indicators || {};
    const series = {
      ma5: sliceSeries(indicators.ma5, start),
      ma10: sliceSeries(indicators.ma10, start),
      ma20: sliceSeries(indicators.ma20, start),
      ma50: sliceSeries(indicators.ma50, start),
      bollUpper: sliceSeries(indicators.boll_upper, start),
      bollLower: sliceSeries(indicators.boll_lower, start),
      rsi: sliceSeries(indicators.rsi14, start),
      macdDif: sliceSeries(indicators.macd_dif, start),
      macdDea: sliceSeries(indicators.macd_dea, start),
      macdHist: sliceSeries(indicators.macd_hist, start),
    };

    const forecast = state.data.forecast;
    const points = Array.isArray(forecast?.points) ? forecast.points : [];
    const futureDates = points.map((point) => formatDate(point.date));
    const historyLength = dates.length;
    const lastIndex = historyLength - 1;
    const totalLength = historyLength + futureDates.length;
    const allDates = dates.concat(futureDates);
    const pad = (array, length = totalLength) => {
      const result = new Array(length).fill(null);
      array.forEach((value, index) => {
        if (index < length) result[index] = value;
      });
      return result;
    };

    const forecastLine = new Array(totalLength).fill(null);
    const forecastLower = new Array(totalLength).fill(null);
    const forecastBand = new Array(totalLength).fill(null);

    if (points.length && historyLength) {
      const lastClose = num(closes[lastIndex]);
      forecastLine[lastIndex] = lastClose;
      forecastLower[lastIndex] = lastClose;
      forecastBand[lastIndex] = 0;
      points.forEach((point, index) => {
        const targetIndex = historyLength + index;
        const price = num(point.price);
        const lower = num(point.lower);
        const upper = num(point.upper);
        forecastLine[targetIndex] = price;
        forecastLower[targetIndex] = lower;
        forecastBand[targetIndex] = Math.max(0, upper - lower);
      });
    }

    return {
      chart,
      n,
      start,
      dates,
      allDates,
      historyLength,
      lastIndex,
      totalLength,
      candles,
      closes,
      volumes,
      series,
      forecast,
      points,
      futureDates,
      forecastLine,
      forecastLower,
      forecastBand,
      pad,
    };
  }

  function buildChartOption() {
    const model = buildChartModel();
    if (!model) return null;
    const {
      dates,
      allDates,
      historyLength,
      lastIndex,
      totalLength,
      candles,
      closes,
      volumes,
      series,
      forecast,
      points,
      futureDates,
      forecastLine,
      forecastLower,
      forecastBand,
      pad,
    } = model;

    const isMobile = window.innerWidth <= 680;
    const left = isMobile ? 68 : 78;
    const right = isMobile ? 14 : 28;
    const z = 0;
    const lastHistoryDate = dates[lastIndex];
    const lastForecastDate = futureDates[futureDates.length - 1] || lastHistoryDate;

    const volumeData = volumes.map((item) => ({
      value: num(item.value),
      itemStyle: {
        color: item.up ? "rgba(255,98,98,.54)" : "rgba(47,208,162,.48)",
        borderRadius: [1, 1, 0, 0],
      },
    })).concat(new Array(futureDates.length).fill(null));

    const macdHistData = pad(series.macdHist).map((value) => {
      if (value === null) return null;
      return {
        value,
        itemStyle: {
          color: value >= 0 ? "rgba(255,98,98,.66)" : "rgba(47,208,162,.62)",
        },
      };
    });

    const mainSeries = [];
    if (state.mode === "candle") {
      mainSeries.push({
        name: "日K",
        type: "candlestick",
        // candlestick 系列不接受 null 数据点，未来区间由坐标轴自然留白
        data: candles,
        itemStyle: {
          color: COLORS.up,
          color0: COLORS.down,
          borderColor: COLORS.up,
          borderColor0: COLORS.down,
          borderWidth: 1,
        },
        barMaxWidth: 9,
        z: 4,
      });
    } else {
      mainSeries.push({
        name: "收盘价",
        type: "line",
        data: pad(closes),
        showSymbol: false,
        symbol: "none",
        smooth: false,
        lineStyle: { color: COLORS.silver, width: 1.65 },
        itemStyle: { color: COLORS.silver },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: "rgba(123,169,217,.16)" },
            { offset: 0.7, color: "rgba(123,169,217,.035)" },
            { offset: 1, color: "rgba(123,169,217,0)" },
          ]),
        },
        z: 4,
      });
    }

    if (state.showMA) {
      mainSeries.push(
        {
          name: "MA5",
          type: "line",
          data: pad(series.ma5),
          showSymbol: false,
          smooth: false,
          lineStyle: { width: 1.1, color: "rgba(242,200,121,.78)" },
          itemStyle: { color: "#f2c879" },
          z: 5,
        },
        {
          name: "MA20",
          type: "line",
          data: pad(series.ma20),
          showSymbol: false,
          smooth: false,
          lineStyle: { width: 1.1, color: "rgba(103,167,255,.72)" },
          itemStyle: { color: "#67a7ff" },
          z: 5,
        },
        {
          name: "MA50",
          type: "line",
          data: pad(series.ma50),
          showSymbol: false,
          smooth: false,
          lineStyle: { width: 1, color: "rgba(179,145,255,.58)" },
          itemStyle: { color: "#b28cff" },
          z: 5,
        }
      );
    }

    if (state.showBoll) {
      mainSeries.push(
        {
          name: "BOLL·上",
          type: "line",
          data: pad(series.bollUpper),
          showSymbol: false,
          smooth: false,
          lineStyle: { width: 0.8, color: "rgba(161,188,217,.33)", type: "dashed" },
          itemStyle: { color: "rgba(161,188,217,.33)" },
          z: 3,
        },
        {
          name: "BOLL·下",
          type: "line",
          data: pad(series.bollLower),
          showSymbol: false,
          smooth: false,
          lineStyle: { width: 0.8, color: "rgba(161,188,217,.33)", type: "dashed" },
          itemStyle: { color: "rgba(161,188,217,.33)" },
          z: 3,
        }
      );
    }

    if (points.length) {
      mainSeries.push(
        {
          name: "置信区间下沿",
          type: "line",
          data: forecastLower,
          stack: "forecast-band",
          showSymbol: false,
          symbol: "none",
          lineStyle: { opacity: 0, width: 0 },
          areaStyle: { opacity: 0 },
          silent: true,
          tooltip: { show: false },
          z: 1,
        },
        {
          name: "80%置信区间",
          type: "line",
          data: forecastBand,
          stack: "forecast-band",
          showSymbol: false,
          symbol: "none",
          lineStyle: { opacity: 0, width: 0 },
          areaStyle: { color: COLORS.forecastBand },
          silent: true,
          tooltip: { show: false },
          z: 1,
        },
        {
          name: "AI预测",
          type: "line",
          data: forecastLine,
          showSymbol: true,
          symbol: "circle",
          symbolSize: 3.5,
          smooth: 0.12,
          connectNulls: false,
          lineStyle: { color: COLORS.gold, width: 1.65, type: "dashed" },
          itemStyle: { color: COLORS.gold, borderColor: "#1a140b", borderWidth: 1 },
          emphasis: { focus: "none", lineStyle: { width: 2.2 } },
          markLine: {
            silent: true,
            symbol: "none",
            lineStyle: { color: "rgba(230,180,92,.28)", type: "dashed", width: 1 },
            label: {
              show: true,
              formatter: "AI 预测起点",
              color: "rgba(230,180,92,.78)",
              fontSize: 16,
              distance: 5,
              position: "insideEndTop",
            },
            data: [{ xAxis: lastHistoryDate }],
          },
          markArea: {
            silent: true,
            itemStyle: { color: "rgba(230,180,92,.026)" },
            data: [[{ xAxis: lastHistoryDate }, { xAxis: lastForecastDate }]],
          },
          z: 7,
        }
      );
    }

    const option = {
      animation: !reduceMotion,
      animationDuration: 650,
      animationEasing: "cubicOut",
      backgroundColor: "transparent",
      textStyle: {
        fontFamily: '"Inter","Segoe UI","Microsoft YaHei",sans-serif',
      },
      grid: [
        { left, right, top: 30, height: "52%" },
        { left, right, top: "66%", height: "11%" },
        { left, right, top: "81%", height: "11%" },
      ],
      axisPointer: {
        link: [{ xAxisIndex: "all" }],
        label: {
          backgroundColor: "#202833",
          borderColor: "rgba(255,255,255,.1)",
          borderWidth: 1,
          color: "#dbe5f2",
          fontSize: 18,
        },
      },
      tooltip: {
        trigger: "axis",
        confine: true,
        backgroundColor: "rgba(10,14,19,.97)",
        borderColor: "rgba(255,255,255,.11)",
        borderWidth: 1,
        padding: 0,
        extraCssText: "box-shadow:0 18px 50px rgba(0,0,0,.45);border-radius:9px;backdrop-filter:blur(13px);",
        axisPointer: {
          type: "cross",
          crossStyle: { color: "rgba(255,255,255,.22)" },
          lineStyle: { color: "rgba(255,255,255,.16)", type: "dashed" },
        },
        formatter: (params) => chartTooltip(params, model),
      },
      xAxis: [0, 1, 2].map((index) => ({
        type: "category",
        gridIndex: index,
        data: allDates,
        boundaryGap: true,
        axisLine: { lineStyle: { color: COLORS.axis } },
        axisTick: { show: false },
        axisLabel:
          index === 2
            ? {
                show: true,
                color: COLORS.muted,
                fontSize: 18,
                margin: 12,
                hideOverlap: true,
                formatter: (value) => formatMD(value),
              }
            : { show: false },
        splitLine: { show: false },
        axisPointer: { label: { formatter: (params) => params.value } },
        min: "dataMin",
        max: "dataMax",
      })),
      yAxis: [
        {
          type: "value",
          gridIndex: 0,
          scale: true,
          splitNumber: 4,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: {
            color: COLORS.muted,
            fontSize: 18,
            margin: 12,
            formatter: (value) => (Math.abs(value) >= 1000 ? fmt(value, 0) : fmt(value, 2)),
          },
          splitLine: { lineStyle: { color: COLORS.grid } },
          axisPointer: {
            label: { formatter: (params) => fmt(params.value, 2) },
          },
        },
        {
          type: "value",
          gridIndex: 1,
          name: "VOL",
          nameTextStyle: { color: "rgba(111,123,140,.7)", fontSize: 16, align: "left" },
          scale: true,
          splitNumber: 2,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: false },
          axisPointer: { label: { formatter: (params) => fmtCompact(params.value) } },
        },
        {
          type: "value",
          gridIndex: 2,
          name: "MACD",
          nameTextStyle: { color: "rgba(111,123,140,.7)", fontSize: 16, align: "left" },
          scale: true,
          splitNumber: 2,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: false },
          axisPointer: { label: { formatter: (params) => fmt(params.value, 2) } },
        },
      ],
      dataZoom: [
        {
          type: "inside",
          xAxisIndex: [0, 1, 2],
          start: 0,
          end: 100,
          zoomOnMouseWheel: true,
          moveOnMouseMove: true,
          moveOnMouseWheel: false,
        },
      ],
      series: [
        ...mainSeries,
        {
          name: "成交量",
          type: "bar",
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: volumeData,
          barMaxWidth: 6,
          z,
        },
        {
          name: "MACD",
          type: "bar",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: macdHistData,
          barMaxWidth: 4,
          z,
        },
        {
          name: "DIF",
          type: "line",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: pad(series.macdDif),
          showSymbol: false,
          lineStyle: { color: "rgba(242,200,121,.8)", width: 1 },
          itemStyle: { color: "#f2c879" },
          z: 1,
        },
        {
          name: "DEA",
          type: "line",
          xAxisIndex: 2,
          yAxisIndex: 2,
          data: pad(series.macdDea),
          showSymbol: false,
          lineStyle: { color: "rgba(105,168,255,.72)", width: 1 },
          itemStyle: { color: "#69a8ff" },
          z: 1,
        },
      ],
    };
    return option;
  }

  function chartTooltip(params, model) {
    const first = Array.isArray(params) ? params[0] : params;
    if (!first) return "";
    const index = first.dataIndex;
    const date = model.allDates[index] || "";
    const isFuture = index > model.lastIndex;
    const priceDigits = 2;
    const rows = [];

    if (isFuture) {
      const point = model.points[index - model.historyLength];
      if (!point) return "";
      const predicted = num(point.price);
      const base = num(model.forecast?.base_price ?? model.closes[model.lastIndex]);
      const change = base ? ((predicted / base) - 1) * 100 : 0;
      rows.push(tipHeader(`${formatDate(date)} · 模型预测`));
      rows.push(tipRow("预测中枢", fmt(predicted, priceDigits), COLORS.gold));
      rows.push(tipRow("80% 区间", `${fmt(point.lower, priceDigits)} – ${fmt(point.upper, priceDigits)}`, COLORS.text));
      rows.push(tipRow("较当前价", `${fmtSigned(change, 2)}%`, change >= 0 ? COLORS.up : COLORS.down));
      return `<div class="chart-tip">${rows.join("")}</div>`;
    }

    const candle = model.candles[index];
    if (!candle) return "";
    const open = num(candle[0]);
    const close = num(candle[1]);
    const low = num(candle[2]);
    const high = num(candle[3]);
    const previous = index > 0 ? num(model.candles[index - 1]?.[1]) : null;
    const dayChange = previous ? ((close / previous) - 1) * 100 : null;
    const toneColor = close >= open ? COLORS.up : COLORS.down;

    rows.push(tipHeader(`${formatDate(date)} · 日线`));
    rows.push(
      `<div class="chart-tip__ohlc">
        <span>开 <b style="color:${toneColor}">${fmt(open, priceDigits)}</b></span>
        <span>高 <b>${fmt(high, priceDigits)}</b></span>
        <span>低 <b>${fmt(low, priceDigits)}</b></span>
        <span>收 <b style="color:${toneColor}">${fmt(close, priceDigits)}</b></span>
      </div>`
    );
    rows.push(tipRow("日涨跌", dayChange === null ? "--" : `${fmtSigned(dayChange, 2)}%`, dayChange === null ? COLORS.muted : dayChange >= 0 ? COLORS.up : COLORS.down));
    const volume = model.volumes[index]?.value;
    if (volume !== undefined) rows.push(tipRow("成交量", fmtCompact(volume), COLORS.muted));
    const ma5 = model.series.ma5[index];
    const ma20 = model.series.ma20[index];
    if (ma5 !== null || ma20 !== null) {
      rows.push(tipRow("MA5 / MA20", `${fmt(ma5, 2)} / ${fmt(ma20, 2)}`, COLORS.muted));
    }
    if (index === model.lastIndex && model.points.length) {
      rows.push(`<div class="chart-tip__note">右侧金色虚线为 AI 预测路径</div>`);
    }
    return `<div class="chart-tip">${rows.join("")}</div>`;
  }

  function tipHeader(text) {
    return `<div class="chart-tip__header">${escapeHtml(text)}</div>`;
  }

  function tipRow(label, value, color) {
    return `<div class="chart-tip__row"><span>${escapeHtml(label)}</span><b style="color:${color}">${escapeHtml(value)}</b></div>`;
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (character) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[character]));
  }

  function renderChart() {
    if (!state.chart) return;
    const option = buildChartOption();
    if (!option) return;
    state.chart.setOption(option, { notMerge: true });
  }

  // --------------------------------------------------------------------- run
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();