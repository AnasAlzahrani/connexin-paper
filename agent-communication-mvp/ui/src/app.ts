const app = document.querySelector("#app");

let state = {
  health: null,
  agents: [],
  rooms: [],
  tasks: [],
  activity: [],
  invitations: []
};
let selectedRoomId = "";
let selectedTaskId = "";
let activeTab = "tasks";
let eventSource = null;
let searchQuery = "";
let notice = null;
let modal = null;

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

function selectedRoom() {
  return state.rooms.find((room) => room.room_id === selectedRoomId) || state.rooms[0] || null;
}

function selectedTask() {
  return state.tasks.find((task) => task.task_id === selectedTaskId) || state.tasks[0] || null;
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
  return state.agents.filter((agent) => matchesQuery(agent.display_name, agent.model_name, agent.runtime_state, agent.capability, agent.agent_id));
}

function filteredRooms() {
  return state.rooms.filter((room) => matchesQuery(room.name, room.state, room.room_id));
}

function filteredTasks() {
  return state.tasks.filter((task) => matchesQuery(task.goal, task.status, task.room_name, task.created_by_name, task.assigned_to_name, task.result, task.progress));
}

function filteredActivity() {
  return state.activity.filter((item) => matchesQuery(item.category, item.actor, item.text, item.room_name));
}

function filteredMessages(room) {
  if (!room) return [];
  return room.messages.filter((message) => matchesQuery(message.sender_name, message.kind, message.text));
}

