const adminTokenInput = document.querySelector("#admin-token");
const adminOperatorInput = document.querySelector("#admin-operator");
const adminFeedback = document.querySelector("#admin-feedback");
const retentionInput = document.querySelector("#retention-days");
const knowledgeFileInput = document.querySelector("#knowledge-file");
const knowledgeUploadButton = document.querySelector("#knowledge-upload-button");
const knowledgeDropzone = document.querySelector("#knowledge-dropzone");
const knowledgeProgress = document.querySelector("#knowledge-upload-progress");
const knowledgeProgressTrack = document.querySelector("#knowledge-progress-track");
const knowledgeProgressBar = document.querySelector("#knowledge-progress-bar");
const knowledgeProgressLabel = document.querySelector("#knowledge-progress-label");
const knowledgeProgressValue = document.querySelector("#knowledge-progress-value");
const revenueFeedback = document.querySelector("#revenue-feedback");
const publishAllRatesButton = document.querySelector("#publish-all-rates");
const MAX_MANUAL_SIZE = 50 * 1024 * 1024;
const SUPPORTED_MANUAL_EXTENSIONS = new Set(["md", "txt", "docx"]);
let selectedKnowledgeFile = null;
let knowledgeUploadInProgress = false;
let currentRecommendations = [];

function createElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function setAdminFeedback(message, isError = false) {
  adminFeedback.textContent = message;
  adminFeedback.className = `admin-feedback${isError ? " error" : ""}`;
}

function setRevenueFeedback(message, isError = false) {
  revenueFeedback.textContent = message;
  revenueFeedback.className = `revenue-feedback${isError ? " error" : ""}`;
}

function adminErrorMessage(status, payload = {}) {
  const statusMessages = {
    400: "管理请求参数不正确",
    401: "管理 Token 无效，请检查后端 HOTEL_ADMIN_TOKEN 配置",
    403: "当前账号没有管理权限",
    404: "管理接口不存在，请重新启动已更新的后端服务",
    409: "当前数据状态冲突，请刷新后重试",
    413: "业务手册超过 50 MB 限制",
    422: "提交的数据未通过校验",
    500: "后端处理失败，请查看服务日志",
    502: "PMS 未确认发布成功，价格没有标记为已发布",
    503: "管理服务暂时不可用",
  };
  const detail = typeof payload.detail === "string" ? payload.detail : "";
  const detailMessages = {
    "admin authentication required": "需要管理员认证，请输入正确的管理 Token",
    "invalid admin token": "管理凭据无效，请检查管理 Token",
    "insufficient admin scope": "当前管理员没有执行此操作的权限",
    "admin rate limit exceeded": "管理请求过于频繁，请稍后重试",
  };
  if (detailMessages[detail]) return detailMessages[detail];
  if (detail && detail !== "Not Found") return detail;
  return statusMessages[status] || `管理接口请求失败（HTTP ${status}）`;
}

async function adminRequest(path, options = {}) {
  const token = adminTokenInput.value.trim();
  if (!token) throw new Error("请先输入管理 Token");
  const headers = {
    "X-Admin-Token": token,
    ...(typeof options.body === "string" ? {"Content-Type": "application/json"} : {}),
    ...(options.headers || {}),
  };
  const response = await fetch(path, {...options, headers});
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(adminErrorMessage(response.status, payload));
  }
  return payload;
}

function formatValue(value) {
  return JSON.stringify(value ?? {}, null, 2);
}

function emptyState(icon, title, description) {
  const fragment = document.createDocumentFragment();
  fragment.append(
    createElement("div", "empty-icon", icon),
    createElement("strong", "", title),
    createElement("span", "", description),
  );
  return fragment;
}

