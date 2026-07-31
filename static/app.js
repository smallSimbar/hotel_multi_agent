const form = document.querySelector("#chat");
const messageInput = document.querySelector("#message");
const submitButton = document.querySelector("#submit-button");
const conversation = document.querySelector("#conversation");
const charCount = document.querySelector("#char-count");
const stayDialog = document.querySelector("#stay-dialog");
const guestIdInput = document.querySelector("#guest-id");
const roomInput = document.querySelector("#room-number");
const checkInInput = document.querySelector("#check-in-date");
const checkOutInput = document.querySelector("#check-out-date");
const memoryConsentInput = document.querySelector("#memory-consent");
const serviceDialog = document.querySelector("#service-dialog");
const serviceFacts = document.querySelector("#service-facts");
const serviceActions = document.querySelector("#service-actions");
const transferForm = document.querySelector("#transfer-form");

let sessionId = localStorage.getItem("hotel-session-id")
  || sessionStorage.getItem("hotel-session-id")
  || crypto.randomUUID();
localStorage.setItem("hotel-session-id", sessionId);
sessionStorage.removeItem("hotel-session-id");

const SERVICE_CATALOG = {
  breakfast: {
    icon: "☕",
    kicker: "DINING",
    title: "早餐服务",
    description: "用餐安排与早餐权益说明",
    facts: [
      ["供应时间", "07:00–10:00", "节假日调整以餐厅当日通知为准"],
      ["用餐地点", "2 楼云庭餐厅", "请携带房卡或按餐厅要求核验"],
      ["早餐价格", "以餐厅当日公示为准", "系统不展示未经酒店确认的固定价格"],
      ["房价是否含早", "以订单确认页为准", "不同房价方案包含的早餐份数可能不同"],
    ],
    notice: "儿童收费、临时营业调整及加购价格，请向云庭餐厅或前台当日确认。",
    actions: [
      {label: "咨询儿童早餐", message: "请只说明儿童早餐的收费确认方式。"},
      {label: "咨询早餐加购", message: "请只说明早餐加购价格应如何确认。"},
    ],
  },
  room: {
    icon: "▦",
    kicker: "IN-ROOM SERVICE",
    title: "客房用品",
    description: "常用物品补充与客房清洁",
    facts: [
      ["可申请用品", "毛巾、饮用水、拖鞋、基础洗漱用品", "实际数量以客房部库存为准"],
      ["配送位置", "当前入住房间", "填写房间号后可减少人工核对"],
      ["客房清洁", "可预约清洁", "具体时间由客房部确认"],
      ["特殊情况", "遗失物或贵重物品请联系值班经理", "此类事项不通过普通用品工单处理"],
    ],
    notice: "请选择明确用品后再提交；系统不会因为打开本页面自动创建工单。",
    actions: [
      {label: "送两条毛巾", message: "请送两条毛巾到我的房间。"},
      {label: "补充饮用水", message: "请补充两瓶饮用水到我的房间。"},
      {label: "补充拖鞋", message: "请送两双拖鞋到我的房间。"},
      {label: "预约客房清洁", message: "我想预约客房清洁，请联系我确认时间。"},
    ],
  },
  facility: {
    icon: "◇",
    kicker: "HOTEL FACILITIES",
    title: "酒店设施",
    description: "位置、开放时间与使用条件",
    facts: [
      ["健身房", "5 楼 · 06:30–22:30", "临时关闭以当日现场通知为准"],
      ["游泳池", "5 楼 · 08:00–21:30", "儿童须由成年人陪同"],
      ["停车服务", "住店客人每间房免费登记 1 辆", "离场前请到前台登记车牌"],
      ["洗衣服务", "每日 10:00 前送洗可申请当日返还", "特殊面料以洗衣单确认为准"],
    ],
    notice: "访客或超额车辆收费、设施临时维护等动态信息，以酒店当日公示为准。",
    actions: [
      {label: "咨询设施临时开放情况", message: "请只说明如何确认酒店设施今天是否临时关闭。"},
      {label: "报告设施故障", compose: "我需要报告酒店设施故障："},
    ],
  },
  transfer: {
    icon: "✈",
    kicker: "TRANSFER SERVICE",
    title: "接送服务",
    description: "机场接送预约要求与需求登记",
    facts: [
      ["预约时限", "至少提前 1 天", "临时需求由礼宾部结合车辆情况确认"],
      ["需要信息", "航班号、日期时间、同行人数", "信息完整后才能登记需求"],
      ["服务价格", "由礼宾部确认", "系统不展示未经确认的一口价"],
      ["确认方式", "礼宾部最终确认车辆与费用", "提交需求不等于预约已经成功"],
    ],
    notice: "请勿填写身份证号、银行卡号、验证码或其他与接送无关的敏感信息。",
    transferForm: true,
    actions: [],
  },
};

