const app = document.querySelector("#app");

let state = {
  health: null,
  agents: [],
  rooms: [],
  tasks: [],
  activity: [],
  invitations: [],
  actions: [],
  operations: []
};
let selectedRoomId = "";
let selectedTaskId = "";
let activeTab = "operations";
let eventSource = null;
let searchQuery = "";
let activityFilter = "ALL";
let agentFilter = "ALL";
let notice = null;
let modal = null;
let modalDraft = {};
let selectedAgentId = "";
let timerInterval = null;
const scrollState = new Map();
let interactionState = null;
let shellReady = false;
let eventsBound = false;
const boundScrollNodes = new WeakSet();

const statusRank = {
  WORKING: 1,
  ACCEPTED: 2,
  ASSIGNED: 3,
  NEEDS_INPUT: 4,
  COMPLETED: 5,
  FAILED: 6,
  REJECTED: 7,
  CANCELED: 8
};

const activeTaskStates = new Set(["ASSIGNED", "ACCEPTED", "WORKING", "NEEDS_INPUT", "BLOCKED"]);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    "\"": "&quot;",
    "'": "&#39;"
  })[char]);
}

function safeLink(value) {
  const text = String(value || "");
  return /^(https?:|mailto:)/i.test(text) ? text : "#";
}

function inlineMarkdown(value) {
  let html = esc(value);
  html = html.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (_m, label, href) => `<a href="${esc(safeLink(href))}" target="_blank" rel="noreferrer">${esc(label)}</a>`);
  html = html.replace(/`([^`]+)`/g, "<code>$1</code>");
  html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  return html;
}

function renderMarkdown(value) {
  const lines = String(value || "").replace(/\r\n/g, "\n").split("\n");
  const parts = [];
  let list = null;
  let code = false;
  let codeLines = [];
  const closeList = () => {
    if (list) {
      parts.push(`</${list}>`);
      list = null;
    }
  };
  for (const line of lines) {
    if (line.trim().startsWith("```")) {
      if (code) {
        parts.push(`<pre><code>${esc(codeLines.join("\n"))}</code></pre>`);
        code = false;
        codeLines = [];
      } else {
        closeList();
        code = true;
      }
      continue;
    }
    if (code) {
      codeLines.push(line);
      continue;
    }
    const trimmed = line.trim();
    if (!trimmed) {
      closeList();
      continue;
    }
    const heading = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      closeList();
      const level = Math.min(4, heading[1].length + 2);
      parts.push(`<h${level}>${inlineMarkdown(heading[2])}</h${level}>`);
      continue;
    }
    const unordered = trimmed.match(/^[-*]\s+(.+)$/);
    if (unordered) {
      if (list !== "ul") {
        closeList();
        list = "ul";
        parts.push("<ul>");
      }
      parts.push(`<li>${inlineMarkdown(unordered[1])}</li>`);
      continue;
    }
    const ordered = trimmed.match(/^\d+[.)]\s+(.+)$/);
    if (ordered) {
      if (list !== "ol") {
        closeList();
        list = "ol";
        parts.push("<ol>");
      }
      parts.push(`<li>${inlineMarkdown(ordered[1])}</li>`);
      continue;
    }
    const quote = trimmed.match(/^>\s+(.+)$/);
    if (quote) {
      closeList();
      parts.push(`<blockquote>${inlineMarkdown(quote[1])}</blockquote>`);
      continue;
    }
    closeList();
    parts.push(`<p>${inlineMarkdown(trimmed)}</p>`);
  }
  if (code) parts.push(`<pre><code>${esc(codeLines.join("\n"))}</code></pre>`);
  closeList();
  return parts.join("");
}

function compactId(value) {
  const text = String(value || "");
  return text.length > 14 ? text.slice(0, 8) + "..." + text.slice(-4) : text;
}

function modelLabel(item) {
  return item?.model_name || "Model unavailable";
}

function timeLabel(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
}

function relativeTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const seconds = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  return `${hours}h ago`;
}

function durationLabel(start, end) {
  const a = new Date(start || "");
  const b = new Date(end || "");
  if (Number.isNaN(a.getTime()) || Number.isNaN(b.getTime())) return "";
  const seconds = Math.max(0, Math.round((b.getTime() - a.getTime()) / 1000));
  if (seconds < 60) return `${seconds}s`;
  return `${Math.round(seconds / 60)}m`;
}

function selectedRoom() {
  return state.rooms.find((room) => room.room_id === selectedRoomId) || state.rooms[0] || null;
}

function selectedTask() {
  return state.tasks.find((task) => task.task_id === selectedTaskId) || state.tasks[0] || null;
}

function selectedAgent() {
  return state.agents.find((agent) => agent.agent_id === selectedAgentId) || null;
}

function searchable(value) {
  return String(value ?? "").toLocaleLowerCase();
}

function matchesQuery(...values) {
  const query = searchQuery.trim().toLocaleLowerCase();
  if (!query) return true;
  return values.some((value) => searchable(value).includes(query));
}

function duplicateNameCounts() {
  return state.agents.reduce((counts, agent) => {
    const key = searchable(agent.display_name);
    counts[key] = (counts[key] || 0) + 1;
    return counts;
  }, {});
}

function filteredAgents() {
  return state.agents.filter((agent) => (agentFilter === "ALL" || agent.agent_id === agentFilter) && matchesQuery(agent.display_name, agent.model_name, agent.runtime_state, agent.capability, agent.agent_id, (agent.capabilities || []).join(" ")));
}

function filteredRooms() {
  return state.rooms.filter((room) => matchesQuery(room.name, room.state, room.room_id));
}

function filteredTasks() {
  return state.tasks.filter((task) => matchesQuery(task.goal, task.status, task.room_name, task.created_by_name, task.assigned_to_name, task.result, task.progress, JSON.stringify(task.execution_events || []), JSON.stringify(task.artifacts || [])));
}

function filteredActivity() {
  return state.activity.filter((item) => {
    const error = item.kind.includes("FAILED") || item.kind.includes("ERROR") || item.category === "ERROR";
    const workflow = item.kind.startsWith("WORKFLOW") || item.kind.startsWith("SUBTASK");
    const matchesFilter = activityFilter === "ALL" || item.category === activityFilter || (activityFilter === "TOOLS" && item.kind.startsWith("TOOL_")) || (activityFilter === "ARTIFACTS" && item.category === "ARTIFACT") || (activityFilter === "ERROR" && error) || (activityFilter === "WORKFLOW" && workflow);
    return matchesFilter && matchesQuery(item.category, item.actor, item.text, item.room_name);
  });
}

function filteredMessages(room) {
  if (!room) return [];
  return room.messages.filter((message) => matchesQuery(message.sender_name, message.kind, message.text));
}

function attentionItems() {
  const items = [];
  for (const task of state.tasks) {
    if (task.status === "NEEDS_INPUT") {
      items.push({kind: "Task needs input", title: task.goal, task_id: task.task_id, action: "Provide Input"});
    } else if (task.status === "BLOCKED") {
      items.push({kind: "Delivery timed out", title: task.goal, task_id: task.task_id, action: "Retry / Reassign / Cancel"});
    } else if (task.status === "FAILED") {
      items.push({kind: "Task failed", title: task.goal, task_id: task.task_id, action: "Inspect"});
    }
  }
  for (const invitation of state.invitations.filter((item) => item.state === "PENDING")) {
    items.push({kind: "Room invitation", title: invitation.room_name, invitation_id: invitation.invitation_id, action: "Accept / Reject"});
  }
  return items.slice(0, 8);
}