function renderApprovals(approvals) {
  const pending = approvals.filter((item) => item.status === "pending");
  const container = document.querySelector("#approval-list");
  document.querySelector("#approval-count").textContent = pending.length;
  document.querySelector("#nav-approval-count").textContent = pending.length;
  document.querySelector("#metric-approvals").textContent = pending.length;
  container.replaceChildren();
  container.classList.toggle("empty-state", pending.length === 0);
  if (!pending.length) {
    container.append(emptyState("✓", "暂无待处理审批", "新的高风险请求会出现在这里"));
    return;
  }

  pending.forEach((approval) => {
    const card = createElement("article", "approval-card");
    card.dataset.approvalId = approval.id;
    const heading = createElement("div", "record-heading");
    heading.append(
      createElement("h3", "", approval.action),
      createElement("span", "", "等待审批"),
    );
    const requestText = createElement(
      "p",
      "",
      `住客请求：${approval.payload?.message || "无请求摘要"}`,
    );
    const parameters = createElement("pre", "", formatValue(approval.payload?.parameters));
    const reason = createElement("input", "approval-reason");
    reason.placeholder = "填写审批理由（至少 2 个字符）";
    const actions = createElement("div", "record-actions");
    const reject = createElement("button", "reject", "拒绝请求");
    reject.type = "button";
    reject.dataset.approvalDecision = "rejected";
    const approve = createElement("button", "", "批准并入队");
    approve.type = "button";
    approve.dataset.approvalDecision = "approved";
    actions.append(reject, approve);
    card.append(heading, requestText, parameters, reason, actions);
    container.append(card);
  });
}

function renderMarketEvents(events) {
  const container = document.querySelector("#event-list");
  document.querySelector("#event-count").textContent = `${events.length} 个`;
  document.querySelector("#nav-event-count").textContent = events.length;
  container.replaceChildren();
  container.classList.toggle("empty-state", events.length === 0);
  if (!events.length) {
    container.append(emptyState("↗", "尚未发现已核验事件", "可立即扫描，或等待后台定时任务"));
    return;
  }
  events.forEach((event) => {
    const card = createElement("article", "market-event-card");
    const heading = createElement("div", "record-heading");
    heading.append(
      createElement("h3", "", event.title),
      createElement("span", "", `影响 ${Math.round(event.impact_score * 100)}`),
    );
    card.append(
      heading,
      createElement(
        "p",
        "",
        `${event.start_date}${event.end_date && event.end_date !== event.start_date ? ` 至 ${event.end_date}` : ""} · ${event.venue}`,
      ),
      createElement("small", "", event.distance_note),
    );
    const sources = createElement("div", "event-sources");
    (event.evidence || []).forEach((source) => {
      const link = createElement("a", "", source.title);
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      sources.append(link);
    });
    card.append(sources);
    if (event.warnings?.length) {
      card.append(createElement("p", "record-warning", event.warnings.join("；")));
    }
    container.append(card);
  });
}

function renderPriceRecommendations(recommendations) {
  currentRecommendations = recommendations;
  const container = document.querySelector("#recommendation-list");
  document.querySelector("#recommendation-count").textContent = `${recommendations.length} 条`;
  const proposed = recommendations.filter((item) => item.status === "proposed");
  document.querySelector("#proposed-recommendation-count").textContent =
    `${proposed.length} 条待发布`;
  syncPublishButtonState();
  container.replaceChildren();
  container.classList.toggle("empty-state", recommendations.length === 0);
  if (!recommendations.length) {
    container.append(emptyState("¥", "暂无房价建议", "事件和 PMS 数据达到条件后生成"));
    return;
  }
  recommendations.forEach((item) => {
    const card = createElement("article", "recommendation-card");
    card.dataset.recommendationId = item.id;
    const heading = createElement("div", "record-heading");
    const statusText = item.status === "published" ? "已发布" : "待发布";
    const status = createElement(
      "span",
      item.status === "published" ? "published-badge" : "",
      `${statusText} · ${item.adjustment_percent >= 0 ? "+" : ""}${Math.round(item.adjustment_percent * 100)}%`,
    );
    heading.append(
      createElement("h3", "", `${item.stay_date} · ${item.room_type_name}`),
      status,
    );
    const price = createElement("div", "recommendation-price");
    price.append(
      createElement("del", "", `¥${item.standard_rate}`),
      createElement("strong", "", `¥${item.suggested_rate}`),
      createElement("small", "", `置信度 ${Math.round(item.confidence * 100)}%`),
    );
    const editor = createElement("div", "recommendation-editor");
    const rateInput = createElement("input", "recommendation-rate-input");
    rateInput.type = "number";
    rateInput.min = "1";
    rateInput.step = "1";
    rateInput.value = String(item.suggested_rate);
    rateInput.setAttribute("aria-label", `${item.stay_date} ${item.room_type_name} 修改价`);
    const updateButton = createElement("button", "", "修改建议价");
    updateButton.type = "button";
    updateButton.dataset.updateRecommendation = item.id;
    editor.append(createElement("span", "", "¥"), rateInput, updateButton);
    const publication = item.status === "published"
      ? `已由 ${item.published_by || "管理员"} 发布到 ${item.publish_result?.simulated ? "模拟 PMS" : "PMS"}`
      : "未发布到 PMS，需经理人工确认";
    card.append(
      heading,
      createElement("p", "", item.event_title),
      price,
      editor,
      createElement("small", "", item.reason),
      createElement(
        "p",
        item.status === "published" ? "record-published" : "record-warning",
        publication,
      ),
    );
    container.append(card);
  });
}