const AGENT_NAMES = {
  pms_agent: "预订与房态",
  room_service_agent: "客房服务",
  facility_agent: "酒店设施",
  complaint_agent: "投诉处理",
  invoice_agent: "发票账单",
  faq_rag_agent: "酒店问答",
  human_check: "人工确认",
  flow_engine: "服务流程",
};

const STATUS_NAMES = {
  completed: "已完成",
  degraded: "部分完成",
  refused: "未执行",
  needs_approval: "等待酒店确认",
};

function createElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function hideWelcome() {
  document.querySelector("#welcome")?.remove();
}

function appendUserMessage(text) {
  hideWelcome();
  const row = createElement("article", "message-row user");
  const bubble = createElement("div", "message-bubble");
  bubble.append(createElement("p", "", text));
  row.append(bubble);
  conversation.append(row);
}

function appendLoading() {
  const row = createElement("article", "message-row assistant");
  row.id = "active-loading";
  row.append(createElement("div", "message-avatar", "AI"));
  const bubble = createElement("div", "message-bubble");
  const label = createElement("div", "agent-meta", "正在理解您的需求");
  const dots = createElement("div", "loading-dots");
  dots.innerHTML = "<i></i><i></i><i></i>";
  bubble.append(label, dots);
  row.append(bubble);
  conversation.append(row);
}

function updateLoading(message) {
  const label = document.querySelector("#active-loading .agent-meta");
  if (label) label.textContent = message;
}