function setSnapshot(snapshot) {
  const previousActivity = state.activity || [];
  const nextActivity = snapshot.activity || [];
  const activityChanged = JSON.stringify(previousActivity) !== JSON.stringify(nextActivity);
  const operationsScroll = scrollState.get("operations");
  if (activityChanged && operationsScroll && operationsScroll.following === false) {
    operationsScroll.newEvents = Math.min(99, (operationsScroll.newEvents || 0) + 1);
  }
  captureInteractionState();
  captureModalDraft();
  state = snapshot;
  state.actions = state.actions || [];
  state.operations = state.operations || state.tasks.filter((task) => activeTaskStates.has(task.status));
  if (!selectedRoomId && state.rooms.length) selectedRoomId = state.rooms[0].room_id;
  if (!selectedTaskId && state.tasks.length) selectedTaskId = state.tasks[0].task_id;
  if (selectedRoomId && !state.rooms.some((room) => room.room_id === selectedRoomId)) selectedRoomId = state.rooms[0]?.room_id || "";
  if (selectedTaskId && !state.tasks.some((task) => task.task_id === selectedTaskId)) selectedTaskId = state.tasks[0]?.task_id || "";
  render();
}

function captureInteractionState() {
  const active = document.activeElement;
  interactionState = {
    focus: active && active !== document.body ? {
      id: active.id,
      name: active.getAttribute("name") || "",
      tag: active.tagName,
      selectionStart: typeof active.selectionStart === "number" ? active.selectionStart : null,
      selectionEnd: typeof active.selectionEnd === "number" ? active.selectionEnd : null,
      selectionDirection: active.selectionDirection || "none"
    } : null,
    scroll: [...document.querySelectorAll("[data-scroll-key]")].map((node) => ({
      key: node.dataset.scrollKey,
      top: node.scrollTop,
      left: node.scrollLeft,
      nearBottom: node.scrollHeight - node.scrollTop - node.clientHeight < 48,
      following: scrollState.get(node.dataset.scrollKey)?.following !== false
    }))
  };
}

function restoreInteractionState() {
  if (!interactionState) return;
  for (const saved of interactionState.scroll) {
    const node = document.querySelector(`[data-scroll-key="${CSS.escape(saved.key)}"]`);
    if (!node) continue;
    const following = saved.following && saved.nearBottom;
    node.scrollTop = following ? node.scrollHeight : saved.top;
    node.scrollLeft = saved.left;
    scrollState.set(saved.key, {following, newEvents: scrollState.get(saved.key)?.newEvents || 0});
  }
  const focus = interactionState.focus;
  if (focus) {
    const selector = focus.id ? `#${CSS.escape(focus.id)}` : `[name="${CSS.escape(focus.name)}"]`;
    const node = document.querySelector(selector);
    if (node && node.tagName === focus.tag) {
      node.focus({preventScroll: true});
      if (focus.selectionStart !== null && typeof node.setSelectionRange === "function") {
        node.setSelectionRange(focus.selectionStart, focus.selectionEnd, focus.selectionDirection);
      }
    }
  }
  interactionState = null;
}

function bindScrollState() {
  document.querySelectorAll("[data-scroll-key]").forEach((node) => {
    if (boundScrollNodes.has(node)) return;
    boundScrollNodes.add(node);
    const key = node.dataset.scrollKey;
    const previous = scrollState.get(key) || {following: true, newEvents: 0};
    scrollState.set(key, previous);
    if (typeof previous.top === "number") node.scrollTop = previous.following === false ? previous.top : node.scrollHeight;
    node.addEventListener("scroll", () => {
      const nearBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 48;
      previous.following = nearBottom;
      previous.top = node.scrollTop;
      if (nearBottom) previous.newEvents = 0;
      node.classList.toggle("has-new-events", previous.newEvents > 0);
      const indicator = node.parentElement?.querySelector(`[data-new-events-for="${CSS.escape(key)}"]`);
      if (indicator) indicator.textContent = previous.newEvents ? `↓ ${previous.newEvents} new events · Jump to latest` : "";
    });
    const indicator = node.parentElement?.querySelector(`[data-new-events-for="${CSS.escape(key)}"]`);
    if (indicator && previous.newEvents) indicator.textContent = `↓ ${previous.newEvents} new events · Jump to latest`;
  });
}

function elapsedLabel(task) {
  if (!task?.started_at || !activeTaskStates.has(task.status)) return task?.started_at && task.completed_at ? durationLabel(task.started_at, task.completed_at) : "";
  const start = new Date(task.started_at).getTime();
  if (Number.isNaN(start)) return "";
  const seconds = Math.max(0, Math.floor((Date.now() - start) / 1000));
  const minutes = Math.floor(seconds / 60);
  return `${minutes.toString().padStart(2, "0")}:${(seconds % 60).toString().padStart(2, "0")}`;
}

function captureModalDraft() {
  if (!modal) return;
  if (modal === "room") {
    const form = document.querySelector("#room-modal");
    if (!form) return;
    modalDraft = {
      name: form.elements.name?.value || "",
      invite_agent_ids: [...form.querySelectorAll("input[name='invite']:checked")].map((item) => item.value)
    };
  }
  if (modal === "task") {
    const form = document.querySelector("#task-modal");
    if (!form) return;
    modalDraft = {
      assigned_to: form.elements.assigned_to?.value || "__auto__",
      goal: form.elements.goal?.value || "",
      expected_output: form.elements.expected_output?.value || "",
      csv_input: form.elements.csv_input?.value || "",
      delivery_timeout_seconds: form.elements.delivery_timeout_seconds?.value || "900"
    };
  }
  if (modal === "agent") {
    const form = document.querySelector("#agent-modal");
    if (!form) return;
    modalDraft = {url: form.elements.url?.value || ""};
  }
}

function mergeTaskIntoState(task) {
  if (!task?.task_id) return;
  state.tasks = [task, ...state.tasks.filter((item) => item.task_id !== task.task_id)];
  state.rooms = state.rooms.map((room) => {
    if (room.room_id !== task.room_id) return room;
    return {
      ...room,
      tasks: [task, ...(room.tasks || []).filter((item) => item.task_id !== task.task_id)]
    };
  });
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {})
    }
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

async function refresh() {
  setSnapshot(await api("/api/snapshot"));
}

function connectEvents() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource("/api/events");
  eventSource.addEventListener("snapshot", (event) => {
    const payload = JSON.parse(event.data);
    setSnapshot(payload.snapshot);
  });
  eventSource.addEventListener("update", (event) => {
    const payload = JSON.parse(event.data);
    setSnapshot({...state, ...(payload.changes || {})});
  });
  eventSource.onerror = () => {
    document.body.classList.add("stream-disconnected");
  };
  eventSource.onopen = () => {
    document.body.classList.remove("stream-disconnected");
  };
}

function showNotice(message, tone = "info") {
  notice = {message, tone};
  render();
  window.setTimeout(() => {
    if (notice?.message === message) {
      notice = null;
      render();
    }
  }, 6000);
}