function syncPublishButtonState() {
  const proposedCount = currentRecommendations.filter(
    (item) => item.status === "proposed",
  ).length;
  publishAllRatesButton.disabled = proposedCount === 0;
  publishAllRatesButton.textContent = proposedCount
    ? "一键发布到 PMS"
    : currentRecommendations.length
      ? "已全部发布"
      : "暂无待发布价格";
}

function renderExecutions(executions) {
  const container = document.querySelector("#execution-list");
  document.querySelector("#execution-count").textContent = executions.length;
  container.replaceChildren();
  container.classList.toggle("empty-state", executions.length === 0);
  if (!executions.length) {
    container.append(emptyState("↻", "暂无执行任务", "批准后的任务会进入持久化队列"));
    return;
  }

  executions.forEach((execution) => {
    const row = createElement("article", "execution-row");
    const main = createElement("div", "execution-main");
    main.append(
      createElement("h3", "", execution.action),
      createElement("p", "", `任务编号：${execution.id}`),
      createElement("pre", "", formatValue(execution.result || execution.last_error)),
    );
    const side = createElement("div", "execution-side");
    side.append(
      createElement("span", "status-badge", execution.status),
      createElement("small", "", `尝试 ${execution.attempts}/${execution.max_attempts}`),
    );
    if (execution.status === "failed") {
      const retry = createElement("button", "", "重新入队");
      retry.type = "button";
      retry.dataset.retryExecution = execution.id;
      side.append(retry);
    }
    row.append(main, side);
    container.append(row);
  });
}

const TASK_CATEGORY_NAMES = {
  room_service: "客房服务",
  facility: "设施与接送",
  transfer: "礼宾接送",
  complaint: "投诉处理",
};

const TASK_STATUS_NAMES = {
  created: "待处理",
  in_progress: "处理中",
  completed: "已完成",
  cancelled: "已取消",
};

function renderServiceTasks(tasks) {
  const container = document.querySelector("#service-task-list");
  document.querySelector("#service-task-count").textContent = tasks.length;
  document.querySelector("#nav-task-count").textContent = tasks.length;
  document.querySelector("#metric-service-tasks").textContent = tasks.length;
  container.replaceChildren();
  container.classList.toggle("empty-state", tasks.length === 0);
  if (!tasks.length) {
    container.append(
      emptyState("□", "暂无服务任务", "住客提交的普通服务需求会出现在这里"),
    );
    return;
  }

  tasks.forEach((task) => {
    const row = createElement("article", "execution-row service-task-row");
    const main = createElement("div", "execution-main");
    const category = TASK_CATEGORY_NAMES[task.category] || task.category;
    main.append(
      createElement("h3", "", `${category} · ${task.summary || "未提供任务摘要"}`),
      createElement(
        "p",
        "",
        `工单：${task.id} · 会话：${task.session_id} · ${task.created_at}`,
      ),
    );
    const operational = {};
    if (task.payload?.room) operational.room = task.payload.room;
    if (task.payload?.guest_id) operational.guest_id = task.payload.guest_id;
    if (Object.keys(operational).length) {
      main.append(createElement("pre", "", formatValue(operational)));
    }
    const side = createElement("div", "execution-side");
    side.append(
      createElement(
        "span",
        `status-badge task-${task.status}`,
        TASK_STATUS_NAMES[task.status] || task.status,
      ),
    );
    row.append(main, side);
    container.append(row);
  });
}