function plainMessage(text = "") {
  return text
    .replace(/\*\*(.*?)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^#{1,6}\s+/gm, "");
}

function usefulDetails(data = {}) {
  const details = [];
  if (data.time && data.timezone) details.push(`${data.date || ""} ${data.time} · ${data.timezone}`.trim());
  if (data.weekday) details.push(data.weekday);
  if (data.work_order_id) details.push(`工单 ${data.work_order_id}`);
  if (data.work_order?.work_order_id) details.push(`工单 ${data.work_order.work_order_id}`);
  if (data.retriever) details.push("酒店知识库");
  return details;
}

function beginResponse(payload) {
  const row = createElement("article", "message-row assistant");
  row.append(createElement("div", "message-avatar", "AI"));
  const bubble = createElement("div", "message-bubble");

  payload.results.forEach((result, index) => {
    const block = createElement("section", "agent-result");
    const meta = createElement("div", "agent-meta");
    meta.append(
      createElement("strong", "", AGENT_NAMES[result.agent] || result.agent),
      createElement("span", "", STATUS_NAMES[result.status] || result.status),
    );
    const message = createElement("p", "streaming-text");
    message.dataset.streamIndex = String(index);
    block.append(meta, message);
    bubble.append(block);
  });

  row.append(bubble);
  conversation.append(row);
  return row;
}

function appendResponseDelta(row, index, text) {
  const message = row.querySelector(`[data-stream-index="${index}"]`);
  if (message) message.textContent += text;
}

function finalizeResponse(row, payload) {
  payload.results.forEach((result, index) => {
    const message = row.querySelector(`[data-stream-index="${index}"]`);
    const block = message?.closest(".agent-result");
    if (!message || !block) return;
    message.textContent = plainMessage(result.message);
    message.classList.remove("streaming-text");

    const details = usefulDetails(result.data);
    if (details.length) {
      const detailRow = createElement("div", "result-details");
      details.forEach((detail) => detailRow.append(createElement("span", "", detail)));
      block.append(detailRow);
    }

    if (result.sources?.length) {
      const sources = createElement("div", "source-list");
      result.sources.forEach((source) => {
        if (source.url) {
          const link = createElement("a", "", `${source.title} · 查看`);
          link.href = source.url;
          link.target = "_blank";
          link.rel = "noreferrer";
          sources.append(link);
        } else {
          const followup = createElement("button", "", `${source.title} · ${source.section}`);
          followup.type = "button";
          followup.dataset.followup = `请详细介绍“${source.section}”。`;
          sources.append(followup);
        }
      });
      block.append(sources);
    }
  });
}

function appendResponse(payload) {
  const row = beginResponse(payload);
  finalizeResponse(row, payload);
}

function appendError(message) {
  const row = createElement("article", "message-row assistant error-message");
  row.append(createElement("div", "message-avatar", "!"));
  const bubble = createElement("div", "message-bubble");
  bubble.append(createElement("p", "", message));
  row.append(bubble);
  conversation.append(row);
}

function appendHistoricalExchange(turn) {
  appendUserMessage(turn.request || "");
  const results = Array.isArray(turn.results) && turn.results.length
    ? turn.results
    : [{
        agent: "faq_rag_agent",
        intent: "faq",
        status: "completed",
        message: turn.response || "历史回复不可用",
      }];
  appendResponse({results});
}

function scrollToLatest() {
  conversation.scrollTo({top: conversation.scrollHeight, behavior: "smooth"});
}

function buildContext() {
  const context = {};
  if (guestIdInput.value.trim()) context.guest_id = guestIdInput.value.trim();
  if (roomInput.value.trim()) context.room = roomInput.value.trim();
  if (checkInInput.value) context.check_in_date = checkInInput.value;
  if (checkOutInput.value) context.check_out_date = checkOutInput.value;
  if (memoryConsentInput.checked) context.memory_consent = "granted";
  return context;
}

async function loadConversationHistory() {
  const requestedSession = sessionId;
  try {
    const response = await fetch(
      `/api/v1/chat/history/${encodeURIComponent(requestedSession)}`,
    );
    if (!response.ok) throw new Error();
    const history = await response.json();
    if (sessionId !== requestedSession || !Array.isArray(history) || !history.length) {
      return;
    }
    history.forEach(appendHistoricalExchange);
    scrollToLatest();
  } catch {
    // 历史恢复失败不阻断住客继续发起新请求。
  }
}

function openService(serviceKey) {
  const service = SERVICE_CATALOG[serviceKey];
  if (!service) return;

  document.querySelectorAll("[data-service]").forEach((button) => {
    button.classList.toggle("active", button.dataset.service === serviceKey);
  });
  document.querySelector("#service-icon").textContent = service.icon;
  document.querySelector("#service-kicker").textContent = service.kicker;
  document.querySelector("#service-title").textContent = service.title;
  document.querySelector("#service-description").textContent = service.description;
  document.querySelector("#service-notice").textContent = service.notice;

  serviceFacts.replaceChildren();
  service.facts.forEach(([label, value, detail]) => {
    const fact = createElement("article", "service-fact");
    fact.append(
      createElement("span", "", label),
      createElement("strong", "", value),
      createElement("small", "", detail),
    );
    serviceFacts.append(fact);
  });

  serviceActions.replaceChildren();
  service.actions.forEach((action) => {
    const button = createElement("button", "", action.label);
    button.type = "button";
    if (action.message) button.dataset.serviceMessage = action.message;
    if (action.compose) button.dataset.serviceCompose = action.compose;
    serviceActions.append(button);
  });

  transferForm.classList.toggle("hidden", !service.transferForm);
  if (!serviceDialog.open) serviceDialog.showModal();
}

async function sendMessage(text) {
  appendUserMessage(text);
  appendLoading();
  scrollToLatest();
  submitButton.disabled = true;
  messageInput.disabled = true;

  try {
    const response = await fetch("/api/v1/chat/stream", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        session_id: sessionId,
        message: text,
        idempotency_key: crypto.randomUUID(),
        context: buildContext(),
      }),
    });
    if (!response.ok) {
      const errorPayload = await response.json().catch(() => ({}));
      throw new Error(
        typeof errorPayload.detail === "string"
          ? errorPayload.detail
          : `服务请求失败（HTTP ${response.status}）`,
      );
    }
    if (!response.body) throw new Error("当前浏览器不支持流式响应");

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalPayload;
    let streamedRow;

    while (true) {
      const {value, done} = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), {stream: !done});
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        if (event.event === "status") updateLoading(event.data.message);
        if (event.event === "result_start") {
          document.querySelector("#active-loading")?.remove();
          streamedRow = beginResponse(event.data);
          scrollToLatest();
        }
        if (event.event === "delta" && streamedRow) {
          appendResponseDelta(streamedRow, event.data.index, event.data.text);
          scrollToLatest();
          // 即使多个 NDJSON 事件进入同一网络分片，也逐帧提交 DOM 更新。
          await new Promise((resolve) => requestAnimationFrame(resolve));
        }
        if (event.event === "result") {
          finalPayload = event.data;
          if (streamedRow) finalizeResponse(streamedRow, finalPayload);
        }
      }
      if (done) break;
    }

    if (!finalPayload) throw new Error("服务未返回完整结果");
    document.querySelector("#active-loading")?.remove();
    if (!streamedRow) appendResponse(finalPayload);
  } catch (error) {
    document.querySelector("#active-loading")?.remove();
    document.querySelector(".message-row.assistant:has(.streaming-text)")?.remove();
    appendError(error instanceof Error ? error.message : "服务暂时不可用，请稍后重试。");
  } finally {
    submitButton.disabled = false;
    messageInput.disabled = false;
    messageInput.value = "";
    updateComposer();
    messageInput.focus();
    scrollToLatest();
  }
}

