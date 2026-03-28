const els = {
  cpaCount: document.getElementById("cpaCount"),
  redisCount: document.getElementById("redisCount"),
  targetCount: document.getElementById("targetCount"),
  slotReservations: document.getElementById("slotReservations"),
  registerSuccess: document.getElementById("registerSuccess"),
  registerFailed: document.getElementById("registerFailed"),
  automationEnabled: document.getElementById("automationEnabled"),
  registrationRunning: document.getElementById("registrationRunning"),
  lastCheckAt: document.getElementById("lastCheckAt"),
  nextCheckAt: document.getElementById("nextCheckAt"),
  lastRedisCleanupAt: document.getElementById("lastRedisCleanupAt"),
  lastRegistrationAt: document.getElementById("lastRegistrationAt"),
  uploadSuccess: document.getElementById("uploadSuccess"),
  redisSaved: document.getElementById("redisSaved"),
  redisCleaned: document.getElementById("redisCleaned"),
  lastError: document.getElementById("lastError"),
  statusPill: document.getElementById("statusPill"),
  logList: document.getElementById("logList"),
  configForm: document.getElementById("configForm"),
  saveMessage: document.getElementById("saveMessage"),
  checkNowBtn: document.getElementById("checkNowBtn"),
  startRegisterBtn: document.getElementById("startRegisterBtn"),
  stopRegisterBtn: document.getElementById("stopRegisterBtn"),
  clearLogsBtn: document.getElementById("clearLogsBtn"),
  autoScrollBtn: document.getElementById("autoScrollBtn"),
  manualScrollBtn: document.getElementById("manualScrollBtn"),
  scrollBottomBtn: document.getElementById("scrollBottomBtn"),
};

const providerBlocks = Array.from(document.querySelectorAll("[data-provider-block]"));
const providerSelect = document.getElementById("registration_provider");
const pageType = document.body.dataset.page || "dashboard";
let autoScrollEnabled = true;

const fields = [
  "target_count",
  "check_interval_seconds",
  "redis_cleanup_interval_seconds",
  "proxy_url",
  "concurrent_workers",
  "automation_enabled",
  "registration_provider",
  "registration_email_note",
  "duckmail_api_key",
  "duckmail_preferred_domain",
  "duckmail_expires_in",
  "yyds_base_url",
  "yyds_api_key",
  "yyds_preferred_domain",
  "yyds_expires_in",
  "cpa_base_url",
  "cpa_management_key",
  "cpa_verify_tls",
  "upstash_rest_url",
  "upstash_rest_token",
  "upstash_key_prefix",
];

function toLocalTime(value) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function setStatusPill(state) {
  const lastError = state.last_error || "";
  if (lastError) {
    els.statusPill.className = "status-pill alert";
    els.statusPill.textContent = "Attention";
    return;
  }
  if (state.registration_running) {
    els.statusPill.className = "status-pill running";
    els.statusPill.textContent = "Running";
    return;
  }
  els.statusPill.className = "status-pill idle";
  els.statusPill.textContent = "Idle";
}

function renderLogs(logs) {
  if (!els.logList) return;
  els.logList.innerHTML = "";
  if (!logs.length) {
    els.logList.innerHTML = '<div class="log-item"><span class="log-time">-</span><div>当前还没有日志。</div></div>';
    if (autoScrollEnabled) {
      els.logList.scrollTop = els.logList.scrollHeight;
    }
    return;
  }
  logs.forEach((item) => {
    const wrapper = document.createElement("div");
    wrapper.className = "log-item";
    wrapper.innerHTML = `
      <span class="log-time">${toLocalTime(item.time)}</span>
      <div>${item.message}</div>
    `;
    els.logList.appendChild(wrapper);
  });
  if (autoScrollEnabled) {
    requestAnimationFrame(() => {
      els.logList.scrollTop = els.logList.scrollHeight;
    });
  }
}

function updateScrollButtons() {
  if (!els.autoScrollBtn || !els.manualScrollBtn) return;
  els.autoScrollBtn.classList.toggle("active", autoScrollEnabled);
  els.manualScrollBtn.classList.toggle("active", !autoScrollEnabled);
}

function scrollLogsToBottom() {
  if (!els.logList) return;
  els.logList.scrollTop = els.logList.scrollHeight;
}

function updateProviderBlocks() {
  if (!providerSelect) return;
  const provider = providerSelect?.value || "tempmail_lol";
  providerBlocks.forEach((block) => {
    const matches = block.dataset.providerBlock === provider;
    block.classList.toggle("active", matches);
  });
}

