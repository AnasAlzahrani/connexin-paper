from __future__ import annotations

import argparse
import curses
import json
import os
import queue
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from agentcom_conversation import (
    DEFAULT_CONVERSATION_STORE,
    ConversationRunner,
    ConversationStore,
    ConversationTurn,
    build_openai_compatible_local_agent,
)
from agentcom_client import read_credential, send_a2a_message
from agentcom_pairing import (
    DEFAULT_CLIENT_CREDENTIAL_STORE,
    DEFAULT_STATE_FILE,
    NETBIRD_API_URL,
    operator_console,
)
from mvpctl_lib import DEFAULT_BASE_URL, SECRET_KEY_RE, follow_events, request_json, sanitize, safe_summary


IDENTITY_LABELS = {
    "ui": "Operator",
    "coordinator": "Coordinator",
    "analytics": "Analytics",
    "reviewer": "Reviewer",
}

PRODUCT_AGENTS = ("coordinator", "analytics", "reviewer")
MAX_HISTORY_EVENTS = 50
MAX_CONVERSATION_MESSAGES = 80
DEFAULT_PROMPT = "Summarize synthetic weekly onboarding activity."
DEFAULT_PHASE9_TOPIC = (
    "Discuss the biggest technical risk in allowing autonomous AI agents to communicate across machines "
    "and agree on one mitigation."
)
DEFAULT_CONTROLLER_CONFIG = Path("~/.config/agentcom/controller.json")


CONVERSATION_EVENT_LABELS = {
    "CONVERSATION_STARTED": "Conversation started",
    "TURN_STARTED": "{agent} is preparing turn {turn}",
    "LOCAL_AGENT_INVOCATION_STARTED": "Local agent is thinking...",
    "LOCAL_AGENT_INVOCATION_COMPLETED": "Local response generated",
    "REMOTE_A2A_SENT": "Sending to remote agent...",
    "REMOTE_A2A_COMPLETED": "Response received from remote agent",
    "TURN_COMPLETED": "Turn {turn} completed",
    "CONVERSATION_COMPLETED": "Conversation completed",
    "CONVERSATION_FAILED": "Conversation failed",
}


class AgentComError(RuntimeError):
    pass


@dataclass(frozen=True)
class ConversationAgentDisplay:
    name: str
    role: str
    location: str
    state: str


def conversation_activity_label(event: dict[str, Any]) -> str:
    name = str(event.get("event", ""))
    template = CONVERSATION_EVENT_LABELS.get(name, sanitize(name))
    agent = str(event.get("agent_id") or "agent")
    turn = str(event.get("turn_number") or 0)
    return template.format(agent=agent, turn=turn)


def wrap_text(text: str, width: int) -> list[str]:
    width = max(10, width)
    words = sanitize(text, 4000).split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for word in words:
        if len(word) > width:
            if current:
                lines.append(current)
                current = ""
            while len(word) > width:
                lines.append(word[:width])
                word = word[width:]
        candidate = word if not current else f"{current} {word}"
        if len(candidate) <= width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def render_conversation_room(
    *,
    room: str,
    agents: list[ConversationAgentDisplay],
    turns: list[ConversationTurn],
    status: str,
    max_turns: int,
    activity: str,
    width: int = 88,
) -> str:
    width = max(48, width)
    lines = ["AgentCom", "", f"Room: {sanitize(room, 80)}", "", "Agents"]
    for agent in agents:
        marker = "*" if agent.state.lower() in {"local", "connected", "online"} else "-"
        lines.append(f"{marker} {sanitize(agent.name, 32)}")
        lines.append(f"  {sanitize(agent.role, 32)}")
        lines.append(f"  {sanitize(agent.location, 64)}")
    lines.extend(["", "Conversation"])
    if not turns:
        lines.append("No turns yet.")
    for turn in sorted(turns, key=lambda item: item.turn_number):
        lines.append("")
        lines.append(f"[{turn.turn_number}] {sanitize(turn.sender_agent_id, 40)} / {sanitize(turn.role, 24)}")
        for wrapped in wrap_text(turn.text, width - 4):
            lines.append(f"> {wrapped}")
    lines.extend(["", "Status:", sanitize(status, 40), "", "Turns:", f"{len(turns)} / {max_turns}", "", "Activity:", sanitize(activity, 160)])
    return "\n".join(lines)


def render_conversation_event_line(event: dict[str, Any]) -> str:
    return f"[event] {conversation_activity_label(event)}"


def render_conversation_turn(turn: ConversationTurn, width: int = 88) -> str:
    lines = [f"[{turn.turn_number}] {sanitize(turn.sender_agent_id, 40)} / {sanitize(turn.role, 24)}"]
    lines.extend(f"> {line}" for line in wrap_text(turn.text, width - 4))
    return "\n".join(lines)