function renderAudit(events) {
  const container = document.querySelector("#audit-list");
  document.querySelector("#audit-count").textContent = events.length;
  document.querySelector("#metric-audit").textContent = events.length;
  container.replaceChildren();
  container.classList.toggle("empty-state", events.length === 0);
  if (!events.length) {
    container.append(emptyState("◎", "暂无审计记录", "审批、重试和策略修改会记录在这里"));
    return;
  }

  events.forEach((event) => {
    const item = createElement("article", "audit-item");
    const identity = createElement("div", "");
    identity.append(
      createElement("h3", "", event.event_type),
      createElement("time", "", event.created_at),
    );
    item.append(
      createElement("i", "audit-dot"),
      identity,
      createElement("pre", "", formatValue(event.detail)),
    );
    container.append(item);
  });
}

function formatFileSize(size) {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

function setKnowledgeProgress(label, {percent = null, indeterminate = false, state = ""} = {}) {
  knowledgeProgress.hidden = false;
  knowledgeProgress.className = `knowledge-upload-progress${state ? ` ${state}` : ""}`;
  knowledgeProgressLabel.textContent = label;
  knowledgeProgressTrack.classList.toggle("indeterminate", indeterminate);
  if (indeterminate) {
    knowledgeProgressTrack.removeAttribute("aria-valuenow");
    knowledgeProgressValue.textContent = "处理中";
    knowledgeProgressBar.style.width = "";
    return;
  }
  const safePercent = Math.max(0, Math.min(percent ?? 0, 100));
  knowledgeProgressTrack.setAttribute("aria-valuenow", String(safePercent));
  knowledgeProgressValue.textContent = `${safePercent}%`;
  knowledgeProgressBar.style.width = `${safePercent}%`;
}

function selectKnowledgeFile(file) {
  const selection = document.querySelector("#knowledge-file-selection");
  knowledgeProgress.hidden = true;
  knowledgeProgress.className = "knowledge-upload-progress";
  selectedKnowledgeFile = null;
  selection.className = "knowledge-file-selection";
  if (!file) {
    selection.textContent = "尚未选择文件";
    knowledgeUploadButton.disabled = true;
    return;
  }

  const extension = file.name.split(".").pop()?.toLowerCase() || "";
  let validationError = "";
  if (!SUPPORTED_MANUAL_EXTENSIONS.has(extension)) {
    validationError = "仅支持 Markdown、TXT 和 DOCX 格式";
  } else if (file.size === 0) {
    validationError = "业务手册不能为空";
  } else if (file.size > MAX_MANUAL_SIZE) {
    validationError = "业务手册超过 50 MB，无法上传";
  }
  if (validationError) {
    selection.textContent = `${file.name} · ${validationError}`;
    selection.classList.add("invalid");
    knowledgeUploadButton.disabled = true;
    setAdminFeedback(validationError, true);
    return;
  }

  selectedKnowledgeFile = file;
  selection.textContent = `${file.name} · ${formatFileSize(file.size)} · 已准备`;
  selection.classList.add("has-file");
  knowledgeUploadButton.disabled = false;
  setAdminFeedback(`已选择 ${file.name}，点击按钮后将上传并更新知识库`);
}

function uploadKnowledgeManual(file) {
  const token = adminTokenInput.value.trim();
  if (!token) return Promise.reject(new Error("请先输入管理 Token"));
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("PUT", "/api/v1/admin/knowledge/manuals");
    request.responseType = "json";
    request.setRequestHeader("X-Admin-Token", token);
    request.setRequestHeader("X-Manual-Filename", encodeURIComponent(file.name));
    request.upload.addEventListener("progress", (event) => {
      if (!event.lengthComputable) {
        setKnowledgeProgress(`正在上传 ${file.name}`, {indeterminate: true});
        return;
      }
      const percent = Math.round((event.loaded / event.total) * 100);
      setKnowledgeProgress(`正在上传 ${file.name}`, {percent});
    });
    request.upload.addEventListener("load", () => {
      setKnowledgeProgress("文件上传完成，正在解析并构建知识索引", {
        indeterminate: true,
      });
    });
    request.addEventListener("load", () => {
      const payload = request.response || {};
      if (request.status >= 200 && request.status < 300) {
        resolve(payload);
        return;
      }
      reject(new Error(adminErrorMessage(request.status, payload)));
    });
    request.addEventListener("error", () => {
      reject(new Error("网络连接失败，业务手册未更新"));
    });
    request.addEventListener("abort", () => {
      reject(new Error("业务手册上传已取消"));
    });
    request.send(file);
  });
}