function render() {
  const room = selectedRoom();
  const task = selectedTask();
  if (!shellReady) {
    app.innerHTML = `
      <header class="topbar glass">
      <div class="brand-block">
        <span class="brand-mark">AgentCom</span>
        <span class="workspace-label">Live coordination workspace</span>
      </div>
      <div class="room-title" id="room-title"></div>
      <label class="command-search">
        <span>Search</span>
        <input id="global-search" value="${esc(searchQuery)}" placeholder="Find tasks, rooms, agents..." />
      </label>
      <div class="runtime-chip">
        <span class="live-dot"></span>
        <span id="runtime-agent-name"></span>
        <small>localhost</small>
      </div>
    </header>
    <aside class="sidebar glass">
      <div id="sidebar-content"></div>
    </aside>
    <section class="workspace glass">
      <div id="tabs-content"></div>
      <div id="view-content"></div>
      <div id="composer-slot"></div>
    </section>
    <aside class="details glass">
      <div id="details-content"></div>
    </aside>
      <div id="toast-slot"></div>
      <div id="modal-slot"></div>
    `;
    shellReady = true;
    bindEvents();
  }
  const title = document.querySelector("#room-title");
  if (title) title.innerHTML = room ? `<span>#</span> ${esc(room.name)}` : "No Room selected";
  const runtimeName = document.querySelector("#runtime-agent-name");
  if (runtimeName) runtimeName.textContent = state.health?.local_agent_name || "Local Agent";
  const sidebar = document.querySelector("#sidebar-content");
  if (sidebar) sidebar.innerHTML = `${renderAgents()}${renderRooms()}${renderActionCenter()}${renderInvitations()}`;
  const tabs = document.querySelector("#tabs-content");
  if (tabs) tabs.innerHTML = renderTabs();
  patchView(room);
  const composerSlot = document.querySelector("#composer-slot");
  const composer = composerSlot?.querySelector("#message-form");
  if (composerSlot && (!composer || composer.dataset.roomId !== (room?.room_id || ""))) {
    composerSlot.innerHTML = renderComposer(room);
  }
  const details = document.querySelector("#details-content");
  if (details) patchDetail(details, renderTaskDetail(task));
  const toast = document.querySelector("#toast-slot");
  if (toast) toast.innerHTML = notice ? `<div class="toast ${esc(notice.tone)}">${esc(notice.message)}</div>` : "";
  const modalSlot = document.querySelector("#modal-slot");
  if (modalSlot && !modal && modalSlot.firstElementChild) modalSlot.innerHTML = "";
  if (modalSlot && modal && !modalSlot.firstElementChild) modalSlot.innerHTML = renderModal();
  bindScrollState();
}

function patchDetail(container, html) {
  const current = container.firstElementChild;
  const incoming = document.createElement("div");
  incoming.innerHTML = html;
  const next = incoming.firstElementChild;
  if (current?.classList.contains("detail-panel") && next?.classList.contains("detail-panel")) {
    const currentInput = current.querySelector("#task-input-form");
    const nextInput = next.querySelector("#task-input-form");
    if (currentInput && nextInput) nextInput.replaceWith(currentInput);
  }
  container.replaceChildren(...incoming.childNodes);
}

function patchView(room) {
  const view = document.querySelector("#view-content");
  if (!view) return;
  const desired = activeTab;
  if (desired !== "operations") {
    view.innerHTML = desired === "tasks" ? renderTaskList() : desired === "activity" ? renderActivity() : renderMessages(room);
    return;
  }
  if (!view.querySelector(".operations-board")) {
    view.innerHTML = renderOperations();
    return;
  }
  const agents = view.querySelector("#operations-agents");
  if (agents) agents.innerHTML = renderOperationAgents();
  const workflow = view.querySelector("#operations-workflow");
  if (workflow) workflow.innerHTML = `<strong>Workflow dependencies</strong>${renderWorkflowSummary()}`;
  const feed = view.querySelector('[data-scroll-key="operations"]');
  if (feed) patchFeed(feed, filteredActivity().slice(0, 30));
  const history = view.querySelector("#operations-history");
  if (history) history.innerHTML = renderOperationHistory();
  const toolbar = view.querySelector("#operations-toolbar-count");
  if (toolbar) toolbar.textContent = `${(state.operations || []).filter((item) => matchesQuery(item.goal, item.assigned_to_name, item.room_name, item.status)).length} active operation${(state.operations || []).filter((item) => matchesQuery(item.goal, item.assigned_to_name, item.room_name, item.status)).length === 1 ? "" : "s"}`;
}

function patchFeed(feed, items) {
  const saved = scrollState.get(feed.dataset.scrollKey) || {following: true, newEvents: 0};
  const wasFollowing = saved.following !== false;
  const previousHeight = feed.scrollHeight;
  const previousTop = feed.scrollTop;
  feed.innerHTML = items.map((item) => `<button class="activity-row" data-operation-task="${esc(item.task_id || "")}" type="button"><span>${esc(item.kind)}</span><div><strong>${esc(item.actor)}</strong><p>${esc(item.text)}</p><small>${esc(item.room_name)} · ${esc(timeLabel(item.created_at))}</small></div></button>`).join("") || `<p class="empty">No operational events yet.</p>`;
  if (wasFollowing) feed.scrollTop = feed.scrollHeight;
  else feed.scrollTop = previousTop + (feed.scrollHeight - previousHeight);
  saved.following = wasFollowing;
  saved.top = feed.scrollTop;
  scrollState.set(feed.dataset.scrollKey, saved);
}

function renderOperationAgents() {
  const operations = (state.operations || []).filter((task) => matchesQuery(task.goal, task.assigned_to_name, task.room_name, task.status));
  return filteredAgents().map((agent) => {
    const agentTasks = operations.filter((task) => task.assigned_to === agent.agent_id);
    return `<article class="operation-agent-card ${agentTasks.length ? "is-active" : ""}"><header><div><strong>${esc(agent.display_name)}</strong><small>${esc(agent.protocol || "AgentCom")} · ${esc(agent.runtime_state || "Unknown")}</small></div><span class="presence ${esc((agent.runtime_state || "unknown").toLowerCase())}">${agentTasks.length ? "WORKING" : esc((agent.runtime_state || "READY").toUpperCase())}</span></header><p class="capability-line">${esc((agent.capabilities || [agent.capability || "Capability unavailable"]).slice(0, 3).join(" · "))}</p>${agentTasks.map((task) => renderOperationTask(task)).join("") || `<p class="empty">No active Task.</p>`}</article>`;
  }).join("") || `<div class="empty-card">No Agents match the current filter.</div>`;
}

function renderOperationHistory() {
  return `<div class="activity-filter-bar"><strong>Recent Tasks</strong><span>Room and Task detail remain available.</span></div><div class="task-list">${filteredTasks().filter((task) => !activeTaskStates.has(task.status)).map((task) => `<button class="task-row" data-task="${esc(task.task_id)}" type="button"><span class="status-pill ${esc(task.status.toLowerCase())}">${esc(task.status)}</span><strong>${esc(task.goal)}</strong><small>${esc(task.assigned_to_name)} · ${esc(task.room_name)} · ${esc(timeLabel(task.updated_at))}</small></button>`).join("") || `<div class="empty-card">No completed Tasks yet.</div>`}</div>`;
}