function updateComposer() {
  charCount.textContent = `${messageInput.value.length} / 2000`;
  messageInput.style.height = "auto";
  messageInput.style.height = `${Math.min(messageInput.scrollHeight, 140)}px`;
}

async function loadHealth() {
  const dot = document.querySelector("#service-state-dot");
  const text = document.querySelector("#service-state-text");
  try {
    const response = await fetch("/health");
    if (!response.ok) throw new Error();
    const health = await response.json();
    const healthy =
      health.llm_configured && health.memory?.short_memory && health.memory?.mysql;
    dot.className = healthy ? "online" : "";
    text.textContent = healthy ? "智能服务运行正常" : "部分服务需要检查";
  } catch {
    dot.className = "offline";
    text.textContent = "暂时无法连接服务";
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = messageInput.value.trim();
  if (text && !submitButton.disabled) sendMessage(text);
});

messageInput.addEventListener("input", updateComposer);
messageInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

document.querySelectorAll("[data-prompt]").forEach((button) => {
  button.addEventListener("click", () => {
    messageInput.value = button.dataset.prompt;
    updateComposer();
    messageInput.focus();
  });
});

document.querySelectorAll("[data-service]").forEach((button) => {
  button.addEventListener("click", () => openService(button.dataset.service));
});

serviceActions.addEventListener("click", (event) => {
  const action = event.target.closest("button");
  if (!action || submitButton.disabled) return;
  if (action.dataset.serviceMessage) {
    serviceDialog.close();
    sendMessage(action.dataset.serviceMessage);
  }
  if (action.dataset.serviceCompose) {
    serviceDialog.close();
    messageInput.value = action.dataset.serviceCompose;
    updateComposer();
    messageInput.focus();
  }
});

transferForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const type = document.querySelector("#transfer-type").value;
  const flight = document.querySelector("#flight-number").value.trim();
  const time = document.querySelector("#transfer-time").value;
  const passengers = document.querySelector("#passenger-count").value;
  if (!flight || !time || !passengers || submitButton.disabled) return;

  serviceDialog.close();
  sendMessage(
    `请登记${type}需求：航班号 ${flight}，日期时间 ${time.replace("T", " ")}，`
    + `同行 ${passengers} 人。价格和车辆安排请由礼宾部确认。`,
  );
  transferForm.reset();
});

document.querySelector("#service-close").addEventListener("click", () => {
  serviceDialog.close();
});

serviceDialog.addEventListener("close", () => {
  document.querySelectorAll("[data-service].active").forEach((button) => {
    button.classList.remove("active");
  });
});

conversation.addEventListener("click", (event) => {
  const source = event.target.closest("[data-followup]");
  if (source && !submitButton.disabled) sendMessage(source.dataset.followup);
});

document.querySelector("#new-chat").addEventListener("click", () => {
  sessionId = crypto.randomUUID();
  localStorage.setItem("hotel-session-id", sessionId);
  conversation.replaceChildren();
  const reset = createElement("div", "welcome");
  reset.id = "welcome";
  reset.innerHTML = `
    <div class="welcome-mark" aria-hidden="true">成</div>
    <p class="welcome-kicker">NEW CONVERSATION</p>
    <h1>新的对话已经开始</h1>
    <p class="welcome-copy">请告诉我您需要的酒店服务。</p>
  `;
  conversation.append(reset);
  messageInput.focus();
});

document.querySelector("#stay-settings").addEventListener("click", () => {
  stayDialog.showModal();
});

loadHealth();
loadConversationHistory();
updateComposer();