function renderKnowledge(payload) {
  const documents = payload.documents || [];
  const container = document.querySelector("#knowledge-document-list");
  const statusDot = document.querySelector("#knowledge-status-dot");
  const activeCollection = payload.index?.active_collection;
  const activeVersion = payload.index?.active_version;
  const indexReady = Boolean(payload.index?.available && activeCollection);
  statusDot.className = indexReady ? "online" : "offline";
  document.querySelector("#knowledge-version").textContent =
    activeVersion || activeCollection || payload.index?.error || "尚未部署";
  document.querySelector("#knowledge-document-count").textContent =
    `${documents.length} 个文件`;
  container.replaceChildren();
  if (!documents.length) {
    const empty = createElement("div", "empty-state");
    empty.append(emptyState("◇", "暂无业务手册", "选择文件上传后将自动创建知识索引"));
    container.append(empty);
    return;
  }
  documents.forEach((document) => {
    const row = createElement("article", "knowledge-document-row");
    const detail = createElement("div", "");
    detail.append(
      createElement("strong", "", document.filename),
      createElement("small", "", `${formatFileSize(document.size)} · 可上传同名文件替换`),
    );
    const updated = createElement(
      "time",
      "",
      new Date(document.updated_at).toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      }),
    );
    row.append(createElement("i", "", document.format), detail, updated);
    container.append(row);
  });
}

function setHealthIndicator(id, healthy) {
  document.querySelector(`#${id}`).className = healthy ? "online" : "offline";
}

async function loadReadiness() {
  const statusDot = document.querySelector("#sidebar-status-dot");
  const statusText = document.querySelector("#sidebar-status-text");
  try {
    const response = await fetch("/health/ready");
    const health = await response.json();
    setHealthIndicator("health-model", health.model);
    setHealthIndicator("health-knowledge", health.knowledge);
    setHealthIndicator("health-memory", health.short_memory);
    setHealthIndicator("health-mysql", health.mysql);
    document.querySelector("#health-memory-label").textContent =
      health.short_memory_backend === "redis" ? "Redis 记忆" : "进程记忆";
    document.querySelector("#health-score").textContent = health.ready ? "全部正常" : "部分异常";
    statusDot.className = health.ready ? "online" : "offline";
    statusText.textContent = health.ready ? "全部服务正常" : "部分服务异常";
  } catch {
    ["health-model", "health-knowledge", "health-memory", "health-mysql"].forEach((id) => {
      setHealthIndicator(id, false);
    });
    document.querySelector("#health-score").textContent = "无法连接";
    statusDot.className = "offline";
    statusText.textContent = "服务连接失败";
  }
}

async function loadAdminData() {
  if (!adminTokenInput.value.trim()) {
    // 管理凭据不能写入静态页面；未输入时停止请求，避免页面加载即产生一组无效 401。
    setAdminFeedback("请输入管理 Token，然后点击“刷新数据”完成身份验证");
    setRevenueFeedback("完成管理员认证后，可扫描市场事件并查看房价建议");
    return;
  }
  setAdminFeedback("正在同步服务任务、审批、执行和审计数据…");
  try {
    const [
      approvals,
      serviceTasks,
      executions,
      audit,
      retention,
      knowledge,
      marketEvents,
      recommendations,
    ] = await Promise.all([
      adminRequest("/api/v1/admin/approvals"),
      adminRequest("/api/v1/admin/service-tasks?limit=100"),
      adminRequest("/api/v1/admin/executions?limit=50"),
      adminRequest("/api/v1/admin/audit?limit=30"),
      adminRequest("/api/v1/admin/settings/retention"),
      adminRequest("/api/v1/admin/knowledge/manuals"),
      adminRequest("/api/v1/admin/revenue/events"),
      adminRequest("/api/v1/admin/revenue/recommendations"),
    ]);
    renderApprovals(approvals);
    renderServiceTasks(serviceTasks);
    renderExecutions(executions);
    renderAudit(audit);
    renderKnowledge(knowledge);
    renderMarketEvents(marketEvents);
    renderPriceRecommendations(recommendations);
    retentionInput.value = retention.conversation_retention_days;
    document.querySelector("#last-updated").textContent =
      `最近同步 ${new Date().toLocaleTimeString("zh-CN", {hour: "2-digit", minute: "2-digit"})}`;
    setAdminFeedback(`数据同步完成；住客会话退房后继续保留 ${retention.post_stay_memory_days} 天`);
  } catch (error) {
    setAdminFeedback(error instanceof Error ? error.message : "管理数据加载失败", true);
  }
}