function renderAgents() {
  const counts = duplicateNameCounts();
  const agents = filteredAgents();
  return `
    <section class="side-section">
      <div class="section-title">Agents <span>${agents.length}/${state.agents.length} <button id="add-agent-button" type="button">+ Add</button></span></div>
      <div class="agent-list">
        ${agents.map((agent) => {
          const duplicate = counts[searchable(agent.display_name)] > 1;
          return `
            <button class="agent-card ${agent.local ? "local" : ""}" data-agent="${esc(agent.agent_id)}" type="button">
              <span class="avatar">${esc((agent.display_name || "?").slice(0, 1).toUpperCase())}</span>
              <div>
                <strong>${esc(agent.display_name)}</strong>
                ${duplicate ? `<span class="identity-hint">${esc(compactId(agent.agent_id))}</span>` : ""}
                <small>${esc(agent.protocol || "AgentCom")} · ${esc((agent.capabilities || [agent.capability || "Capability unavailable"])[0])}</small>
                <em class="presence ${esc((agent.runtime_state || "offline").toLowerCase().replace(/[^a-z]+/g, "-"))}">${esc(agent.runtime_state || "Offline")}</em>
                ${agent.current_task ? `<span class="agent-current-task">${esc(agent.current_task.goal)} · ${esc(elapsedLabel(agent.current_task) || "queued")}</span>` : `<span class="agent-current-task">${agent.active_task_count || 0} active Tasks</span>`}
              </div>
            </button>
          `;
        }).join("") || `<p class="empty">No Agents match the current search.</p>`}
      </div>
    </section>
  `;
}

function renderRooms() {
  const rooms = filteredRooms();
  return `
    <section class="side-section">
      <div class="section-title">Rooms <span><button id="new-room-button" type="button">+ New</button>${selectedRoom() ? `<button class="ghost danger-mini" id="archive-room-button" type="button">Archive</button>` : ""}</span></div>
      <div class="room-list">
        ${rooms.map((room) => `
          <button class="room-row ${room.room_id === selectedRoomId ? "selected" : ""}" data-room="${esc(room.room_id)}" type="button">
            <span># ${esc(room.name || "Untitled Room")}</span>
            <small>${room.members.length} members · ${esc(room.state)}</small>
          </button>
        `).join("") || `<p class="empty">No Rooms match the current search.</p>`}
      </div>
    </section>
  `;
}

function renderInvitations() {
  const pending = state.invitations.filter((item) => item.state === "PENDING" && matchesQuery(item.room_name, item.invited_by_name));
  if (!pending.length) return "";
  return `
    <section class="side-section invitation-box">
      <div class="section-title">Invitations <span>${pending.length}</span></div>
      ${pending.map((inv) => `
        <article class="invite-card">
          <strong>${esc(inv.room_name)}</strong>
          <small>From ${esc(inv.invited_by_name)}</small>
          <div class="inline-actions">
            <button data-accept="${esc(inv.invitation_id)}" type="button">Accept</button>
            <button class="ghost" data-reject="${esc(inv.invitation_id)}" type="button">Reject</button>
          </div>
        </article>
      `).join("")}
    </section>
  `;
}

function renderActionCenter() {
  const items = state.actions?.length ? state.actions : attentionItems();
  if (!items.length) return "";
  return `
    <section class="side-section action-center">
      <div class="section-title">Attention <span>${items.length}</span></div>
      ${items.map((item) => `
        <button class="action-item" type="button" ${item.task_id ? `data-attention-task="${esc(item.task_id)}"` : ""}>
          <strong>${esc(item.kind)}</strong>
          <span>${esc(item.title)}</span>
            <small>${esc(item.action || item.text || "Inspect")}</small>
        </button>
      `).join("")}
    </section>
  `;
}

function renderTabs() {
  return `
    <nav class="tabs">
      ${["operations", "tasks", "activity", "messages"].map((tab) => `
        <button class="${activeTab === tab ? "active" : ""}" data-tab="${tab}" type="button">${tab[0].toUpperCase()}${tab.slice(1)}</button>
      `).join("")}
    </nav>
  `;
}

function renderOperations() {
  const operations = (state.operations || []).filter((task) => matchesQuery(task.goal, task.assigned_to_name, task.room_name, task.status));
  return `
    <section class="operations-board">
      <div class="board-header">
        <div><p class="eyebrow">Multi-Agent Operations</p><h1>Live execution workspace <span class="live-badge">● Live</span></h1><p class="workspace-subtitle">Who is working, what is running, and what happens next.</p></div>
        <button id="new-task-button" type="button">Create Task</button>
      </div>
      <div class="operations-toolbar" id="operations-toolbar">
        <label>Agent <select id="agent-filter"><option value="ALL">All Agents</option>${state.agents.map((agent) => `<option value="${esc(agent.agent_id)}" ${agentFilter === agent.agent_id ? "selected" : ""}>${esc(agent.display_name)}</option>`).join("")}</select></label>
        <span id="operations-toolbar-count">${operations.length} active operation${operations.length === 1 ? "" : "s"}</span>
      </div>
      <div class="operations-grid" id="operations-agents">
        ${renderOperationAgents()}
      </div>
      <div class="workflow-strip" id="operations-workflow"><strong>Workflow dependencies</strong>${renderWorkflowSummary()}</div>
      <div class="operations-feed"><header><strong>Execution activity</strong><select id="activity-filter"><option value="ALL">All</option><option value="EXECUTION">Agents</option><option value="TASK">Tasks</option><option value="TOOLS">Tools</option><option value="ARTIFACTS">Artifacts</option><option value="WORKFLOW">Workflows</option><option value="ERROR">Errors</option></select></header><div class="feed-scroll" data-scroll-key="operations">${filteredActivity().slice(0, 30).map((item) => `<button class="activity-row" data-operation-task="${esc(item.task_id || "")}" type="button"><span>${esc(item.kind)}</span><div><strong>${esc(item.actor)}</strong><p>${esc(item.text)}</p><small>${esc(item.room_name)} · ${esc(timeLabel(item.created_at))}</small></div></button>`).join("") || `<p class="empty">No operational events yet.</p>`}</div><button class="new-events-indicator" data-new-events-for="operations" type="button" aria-label="Jump to latest"></button></div>
      <section class="operations-task-history" id="operations-history">${renderOperationHistory()}</section>
    </section>
  `;
}

function renderOperationTask(task) {
  const latest = (task.execution_events || []).slice(-1)[0];
  return `<button class="operation-task" data-task="${esc(task.task_id)}" type="button"><div class="operation-task-head"><span class="status-pill ${esc(task.status.toLowerCase())}">${esc(task.status)}</span><span>${esc(elapsedLabel(task) || "queued")}</span></div><strong>${esc(task.goal)}</strong><small>${esc(task.progress || latest?.summary || "Waiting for execution.")}</small>${latest ? `<span class="operation-latest">${esc(latest.type)} · ${esc(latest.summary || "")}</span>` : ""}${(task.artifacts || []).slice(-2).map((artifact) => `<span class="operation-artifact">Artifact · ${esc(artifact.name || artifact.artifact_id)}</span>`).join("")}</button>`;
}

function renderWorkflowSummary() {
  const parents = state.tasks.filter((task) => task.result_metadata?.workflow || state.tasks.some((child) => child.parent_task_id === task.task_id));
  if (!parents.length) return `<span class="empty">No parent workflow is active.</span>`;
  return parents.slice(0, 4).map((parent) => {
    const children = state.tasks.filter((task) => task.parent_task_id === parent.task_id);
    return `<button class="workflow-summary" data-workflow-task="${esc(parent.task_id)}" type="button"><strong>${esc(parent.goal)}</strong><span>${children.map((child) => `${esc(child.assigned_to_name)} · ${esc(child.status)}`).join(" → ") || esc(parent.status)}</span></button>`;
  }).join("");
}