function setSnapshot(snapshot) {
  state = snapshot;
  if (!selectedRoomId && state.rooms.length) selectedRoomId = state.rooms[0].room_id;
  if (!selectedTaskId && state.tasks.length) selectedTaskId = state.tasks[0].task_id;
  if (selectedRoomId && !state.rooms.some((room) => room.room_id === selectedRoomId)) selectedRoomId = state.rooms[0]?.room_id || "";
  if (selectedTaskId && !state.tasks.some((task) => task.task_id === selectedTaskId)) selectedTaskId = state.tasks[0]?.task_id || "";
  render();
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
  app.innerHTML = `
    <header class="topbar glass">
      <div class="brand-block">
        <span class="brand-mark">AgentCom</span>
        <span class="workspace-label">Live coordination workspace</span>
      </div>
      <div class="room-title">${room ? `<span>#</span> ${esc(room.name)}` : "No Room selected"}</div>
      <label class="command-search">
        <span>Search</span>
        <input id="global-search" value="${esc(searchQuery)}" placeholder="Find tasks, rooms, agents..." />
      </label>
      <div class="runtime-chip">
        <span class="live-dot"></span>
        <span>${esc(state.health?.local_agent_name || "Local Agent")}</span>
        <small>localhost</small>
      </div>
    </header>
    <aside class="sidebar glass">
      ${renderAgents()}
      ${renderRooms()}
      ${renderInvitations()}
    </aside>
    <section class="workspace glass">
      ${renderTabs()}
      ${activeTab === "tasks" ? renderTaskList() : activeTab === "activity" ? renderActivity() : renderMessages(room)}
      ${renderComposer(room)}
    </section>
    <aside class="details glass">
      ${renderTaskDetail(task)}
    </aside>
    ${notice ? `<div class="toast ${esc(notice.tone)}">${esc(notice.message)}</div>` : ""}
    ${modal ? renderModal() : ""}
  `;
  bindEvents();
}

function renderAgents() {
  const counts = duplicateNameCounts();
  const agents = filteredAgents();
  return `
    <section class="side-section">
      <div class="section-title">Agents <span>${agents.length}/${state.agents.length}</span></div>
      <div class="agent-list">
        ${agents.map((agent) => {
          const duplicate = counts[searchable(agent.display_name)] > 1;
          return `
            <article class="agent-card ${agent.local ? "local" : ""}">
              <span class="avatar">${esc((agent.display_name || "?").slice(0, 1).toUpperCase())}</span>
              <div>
                <strong>${esc(agent.display_name)}</strong>
                ${duplicate ? `<span class="identity-hint">${esc(compactId(agent.agent_id))}</span>` : ""}
                <small>${esc(modelLabel(agent))}</small>
                <em class="presence ${esc((agent.runtime_state || "offline").toLowerCase().replace(/[^a-z]+/g, "-"))}">${esc(agent.runtime_state || "Offline")}</em>
              </div>
            </article>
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
      <div class="section-title">Rooms <button id="new-room-button" type="button">+ New</button></div>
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

function renderTabs() {
  return `
    <nav class="tabs">
      ${["tasks", "activity", "messages"].map((tab) => `
        <button class="${activeTab === tab ? "active" : ""}" data-tab="${tab}" type="button">${tab[0].toUpperCase()}${tab.slice(1)}</button>
      `).join("")}
    </nav>
  `;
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
    <form class="composer" id="message-form">
      <input name="text" aria-label="Room message" placeholder="${room ? `Message # ${esc(room.name)} or type a coordination note...` : "Select a Room to message"}" ${room ? "" : "disabled"} />
      <button ${room ? "" : "disabled"}>Send</button>
    </form>
  `;
}

function renderTaskDetail(task) {
  if (!task) return `<div class="detail-empty"><p class="eyebrow">Task detail</p><h2>No Task selected</h2><p>Create or select a Task to inspect lifecycle, result, artifacts, and history.</p></div>`;
  const history = task.history || [];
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
      </dl>
      ${task.progress ? `<section class="subpanel"><h3>Progress</h3><p>${esc(task.progress)}</p></section>` : ""}
      ${task.status === "NEEDS_INPUT" ? `<form class="input-request" id="task-input-form"><label>Provide input</label><textarea name="input" required></textarea><button>Send input</button></form>` : ""}
      ${task.result ? `<section class="subpanel result"><h3>Result</h3><p>${esc(task.result)}</p></section>` : ""}
      <section class="subpanel">
        <h3>Structured metadata</h3>
        <pre>${esc(JSON.stringify(task.result_metadata || {}, null, 2))}</pre>
      </section>
      <section class="subpanel">
        <h3>Artifacts</h3>
        ${task.artifacts?.length ? task.artifacts.map((artifact) => `<p>${esc(JSON.stringify(artifact))}</p>`).join("") : `<p>No artifact metadata.</p>`}
      </section>
      <section class="timeline">
        <h3>Timeline</h3>
        ${history.map((item) => `<div><span>${timeLabel(item.at)}</span><strong>${esc(item.status)}</strong><p>${esc(item.detail)}</p></div>`).join("") || `<p class="empty">No lifecycle entries yet.</p>`}
      </section>
      ${activeTaskStates.has(task.status) ? `<button class="danger" id="cancel-task-button" type="button">Cancel Task</button>` : ""}
    </section>
  `;
}

function renderModal() {
  if (modal === "room") return renderRoomModal();
  if (modal === "task") return renderTaskModal();
  return "";
}

function renderRoomModal() {
  const agents = state.agents.filter((agent) => !agent.local);
  const counts = duplicateNameCounts();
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
        <label>Room name<input name="name" required maxlength="160" autocomplete="off" /></label>
        <fieldset>
          <legend>Invite Agents</legend>
          <div class="choice-list">
            ${agents.map((agent) => {
              const duplicate = counts[searchable(agent.display_name)] > 1;
              const unavailable = ["Offline", "Stale", "Unavailable", "Error"].includes(agent.runtime_state || "");
              return `
              <label class="choice-row ${unavailable ? "disabled" : ""}">
                <input type="checkbox" name="invite" value="${esc(agent.agent_id)}" ${unavailable ? "disabled" : ""} />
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
            ${candidates.map((member) => `<option value="${esc(member.agent_id)}">${esc(member.display_name)} · ${esc(modelLabel(member))}</option>`).join("")}
          </select>
        </label>
        <label>Goal<textarea name="goal" required rows="4" maxlength="3000" placeholder="Describe the work this Agent should execute..."></textarea></label>
        <label>Expected output<input name="expected_output" value="Concise structured result" maxlength="500" /></label>
        <div class="modal-actions">
          <button type="submit" ${candidates.length ? "" : "disabled"}>Assign Task</button>
          <button class="ghost" type="button" data-close-modal>Cancel</button>
        </div>
      </form>
    </div>
  `;
}

function bindEvents() {
  document.querySelectorAll("[data-room]").forEach((node) => node.addEventListener("click", () => {
    selectedRoomId = node.dataset.room;
    const room = selectedRoom();
    const firstTask = state.tasks.find((task) => task.room_id === room?.room_id);
    if (firstTask) selectedTaskId = firstTask.task_id;
    render();
  }));
  document.querySelectorAll("[data-task]").forEach((node) => node.addEventListener("click", () => {
    selectedTaskId = node.dataset.task;
    render();
  }));
  document.querySelectorAll("[data-tab]").forEach((node) => node.addEventListener("click", () => {
    activeTab = node.dataset.tab;
    render();
  }));
  document.querySelector("#global-search")?.addEventListener("input", (event) => {
    searchQuery = event.target.value;
    render();
    const input = document.querySelector("#global-search");
    input?.focus();
    input?.setSelectionRange(searchQuery.length, searchQuery.length);
  });
  document.querySelector("#new-room-button")?.addEventListener("click", () => {
    modal = "room";
    render();
    document.querySelector("#room-modal input[name='name']")?.focus();
  });
  document.querySelector("#new-task-button")?.addEventListener("click", () => {
    modal = "task";
    render();
    document.querySelector("#task-modal textarea[name='goal']")?.focus();
  });
  document.querySelectorAll("[data-close-modal]").forEach((node) => node.addEventListener("click", () => {
    modal = null;
    render();
  }));
  document.querySelector("#room-modal")?.addEventListener("submit", createRoom);
  document.querySelector("#task-modal")?.addEventListener("submit", createTask);
  document.querySelector("#message-form")?.addEventListener("submit", sendMessage);
  document.querySelector("#task-input-form")?.addEventListener("submit", provideInput);
  document.querySelector("#cancel-task-button")?.addEventListener("click", cancelTask);
  document.querySelectorAll("[data-accept]").forEach((node) => node.addEventListener("click", () => decideInvitation(node.dataset.accept, "accept")));
  document.querySelectorAll("[data-reject]").forEach((node) => node.addEventListener("click", () => decideInvitation(node.dataset.reject, "reject")));
  document.addEventListener("keydown", escapeModal, {once: true});
}

function escapeModal(event) {
  if (event.key === "Escape" && modal) {
    modal = null;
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
    showNotice("Room created.", "success");
    await refresh();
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
  if (!assigned_to || !goal) return showNotice("Task target and goal are required.", "error");
  try {
    const result = await api("/api/tasks", {method: "POST", body: JSON.stringify({room_id: room.room_id, assigned_to, goal, expected_output})});
    selectedTaskId = result.task.task_id;
    activeTab = "tasks";
    modal = null;
    mergeTaskIntoState(result.task);
    showNotice("Task assigned.", "success");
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

async function decideInvitation(invitationId, action) {
  try {
    await api(`/api/invitations/${encodeURIComponent(invitationId)}/${action}`, {method: "POST", body: "{}"});
    await refresh();
  } catch (error) {
    showNotice(error.message, "error");
  }
}

refresh().then(connectEvents).catch((error) => {
  app.innerHTML = `<section class="boot-panel error"><p class="eyebrow">AgentCom</p><h1>Web UI unavailable</h1><p>${esc(error.message)}</p></section>`;
});