function renderStats(payload) {
  if (!els.cpaCount) return;
  const state = payload.state;
  els.cpaCount.textContent = state.current_cpa_count ?? 0;
  els.redisCount.textContent = state.current_redis_count ?? 0;
  els.targetCount.textContent = state.target_count ?? 0;
  els.slotReservations.textContent = state.slot_reservations ?? 0;
  els.registerSuccess.textContent = state.total_registered_success ?? 0;
  els.registerFailed.textContent = state.total_registered_failed ?? 0;
  els.automationEnabled.textContent = state.automation_enabled ? "开启" : "关闭";
  els.registrationRunning.textContent = state.registration_running ? "运行中" : "空闲";
  els.lastCheckAt.textContent = toLocalTime(state.last_check_at);
  els.nextCheckAt.textContent = toLocalTime(state.next_check_at);
  if (els.lastRedisCleanupAt) {
    els.lastRedisCleanupAt.textContent = toLocalTime(state.last_redis_cleanup_at);
  }
  els.lastRegistrationAt.textContent = toLocalTime(state.last_registration_at);
  els.uploadSuccess.textContent = state.total_uploaded_success ?? 0;
  els.redisSaved.textContent = state.total_redis_saved ?? 0;
  if (els.redisCleaned) {
    els.redisCleaned.textContent = state.total_redis_cleaned ?? 0;
  }
  els.lastError.textContent = state.last_error || "-";
  setStatusPill(state);
  renderLogs(payload.logs || []);
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `Request failed: ${response.status}`);
  }
  return response.json();
}

async function loadStats() {
  if (pageType !== "dashboard") return;
  const payload = await fetchJson("/api/stats");
  renderStats(payload);
}

async function loadConfig() {
  if (!els.configForm && !providerSelect) return;
  const config = await fetchJson("/api/config");
  fields.forEach((field) => {
    const el = document.getElementById(field);
    if (!el) return;
    if (el.type === "checkbox") {
      el.checked = Boolean(config[field]);
    } else {
      el.value = config[field] ?? "";
    }
  });
  updateProviderBlocks();
}

function readConfigForm() {
  const payload = {};
  fields.forEach((field) => {
    const el = document.getElementById(field);
    if (!el) return;
    if (el.type === "checkbox") {
      payload[field] = el.checked;
    } else if (el.type === "number") {
      payload[field] = Number(el.value);
    } else {
      payload[field] = el.value;
    }
  });
  return payload;
}

async function saveConfig(event) {
  event.preventDefault();
  els.saveMessage.textContent = "正在保存...";
  try {
    await fetchJson("/api/config", {
      method: "PUT",
      body: JSON.stringify(readConfigForm()),
    });
    els.saveMessage.textContent = "配置已保存";
    await loadStats();
  } catch (error) {
    els.saveMessage.textContent = `保存失败: ${error.message}`;
  }
}

async function bindActions() {
  if (els.configForm) {
    els.configForm.addEventListener("submit", saveConfig);
  }
  providerSelect?.addEventListener("change", updateProviderBlocks);

  if (els.checkNowBtn) {
    els.checkNowBtn.addEventListener("click", async () => {
      await fetchJson("/api/check-now", { method: "POST" });
      await loadStats();
    });
  }

  if (els.startRegisterBtn) {
    els.startRegisterBtn.addEventListener("click", async () => {
      await fetchJson("/api/start-registration", { method: "POST" });
      await loadStats();
    });
  }

  if (els.stopRegisterBtn) {
    els.stopRegisterBtn.addEventListener("click", async () => {
      await fetchJson("/api/stop-registration", { method: "POST" });
      await loadStats();
    });
  }

  if (els.clearLogsBtn) {
    els.clearLogsBtn.addEventListener("click", async () => {
      await fetchJson("/api/logs/clear", { method: "POST" });
      await loadStats();
    });
  }

  if (els.autoScrollBtn) {
    els.autoScrollBtn.addEventListener("click", () => {
      autoScrollEnabled = true;
      updateScrollButtons();
      scrollLogsToBottom();
    });
  }

  if (els.manualScrollBtn) {
    els.manualScrollBtn.addEventListener("click", () => {
      autoScrollEnabled = false;
      updateScrollButtons();
    });
  }

  if (els.scrollBottomBtn) {
    els.scrollBottomBtn.addEventListener("click", () => {
      scrollLogsToBottom();
    });
  }
}

async function boot() {
  await bindActions();
  updateScrollButtons();
  if (pageType === "config") {
    await loadConfig();
    updateProviderBlocks();
  }
  if (pageType === "dashboard") {
    await loadStats();
    setInterval(() => {
      loadStats().catch((error) => {
        console.error(error);
      });
    }, 1500);
  }
}

boot().catch((error) => {
  console.error(error);
  els.saveMessage.textContent = `初始化失败: ${error.message}`;
});