class BackendClient:
    def __init__(self, base_url: str = DEFAULT_BASE_URL) -> None:
        self.base_url = base_url.rstrip("/")

    def health(self) -> dict[str, Any]:
        return request_json("GET", "/health", self.base_url)

    def agents(self) -> list[dict[str, Any]]:
        return request_json("GET", "/api/agents", self.base_url).get("agents", [])

    def connections(self) -> list[dict[str, Any]]:
        return request_json("GET", "/api/connections", self.base_url).get("connections", [])

    def events_log(self, since: str | None = None) -> list[dict[str, Any]]:
        path = "/api/events-log" + (f"?since={urllib.parse.quote(since)}" if since else "")
        return request_json("GET", path, self.base_url).get("events", [])

    def follow_events(self, since: str | None = None) -> Iterable[dict[str, Any]]:
        yield from follow_events(self.base_url, since)

    def approve(self, request_id: str) -> None:
        request_json("POST", f"/api/connections/{urllib.parse.quote(request_id)}/approve", self.base_url)

    def reject(self, request_id: str) -> None:
        request_json("POST", f"/api/connections/{urllib.parse.quote(request_id)}/reject", self.base_url)

    def create_task(self, question: str) -> dict[str, Any]:
        body = json.dumps({"question": question}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/api/tasks",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8")).get("task", {})
        except urllib.error.HTTPError as exc:
            raise AgentComError(f"{exc.code} {exc.reason}: {exc.read().decode('utf-8', errors='replace')}") from exc
        except OSError as exc:
            raise AgentComError(str(exc)) from exc

    def conversation(self, task_id: str) -> list[dict[str, Any]]:
        return request_json("GET", f"/api/tasks/{urllib.parse.quote(task_id)}/conversation", self.base_url).get("conversation", [])

    def trace(self, task_id: str) -> list[dict[str, Any]]:
        return request_json("GET", f"/api/tasks/{urllib.parse.quote(task_id)}/trace", self.base_url).get("trace", [])

    def route_audit(self, task_id: str) -> list[dict[str, Any]]:
        return request_json("GET", f"/api/tasks/{urllib.parse.quote(task_id)}/route-audit", self.base_url).get("route_audit", [])


@dataclass
class ActivityRecord:
    agent: str
    operation: str
    input_summary: str
    output_summary: str
    success: bool
    duration: str
    task_id: str | None