document.querySelector("#admin-refresh").addEventListener("click", loadAdminData);

adminTokenInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    loadAdminData();
  }
});

document.querySelector("#revenue-scan").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = "扫描并核验中…";
  setRevenueFeedback("正在联网检索并核验日期、场馆和来源，通常需要 20–60 秒…");
  setAdminFeedback("正在检索长沙未来事件，并核对日期、场馆和来源…");
  try {
    const result = await adminRequest("/api/v1/admin/revenue/scan", {method: "POST"});
    await loadAdminData();
    setAdminFeedback(
      `扫描完成：发现 ${result.events_found} 个事件，生成 ${result.recommendations_created} 条建议`,
    );
    setRevenueFeedback(
      `扫描完成：发现 ${result.events_found} 个事件，生成 ${result.recommendations_created} 条建议`,
    );
  } catch (error) {
    const message = error instanceof Error ? error.message : "事件扫描失败";
    setAdminFeedback(message, true);
    setRevenueFeedback(message, true);
  } finally {
    button.disabled = false;
    button.textContent = "立即扫描热点";
  }
});

document.querySelector("#recommendation-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-update-recommendation]");
  if (!button) return;
  const card = button.closest("[data-recommendation-id]");
  const input = card.querySelector(".recommendation-rate-input");
  const suggestedRate = Number.parseFloat(input.value);
  if (!Number.isFinite(suggestedRate) || suggestedRate <= 0) {
    setRevenueFeedback("请输入有效的建议价", true);
    return;
  }
  button.disabled = true;
  try {
    await adminRequest(
      `/api/v1/admin/revenue/recommendations/${button.dataset.updateRecommendation}`,
      {
        method: "PUT",
        body: JSON.stringify({suggested_rate: suggestedRate}),
      },
    );
    await loadAdminData();
    setRevenueFeedback(`建议价已修改为 ¥${suggestedRate}，等待发布到 PMS`);
  } catch (error) {
    setRevenueFeedback(error instanceof Error ? error.message : "建议价修改失败", true);
  } finally {
    button.disabled = false;
  }
});

publishAllRatesButton.addEventListener("click", async () => {
  const proposed = currentRecommendations.filter((item) => item.status === "proposed");
  if (!proposed.length) return;
  const confirmed = window.confirm(
    `确认将 ${proposed.length} 条日期房价发布到 PMS？此操作会改变酒店售卖价格。`,
  );
  if (!confirmed) return;
  publishAllRatesButton.disabled = true;
  publishAllRatesButton.textContent = "发布中…";
  setRevenueFeedback(`正在向 PMS 发布 ${proposed.length} 条价格…`);
  try {
    const result = await adminRequest("/api/v1/admin/revenue/recommendations/publish", {
      method: "POST",
      body: JSON.stringify({
        recommendation_ids: proposed.map((item) => item.id),
      }),
    });
    await loadAdminData();
    const destination = result.simulated ? "模拟 PMS" : "PMS";
    setRevenueFeedback(
      `已发布到${destination}：${result.published} 条建议合并为 ${result.rates_published} 条日期房价`,
    );
  } catch (error) {
    setRevenueFeedback(error instanceof Error ? error.message : "PMS 发布失败", true);
  } finally {
    syncPublishButtonState();
  }
});

document.querySelector("#approvals").addEventListener("click", async (event) => {
  const decisionButton = event.target.closest("[data-approval-decision]");
  if (!decisionButton) return;
  try {
    const card = decisionButton.closest("[data-approval-id]");
    const reason = card.querySelector(".approval-reason").value.trim();
    if (reason.length < 2) throw new Error("审批理由至少需要 2 个字符");
    await adminRequest(`/api/v1/admin/approvals/${card.dataset.approvalId}`, {
      method: "POST",
      body: JSON.stringify({
        decision: decisionButton.dataset.approvalDecision,
        reason,
        operator: adminOperatorInput.value.trim() || "admin",
      }),
    });
    setAdminFeedback("审批决定已保存；批准任务将由独立 Worker 执行");
    await loadAdminData();
  } catch (error) {
    setAdminFeedback(error instanceof Error ? error.message : "审批操作失败", true);
  }
});