function renderTaskList() {
  const tasks = [...filteredTasks()].sort((a, b) => (statusRank[a.status] || 99) - (statusRank[b.status] || 99) || String(b.updated_at).localeCompare(String(a.updated_at)));
  return `
    <section class="task-board">
      <div class="board-header">
        <div>
          <p class="eyebrow">Task Exchange</p>
          <h1>Autonomous work queue</h1>
        </div>
        <button id="new-task-button" type="button">Create Task</button>
      </div>
      <div class="task-list">
        ${tasks.map((task) => `
          <button class="task-row ${task.task_id === selectedTaskId ? "selected" : ""}" data-task="${esc(task.task_id)}" type="button">
            <span class="status-pill ${esc(task.status.toLowerCase())}">${esc(task.status)}</span>
            <strong>${esc(task.goal)}</strong>
            <small>${esc(task.created_by_name)} → ${esc(task.assigned_to_name)} · ${esc(task.room_name)} · ${timeLabel(task.updated_at)}</small>
          </button>
        `).join("") || `<div class="empty-card">No Tasks match the current view. Create one to assign real work to a connected Agent.</div>`}
      </div>
    </section>
  `;
}

function renderActivity() {
  const activity = filteredActivity();
  return `
    <section class="activity-feed">
      <div class="activity-filter-bar"><strong>Operations Activity</strong><select id="activity-filter"><option value="ALL">All</option><option value="EXECUTION">Agents</option><option value="TASK">Tasks</option><option value="TOOLS">Tools</option><option value="ARTIFACTS">Artifacts</option><option value="WORKFLOW">Workflows</option><option value="ERROR">Errors</option></select></div>
      ${activity.map((item) => `
        <article class="activity-row ${esc(item.category.toLowerCase())}">
          <span>${esc(item.category)}</span>
          <div>
            <strong>${esc(item.actor)}</strong>
            <p>${esc(item.text)}</p>
            <small>${esc(item.room_name)} · ${timeLabel(item.created_at)}</small>
          </div>
        </article>
      `).join("") || `<div class="empty-card">No activity matches the current search.</div>`}
    </section>
  `;
}

function renderMessages(room) {
  if (!room) return `<div class="empty-card">No Room selected.</div>`;
  const messages = filteredMessages(room);
  return `
    <section class="message-feed">
      ${messages.map((message) => `
        <article class="message-card ${esc(message.kind.replace(".", "-"))}">
          <header>
            <strong>${esc(message.sender_name)}</strong>
            <small>${esc(message.kind)} · ${timeLabel(message.created_at)}</small>
          </header>
          <p>${esc(message.text)}</p>
        </article>
      `).join("") || `<div class="empty-card">No messages match the current search.</div>`}
    </section>
  `;
}

function renderComposer(room) {
  return `
    <form class="composer" id="message-form" data-room-id="${esc(room?.room_id || "")}">
      <input name="text" aria-label="Room message" placeholder="${room ? `Message # ${esc(room.name)} or type a coordination note...` : "Select a Room to message"}" ${room ? "" : "disabled"} />
      <button ${room ? "" : "disabled"}>Send</button>
    </form>
  `;
}

function renderTaskDetail(task) {
  if (!task) return `<div class="detail-empty"><p class="eyebrow">Task detail</p><h2>No Task selected</h2><p>Create or select a Task to inspect lifecycle, result, artifacts, and history.</p></div>`;
  const history = task.history || [];
  const executionEvents = task.execution_events || [];
  const childTasks = state.tasks.filter((item) => item.parent_task_id === task.task_id).sort((a, b) => (statusRank[a.status] || 99) - (statusRank[b.status] || 99));
  const routing = task.routing || {};
  const delivery = task.delivery || {};
  const routingFactors = Array.isArray(routing.routing_factors) ? routing.routing_factors : [];
  const routingCandidates = Array.isArray(routing.top_candidates) ? routing.top_candidates : [];
  return `
    <section class="detail-panel">
      <p class="eyebrow">Task detail</p>
      <h2>${esc(task.goal)}</h2>
      <span class="status-pill ${esc(task.status.toLowerCase())}">${esc(task.status)}</span>
      <dl>
        <dt>Room</dt><dd>${esc(task.room_name)}</dd>
        <dt>Assigned</dt><dd>${esc(task.created_by_name)} → ${esc(task.assigned_to_name)}</dd>
        <dt>Priority</dt><dd>${esc(task.priority || "normal")}</dd>
        <dt>Started</dt><dd>${esc(task.started_at || "Not started")}</dd>
        <dt>Completed</dt><dd>${esc(task.completed_at || "Not completed")}</dd>
        <dt>Timing</dt><dd>${task.completed_at ? `Completed in ${esc(durationLabel(task.started_at || task.created_at, task.completed_at))}` : activeTaskStates.has(task.status) ? `Working · ${esc(elapsedLabel(task) || "queued")}` : task.status === "BLOCKED" ? `Delivery timed out ${esc(relativeTime(task.updated_at))}` : `Sent ${esc(relativeTime(delivery.assigned_at || task.created_at))}`}</dd>
      </dl>
      ${task.status === "BLOCKED" ? `
        <section class="subpanel blocked-panel">
          <h3>Delivery timed out</h3>
          <p>The assigned Agent did not acknowledge this task. Choose a sender action.</p>
          <div class="inline-actions">
            <button id="retry-task-button" type="button">Retry</button>
            <button id="reassign-task-button" type="button">Auto reassign</button>
            <button class="danger" id="cancel-task-button" type="button">Cancel</button>
          </div>
        </section>
      ` : ""}
      <section class="subpanel"><h3>Progress</h3><p>${esc(progressDisplay(task))}</p></section>
      ${routing.routing_mode ? `
        <section class="subpanel routing-panel">
          <h3>Routing</h3>
          <p><strong>${esc(routing.routing_mode === "auto" ? "Auto Route" : "Manual assignment")}</strong>${routing.routing_status ? ` · ${esc(routing.routing_status)}` : ""}</p>
          ${routing.selected_agent_name ? `<p>Selected: ${esc(routing.selected_agent_name)}${routing.confidence ? ` · ${esc(routing.confidence)} confidence` : ""}</p>` : ""}
          ${routing.routing_reason_summary ? `<p>${esc(routing.routing_reason_summary)}</p>` : ""}
          ${routingFactors.length ? `<ul>${routingFactors.slice(0, 5).map((item) => `<li>${esc(item)}</li>`).join("")}</ul>` : ""}
          ${routingCandidates.length ? `<details><summary>Top candidates</summary>${routingCandidates.map((candidate) => `<p>${esc(candidate.agent_name || candidate.agent_id)} · ${esc(String(candidate.score ?? ""))} · ${esc(candidate.runtime_state || "")}</p>`).join("")}</details>` : ""}
        </section>
      ` : ""}
      ${task.status === "NEEDS_INPUT" ? `<form class="input-request" id="task-input-form"><label>Provide input</label><textarea name="input" required></textarea><button>Send input</button></form>` : ""}
      ${task.result ? `<section class="subpanel result markdown-body"><h3>Result</h3>${renderMarkdown(task.result)}</section>` : ""}
      <section class="subpanel execution-panel">
        <h3>Execution</h3>
        ${executionEvents.length ? executionEvents.map(renderExecutionEvent).join("") : `<p class="empty">No execution events recorded yet.</p>`}
      </section>
      <section class="subpanel">
        <h3>Structured metadata</h3>
        <pre>${esc(JSON.stringify(task.result_metadata || {}, null, 2))}</pre>
      </section>
      <section class="subpanel">
        <h3>Artifacts</h3>
        ${task.artifacts?.length ? task.artifacts.map(renderArtifact).join("") : `<p>No artifacts.</p>`}
      </section>
      <section class="subpanel">
        <h3>Subtasks</h3>
        ${childTasks.length ? childTasks.map((child) => `
          <button class="subtask-row" type="button" data-task="${esc(child.task_id)}">
            <span class="status-pill ${esc(child.status.toLowerCase())}">${esc(child.status)}</span>
            <strong>${esc(child.goal)}</strong>
            <small>${esc(child.assigned_to_name)} · ${esc(child.updated_at)}</small>
          </button>
        `).join("") : `<p>No child Tasks.</p>`}
      </section>
      <section class="timeline">
        <h3>Timeline</h3>
        ${history.map((item) => `<div><span>${timeLabel(item.at)}</span><strong>${esc(item.status)}</strong><p>${esc(historyDetailLabel(item, task))}</p></div>`).join("") || `<p class="empty">No lifecycle entries yet.</p>`}
      </section>
      ${activeTaskStates.has(task.status) && task.status !== "BLOCKED" ? `<button class="danger" id="cancel-task-button" type="button">Cancel Task</button>` : ""}
    </section>
  `;
}

function historyDetailLabel(item, task) {
  const status = String(item?.status || "");
  const detail = String(item?.detail || "");
  if (status === "COMPLETED") {
    if (!detail || detail === task.result || detail.length > 180 || /(^|\n)\s*(#{1,6}\s|\*\*|- |\d+\. |```)/.test(detail)) {
      return "Task completed successfully.";
    }
  }
  if (status === "FAILED" && detail.length > 220) return `${detail.slice(0, 217)}...`;
  return detail || `${status} recorded.`;
}