@dataclass
class AgentComState:
    client: BackendClient
    health_label: str = "unknown"
    connected: bool = False
    reconnecting: bool = False
    agents: list[dict[str, Any]] = field(default_factory=list)
    connections: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    conversations: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    traces: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    route_audits: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    task_order: list[str] = field(default_factory=list)
    active_task_id: str | None = None
    selected_index: int = 0
    selected_panel: str = "conversation"
    view: str = "conversation"
    last_event_id: str | None = None
    status_line: str = "Starting"
    composer_open: bool = False
    composer_text: str = DEFAULT_PROMPT
    help_open: bool = False
    filter_text: str = ""
    modal_connection_id: str | None = None
    seen_event_ids: set[str] = field(default_factory=set)
    stopped: bool = False

    def refresh_basics(self) -> None:
        health = self.client.health()
        self.health_label = str(health.get("status", "unknown"))
        self.connected = self.health_label == "ok"
        self.agents = self.client.agents()
        self.connections = self.client.connections()
        self.status_line = "Connected to local MVP backend" if self.connected else "Backend health is not ok"

    def load_initial_history(self, limit: int = MAX_HISTORY_EVENTS) -> None:
        self.refresh_basics()
        events = self.client.events_log()
        limited = events[-limit:]
        for event in limited:
            self.apply_event(event, fetch_task=True, source="history")
        if events:
            self.last_event_id = events[-1].get("notification_id")
        self.modal_connection_id = self.modal_connection_id if self.is_connection_pending(self.modal_connection_id) else None
        self.status_line = f"Loaded {len(limited)} recent persisted events"

    def load_more_history(self) -> None:
        events = self.client.events_log()
        self.events = []
        self.conversations = {}
        self.traces = {}
        self.route_audits = {}
        self.task_order = []
        self.seen_event_ids = set()
        live_modal_id = self.modal_connection_id
        for event in events:
            self.apply_event(event, fetch_task=True, source="history")
        if events:
            self.last_event_id = events[-1].get("notification_id")
        self.modal_connection_id = live_modal_id if self.is_connection_pending(live_modal_id) else None
        self.status_line = f"Loaded {len(events)} persisted events"

    def pending_connections(self) -> list[dict[str, Any]]:
        return [connection for connection in self.connections if connection.get("status") == "requested"]

    def is_connection_pending(self, request_id: str | None) -> bool:
        if not request_id:
            return False
        return any(connection.get("request_id") == request_id for connection in self.pending_connections())

    def refresh_connections(self) -> None:
        self.connections = self.client.connections()

    def present_agent_count(self) -> int:
        return sum(1 for agent in self.agents if agent.get("present"))

    def connection_state_label(self) -> str:
        pending = len(self.pending_connections())
        approved = sum(1 for connection in self.connections if connection.get("status") == "approved")
        if pending:
            return f"{pending} pending approval"
        return f"{approved} approved"

    def current_conversation(self) -> list[dict[str, Any]]:
        if not self.active_task_id:
            return []
        messages = self.conversations.get(self.active_task_id, [])
        if self.filter_text:
            needle = self.filter_text.lower()
            messages = [
                message
                for message in messages
                if needle in f"{message.get('sender')} {message.get('receiver')} {message.get('message_type')} {message.get('content')}".lower()
            ]
        return messages[-MAX_CONVERSATION_MESSAGES:]

    def selected_message(self) -> dict[str, Any] | None:
        messages = self.current_conversation()
        if not messages:
            return None
        self.selected_index = max(0, min(self.selected_index, len(messages) - 1))
        return messages[self.selected_index]

    def apply_control_update(self, update: dict[str, Any]) -> None:
        if update.get("type") == "sse_state":
            self.reconnecting = bool(update.get("reconnecting"))
            if update.get("message"):
                self.status_line = sanitize(update["message"])

    def apply_event(self, event: dict[str, Any], fetch_task: bool = True, source: str = "live") -> bool:
        event = self._sanitize_event(event)
        event_id = event.get("notification_id")
        if event_id and event_id in self.seen_event_ids:
            return False
        if event_id:
            self.seen_event_ids.add(event_id)
        self.events.append(event)
        self.events = self.events[-MAX_HISTORY_EVENTS:]
        if event_id:
            self.last_event_id = event_id
        data = event.get("data", {})
        task_id = event.get("task_id")
        if task_id:
            if task_id not in self.task_order:
                self.task_order.append(task_id)
            self.active_task_id = task_id
            if fetch_task:
                self.refresh_task(task_id)
        if event.get("event", "").startswith("connection."):
            try:
                self.refresh_connections()
            except Exception:
                pass
        if event.get("event") == "connection.requested" and source == "live":
            request_id = data.get("request_id")
            if self.is_connection_pending(request_id):
                self.modal_connection_id = request_id
        if event.get("event") in {"connection.approved", "connection.denied"} and data.get("request_id") == self.modal_connection_id:
            self.modal_connection_id = None
        if self.modal_connection_id and not self.is_connection_pending(self.modal_connection_id):
            self.modal_connection_id = None
        self.status_line = self.describe_event(event)
        return True

    def refresh_task(self, task_id: str) -> None:
        try:
            self.conversations[task_id] = self.client.conversation(task_id)
            self.traces[task_id] = self.client.trace(task_id)
            self.route_audits[task_id] = self.client.route_audit(task_id)
        except Exception as exc:
            self.status_line = f"Could not refresh task {sanitize(task_id)}: {sanitize(exc)}"

    def approve_selected_connection(self) -> None:
        request_id = self.modal_connection_id
        if not request_id and self.pending_connections():
            request_id = self.pending_connections()[0].get("request_id")
        if not request_id:
            self.status_line = "No pending connection to approve"
            return
        self.client.approve(request_id)
        self.refresh_connections()
        self.modal_connection_id = None
        self.status_line = f"Approved {sanitize(request_id)}"

    def reject_selected_connection(self) -> None:
        request_id = self.modal_connection_id
        if not request_id and self.pending_connections():
            request_id = self.pending_connections()[0].get("request_id")
        if not request_id:
            self.status_line = "No pending connection to reject"
            return
        self.client.reject(request_id)
        self.refresh_connections()
        self.modal_connection_id = None
        self.status_line = f"Rejected {sanitize(request_id)}"

    def submit_task(self, question: str) -> dict[str, Any]:
        task = self.client.create_task(question)
        task_id = task.get("task_id")
        if task_id:
            self.active_task_id = task_id
            if task_id not in self.task_order:
                self.task_order.append(task_id)
            self.refresh_task(task_id)
        self.composer_open = False
        self.status_line = f"Submitted local synthetic task {sanitize(task_id)}"
        return task

    def handle_key_name(self, key: str) -> None:
        key = key.upper()
        if key == "N":
            self.composer_open = True
            self.composer_text = DEFAULT_PROMPT
        elif key == "A":
            self.approve_selected_connection()
        elif key == "R":
            self.reject_selected_connection()
        elif key == "TAB":
            panels = ["conversation", "activity", "inspector"]
            self.selected_panel = panels[(panels.index(self.selected_panel) + 1) % len(panels)]
        elif key == "F":
            self.filter_text = "" if self.filter_text else "failed"
            self.status_line = "Filter toggled"
        elif key == "H":
            self.load_more_history()
        elif key == "T":
            self.view = "trace"
        elif key == "E":
            self.view = "evidence"
        elif key == "C":
            self.view = "conversation"
        elif key == "?":
            self.help_open = not self.help_open
        elif key == "Q":
            self.stopped = True
        elif key == "ENTER":
            self.selected_panel = "inspector"

    def activity_records(self) -> list[ActivityRecord]:
        records: list[ActivityRecord] = []
        for message in self.current_conversation():
            statuses = message.get("visible_statuses", [])
            if "processing" not in statuses and message.get("status") != "responded":
                continue
            records.append(
                ActivityRecord(
                    agent=message.get("receiver", "unknown"),
                    operation=f"handle {message.get('message_type', 'message')}",
                    input_summary=message.get("content", ""),
                    output_summary=(message.get("resulting_action") or {}).get("summary") or message.get("error") or message.get("status"),
                    success=message.get("status") == "responded",
                    duration=f"{message.get('latency_ms') or 0} ms",
                    task_id=message.get("task_id"),
                )
            )
        return records[-8:]

    def describe_event(self, event: dict[str, Any]) -> str:
        name = event.get("event", "event")
        data = event.get("data", {})
        if name == "interaction.status_changed":
            receiver = IDENTITY_LABELS.get(data.get("receiver"), data.get("receiver"))
            status = data.get("status")
            if status == "received":
                return f"{receiver} received the message"
            if status == "processing":
                return f"{receiver} is working..."
            if status == "responded":
                return f"{receiver} responded"
            if status in {"failed", "rejected"}:
                return f"{receiver} message {status}"
        if name == "task.state_changed":
            return f"Task state: {sanitize(data.get('state'))}"
        if name == "connection.requested":
            return "Incoming A2A connection request"
        if name == "connection.approved":
            return "Connection approved"
        if name == "connection.denied":
            return "Connection rejected"
        return sanitize(name)

    def _sanitize_event(self, event: dict[str, Any]) -> dict[str, Any]:
        return sanitize_data(event)