document.querySelector("#executions").addEventListener("click", async (event) => {
  const retryButton = event.target.closest("[data-retry-execution]");
  if (!retryButton) return;
  try {
    await adminRequest(
      `/api/v1/admin/executions/${retryButton.dataset.retryExecution}/retry`,
      {method: "POST"},
    );
    setAdminFeedback("失败任务已重新入队");
    await loadAdminData();
  } catch (error) {
    setAdminFeedback(error instanceof Error ? error.message : "任务重试失败", true);
  }
});

document.querySelector("#retention-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await adminRequest("/api/v1/admin/settings/retention", {
      method: "PUT",
      body: JSON.stringify({
        conversation_retention_days: Number.parseInt(retentionInput.value, 10),
      }),
    });
    setAdminFeedback("对话保留策略已保存");
  } catch (error) {
    setAdminFeedback(error instanceof Error ? error.message : "策略保存失败", true);
  }
});

knowledgeFileInput.addEventListener("change", () => {
  selectKnowledgeFile(knowledgeFileInput.files?.[0] || null);
});

knowledgeDropzone.addEventListener("dragenter", (event) => {
  event.preventDefault();
  if (!knowledgeUploadInProgress) knowledgeDropzone.classList.add("drag-active");
});

knowledgeDropzone.addEventListener("dragover", (event) => {
  event.preventDefault();
  if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
});

knowledgeDropzone.addEventListener("dragleave", (event) => {
  if (!knowledgeDropzone.contains(event.relatedTarget)) {
    knowledgeDropzone.classList.remove("drag-active");
  }
});

knowledgeDropzone.addEventListener("drop", (event) => {
  event.preventDefault();
  knowledgeDropzone.classList.remove("drag-active");
  if (knowledgeUploadInProgress) return;
  selectKnowledgeFile(event.dataTransfer?.files?.[0] || null);
});

document.querySelector("#knowledge-upload-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = selectedKnowledgeFile;
  if (!file) return;
  knowledgeUploadInProgress = true;
  knowledgeFileInput.disabled = true;
  knowledgeDropzone.classList.add("uploading");
  knowledgeUploadButton.disabled = true;
  knowledgeUploadButton.textContent = "正在更新知识库…";
  setKnowledgeProgress(`正在上传 ${file.name}`, {percent: 0});
  setAdminFeedback(`正在上传 ${file.name} 并更新知识库，请勿重复提交…`);
  try {
    const result = await uploadKnowledgeManual(file);
    setKnowledgeProgress("知识索引更新完成", {percent: 100, state: "success"});
    selectedKnowledgeFile = null;
    knowledgeFileInput.value = "";
    const selection = document.querySelector("#knowledge-file-selection");
    selection.textContent = `${file.name} · 更新成功`;
    selection.className = "knowledge-file-selection has-file";
    await loadAdminData();
    const action = result.replaced ? "替换" : "上传";
    setAdminFeedback(
      `${file.name} 已${action}，知识库已切换到版本 ${result.index?.version || "最新版本"}`,
    );
    await loadReadiness();
  } catch (error) {
    setKnowledgeProgress("更新状态未确认，请刷新后再决定是否重试", {
      percent: 100,
      state: "error",
    });
    setAdminFeedback(error instanceof Error ? error.message : "业务手册更新失败", true);
  } finally {
    knowledgeUploadInProgress = false;
    knowledgeFileInput.disabled = false;
    knowledgeDropzone.classList.remove("uploading");
    knowledgeUploadButton.textContent = "上传并更新知识库";
    knowledgeUploadButton.disabled = !selectedKnowledgeFile;
  }
});

document.querySelectorAll(".admin-sidebar nav a").forEach((link) => {
  link.addEventListener("click", () => {
    document.querySelectorAll(".admin-sidebar nav a").forEach((item) => {
      item.classList.toggle("active", item === link);
    });
  });
});

loadReadiness();
loadAdminData();