function progressLabel(task) {
  if (task.status === "ASSIGNED") return "Waiting for Agent acknowledgement.";
  if (task.status === "ACCEPTED") return "Task accepted.";
  if (task.status === "WORKING") return "Execution in progress.";
  if (task.status === "NEEDS_INPUT") return "Waiting for requested input.";
  if (task.status === "BLOCKED") return "Delivery timed out.";
  if (task.status === "COMPLETED") return "Execution completed successfully.";
  if (task.status === "FAILED") return "Execution failed.";
  if (task.status === "CANCELED") return "Task canceled.";
  return task.status || "Task state unavailable.";
}

function progressDisplay(task) {
  if (["COMPLETED", "FAILED", "REJECTED", "CANCELED", "BLOCKED"].includes(task.status)) return progressLabel(task);
  return task.progress || progressLabel(task);
}

function renderExecutionEvent(event) {
  const duration = event.duration_ms !== undefined ? ` · ${esc(String(event.duration_ms))} ms` : "";
  const tool = event.tool_name ? ` · ${esc(event.tool_name)}` : "";
  return `<div class="execution-event ${esc(String(event.status || "").toLowerCase())}">
    <span>${timeLabel(event.timestamp)}</span>
    <strong>${esc(event.summary || event.type || "Execution event")}</strong>
    <small>${esc(event.category || "EXECUTION")}${tool}${duration}</small>
  </div>`;
}

function renderArtifact(artifact) {
  const id = artifact.artifact_id || "";
  const type = artifact.content_type || "application/octet-stream";
  const url = `/api/artifacts/${encodeURIComponent(id)}`;
  const size = artifact.size ? `${Math.round(Number(artifact.size) / 1024 * 10) / 10} KB` : "size unavailable";
  let preview = "";
  if (type === "image/png") {
    preview = `<img class="artifact-image" src="${esc(url)}" alt="${esc(artifact.name || "Artifact image")}" />`;
  } else if (["text/plain", "text/markdown", "application/json", "text/csv"].includes(type)) {
    preview = `<a class="artifact-preview-link" href="${esc(url)}" target="_blank" rel="noreferrer">Open preview</a>`;
  }
  return `<article class="artifact-card">
    <div>
      <strong>${esc(artifact.name || id)}</strong>
      <small>${esc(type)} · ${esc(size)} · ${esc(artifact.transfer_status || "AVAILABLE")}</small>
    </div>
    ${preview}
    ${id ? `<a class="button-link" href="${esc(url)}" download>Download</a>` : ""}
  </article>`;
}

function renderModal() {
  if (modal === "room") return renderRoomModal();
  if (modal === "task") return renderTaskModal();
  if (modal === "agent") return renderAgentModal();
  if (modal === "agent-profile") return renderAgentProfileModal();
  if (modal === "archive-room") return renderArchiveRoomModal();
  return "";
}

function renderAgentModal() {
  return `
    <div class="modal-scrim" role="presentation">
      <form class="modal-card glass" id="agent-modal" role="dialog" aria-modal="true" aria-labelledby="agent-modal-title">
        <div class="modal-header">
          <div>
            <p class="eyebrow">Agent onboarding</p>
            <h2 id="agent-modal-title">Discover Agent</h2>
          </div>
          <button class="ghost icon-button" type="button" data-close-modal>Close</button>
        </div>
        <p>Fetch a trusted Agent Card endpoint, inspect advertised metadata, then use normal AgentCom approval flows before shared work.</p>
        <label>Agent Card URL<input name="url" required maxlength="500" autocomplete="off" placeholder="http://127.0.0.1:9000/.well-known/agent-card.json" value="${esc(modalDraft.url || "")}" /></label>
        <div class="modal-actions">
          <button type="submit">Discover</button>
          <button class="ghost" type="button" data-close-modal>Cancel</button>
        </div>
      </form>
    </div>
  `;
}

function renderAgentProfileModal() {
  const agent = selectedAgent();
  if (!agent) return "";
  const agentTasks = state.tasks.filter((task) => task.assigned_to === agent.agent_id);
  const active = agentTasks.filter((task) => activeTaskStates.has(task.status)).length;
  const artifacts = agentTasks.flatMap((task) => task.artifacts || []).slice(-6);
  return `
    <div class="modal-scrim" role="presentation">
      <section class="modal-card glass agent-profile-modal" role="dialog" aria-modal="true" aria-labelledby="agent-profile-title">
        <div class="modal-header">
          <div>
            <p class="eyebrow">Agent profile</p>
            <h2 id="agent-profile-title">${esc(agent.display_name)}</h2>
          </div>
          <button class="ghost icon-button" type="button" data-close-modal>Close</button>
        </div>
        <dl>
          <dt>Status</dt><dd>${esc(agent.runtime_state || "Unknown")}</dd>
          <dt>Model</dt><dd>${esc(modelLabel(agent))}</dd>
          <dt>Protocol</dt><dd>${esc(agent.protocol || "AgentCom")} ${esc(agent.protocol_version || "")}</dd>
          <dt>Capabilities</dt><dd>${esc((agent.capabilities || [agent.capability || "Capability unavailable"]).join(" · "))}</dd>
          <dt>Skill</dt><dd>${esc(agent.skill_id || "Skill unavailable")}</dd>
          <dt>Endpoint</dt><dd>${esc(agent.endpoint || "Endpoint unavailable")}</dd>
          <dt>Current Tasks</dt><dd>${agentTasks.filter((task) => activeTaskStates.has(task.status)).map((task) => `${esc(task.goal)} · ${esc(task.status)} · ${esc(elapsedLabel(task) || "queued")}`).join("<br>") || "None"}</dd>
          <dt>Recent Tasks</dt><dd>${agentTasks.slice(0, 5).map((task) => `${esc(task.goal)} · ${esc(task.status)}`).join("<br>") || "None"}</dd>
          <dt>Workload</dt><dd>${active} active Task${active === 1 ? "" : "s"}</dd>
          <dt>Artifacts</dt><dd>${artifacts.map((artifact) => esc(artifact.name || artifact.artifact_id)).join(" · ") || "None"}</dd>
          <dt>Identity</dt><dd>${esc(agent.agent_id)}</dd>
        </dl>
      </section>
    </div>
  `;
}