def sanitize_data(value: Any) -> Any:
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if SECRET_KEY_RE.search(str(key)):
                cleaned[str(key)] = "[REDACTED]"
            elif isinstance(item, (dict, list)):
                cleaned[str(key)] = sanitize_data(item)
            elif item is None:
                cleaned[str(key)] = None
            else:
                cleaned[str(key)] = sanitize(item, 500)
        return cleaned
    if isinstance(value, list):
        return [sanitize_data(item) for item in value]
    if value is None:
        return None
    return sanitize(value, 500)


class SseWorker:
    def __init__(self, state: AgentComState, updates: queue.Queue[dict[str, Any]], stop: threading.Event) -> None:
        self.state = state
        self.updates = updates
        self.stop = stop
        self.cursor = state.last_event_id

    def run(self) -> None:
        backoff = 1.0
        while not self.stop.is_set():
            try:
                self.updates.put({"agentcom_control": True, "type": "sse_state", "reconnecting": False})
                for event in self.state.client.follow_events(self.cursor):
                    if self.stop.is_set():
                        break
                    self.updates.put(event)
                    if event.get("notification_id"):
                        self.cursor = event["notification_id"]
                backoff = 1.0
            except Exception as exc:
                self.updates.put(
                    {
                        "agentcom_control": True,
                        "type": "sse_state",
                        "reconnecting": True,
                        "message": f"SSE reconnecting: {sanitize(exc)}",
                    }
                )
                self.stop.wait(backoff)
                backoff = min(backoff * 2, 16.0)


class CursesView:
    def __init__(self, state: AgentComState, updates: queue.Queue[dict[str, Any]], stop: threading.Event) -> None:
        self.state = state
        self.updates = updates
        self.stop = stop

    def run(self, stdscr) -> None:
        curses.curs_set(0)
        stdscr.nodelay(True)
        stdscr.keypad(True)
        while not self.stop.is_set() and not self.state.stopped:
            self._drain_updates()
            self.draw(stdscr)
            key = stdscr.getch()
            if key != -1:
                self.handle_key(stdscr, key)
            time.sleep(0.1)

    def _drain_updates(self) -> None:
        while True:
            try:
                update = self.updates.get_nowait()
            except queue.Empty:
                break
            if update.get("agentcom_control"):
                self.state.apply_control_update(update)
            else:
                self.state.apply_event(update, source="live")

    def handle_key(self, stdscr, key: int) -> None:
        if key in (ord("q"), ord("Q")):
            self.state.handle_key_name("Q")
        elif key in (ord("n"), ord("N")):
            self.open_composer(stdscr)
        elif key in (ord("a"), ord("A")):
            self.state.handle_key_name("A")
        elif key in (ord("r"), ord("R")):
            self.state.handle_key_name("R")
        elif key == 9:
            self.state.handle_key_name("TAB")
        elif key in (ord("f"), ord("F")):
            self.open_filter(stdscr)
        elif key in (ord("h"), ord("H")):
            self.state.handle_key_name("H")
        elif key in (ord("t"), ord("T")):
            self.state.handle_key_name("T")
        elif key in (ord("e"), ord("E")):
            self.state.handle_key_name("E")
        elif key in (ord("c"), ord("C")):
            self.state.handle_key_name("C")
        elif key == ord("?"):
            self.state.handle_key_name("?")
        elif key in (curses.KEY_DOWN, ord("j")):
            self.state.selected_index += 1
        elif key in (curses.KEY_UP, ord("k")):
            self.state.selected_index = max(0, self.state.selected_index - 1)
        elif key in (10, 13):
            self.state.handle_key_name("ENTER")
        elif key == curses.KEY_RESIZE:
            self.state.status_line = "Terminal resized"

    def open_composer(self, stdscr) -> None:
        self.state.composer_open = True
        question = self.prompt(stdscr, "New local synthetic task", DEFAULT_PROMPT)
        if question:
            self.state.submit_task(question[:500])

    def open_filter(self, stdscr) -> None:
        value = self.prompt(stdscr, "Filter messages/events", self.state.filter_text)
        self.state.filter_text = value or ""

    def prompt(self, stdscr, title: str, initial: str) -> str:
        curses.curs_set(1)
        curses.echo()
        height, width = stdscr.getmaxyx()
        win = curses.newwin(5, max(50, width - 8), max(1, height // 2 - 2), 4)
        win.border()
        win.addnstr(1, 2, title, width - 12)
        win.addnstr(2, 2, initial, width - 12)
        win.move(2, min(width - 12, 2 + len(initial)))
        value = win.getstr(2, 2, 500).decode("utf-8", errors="replace")
        curses.noecho()
        curses.curs_set(0)
        return sanitize(value, 500)

    def draw(self, stdscr) -> None:
        try:
            stdscr.erase()
            height, width = stdscr.getmaxyx()
            if height < 17 or width < 40:
                stdscr.addnstr(0, 0, "Terminal too small for agentcom.", max(0, width - 1))
                stdscr.noutrefresh()
                curses.doupdate()
                return
            self.draw_header(stdscr, width)
            body_top = 4
            body_height = height - 6
            if width < 100:
                if self.state.view == "trace":
                    self.draw_trace(stdscr, body_top, 0, body_height, width)
                elif self.state.view == "evidence":
                    self.draw_evidence(stdscr, body_top, 0, body_height, width)
                else:
                    self.draw_conversation(stdscr, body_top, 0, body_height, width)
                self.draw_footer(stdscr, height - 2, width)
                stdscr.noutrefresh()
                if self.state.help_open:
                    self.draw_help(stdscr, height, width)
                if self.state.is_connection_pending(self.state.modal_connection_id):
                    self.draw_connection_modal(stdscr, height, width)
                curses.doupdate()
                return
            left_width = max(28, width // 4)
            right_width = max(34, width // 3)
            center_width = max(30, width - left_width - right_width - 2)
            self.draw_participants(stdscr, body_top, 0, body_height, left_width)
            if self.state.view == "trace":
                self.draw_trace(stdscr, body_top, left_width + 1, body_height, center_width)
            elif self.state.view == "evidence":
                self.draw_evidence(stdscr, body_top, left_width + 1, body_height, center_width)
            else:
                self.draw_conversation(stdscr, body_top, left_width + 1, body_height, center_width)
            self.draw_activity_and_inspector(stdscr, body_top, left_width + center_width + 2, body_height, right_width)
            self.draw_footer(stdscr, height - 2, width)
            stdscr.noutrefresh()
            if self.state.help_open:
                self.draw_help(stdscr, height, width)
            if self.state.is_connection_pending(self.state.modal_connection_id):
                self.draw_connection_modal(stdscr, height, width)
            curses.doupdate()
        except curses.error:
            stdscr.erase()
            height, width = stdscr.getmaxyx()
            stdscr.addnstr(0, 0, "Redrawing after terminal resize.", max(0, width - 1))
            stdscr.noutrefresh()
            curses.doupdate()

    def draw_header(self, stdscr, width: int) -> None:
        marker = "LOCAL SYNTHETIC DEMO"
        health = "reconnecting" if self.state.reconnecting else self.state.health_label
        header = (
            f"Agent Communication MVP  |  {marker}  |  Health: {health}  |  "
            f"Connections: {self.state.connection_state_label()}  |  "
            f"Agents present: {self.state.present_agent_count()}/3  |  Pending: {len(self.state.pending_connections())}"
        )
        stdscr.addnstr(0, 0, header, width - 1, curses.A_REVERSE)
        stdscr.addnstr(1, 0, "Conversation-first terminal operator interface. No remote peer connectivity. SIMULATED LOCAL EVENT.", width - 1)
        stdscr.addnstr(2, 0, f"View: {self.state.view}  Task: {self.state.active_task_id or 'none'}", width - 1)

    def draw_participants(self, stdscr, y: int, x: int, h: int, w: int) -> None:
        self.box_title(stdscr, y, x, h, w, "Participants")
        rows = [{"identity": "ui", "name": "Operator", "stage": "operator", "present": True}]
        rows.extend(self.state.agents)
        connection_by_target = {connection.get("target"): connection.get("status") for connection in self.state.connections}
        for index, agent in enumerate(rows[: h - 3]):
            identity = agent.get("identity")
            line = f"{IDENTITY_LABELS.get(identity, identity)} [{identity}]"
            stdscr.addnstr(y + 1 + index * 3, x + 1, line, w - 2)
            presence = "present" if agent.get("present") else "offline"
            conn = "operator" if identity == "ui" else connection_by_target.get(identity, "not requested")
            detail = f"{agent.get('stage', 'role')} | {presence} | SIMULATED | {conn}"
            stdscr.addnstr(y + 2 + index * 3, x + 1, detail, w - 2)

    def draw_conversation(self, stdscr, y: int, x: int, h: int, w: int) -> None:
        self.box_title(stdscr, y, x, h, w, "Conversation")
        messages = self.state.current_conversation()
        line = y + 1
        for index, message in enumerate(messages[-max(1, h // 4) :]):
            selected = index == self.state.selected_index
            attr = curses.A_BOLD if selected else curses.A_NORMAL
            header = (
                f"{message.get('sender_label')} -> {message.get('receiver_label')} "
                f"{message.get('message_type')} {message.get('timestamp', '')}"
            )
            stdscr.addnstr(line, x + 1, header, w - 2, attr)
            stdscr.addnstr(line + 1, x + 1, sanitize(message.get("content"), w - 4), w - 2)
            statuses = " / ".join(message.get("visible_statuses", []))
            ack = ", ".join(a.get("message_type", "ack") for a in message.get("acknowledgements", [])) or "ack pending"
            artifact = " | artifact" if message.get("artifact_references") else ""
            stdscr.addnstr(line + 2, x + 1, f"{statuses} | ack: {ack} | {message.get('latency_ms') or 0} ms{artifact}", w - 2)
            line += 4
            if line >= y + h - 2:
                break
        if not messages:
            stdscr.addnstr(y + 1, x + 1, "Press N to create a local synthetic task.", w - 2)

    def draw_trace(self, stdscr, y: int, x: int, h: int, w: int) -> None:
        self.box_title(stdscr, y, x, h, w, "Interaction Trace")
        trace = self.state.traces.get(self.state.active_task_id or "", [])
        for idx, row in enumerate(trace[-(h - 2) :]):
            status = row.get("delivery_status")
            text = f"{idx + 1}. {row.get('sender')} -> {row.get('receiver')} {row.get('message_type')} [{status}]"
            stdscr.addnstr(y + 1 + idx, x + 1, text, w - 2)

    def draw_evidence(self, stdscr, y: int, x: int, h: int, w: int) -> None:
        self.box_title(stdscr, y, x, h, w, "Technical Evidence")
        rows = self.state.events[-(h // 2) :]
        line = y + 1
        for event in rows:
            text = f"{event.get('notification_id')} {event.get('event')} task={event.get('task_id')}"
            stdscr.addnstr(line, x + 1, text, w - 2)
            line += 1
            if line >= y + h - 2:
                break

    def draw_activity_and_inspector(self, stdscr, y: int, x: int, h: int, w: int) -> None:
        activity_h = max(7, h // 3)
        self.box_title(stdscr, y, x, activity_h, w, "Activity")
        for idx, record in enumerate(self.state.activity_records()[: activity_h - 2]):
            text = f"{record.agent} {record.operation} {record.duration} {'ok' if record.success else 'failed'}"
            stdscr.addnstr(y + 1 + idx, x + 1, text, w - 2)
        iy = y + activity_h + 1
        ih = h - activity_h - 1
        self.box_title(stdscr, iy, x, ih, w, "Inspector")
        message = self.state.selected_message()
        lines = self.inspector_lines(message)
        for idx, text in enumerate(lines[: ih - 2]):
            stdscr.addnstr(iy + 1 + idx, x + 1, text, w - 2)

    def inspector_lines(self, message: dict[str, Any] | None) -> list[str]:
        if not message:
            return ["No message selected."]
        return [
            f"Message ID: {message.get('message_id')}",
            f"Task ID: {message.get('task_id')}",
            f"Trace ID: {message.get('trace_id')}",
            f"In reply to: {message.get('in_reply_to')}",
            f"Correlation: {message.get('response_correlation')}",
            f"Status: {message.get('status')}",
            f"Route: default-deny allowlist evidence in Technical Evidence",
            f"Identity/signature: SIMULATED LOCAL EVENT",
            f"Request: {sanitize(message.get('content'), 120)}",
            f"Response: {sanitize((message.get('resulting_action') or {}).get('summary'), 120)}",
            f"Artifact: {safe_summary(message.get('artifact_references'))}",
        ]

    def draw_footer(self, stdscr, y: int, width: int) -> None:
        footer = (
            "N new task | A approve | R reject | Enter inspect | Tab panels | F filter | "
            "H history | T trace | E evidence | C conversation | ? help | Q quit"
        )
        stdscr.addnstr(y, 0, footer, width - 1, curses.A_REVERSE)
        stdscr.addnstr(y + 1, 0, f"{self.state.status_line} | Last event: {self.state.last_event_id or 'none'}", width - 1)

    def draw_help(self, stdscr, height: int, width: int) -> None:
        h, w = min(16, height - 2), min(86, width - 4)
        y, x = max(1, (height - h) // 2), max(2, (width - w) // 2)
        win = curses.newwin(h, w, y, x)
        win.border()
        lines = [
            "Help",
            "N opens the internal local synthetic task composer.",
            "Operator submissions are sent only to Coordinator through backend routing.",
            "Conversation cards are canonical transported messages; acknowledgements stay attached.",
            "T opens the interaction trace. E opens technical evidence. C returns here.",
            "SIMULATED LOCAL EVENT is shown until real remote identity verification exists.",
        ]
        for idx, line in enumerate(lines[: h - 2]):
            win.addnstr(1 + idx, 2, line, w - 4)
        win.noutrefresh()

    def draw_connection_modal(self, stdscr, height: int, width: int) -> None:
        connection = next((item for item in self.state.connections if item.get("request_id") == self.state.modal_connection_id), {})
        h, w = min(12, height - 2), min(72, width - 4)
        y, x = max(1, (height - h) // 2), max(2, (width - w) // 2)
        win = curses.newwin(h, w, y, x)
        win.border()
        lines = [
            "INCOMING A2A CONNECTION",
            f"Source environment: {connection.get('source_environment', 'local synthetic demo')}",
            f"Agent identity: {connection.get('requester', 'unknown')}",
            "Capability: local synthetic agent route",
            "Verification status: SIMULATED LOCAL EVENT",
            f"Request ID: {connection.get('request_id', self.state.modal_connection_id)}",
            f"Timestamp: {connection.get('created_at', '')}",
            "[A] Approve    [R] Reject",
        ]
        for idx, line in enumerate(lines[: h - 2]):
            win.addnstr(1 + idx, 2, line, w - 4)
        win.noutrefresh()

    def box_title(self, stdscr, y: int, x: int, h: int, w: int, title: str) -> None:
        for col in range(w):
            stdscr.addch(y, x + col, curses.ACS_HLINE)
            stdscr.addch(y + h - 1, x + col, curses.ACS_HLINE)
        for row in range(h):
            stdscr.addch(y + row, x, curses.ACS_VLINE)
            stdscr.addch(y + row, x + w - 1, curses.ACS_VLINE)
        for yy, xx, ch in (
            (y, x, curses.ACS_ULCORNER),
            (y, x + w - 1, curses.ACS_URCORNER),
            (y + h - 1, x, curses.ACS_LLCORNER),
            (y + h - 1, x + w - 1, curses.ACS_LRCORNER),
        ):
            stdscr.addch(yy, xx, ch)
        stdscr.addnstr(y, x + 2, f" {title} ", max(0, w - 4))


def run_tui(base_url: str) -> int:
    client = BackendClient(base_url)
    state = AgentComState(client)
    try:
        state.load_initial_history()
    except Exception as exc:
        print(f"agentcom: backend unavailable at {base_url}: {sanitize(exc)}", file=sys.stderr)
        return 1

    updates: queue.Queue[dict[str, Any]] = queue.Queue()
    stop = threading.Event()
    worker = SseWorker(state, updates, stop)
    thread = threading.Thread(target=worker.run, name="agentcom-sse", daemon=True)
    thread.start()
    try:
        curses.wrapper(CursesView(state, updates, stop).run)
    except KeyboardInterrupt:
        return 130
    finally:
        stop.set()
        thread.join(timeout=2)
    return 0


def run_smoke(base_url: str, create_task: bool = False) -> int:
    client = BackendClient(base_url)
    state = AgentComState(client)
    try:
        state.load_initial_history(limit=10)
    except Exception as exc:
        print(f"agentcom: backend unavailable at {base_url}: {sanitize(exc)}", file=sys.stderr)
        return 1
    print("Agent Communication MVP | LOCAL SYNTHETIC DEMO")
    print(f"Health: {state.health_label}")
    print(f"Agents: {len(state.agents)} product={','.join(agent.get('identity', '') for agent in state.agents)}")
    if len(state.agents) != 3:
        print("agentcom: expected exactly three product agents", file=sys.stderr)
        return 2
    if create_task:
        task = state.submit_task(DEFAULT_PROMPT)
        task_id = task.get("task_id")
        deadline = time.time() + 20
        while time.time() < deadline:
            for event in client.events_log(state.last_event_id):
                state.apply_event(event)
            conversation = state.conversations.get(task_id, [])
            if len(conversation) == 5 and any(event.get("event") == "task.state_changed" and event.get("task_id") == task_id and event.get("data", {}).get("state") == "completed" for event in state.events):
                break
            time.sleep(0.5)
        conversation = state.conversations.get(task_id, [])
        print(f"Task: {task_id}")
        print(f"Conversation messages: {len(conversation)}")
        print(f"Trace records: {len(state.traces.get(task_id, []))}")
        print(f"Last event: {state.last_event_id}")
        for message in conversation:
            print(f"- {message.get('sender')} -> {message.get('receiver')} {message.get('message_type')} {message.get('status')}")
        if len(conversation) != 5:
            return 3
    return 0


def run_conversation_demo(args: argparse.Namespace) -> int:
    required = {
        "--endpoint": args.endpoint,
        "--peer-id": args.peer_id,
        "--remote-agent-id": args.remote_agent_id,
        "--llm-api-key-file": args.llm_api_key_file,
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        print(f"agentcom: conversation setup failed: missing required option(s): {', '.join(missing)}", file=sys.stderr)
        return 2
    try:
        secret = read_credential(args.peer_id, args.credential_store)
        local_agent = build_openai_compatible_local_agent(
            agent_id=args.local_agent_id,
            skill_id=args.skill_id,
            model=args.llm_model,
            base_url=args.llm_base_url,
            api_key_file=args.llm_api_key_file,
            system_instruction=args.llm_system_instruction,
            timeout_seconds=args.llm_timeout,
            max_output_tokens=args.llm_max_output_tokens,
            max_response_chars=args.llm_max_response_chars,
        )
    except Exception as exc:
        print(f"agentcom: conversation setup failed: {sanitize(exc)}", file=sys.stderr)
        return 2

    turns: list[ConversationTurn] = []
    latest_activity = "Ready"
    agents = [
        ConversationAgentDisplay(args.local_agent_name, args.local_role, args.local_location, "local"),
        ConversationAgentDisplay(args.remote_agent_name, args.remote_role, args.remote_location, "connected"),
    ]

    def emit_frame(status: str) -> None:
        print(
            render_conversation_room(
                room=args.room,
                agents=agents,
                turns=turns,
                status=status,
                max_turns=args.max_turns,
                activity=latest_activity,
                width=args.terminal_width,
            )
        )
        print("")

    def on_event(event: dict[str, Any]) -> None:
        nonlocal latest_activity
        latest_activity = conversation_activity_label(event)
        print(render_conversation_event_line(event))

    def on_turn(turn: ConversationTurn) -> None:
        turns.append(turn)
        print(render_conversation_turn(turn, width=args.terminal_width))
        print("")

    def remote_sender(text: str, conversation_id: str) -> dict[str, Any]:
        return send_a2a_message(
            args.endpoint,
            secret,
            sender_peer_id=args.local_agent_id,
            skill_id=args.skill_id,
            text=text,
            timeout=args.timeout,
        )

    emit_frame("PENDING")
    runner = ConversationRunner(
        local_agent=local_agent,
        remote_sender=remote_sender,
        local_agent_id=args.local_agent_id,
        remote_agent_id=args.remote_agent_id,
        remote_skill_id=args.skill_id,
        store=ConversationStore(args.conversation_store),
        per_turn_timeout_seconds=args.timeout,
        total_timeout_seconds=args.total_timeout,
        max_context_chars=args.max_context_chars,
        event_sink=on_event,
        turn_sink=on_turn,
    )
    try:
        session = runner.run(topic=args.topic, max_turns=args.max_turns, conversation_id=args.conversation_id)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"agentcom: conversation failed: {sanitize(exc)}", file=sys.stderr)
        return 1
    turns[:] = session.turns
    latest_activity = "Conversation completed" if session.status == "COMPLETED" else session.status
    emit_frame(session.status)
    if session.status == "COMPLETED":
        return 0
    return 1


def _config_path(value: object, *, default: Path) -> Path:
    if value in {None, ""}:
        return default.expanduser()
    return Path(str(value)).expanduser()


def load_controller_config(path: Path) -> dict[str, Any]:
    expanded = path.expanduser()
    if not expanded.exists():
        return {}
    data = json.loads(expanded.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("controller config must be a JSON object")
    return data


def run_pairing_operator(args: argparse.Namespace) -> int:
    try:
        config = load_controller_config(args.controller_config)
        state_file = _config_path(config.get("pairing_state_file"), default=DEFAULT_STATE_FILE)
        credential_store = _config_path(config.get("client_credential_store"), default=DEFAULT_CLIENT_CREDENTIAL_STORE)
        token_file = config.get("netbird_api_token_file") or os.environ.get("AGENTCOM_NETBIRD_API_TOKEN_FILE")
        netbird_api_token_file = Path(str(token_file)).expanduser() if token_file else None
        groups = config.get("netbird_auto_groups", [])
        if not isinstance(groups, list) or not all(isinstance(item, str) for item in groups):
            raise ValueError("controller config netbird_auto_groups must be a list of strings")
        poll_interval = float(config.get("poll_interval", args.pairing_poll_interval))
        print("AgentCom")
        print("")
        print("Status: Ready")
        print("")
        return operator_console(
            state_file,
            client_credential_store=credential_store,
            netbird_api_token_file=netbird_api_token_file,
            netbird_auto_groups=groups,
            netbird_api_url=str(config.get("netbird_api_url") or NETBIRD_API_URL),
            poll_interval=poll_interval,
            once=args.pairing_once,
            max_requests=args.pairing_max_requests,
        )
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"agentcom: operator failed: {sanitize(exc)}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcom", description="Terminal operator interface for the local Agent Communication MVP.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Local MVP base URL. Defaults to http://127.0.0.1:18081")
    parser.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--smoke-task", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--pairing-operator", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--controller-config", type=Path, default=DEFAULT_CONTROLLER_CONFIG, help=argparse.SUPPRESS)
    parser.add_argument("--pairing-poll-interval", type=float, default=2.0, help=argparse.SUPPRESS)
    parser.add_argument("--pairing-once", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--pairing-max-requests", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--conversation-demo", action="store_true", help="run the conversation-first AgentCom terminal demo")
    parser.add_argument("--endpoint", default="", help="remote AgentCom Peer endpoint for conversation demo")
    parser.add_argument("--peer-id", default="", help="remote peer id for protected credential lookup")
    parser.add_argument("--credential-store", type=Path, default=Path("~/.local/share/agentcom/credentials"))
    parser.add_argument("--local-agent-id", default="local-coordinator")
    parser.add_argument("--remote-agent-id", default="")
    parser.add_argument("--local-agent-name", default="Local Agent")
    parser.add_argument("--remote-agent-name", default="Remote Agent")
    parser.add_argument("--local-role", default="Coordinator")
    parser.add_argument("--remote-role", default="Reviewer")
    parser.add_argument("--local-location", default="Local")
    parser.add_argument("--remote-location", default="Connected via AgentCom")
    parser.add_argument("--skill-id", default="skill.rehearsal")
    parser.add_argument("--room", default="architecture-review")
    parser.add_argument("--topic", default=DEFAULT_PHASE9_TOPIC)
    parser.add_argument("--max-turns", type=int, default=4)
    parser.add_argument("--conversation-id")
    parser.add_argument("--conversation-store", type=Path, default=DEFAULT_CONVERSATION_STORE)
    parser.add_argument("--llm-api-key-file", type=Path)
    parser.add_argument("--llm-base-url", default="https://openrouter.ai/api/v1")
    parser.add_argument("--llm-model", default="openai/gpt-4o-mini")
    parser.add_argument("--llm-system-instruction", default="You are an AgentCom coordinator. Propose, synthesize, and ask focused follow-up questions.")
    parser.add_argument("--llm-timeout", type=float, default=60.0)
    parser.add_argument("--llm-max-output-tokens", type=int, default=180)
    parser.add_argument("--llm-max-response-chars", type=int, default=4000)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--total-timeout", type=float, default=240.0)
    parser.add_argument("--max-context-chars", type=int, default=6000)
    parser.add_argument("--terminal-width", type=int, default=88)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.smoke_test:
        return run_smoke(args.base_url, create_task=False)
    if args.smoke_task:
        return run_smoke(args.base_url, create_task=True)
    if args.pairing_operator:
        return run_pairing_operator(args)
    if args.conversation_demo:
        return run_conversation_demo(args)
    return run_tui(args.base_url)


if __name__ == "__main__":
    raise SystemExit(main())