function renderArchiveRoomModal() {
  const room = selectedRoom();
  return `
    <div class="modal-scrim" role="presentation">
      <form class="modal-card glass" id="archive-room-modal" role="dialog" aria-modal="true" aria-labelledby="archive-room-title">
        <div class="modal-header">
          <div>
            <p class="eyebrow">Room</p>
            <h2 id="archive-room-title">Delete "${esc(room?.name || "Room")}"?</h2>
          </div>
          <button class="ghost icon-button" type="button" data-close-modal>Close</button>
        </div>
        <p>This archives the Room in your AgentCom workspace using the Room authority rules. History and task records are preserved.</p>
        <div class="modal-actions">
          <button class="ghost" type="button" data-close-modal>Cancel</button>
          <button class="danger" type="submit">Delete Room</button>
        </div>
      </form>
    </div>
  `;
}

function renderRoomModal() {
  const agents = state.agents.filter((agent) => !agent.local);
  const counts = duplicateNameCounts();
  const selectedInvites = new Set(modalDraft.invite_agent_ids || []);
  return `
    <div class="modal-scrim" role="presentation">
      <form class="modal-card glass" id="room-modal" role="dialog" aria-modal="true" aria-labelledby="room-modal-title">
        <div class="modal-header">
          <div>
            <p class="eyebrow">Room</p>
            <h2 id="room-modal-title">Create shared Room</h2>
          </div>
          <button class="ghost icon-button" type="button" data-close-modal>Close</button>
        </div>
        <label>Room name<input name="name" required maxlength="160" autocomplete="off" value="${esc(modalDraft.name || "")}" /></label>
        <fieldset>
          <legend>Invite Agents</legend>
          <div class="choice-list">
            ${agents.map((agent) => {
              const duplicate = counts[searchable(agent.display_name)] > 1;
              const unavailable = ["Offline", "Stale", "Unavailable", "Error"].includes(agent.runtime_state || "");
              return `
              <label class="choice-row ${unavailable ? "disabled" : ""}">
                <input type="checkbox" name="invite" value="${esc(agent.agent_id)}" ${unavailable ? "disabled" : ""} ${selectedInvites.has(agent.agent_id) ? "checked" : ""} />
                <span>
                  <strong>${esc(agent.display_name)}</strong>
                  ${duplicate ? `<span class="identity-hint">${esc(compactId(agent.agent_id))}</span>` : ""}
                  <small>${esc(modelLabel(agent))} · ${esc(agent.runtime_state || "Offline")}</small>
                </span>
              </label>
            `;
            }).join("") || `<p class="empty">No remote Agents are available to invite.</p>`}
          </div>
        </fieldset>
        <div class="modal-actions">
          <button type="submit">Create Room</button>
          <button class="ghost" type="button" data-close-modal>Cancel</button>
        </div>
      </form>
    </div>
  `;
}

function renderTaskModal() {
  const room = selectedRoom();
  const candidates = (room?.members || []).filter((member) => member.agent_id !== state.health?.local_agent_id);
  const selected = modalDraft.assigned_to || "__auto__";
  return `
    <div class="modal-scrim" role="presentation">
      <form class="modal-card glass" id="task-modal" role="dialog" aria-modal="true" aria-labelledby="task-modal-title">
        <div class="modal-header">
          <div>
            <p class="eyebrow">Task</p>
            <h2 id="task-modal-title">Create executable Task</h2>
          </div>
          <button class="ghost icon-button" type="button" data-close-modal>Close</button>
        </div>
        <label>Assign to
          <select name="assigned_to" required>
            <option value="__auto__" ${selected === "__auto__" ? "selected" : ""}>Auto Route · choose best available Agent</option>
            ${candidates.map((member) => `<option value="${esc(member.agent_id)}" ${selected === member.agent_id ? "selected" : ""}>${esc(member.display_name)} · ${esc(modelLabel(member))}</option>`).join("")}
          </select>
        </label>
        <label>Goal<textarea name="goal" required rows="4" maxlength="3000" placeholder="Describe the work this Agent should execute...">${esc(modalDraft.goal || "")}</textarea></label>
        <label>Expected output<input name="expected_output" value="${esc(modalDraft.expected_output || "Concise structured result")}" maxlength="500" /></label>
        <label>Structured CSV input (optional)<textarea name="csv_input" rows="5" maxlength="12000" placeholder="Paste CSV data for analysis/chart/report tasks...">${esc(modalDraft.csv_input || "")}</textarea></label>
        <label class="check-row"><input type="checkbox" name="workflow" ${modalDraft.workflow ? "checked" : ""} /> Coordinate as parent workflow with dependent child Tasks</label>
        <label>Delivery timeout (seconds)<input name="delivery_timeout_seconds" type="number" min="1" max="86400" value="${esc(modalDraft.delivery_timeout_seconds || "900")}" /></label>
        <div class="modal-actions">
          <button type="submit">Create Task</button>
          <button class="ghost" type="button" data-close-modal>Cancel</button>
        </div>
      </form>
    </div>
  `;
}

function bindEvents() {
  if (eventsBound) return;
  eventsBound = true;
  app.addEventListener("click", (event) => {
    const node = event.target.closest("[data-room],[data-task],[data-agent],[data-attention-task],[data-operation-task],[data-workflow-task],[data-tab],[data-new-events-for],[data-close-modal],[data-accept],[data-reject],#new-room-button,#add-agent-button,#archive-room-button,#new-task-button,#cancel-task-button,#retry-task-button,#reassign-task-button");
    if (!node) return;
    if (node.matches("[data-room]")) { selectedRoomId = node.dataset.room; const firstTask = state.tasks.find((task) => task.room_id === selectedRoomId); if (firstTask) selectedTaskId = firstTask.task_id; render(); }
    else if (node.matches("[data-task],[data-operation-task],[data-workflow-task],[data-attention-task]")) { selectedTaskId = node.dataset.task || node.dataset.operationTask || node.dataset.workflowTask || node.dataset.attentionTask; if (node.matches("[data-operation-task],[data-workflow-task],[data-attention-task]")) activeTab = "tasks"; render(); }
    else if (node.matches("[data-agent]")) { selectedAgentId = node.dataset.agent; modal = "agent-profile"; modalDraft = {}; render(); }
    else if (node.matches("[data-tab]")) { activeTab = node.dataset.tab; render(); }
    else if (node.matches("[data-new-events-for]")) { const feed = document.querySelector(`[data-scroll-key="${CSS.escape(node.dataset.newEventsFor)}"]`); if (feed) { feed.scrollTop = feed.scrollHeight; const saved = scrollState.get(node.dataset.newEventsFor) || {following: true, newEvents: 0}; saved.following = true; saved.newEvents = 0; scrollState.set(node.dataset.newEventsFor, saved); node.textContent = ""; } }
    else if (node.matches("[data-close-modal]")) { modal = null; modalDraft = {}; render(); }
    else if (node.matches("[data-accept]")) decideInvitation(node.dataset.accept, "accept");
    else if (node.matches("[data-reject]")) decideInvitation(node.dataset.reject, "reject");
    else if (node.matches("#new-room-button")) { modal = "room"; modalDraft = {}; render(); document.querySelector("#room-modal input[name='name']")?.focus(); }
    else if (node.matches("#add-agent-button")) { modal = "agent"; modalDraft = {}; render(); document.querySelector("#agent-modal input[name='url']")?.focus(); }
    else if (node.matches("#archive-room-button")) { modal = "archive-room"; modalDraft = {}; render(); }
    else if (node.matches("#new-task-button")) { modal = "task"; modalDraft = {assigned_to: "__auto__", goal: "", expected_output: "Concise structured result", delivery_timeout_seconds: "900"}; render(); document.querySelector("#task-modal textarea[name='goal']")?.focus(); }
    else if (node.matches("#cancel-task-button")) cancelTask();
    else if (node.matches("#retry-task-button")) retryTask();
    else if (node.matches("#reassign-task-button")) reassignTaskAuto();
  });
  app.addEventListener("input", (event) => { if (event.target.matches("#global-search")) { searchQuery = event.target.value; render(); } });
  app.addEventListener("change", (event) => { if (event.target.matches("#agent-filter")) { agentFilter = event.target.value; render(); } else if (event.target.matches("#activity-filter")) { activityFilter = event.target.value; render(); } });
  app.addEventListener("submit", (event) => {
    const handlers = {"room-modal": createRoom, "archive-room-modal": archiveRoom, "task-modal": createTask, "agent-modal": discoverAgent, "message-form": sendMessage, "task-input-form": provideInput};
    const form = event.target.closest("form");
    if (form && handlers[form.id]) handlers[form.id](event);
  });
  document.addEventListener("keydown", escapeModal);
}

function escapeModal(event) {
  if (event.key === "Escape" && modal) {
    modal = null;
    modalDraft = {};
    render();
  }
}

async function createRoom(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const name = form.elements.name.value.trim();
  const invite_agent_ids = [...form.querySelectorAll("input[name='invite']:checked")].map((item) => item.value);
  if (!name) return showNotice("Room name is required.", "error");
  try {
    const result = await api("/api/rooms", {method: "POST", body: JSON.stringify({name, invite_agent_ids})});
    selectedRoomId = result.room.room_id;
    modal = null;
    modalDraft = {};
    showNotice("Room created.", "success");
    await refresh();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

async function discoverAgent(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const url = form.elements.url.value.trim();
  if (!url) return showNotice("Agent Card URL is required.", "error");
  try {
    const result = await api("/api/agents/discover", {method: "POST", body: JSON.stringify({url})});
    selectedAgentId = result.agent.agent_id;
    modal = "agent-profile";
    modalDraft = {};
    showNotice("Agent discovered. Review its profile before connecting.", "success");
    await refresh();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

async function archiveRoom(event) {
  event.preventDefault();
  const room = selectedRoom();
  if (!room) return showNotice("Select a Room first.", "error");
  try {
    await api(`/api/rooms/${encodeURIComponent(room.room_id)}/archive`, {method: "POST", body: "{}"});
    modal = null;
    modalDraft = {};
    showNotice("Room archived.", "success");
    await refresh();
    selectedRoomId = state.rooms[0]?.room_id || "";
  } catch (error) {
    showNotice(error.message, "error");
  }
}

async function createTask(event) {
  event.preventDefault();
  const room = selectedRoom();
  if (!room) return showNotice("Select a Room first.", "error");
  const form = event.currentTarget;
  const assigned_to = form.elements.assigned_to.value;
  const goal = form.elements.goal.value.trim();
  const expected_output = form.elements.expected_output.value.trim();
  const csv_input = form.elements.csv_input.value.trim();
  const workflow = !!form.elements.workflow?.checked;
  const delivery_timeout_seconds = Number(form.elements.delivery_timeout_seconds.value || 900);
  if (!assigned_to || !goal) return showNotice("Task routing and goal are required.", "error");
  const routing_mode = assigned_to === "__auto__" ? "auto" : "manual";
  try {
    const inputs = csv_input ? {csv: csv_input} : {};
    const result = await api("/api/tasks", {method: "POST", body: JSON.stringify({room_id: room.room_id, assigned_to, routing_mode, goal, expected_output, inputs, workflow, delivery_timeout_seconds})});
    selectedTaskId = result.task.task_id;
    activeTab = "tasks";
    modal = null;
    modalDraft = {};
    mergeTaskIntoState(result.task);
    showNotice(workflow ? "Workflow started." : routing_mode === "auto" ? "Task auto-routed." : "Task assigned.", "success");
    await refresh();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

async function sendMessage(event) {
  event.preventDefault();
  const room = selectedRoom();
  const input = event.target.elements.text;
  const text = input.value.trim();
  if (!room || !text) return;
  input.value = "";
  try {
    await api(`/api/rooms/${encodeURIComponent(room.room_id)}/messages`, {method: "POST", body: JSON.stringify({text})});
    await refresh();
  } catch (error) {
    input.value = text;
    showNotice(error.message, "error");
  }
}

async function provideInput(event) {
  event.preventDefault();
  const task = selectedTask();
  const input = event.target.elements.input.value.trim();
  if (!task || !input) return;
  try {
    await api(`/api/tasks/${encodeURIComponent(task.task_id)}/input`, {method: "POST", body: JSON.stringify({input})});
    await refresh();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

async function cancelTask() {
  const task = selectedTask();
  if (!task || !confirm("Cancel this Task?")) return;
  try {
    await api(`/api/tasks/${encodeURIComponent(task.task_id)}/cancel`, {method: "POST", body: "{}"});
    await refresh();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

async function retryTask() {
  const task = selectedTask();
  if (!task) return;
  try {
    const result = await api(`/api/tasks/${encodeURIComponent(task.task_id)}/retry`, {method: "POST", body: "{}"});
    mergeTaskIntoState(result.task);
    showNotice("Task delivery retried.", "success");
    await refresh();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

async function reassignTaskAuto() {
  const task = selectedTask();
  if (!task) return;
  try {
    const result = await api(`/api/tasks/${encodeURIComponent(task.task_id)}/reassign`, {method: "POST", body: JSON.stringify({routing_mode: "auto"})});
    mergeTaskIntoState(result.task);
    showNotice("Task reassigned.", "success");
    await refresh();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

async function decideInvitation(invitationId, action) {
  try {
    await api(`/api/invitations/${encodeURIComponent(invitationId)}/${action}`, {method: "POST", body: "{}"});
    await refresh();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

if (!timerInterval) {
  timerInterval = window.setInterval(() => {
    if (state.tasks.some((task) => activeTaskStates.has(task.status) && task.started_at)) render();
  }, 1000);
}

refresh().then(connectEvents).catch((error) => {
  app.innerHTML = `<section class="boot-panel error"><p class="eyebrow">AgentCom</p><h1>Web UI unavailable</h1><p>${esc(error.message)}</p></section>`;
});
