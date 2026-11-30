from __future__ import annotations

import argparse
import json
import mimetypes
import os
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from uuid import uuid4

from agentcom_artifacts import ArtifactStore
from agentcom_client import DEFAULT_CREDENTIAL_STORE
from agentcom_product import (
    AgentRegistry,
    KnownAgent,
    ProductError,
    authenticated_http_json,
    broadcast_room_projection,
    card_to_known_agent,
    deliver_room_invitation,
    ensure_approved_for_room,
    fetch_agent_card,
    list_rooms,
    local_agent_from_config,
    local_peer_config,
    member_from_known,
    pending_room_invitations,
    read_agent_credential,
    record_room_message,
    refresh_registry_metadata,
    resolve_room_reference,
    runtime_label,
    route_task,
    safe_room_text,
    SECRET_SHAPED_RE,
    workspace_sidebar_rooms,
)
from agentcom_room import DEFAULT_TASK_DELIVERY_TIMEOUT_SECONDS, Room, RoomInvitation, RoomMember, RoomStore, RoomTask, utc_timestamp
from agentcom_workflow import advance_workflows
from sdk.a2a_adapter import A2AAgentAdapter, ExternalAgentError


DEFAULT_WEB_HOST = "127.0.0.1"
DEFAULT_WEB_PORT = 3000
DEFAULT_ROOM_STORE = Path("~/.local/share/agentcom/rooms")
DEFAULT_STATIC_ROOT = Path(__file__).resolve().parent / "ui"


class WebError(RuntimeError):
    def __init__(self, message: str, status: int = HTTPStatus.BAD_REQUEST, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = int(status)
        self.details = details or {}


def _safe_error(exc: object) -> str:
    return web_text(str(exc), 600)


def web_text(value: object, limit: int = 4000) -> str:
    text = safe_room_text(value, limit * 4)
    cleaned: list[str] = []
    for char in text:
        category = unicodedata.category(char)
        if category == "Cs":
            continue
        if category == "Cc":
            cleaned.append(" " if char in {"\t", "\n", "\r"} else "")
            continue
        cleaned.append(char)
    return " ".join("".join(cleaned).split())[:limit]


def web_multiline_text(value: object, limit: int = 8000) -> str:
    text = SECRET_SHAPED_RE.sub("[REDACTED]", str(value))[: limit * 4]
    cleaned: list[str] = []
    previous_blank = False
    for char in text:
        category = unicodedata.category(char)
        if category == "Cs":
            continue
        if char in {"\r", "\n"}:
            if not previous_blank:
                cleaned.append("\n")
            previous_blank = True
            continue
        if char == "\t":
            cleaned.append("  ")
            previous_blank = False
            continue
        if category == "Cc":
            continue
        cleaned.append(char)
        if not char.isspace():
            previous_blank = False
    lines = [line.rstrip() for line in "".join(cleaned).split("\n")]
    return "\n".join(lines).strip()[:limit]


def agent_payload(agent: KnownAgent, *, local: bool = False, tasks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    current_tasks = list(tasks or [])
    working_tasks = [task for task in current_tasks if task.get("status") in {"ACCEPTED", "WORKING"}]
    runtime_state = "Working" if working_tasks else runtime_label(agent, fallback="Ready" if local else "Offline")
    return {
        "agent_id": agent.agent_id,
        "display_name": web_text(agent.display_name, 200),
        "capability": web_text(agent.capability, 1000),
        "endpoint": agent.endpoint,
        "skill_id": agent.skill_id,
        "model_provider": web_text(agent.model_provider, 120),
        "model_name": web_text(agent.model_name, 200),
        "runtime_state": runtime_state,
        "presence_state": "local" if local else runtime_state.casefold().replace("...", "").replace(" ", "_"),
        "protocol": web_text(agent.protocol or "AgentCom", 40),
        "protocol_version": web_text(agent.protocol_version, 40),
        "protocol_binding": web_text(agent.protocol_binding, 80),
        "capabilities": [web_text(item, 400) for item in agent.capabilities],
        "current_tasks": current_tasks,
        "active_task_count": len([task for task in current_tasks if task.get("status") not in {"COMPLETED", "FAILED", "REJECTED", "CANCELED"}]),
        "current_task": current_tasks[0] if current_tasks else None,
        "local": local,
    }


def canonical_web_agents(agents: list[KnownAgent]) -> list[KnownAgent]:
    by_endpoint: dict[str, list[KnownAgent]] = {}
    for agent in agents:
        endpoint = (agent.endpoint or "").rstrip("/")
        if endpoint:
            by_endpoint.setdefault(endpoint, []).append(agent)
    superseded: set[str] = set()
    for group in by_endpoint.values():
        if len(group) < 2:
            continue
        live = [agent for agent in group if runtime_label(agent, fallback="Unknown") not in {"Stale", "Offline", "Unavailable", "Unknown"}]
        if not live:
            live = [agent for agent in group if runtime_label(agent, fallback="Unknown") != "Stale"]
        canonical = sorted(live or group, key=lambda item: (runtime_label(item, fallback="Unknown") == "Stale", item.agent_id))[0]
        for agent in group:
            if agent.agent_id != canonical.agent_id and runtime_label(agent, fallback="Unknown") == "Stale":
                superseded.add(agent.agent_id)
    return [agent for agent in agents if agent.agent_id not in superseded]


def member_payload(member: RoomMember) -> dict[str, Any]:
    return {
        "agent_id": member.agent_id,
        "display_name": web_text(member.display_name, 200),
        "capability": web_text(member.capability, 1000),
        "state": member.state,
        "model_provider": web_text(member.model_provider, 120),
        "model_name": web_text(member.model_name, 200),
        "runtime_state": runtime_label(member, fallback="Ready"),
    }


def message_payload(room: Room, message: Any) -> dict[str, Any]:
    member = room.members.get(message.sender_agent_id)
    return {
        "message_id": message.message_id,
        "sender_agent_id": message.sender_agent_id,
        "sender_name": web_text(member.display_name if member else message.sender_agent_id, 200),
        "kind": message.kind,
        "text": web_text(message.text, 8000),
        "task_id": message.task_id,
        "discussion_id": message.discussion_id,
        "turn_index": message.turn_index,
        "created_at": message.created_at,
    }


def task_payload(room: Room, task: RoomTask) -> dict[str, Any]:
    sender = room.members.get(task.sender_agent_id)
    assignee = room.members.get(task.assignee_agent_id)
    return {
        "task_id": task.task_id,
        "room_id": room.room_id,
        "room_name": web_text(room.name, 200),
        "root_task_id": task.root_task_id or task.task_id,
        "parent_task_id": task.parent_task_id,
        "trace_id": task.trace_id or task.task_id,
        "created_by": task.sender_agent_id,
        "created_by_name": web_text(sender.display_name if sender else task.sender_agent_id, 200),
        "assigned_to": task.assignee_agent_id,
        "assigned_to_name": web_text(assignee.display_name if assignee else task.assignee_agent_id, 200),
        "goal": web_text(task.description, 4000),
        "instructions": web_text(task.description, 4000),
        "expected_output": web_text(task.expected_output, 4000) if task.expected_output else "",
        "priority": task.priority,
        "inputs": redact_mapping(task.inputs, preserve_multiline=True),
        "status": task.status,
        "progress": web_text(task.progress, 4000) if task.progress else "",
        "result": web_multiline_text(task.result, 12000) if task.result else "",
        "error": web_text(task.error, 4000) if task.error else "",
        "result_metadata": redact_mapping(task.result_metadata),
        "artifacts": [redact_mapping(item) for item in task.artifacts],
        "execution_events": [redact_mapping(item) for item in task.execution_events],
        "routing": redact_mapping(task.routing),
        "delivery": redact_mapping(task.delivery),
        "history": [redact_mapping(item) for item in task.history],
        "attempt": task.attempt,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "started_at": task.started_at,
        "completed_at": task.completed_at,
    }


def invitation_payload(room: Room, invitation: RoomInvitation) -> dict[str, Any]:
    inviter = room.members.get(invitation.invited_by_agent_id)
    invited = room.members.get(invitation.invited_agent_id)
    return {
        "invitation_id": invitation.invitation_id,
        "room_id": room.room_id,
        "room_name": web_text(room.name, 200),
        "invited_agent_id": invitation.invited_agent_id,
        "invited_agent_name": web_text(invited.display_name if invited else invitation.invited_agent_id, 200),
        "invited_by_agent_id": invitation.invited_by_agent_id,
        "invited_by_name": web_text(inviter.display_name if inviter else invitation.invited_by_agent_id, 200),
        "state": invitation.state,
        "created_at": invitation.created_at,
        "decided_at": invitation.decided_at,
    }


def room_payload(room: Room) -> dict[str, Any]:
    return {
        "room_id": room.room_id,
        "name": web_text(room.name, 200),
        "state": room.state,
        "authority_agent_id": room.authority_agent_id,
        "authority_endpoint": room.authority_endpoint,
        "created_by_agent_id": room.created_by_agent_id,
        "created_at": room.created_at,
        "updated_at": room.updated_at,
        "members": [member_payload(member) for member in sorted(room.members.values(), key=lambda item: item.display_name.casefold())],
        "invitations": [invitation_payload(room, inv) for inv in sorted(room.invitations.values(), key=lambda item: item.created_at)],
        "messages": [message_payload(room, message) for message in room.messages],
        "tasks": [task_payload(room, task) for task in sorted(room.tasks.values(), key=lambda item: item.updated_at, reverse=True)],
        "discussions": [redact_mapping(asdict(item)) for item in room.discussions.values()],
    }


SECRET_KEYS = {"api_key", "authorization", "bearer", "token", "credential", "secret", "api_key_file", "auth_header"}


def redact_mapping(value: Any, *, preserve_multiline: bool = False) -> Any:
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            if any(secret in str(key).lower() for secret in SECRET_KEYS):
                redacted[str(key)] = "[REDACTED]"
            else:
                redacted[str(key)] = redact_mapping(item, preserve_multiline=preserve_multiline)
        return redacted
    if isinstance(value, list):
        return [redact_mapping(item, preserve_multiline=preserve_multiline) for item in value]
    if isinstance(value, str):
        return web_multiline_text(value, 12000) if preserve_multiline else web_text(value, 8000)
    return value


class WebContext:
    def __init__(self, *, install_root: Path, registry: Path, room_store: Path, credential_store: Path, static_root: Path) -> None:
        self.install_root = install_root
        self.registry = AgentRegistry(registry)
        self.room_store = RoomStore(room_store)
        self.credential_store = credential_store
        self.static_root = static_root
        self.event_seq = 0
        self.event_lock = threading.Lock()
        self.last_signature = ""
        self.task_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="agentcom-web-task")
        self.inflight_tasks: set[str] = set()
        self.inflight_lock = threading.Lock()
        try:
            config = local_peer_config(install_root)
            persistence_parent = Path(str(config.get("persistence_path") or Path(install_root).expanduser() / "peer.db")).expanduser().parent
        except Exception:
            persistence_parent = Path(install_root).expanduser()
        self.artifact_store = ArtifactStore(Path(os.environ.get("AGENTCOM_ARTIFACT_STORE", str(persistence_parent / "artifacts"))))

    def local_agent(self) -> KnownAgent:
        return local_agent_from_config(local_peer_config(self.install_root))

    def agents(self) -> list[KnownAgent]:
        try:
            agents = refresh_registry_metadata(self.registry, timeout=0.5)
        except Exception:
            agents = self.registry.load()
        return canonical_web_agents(agents)

    def rooms(self) -> list[Room]:
        rooms = []
        for room in list_rooms(self.room_store):
            try:
                rooms.append(self.room_store.reconcile_task_delivery(room.room_id))
            except Exception:
                rooms.append(room)
        return rooms

    def snapshot(self) -> dict[str, Any]:
        local = self.local_agent()
        for room in list(self.rooms()):
            result = advance_workflows(self.room_store, room.room_id, actor_agent_id=local.agent_id)
            room_current = self.room_store.load(room.room_id)
            pending_local = any(task.status == "ASSIGNED" and task.assignee_agent_id == local.agent_id and not (isinstance(task.inputs, dict) and isinstance(task.inputs.get("workflow"), dict)) for task in room_current.tasks.values())
            pending_remote = any(
                task.status == "ASSIGNED" and task.assignee_agent_id != local.agent_id and not task.delivery.get("acknowledged_at")
                for task in room_current.tasks.values()
            )
            if result.changed or pending_local:
                try:
                    execute_local_assigned_tasks(self, room.room_id)
                except Exception:
                    pass
                room_current = self.room_store.load(room.room_id)
            external_tasks = [
                task for task in room_current.tasks.values()
                if task.status == "ASSIGNED" and task.assignee_agent_id != local.agent_id and self.external_agent(task.assignee_agent_id) is not None
            ]
            for task in external_tasks:
                self.schedule_external_task(room.room_id, task.task_id)
            non_external_pending = any(
                task.status == "ASSIGNED"
                and task.assignee_agent_id != local.agent_id
                and not task.delivery.get("acknowledged_at")
                and self.external_agent(task.assignee_agent_id) is None
                for task in room_current.tasks.values()
            )
            if result.changed and not external_tasks:
                non_external_pending = True
            if non_external_pending:
                broadcast_room_projection(room_current, local, self.registry, self.credential_store)
        rooms = [room_payload(room) for room in workspace_sidebar_rooms([room for room in self.rooms() if room.state != "STOPPED"])]
        tasks = [task for room in rooms for task in room["tasks"]]
        task_by_agent: dict[str, list[dict[str, Any]]] = {}
        for task in tasks:
            task_by_agent.setdefault(str(task.get("assigned_to") or ""), []).append(task)
        agents = [agent_payload(local, local=True, tasks=task_by_agent.get(local.agent_id, []))]
        agents.extend(agent_payload(agent, tasks=task_by_agent.get(agent.agent_id, [])) for agent in self.agents() if agent.agent_id != local.agent_id)
        invitations = [inv for room in rooms for inv in room["invitations"]]
        activity = build_activity(rooms)
        actions = build_action_center(agents, tasks, invitations)
        return {
            "health": {"status": "ok", "local_agent_id": local.agent_id, "local_agent_name": local.display_name},
            "agents": agents,
            "rooms": rooms,
            "tasks": sorted(tasks, key=lambda item: str(item.get("updated_at") or ""), reverse=True),
            "invitations": invitations,
            "activity": activity,
            "actions": actions,
            "operations": [task for task in tasks if task.get("status") in {"ASSIGNED", "ACCEPTED", "WORKING", "NEEDS_INPUT", "BLOCKED"}],
        }

    def external_agent(self, agent_id: str) -> KnownAgent | None:
        for agent in self.agents():
            if agent.agent_id == agent_id and agent.protocol.casefold() == "a2a":
                return agent
        return None

    def schedule_external_task(self, room_id: str, task_id: str) -> None:
        with self.inflight_lock:
            if task_id in self.inflight_tasks:
                return
            self.inflight_tasks.add(task_id)
        self.task_executor.submit(self.execute_external_task, room_id, task_id)

    def execute_external_task(self, room_id: str, task_id: str) -> None:
        try:
            room = self.room_store.load(room_id)
            task = room.tasks.get(task_id)
            if task is None:
                return
            agent = self.external_agent(task.assignee_agent_id)
            if agent is None:
                raise ExternalAgentError("external Agent is no longer routable")
            event_base = {
                "task_id": task.task_id,
                "parent_task_id": task.parent_task_id,
                "agent_id": agent.agent_id,
            }
            self.room_store.update_task(
                room_id,
                task_id,
                status="ACCEPTED",
                progress="External A2A Task accepted.",
                execution_events=[execution_event(event_base, "TASK_ACCEPTED", "External A2A Agent accepted the Task.", status="ACCEPTED")],
                actor_agent_id=agent.agent_id,
            )
            task = self.room_store.load(room_id).tasks[task_id]
            self.room_store.update_task(
                room_id,
                task_id,
                status="WORKING",
                progress=f"Delegating to {agent.display_name} over A2A.",
                execution_events=[execution_event(event_base, "EXECUTION_STARTED", f"A2A request started for {agent.display_name}.", status="STARTED", metadata={"protocol": "A2A", "skill_id": agent.skill_id})],
                actor_agent_id=agent.agent_id,
            )
            profile = A2AAgentAdapter().discover(agent.endpoint)
            secret = read_agent_credential(agent, self.credential_store)
            text = external_task_text(task)
            result = A2AAgentAdapter().invoke(profile, credential=secret, sender_peer_id=self.local_agent().agent_id, skill_id=agent.skill_id, text=text, timeout=60.0)
            artifacts: list[dict[str, Any]] = []
            events = [execution_event(event_base, "EXECUTION_COMPLETED", f"A2A response received from {profile.display_name}.", status="COMPLETED", metadata={"remote_state": result.state, "protocol": "A2A"})]
            remote_metadata = result.metadata.get("agentcom") if isinstance(result.metadata, dict) and isinstance(result.metadata.get("agentcom"), dict) else {}
            remote_events = remote_metadata.get("execution_events") if isinstance(remote_metadata, dict) else []
            if isinstance(remote_events, list):
                for remote_event in remote_events:
                    if not isinstance(remote_event, dict) or not remote_event.get("type"):
                        continue
                    events.insert(0, execution_event(event_base, str(remote_event.get("type")), str(remote_event.get("summary") or "External execution event."), category=str(remote_event.get("category") or "EXECUTION"), status=str(remote_event.get("status") or "COMPLETED"), artifact_id=str(remote_event.get("artifact_id") or ""), metadata={"source": "A2A", "tool_name": str(remote_event.get("tool_name") or ""), **(remote_event.get("metadata") if isinstance(remote_event.get("metadata"), dict) else {})}))
            for item in result.artifacts:
                artifact = self.artifact_store.put_bytes(
                    task_id=task_id,
                    root_task_id=task.root_task_id or task_id,
                    producer_agent_id=agent.agent_id,
                    name=str(item.get("name") or "artifact"),
                    content_type=str(item.get("content_type") or "application/octet-stream"),
                    data=bytes(item.get("data") or b""),
                )
                metadata = artifact.to_metadata()
                metadata["provenance"] = {"protocol": "A2A", "external_artifact_id": item.get("artifact_id") or "", "agent_id": agent.agent_id}
                artifacts.append(metadata)
                events.append(execution_event(event_base, "ARTIFACT_AVAILABLE", f"{metadata['name']} received from {profile.display_name}.", category="ARTIFACT", status="AVAILABLE", artifact_id=metadata["artifact_id"], metadata={"source": "A2A"}))
            if result.state == "TASK_STATE_COMPLETED":
                self.room_store.update_task(room_id, task_id, status="COMPLETED", result=result.text or "External Agent completed the Task.", result_metadata={"protocol": "A2A", "remote_task_id": result.raw_task.get("id", ""), "remote_metadata": result.metadata}, artifacts=artifacts, execution_events=events, actor_agent_id=agent.agent_id)
            elif result.state in {"TASK_STATE_INPUT_REQUIRED", "TASK_STATE_AUTH_REQUIRED"}:
                self.room_store.update_task(room_id, task_id, status="NEEDS_INPUT", progress=result.text or "External Agent requested additional input.", result_metadata={"protocol": "A2A", "remote_task_id": result.raw_task.get("id", "")}, execution_events=events, actor_agent_id=agent.agent_id)
            else:
                self.room_store.update_task(room_id, task_id, status="FAILED", error=result.text or f"External A2A Task ended in {result.state}.", progress="External A2A execution failed.", result_metadata={"protocol": "A2A", "remote_task_id": result.raw_task.get("id", ""), "remote_state": result.state}, execution_events=events + [execution_event(event_base, "EXECUTION_FAILED", f"External A2A Task ended in {result.state}.", status="FAILED")], actor_agent_id=agent.agent_id)
        except Exception as exc:
            try:
                task = self.room_store.load(room_id).tasks.get(task_id)
                if task and task.status not in {"COMPLETED", "FAILED", "REJECTED", "CANCELED"}:
                    self.room_store.update_task(room_id, task_id, status="FAILED", error=_safe_error(exc), progress="External A2A execution failed.", execution_events=[execution_event({"task_id": task_id, "parent_task_id": task.parent_task_id, "agent_id": task.assignee_agent_id}, "EXECUTION_FAILED", "External A2A execution failed.", status="FAILED", metadata={"error_type": exc.__class__.__name__})], actor_agent_id=task.assignee_agent_id)
            except Exception:
                pass
        finally:
            with self.inflight_lock:
                self.inflight_tasks.discard(task_id)

    def next_event_id(self) -> int:
        with self.event_lock:
            self.event_seq += 1
            return self.event_seq


def execute_local_assigned_tasks(context: WebContext, room_id: str) -> str:
    from agentcom_peer.config import load_config
    from agentcom_peer.runtime import PeerRuntime

    manifest_path = context.install_root.expanduser() / ".agentcom-install.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    config_path = Path(str(manifest["config_path"]))
    old_room_store = os.environ.get("AGENTCOM_ROOM_STORE")
    old_artifact_store = os.environ.get("AGENTCOM_ARTIFACT_STORE")
    os.environ["AGENTCOM_ROOM_STORE"] = str(context.room_store.root)
    os.environ["AGENTCOM_ARTIFACT_STORE"] = str(context.artifact_store.root)
    try:
        return PeerRuntime(load_config(config_path)).execute_assigned_room_tasks(room_id)
    finally:
        if old_room_store is None:
            os.environ.pop("AGENTCOM_ROOM_STORE", None)
        else:
            os.environ["AGENTCOM_ROOM_STORE"] = old_room_store
        if old_artifact_store is None:
            os.environ.pop("AGENTCOM_ARTIFACT_STORE", None)
        else:
            os.environ["AGENTCOM_ARTIFACT_STORE"] = old_artifact_store


def build_activity(rooms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    activity: list[dict[str, Any]] = []
    for room in rooms:
        for task in room["tasks"]:
            for event in task.get("execution_events") or []:
                if not isinstance(event, dict):
                    continue
                activity.append(
                    {
                        "id": str(event.get("event_id") or f"{task['task_id']}:{event.get('timestamp', '')}:{event.get('type', '')}"),
                        "room_id": room["room_id"],
                        "room_name": room["name"],
                        "category": "EXECUTION",
                        "kind": str(event.get("type") or "execution.event"),
                        "actor": str(event.get("agent_id") or task.get("assigned_to_name") or ""),
                        "text": str(event.get("summary") or ""),
                        "task_id": task.get("task_id"),
                        "created_at": str(event.get("timestamp") or task.get("updated_at") or ""),
                    }
                )
        for message in room["messages"]:
            category = "MESSAGE"
            if str(message["kind"]).startswith("task."):
                category = "TASK"
            elif str(message["kind"]).startswith("runtime."):
                category = "EXECUTION"
            elif str(message["kind"]).startswith("discussion."):
                category = "DISCUSSION"
            elif str(message["kind"]).startswith("member.") or str(message["kind"]).startswith("invitation."):
                category = "ROOM"
            activity.append(
                {
                    "id": message["message_id"],
                    "room_id": room["room_id"],
                    "room_name": room["name"],
                    "category": category,
                    "kind": message["kind"],
                    "actor": message["sender_name"],
                    "text": message["text"],
                    "task_id": message.get("task_id"),
                    "created_at": message["created_at"],
                }
            )
    return sorted(activity, key=lambda item: str(item["created_at"]), reverse=True)[:150]


def execution_event(base: dict[str, Any], event_type: str, summary: str, *, category: str = "EXECUTION", status: str = "COMPLETED", artifact_id: str = "", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    event = {
        "event_id": f"exec-{uuid4().hex[:12]}",
        "task_id": str(base.get("task_id") or ""),
        "parent_task_id": str(base.get("parent_task_id") or ""),
        "agent_id": str(base.get("agent_id") or ""),
        "timestamp": utc_timestamp(),
        "category": category,
        "type": event_type,
        "status": status,
        "summary": summary,
    }
    if artifact_id:
        event["artifact_id"] = artifact_id
    if metadata:
        event["metadata"] = dict(metadata)
    return event


def external_task_text(task: RoomTask) -> str:
    inputs = task.inputs if isinstance(task.inputs, dict) else {}
    lines = [f"AgentCom Task goal:\n{task.description}"]
    if task.expected_output:
        lines.append(f"Expected output:\n{task.expected_output}")
    csv_input = inputs.get("csv")
    if isinstance(csv_input, str) and csv_input.strip():
        lines.append(f"CSV input:\n```csv\n{csv_input[:24000]}\n```")
    other_inputs = {key: value for key, value in inputs.items() if key != "csv"}
    if other_inputs:
        lines.append("Structured inputs:\n" + json.dumps(redact_mapping(other_inputs), sort_keys=True))
    return "\n\n".join(lines)


def build_action_center(agents: list[dict[str, Any]], tasks: list[dict[str, Any]], invitations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id = {str(agent.get("agent_id")): agent for agent in agents}
    actions: list[dict[str, Any]] = []
    for invitation in invitations:
        if invitation.get("state") == "PENDING":
            actions.append({"id": f"invitation:{invitation.get('invitation_id')}", "kind": "connection_request", "severity": "info", "title": "Room invitation", "text": f"Join {invitation.get('room_name') or 'a Room'}.", "task_id": None})
    for task in tasks:
        status = str(task.get("status") or "")
        agent = by_id.get(str(task.get("assigned_to") or ""), {})
        if status == "NEEDS_INPUT":
            actions.append({"id": f"task:{task.get('task_id')}:input", "kind": "NEEDS_INPUT", "severity": "warning", "title": "Input required", "text": task.get("progress") or task.get("goal") or "Task needs input.", "task_id": task.get("task_id")})
        elif status == "BLOCKED":
            actions.append({"id": f"task:{task.get('task_id')}:blocked", "kind": str(task.get("error") or "BLOCKED"), "severity": "error", "title": "Task blocked", "text": task.get("error") or task.get("progress") or "Task is blocked.", "task_id": task.get("task_id")})
        elif status == "FAILED":
            actions.append({"id": f"task:{task.get('task_id')}:failed", "kind": "FAILED", "severity": "error", "title": "Execution failed", "text": task.get("error") or "Task failed.", "task_id": task.get("task_id")})
        elif str(task.get("routing", {}).get("routing_status") or "") == "NO_SUITABLE_AGENT":
            actions.append({"id": f"task:{task.get('task_id')}:route", "kind": "No Suitable Agent", "severity": "error", "title": "No suitable Agent", "text": task.get("routing", {}).get("routing_reason_summary") or "Routing could not find a suitable Agent.", "task_id": task.get("task_id")})
        elif status in {"ASSIGNED", "ACCEPTED", "WORKING"} and str(agent.get("runtime_state") or "").casefold() in {"offline", "stale", "unavailable"}:
            actions.append({"id": f"task:{task.get('task_id')}:offline", "kind": "offline Agent with assigned work", "severity": "error", "title": "Agent offline", "text": f"{agent.get('display_name') or task.get('assigned_to_name')} has assigned work.", "task_id": task.get("task_id")})
    return actions[:100]


def incremental_snapshot_changes(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    return {key: current[key] for key in current if previous.get(key) != current.get(key)}


def build_dataset_workflow_spec(*, room: Room, local: Any, agents: list[Any], rooms: list[Room], goal: str, expected_output: str) -> dict[str, Any]:
    analysis_decision = route_task(room=room, local_agent=local, agents=agents, rooms=rooms, goal=f"Analyze CSV data and produce structured analysis artifacts. {goal}", expected_output="analysis_summary.csv and analysis.json")
    chart_decision = route_task(room=room, local_agent=local, agents=agents, rooms=rooms, goal=f"Generate chart visualization from analysis artifacts. {goal}", expected_output="trend_chart.png")
    analysis_agent = analysis_decision.selected_agent_id or local.agent_id
    chart_agent = chart_decision.selected_agent_id or analysis_agent
    return {
        "version": 1,
        "kind": "dataset_analysis_report",
        "depth": 1,
        "max_children": 3,
        "objective": web_multiline_text(goal, 4000),
        "children": [
            {
                "key": "analyze-data",
                "goal": f"Analyze the CSV dataset and produce structured analysis artifacts for this objective: {goal}",
                "assigned_to": analysis_agent,
                "required": True,
                "depends_on": [],
                "expected_output": "analysis_summary.csv and analysis.json",
                "copy_parent_inputs": ["csv"],
                "inputs": {"tool": "csv_summary"},
                "routing": analysis_decision.to_dict() if analysis_decision.selected_agent_id else {"routing_mode": "workflow", "routing_status": "LOCAL_FALLBACK"},
            },
            {
                "key": "generate-chart",
                "goal": f"Generate a visualization from the completed analysis artifacts for this objective: {goal}",
                "assigned_to": chart_agent,
                "required": True,
                "depends_on": ["analyze-data"],
                "consume_artifacts_from": ["analyze-data"],
                "expected_output": "trend_chart.png",
                "copy_parent_inputs": ["csv"],
                "inputs": {"tool": "chart_from_analysis"},
                "routing": chart_decision.to_dict() if chart_decision.selected_agent_id else {"routing_mode": "workflow", "routing_status": "LOCAL_FALLBACK"},
            },
            {
                "key": "final-report",
                "goal": f"Review the completed analysis and chart artifacts, then produce the final concise Markdown report for this objective: {goal}",
                "assigned_to": local.agent_id,
                "required": True,
                "depends_on": ["analyze-data", "generate-chart"],
                "consume_artifacts_from": ["analyze-data", "generate-chart"],
                "expected_output": expected_output or "final_report.md",
                "inputs": {"tool": "workflow_report"},
                "routing": {"routing_mode": "workflow", "routing_status": "LOCAL_FINALIZATION", "selected_agent_id": local.agent_id, "selected_agent_name": local.display_name, "routing_reason_summary": "Final workflow aggregation runs on the local coordinator."},
            },
        ],
    }


class AgentComWebHandler(BaseHTTPRequestHandler):
    server: "AgentComWebServer"

    @property
    def context(self) -> WebContext:
        return self.server.context

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise WebError("request body must be a JSON object")
        return data

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, exc: Exception) -> None:
        status = exc.status if isinstance(exc, WebError) else HTTPStatus.BAD_REQUEST
        payload = {"error": _safe_error(exc)}
        if isinstance(exc, WebError) and exc.details:
            payload.update(redact_mapping(exc.details))
        self._send_json(status, payload)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/events":
            self._send_events()
            return
        try:
            if path == "/api/health":
                self._send_json(HTTPStatus.OK, self.context.snapshot()["health"])
            elif path == "/api/snapshot":
                self._send_json(HTTPStatus.OK, self.context.snapshot())
            elif path == "/api/agents":
                self._send_json(HTTPStatus.OK, {"agents": self.context.snapshot()["agents"]})
            elif path.startswith("/api/agents/"):
                agent_id = unquote(path[len("/api/agents/") :])
                snapshot = self.context.snapshot()
                agent = next((item for item in snapshot["agents"] if item.get("agent_id") == agent_id), None)
                if agent is None:
                    raise WebError("unknown Agent", HTTPStatus.NOT_FOUND)
                tasks = [task for task in snapshot["tasks"] if task.get("assigned_to") == agent_id]
                self._send_json(HTTPStatus.OK, {"agent": {**agent, "current_tasks": [task for task in tasks if task.get("status") in {"ASSIGNED", "ACCEPTED", "WORKING", "NEEDS_INPUT", "BLOCKED"}], "recent_tasks": tasks[:12], "recent_artifacts": [artifact for task in tasks for artifact in task.get("artifacts", [])][-20:], "recent_activity": [item for item in snapshot["activity"] if item.get("actor") == agent.get("display_name") or item.get("actor") == agent_id][:30]}})
            elif path == "/api/rooms":
                self._send_json(HTTPStatus.OK, {"rooms": self.context.snapshot()["rooms"]})
            elif path.startswith("/api/rooms/"):
                room_id = unquote(path[len("/api/rooms/") :])
                self._send_json(HTTPStatus.OK, {"room": room_payload(resolve_room_reference(self.context.room_store, room_id))})
            elif path == "/api/tasks":
                self._send_json(HTTPStatus.OK, {"tasks": self.context.snapshot()["tasks"]})
            elif path.startswith("/api/tasks/"):
                task_id = unquote(path[len("/api/tasks/") :])
                for room in self.context.rooms():
                    if task_id in room.tasks:
                        self._send_json(HTTPStatus.OK, {"task": task_payload(room, room.tasks[task_id])})
                        return
                raise WebError("unknown task", HTTPStatus.NOT_FOUND)
            elif path.startswith("/api/artifacts/"):
                artifact_id = unquote(path[len("/api/artifacts/") :])
                self._send_artifact(artifact_id)
            elif path == "/api/activity":
                self._send_json(HTTPStatus.OK, {"activity": self.context.snapshot()["activity"]})
            else:
                self._send_static(path)
        except Exception as exc:
            self._send_error(exc)

    def do_POST(self) -> None:
        try:
            path = urlparse(self.path).path
            payload = self._read_json()
            local = self.context.local_agent()
            if path == "/api/rooms":
                name = str(payload.get("name") or "").strip()
                if not name:
                    raise WebError("Room name is required")
                room = self.context.room_store.create(name, member_from_known(local, "Connected"), authority_endpoint=local.endpoint)
                self.context.room_store.add_message(room.room_id, local.agent_id, f"Room created: {name}", kind="room.created")
                for agent_id in payload.get("invite_agent_ids") or []:
                    target = resolve_agent(self.context.registry, str(agent_id))
                    ensure_approved_for_room(local, target)
                    invitation = self.context.room_store.invite(room.room_id, member_from_known(target, "Waiting approval"), local.agent_id)
                    deliver_room_invitation(self.context.room_store.load(room.room_id), invitation.invitation_id, local, target, self.context.credential_store)
                self._send_json(HTTPStatus.CREATED, {"room": room_payload(self.context.room_store.load(room.room_id))})
                return
            if path == "/api/agents/discover":
                endpoint = str(payload.get("url") or payload.get("endpoint") or "").strip()
                if not endpoint:
                    raise WebError("Agent Card URL is required")
                agent = card_to_known_agent(fetch_agent_card(endpoint, timeout=3.0))
                self.context.registry.upsert(agent)
                self._send_json(HTTPStatus.CREATED, {"agent": agent_payload(agent)})
                return
            if path.startswith("/api/rooms/") and path.endswith("/invite"):
                room_id = unquote(path[len("/api/rooms/") : -len("/invite")])
                room = resolve_room_reference(self.context.room_store, room_id)
                target = resolve_agent(self.context.registry, str(payload.get("agent_id") or ""))
                ensure_approved_for_room(local, target)
                invitation = self.context.room_store.invite(room.room_id, member_from_known(target, "Waiting approval"), local.agent_id)
                room = self.context.room_store.load(room.room_id)
                deliver_room_invitation(room, invitation.invitation_id, local, target, self.context.credential_store)
                self._send_json(HTTPStatus.CREATED, {"invitation": invitation_payload(room, invitation), "room": room_payload(room)})
                return
            if path.startswith("/api/rooms/") and path.endswith("/messages"):
                room_id = unquote(path[len("/api/rooms/") : -len("/messages")])
                room = resolve_room_reference(self.context.room_store, room_id)
                text = str(payload.get("text") or "").strip()
                if not text:
                    raise WebError("message text is required")
                message_id = record_room_message(
                    store=self.context.room_store,
                    registry=self.context.registry,
                    room=room,
                    local_agent=local,
                    sender_agent_id=local.agent_id,
                    text=text,
                    credential_store=self.context.credential_store,
                )
                self._send_json(HTTPStatus.CREATED, {"message_id": message_id, "room": room_payload(self.context.room_store.load(room.room_id))})
                return
            if path.startswith("/api/rooms/") and path.endswith("/archive"):
                room_id = unquote(path[len("/api/rooms/") : -len("/archive")])
                room = resolve_room_reference(self.context.room_store, room_id)
                archived = self.context.room_store.archive_room(room.room_id, actor_agent_id=local.agent_id)
                broadcast_room_projection(archived, local, self.context.registry, self.context.credential_store)
                self._send_json(HTTPStatus.OK, {"room": room_payload(archived)})
                return
            if path == "/api/tasks":
                room = resolve_room_reference(self.context.room_store, str(payload.get("room_id") or ""))
                goal = str(payload.get("goal") or "").strip()
                if not goal:
                    raise WebError("task goal is required")
                workflow_payload = payload.get("workflow")
                workflow_requested = bool(workflow_payload)
                routing_mode = str(payload.get("routing_mode") or "").strip().casefold()
                assigned_to = str(payload.get("assigned_to") or "").strip()
                routing: dict[str, Any] = {"routing_mode": "manual", "routing_status": "MANUAL_TARGET"}
                if workflow_requested:
                    assignee = room.members.get(local.agent_id) or member_from_known(local, "Connected")
                    routing = {"routing_mode": "workflow", "routing_status": "COORDINATOR", "selected_agent_id": local.agent_id, "selected_agent_name": local.display_name, "routing_reason_summary": "Workflow parent is coordinated by the local AgentCom authority."}
                elif routing_mode == "auto" or assigned_to in {"", "__auto__"}:
                    decision = route_task(
                        room=room,
                        local_agent=local,
                        agents=self.context.agents(),
                        rooms=self.context.rooms(),
                        goal=goal,
                        expected_output=str(payload.get("expected_output") or ""),
                    )
                    routing = decision.to_dict()
                    if not decision.selected_agent_id:
                        raise WebError(decision.routing_reason_summary or "No suitable Agent found", HTTPStatus.CONFLICT, details={"routing": routing})
                    assignee = resolve_member_or_agent(room, self.context.registry, decision.selected_agent_id)
                else:
                    assignee = resolve_member_or_agent(room, self.context.registry, assigned_to)
                delivery_timeout_seconds = int(payload.get("delivery_timeout_seconds") or DEFAULT_TASK_DELIVERY_TIMEOUT_SECONDS)
                parent_task_id = str(payload.get("parent_task_id") or "").strip()
                root_task_id = str(payload.get("root_task_id") or "").strip()
                if parent_task_id:
                    parent = room.tasks.get(parent_task_id)
                    if parent is None:
                        raise WebError("parent Task is not in this Room", HTTPStatus.BAD_REQUEST)
                    root_task_id = parent.root_task_id or parent.task_id
                inputs = payload.get("inputs") if isinstance(payload.get("inputs"), dict) else {}
                if workflow_requested:
                    inputs = dict(inputs)
                    if isinstance(workflow_payload, dict):
                        inputs["workflow"] = workflow_payload
                    else:
                        inputs["workflow"] = build_dataset_workflow_spec(
                            room=room,
                            local=local,
                            agents=self.context.agents(),
                            rooms=self.context.rooms(),
                            goal=goal,
                            expected_output=str(payload.get("expected_output") or ""),
                        )
                task = self.context.room_store.assign_task(
                    room.room_id,
                    local.agent_id,
                    assignee.agent_id,
                    goal,
                    root_task_id=root_task_id,
                    parent_task_id=parent_task_id,
                    expected_output=str(payload.get("expected_output") or ""),
                    priority=str(payload.get("priority") or "normal"),
                    inputs=inputs,
                    routing=routing,
                    delivery_timeout_seconds=delivery_timeout_seconds,
                )
                if workflow_requested:
                    task = self.context.room_store.update_task(
                        room.room_id,
                        task.task_id,
                        status="WORKING",
                        progress="Workflow started.",
                        result_metadata={"workflow": {"status": "RUNNING", "children": {}, "child_count": len(inputs["workflow"].get("children") or [])}},
                        actor_agent_id=local.agent_id,
                    )
                    advance_workflows(self.context.room_store, room.room_id, actor_agent_id=local.agent_id)
                room = self.context.room_store.load(room.room_id)
                broadcast_room_projection(room, local, self.context.registry, self.context.credential_store)
                task = room.tasks.get(task.task_id, task)
                self._send_json(HTTPStatus.CREATED, {"task": task_payload(room, task)})
                return
            if path.startswith("/api/tasks/") and path.endswith("/cancel"):
                task_id = unquote(path[len("/api/tasks/") : -len("/cancel")])
                room, task = find_task(self.context.room_store, task_id)
                updated = self.context.room_store.update_task(room.room_id, task.task_id, status="CANCELED", actor_agent_id=local.agent_id)
                broadcast_room_projection(self.context.room_store.load(room.room_id), local, self.context.registry, self.context.credential_store)
                self._send_json(HTTPStatus.OK, {"task": task_payload(self.context.room_store.load(room.room_id), updated)})
                return
            if path.startswith("/api/tasks/") and path.endswith("/retry"):
                task_id = unquote(path[len("/api/tasks/") : -len("/retry")])
                room, task = find_task(self.context.room_store, task_id)
                if task.sender_agent_id != local.agent_id:
                    raise WebError("only the task sender can retry delivery", HTTPStatus.FORBIDDEN)
                updated = self.context.room_store.retry_task_delivery(room.room_id, task.task_id, actor_agent_id=local.agent_id)
                broadcast_room_projection(self.context.room_store.load(room.room_id), local, self.context.registry, self.context.credential_store)
                self._send_json(HTTPStatus.OK, {"task": task_payload(self.context.room_store.load(room.room_id), updated)})
                return
            if path.startswith("/api/tasks/") and path.endswith("/reassign"):
                task_id = unquote(path[len("/api/tasks/") : -len("/reassign")])
                room, task = find_task(self.context.room_store, task_id)
                if task.sender_agent_id != local.agent_id:
                    raise WebError("only the task sender can reassign this task", HTTPStatus.FORBIDDEN)
                mode = str(payload.get("routing_mode") or "manual").casefold()
                routing = dict(task.routing)
                if mode == "auto":
                    decision = route_task(
                        room=room,
                        local_agent=local,
                        agents=self.context.agents(),
                        rooms=self.context.rooms(),
                        goal=task.description,
                        expected_output=task.expected_output,
                        exclude_agent_ids={task.assignee_agent_id},
                    )
                    routing = decision.to_dict()
                    if not decision.selected_agent_id:
                        raise WebError(decision.routing_reason_summary or "No suitable Agent found", HTTPStatus.CONFLICT, details={"routing": routing})
                    assignee = resolve_member_or_agent(room, self.context.registry, decision.selected_agent_id)
                else:
                    assignee = resolve_member_or_agent(room, self.context.registry, str(payload.get("assigned_to") or ""))
                updated = self.context.room_store.reassign_task(room.room_id, task.task_id, assignee.agent_id, actor_agent_id=local.agent_id, routing=routing)
                broadcast_room_projection(self.context.room_store.load(room.room_id), local, self.context.registry, self.context.credential_store)
                self._send_json(HTTPStatus.OK, {"task": task_payload(self.context.room_store.load(room.room_id), updated)})
                return
            if path.startswith("/api/tasks/") and path.endswith("/input"):
                task_id = unquote(path[len("/api/tasks/") : -len("/input")])
                room, task = find_task(self.context.room_store, task_id)
                text = str(payload.get("input") or "").strip()
                if not text:
                    raise WebError("input is required")
                updated = self.context.room_store.update_task(room.room_id, task.task_id, status="WORKING", progress=f"Input provided: {text}", actor_agent_id=local.agent_id)
                broadcast_room_projection(self.context.room_store.load(room.room_id), local, self.context.registry, self.context.credential_store)
                self._send_json(HTTPStatus.OK, {"task": task_payload(self.context.room_store.load(room.room_id), updated)})
                return
            if path.startswith("/api/invitations/"):
                invitation_id, _, action = unquote(path[len("/api/invitations/") :]).partition("/")
                if action not in {"accept", "reject"}:
                    raise WebError("unsupported invitation action")
                room, invitation = find_invitation(self.context.room_store, invitation_id)
                authority = KnownAgent(room.authority_agent_id, room.authority_agent_id, "Room authority", room.authority_endpoint, "")
                secret = read_agent_credential(authority, self.context.credential_store)
                response = authenticated_http_json(
                    "POST",
                    room.authority_endpoint.rstrip("/") + f"/rooms/{room.room_id}/invitations/{invitation.invitation_id}/{'approve' if action == 'accept' else 'reject'}",
                    {"sender_agent_id": local.agent_id, "member": member_from_known(local, "Connected").to_dict()},
                    secret,
                )
                updated_room = response.get("room")
                if isinstance(updated_room, dict):
                    self.context.room_store.save_projection(updated_room)
                self._send_json(HTTPStatus.OK, {"room": room_payload(self.context.room_store.load(room.room_id))})
                return
            raise WebError("unknown API route", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_error(exc)

    def do_DELETE(self) -> None:
        try:
            path = urlparse(self.path).path
            local = self.context.local_agent()
            if path.startswith("/api/rooms/"):
                room_id = unquote(path[len("/api/rooms/") :])
                room = resolve_room_reference(self.context.room_store, room_id)
                archived = self.context.room_store.archive_room(room.room_id, actor_agent_id=local.agent_id)
                broadcast_room_projection(archived, local, self.context.registry, self.context.credential_store)
                self._send_json(HTTPStatus.OK, {"room": room_payload(archived)})
                return
            raise WebError("unknown endpoint", HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_error(exc)

    def _send_events(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        last = ""
        previous_snapshot: dict[str, Any] | None = None
        deadline = time.monotonic() + 3600
        while time.monotonic() < deadline:
            try:
                snapshot = self.context.snapshot()
            except Exception as exc:
                try:
                    payload = json.dumps({"error": _safe_error(exc)}, ensure_ascii=True)
                    self.wfile.write(f"event: error\ndata: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return
            signature = json.dumps(snapshot, sort_keys=True)
            if signature != last:
                last = signature
                event_id = self.context.next_event_id()
                if previous_snapshot is None:
                    event_name = "snapshot"
                    body = {"event_id": event_id, "snapshot": snapshot}
                else:
                    event_name = "update"
                    body = {"event_id": event_id, "changes": incremental_snapshot_changes(previous_snapshot, snapshot)}
                payload = json.dumps(body, ensure_ascii=True)
                previous_snapshot = snapshot
                try:
                    self.wfile.write(f"id: {event_id}\nevent: {event_name}\ndata: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return
            time.sleep(1.0)

    def _send_static(self, path: str) -> None:
        rel = "index.html" if path in {"", "/"} else path.lstrip("/")
        if rel.startswith("api/") or ".." in Path(rel).parts:
            raise WebError("not found", HTTPStatus.NOT_FOUND)
        target = (self.context.static_root / rel).resolve()
        root = self.context.static_root.resolve()
        if root not in target.parents and target != root:
            raise WebError("not found", HTTPStatus.NOT_FOUND)
        if not target.is_file():
            target = root / "index.html"
        data = target.read_bytes()
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_artifact(self, artifact_id: str) -> None:
        metadata, data = self.context.artifact_store.read(artifact_id)
        task_id = str(metadata.get("task_id") or "")
        if not any(task_id in room.tasks for room in self.context.rooms()):
            raise WebError("artifact is not available in this workspace", HTTPStatus.FORBIDDEN)
        content_type = str(metadata.get("content_type") or "application/octet-stream")
        name = str(metadata.get("name") or artifact_id).replace('"', "")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", f'inline; filename="{name}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def resolve_agent(registry: AgentRegistry, label: str) -> KnownAgent:
    try:
        return registry.resolve(label)
    except ProductError:
        for agent in registry.load():
            if agent.agent_id == label:
                return agent
        raise


def resolve_member_or_agent(room: Room, registry: AgentRegistry, label: str) -> RoomMember:
    if label in room.members:
        return room.members[label]
    lowered = label.casefold().strip()
    matches = [member for member in room.members.values() if member.display_name.casefold() == lowered]
    if len(matches) == 1:
        return matches[0]
    agent = resolve_agent(registry, label)
    if agent.agent_id not in room.members:
        raise WebError("selected Agent is not a Room member")
    return room.members[agent.agent_id]


def find_task(store: RoomStore, task_id: str) -> tuple[Room, RoomTask]:
    for room in list_rooms(store):
        task = room.tasks.get(task_id)
        if task is not None:
            return room, task
    raise WebError("unknown task", HTTPStatus.NOT_FOUND)


def find_invitation(store: RoomStore, invitation_id: str) -> tuple[Room, RoomInvitation]:
    for room in list_rooms(store):
        invitation = room.invitations.get(invitation_id)
        if invitation is not None:
            return room, invitation
    raise WebError("unknown invitation", HTTPStatus.NOT_FOUND)


class AgentComWebServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], context: WebContext) -> None:
        self.context = context
        super().__init__(address, AgentComWebHandler)


def run_web_server(
    *,
    host: str = DEFAULT_WEB_HOST,
    port: int = DEFAULT_WEB_PORT,
    install_root: Path,
    registry: Path,
    room_store: Path,
    credential_store: Path,
    static_root: Path = DEFAULT_STATIC_ROOT,
) -> int:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        print(f"Warning: AgentCom Web UI binding to non-loopback host {host}.")
    context = WebContext(install_root=install_root, registry=registry, room_store=room_store, credential_store=credential_store, static_root=static_root)
    server = AgentComWebServer((host, port), context)
    print(f"AgentCom Web UI")
    print(f"URL: http://{host}:{server.server_port}")
    print("Bind: loopback" if host in {"127.0.0.1", "localhost", "::1"} else f"Bind: {host}")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nAgentCom Web UI stopped.")
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agentcom web")
    parser.add_argument("--host", default=DEFAULT_WEB_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_WEB_PORT)
    parser.add_argument("--install-root", type=Path, default=Path("~/.local/share/agentcom-peer"))
    parser.add_argument("--registry", type=Path, default=Path("~/.config/agentcom/agents.json"))
    parser.add_argument("--room-store", type=Path, default=DEFAULT_ROOM_STORE)
    parser.add_argument("--credential-store", type=Path, default=DEFAULT_CREDENTIAL_STORE)
    parser.add_argument("--static-root", type=Path, default=DEFAULT_STATIC_ROOT)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_web_server(
        host=args.host,
        port=args.port,
        install_root=args.install_root,
        registry=args.registry,
        room_store=args.room_store,
        credential_store=args.credential_store,
        static_root=args.static_root,
    )


if __name__ == "__main__":
    raise SystemExit(main())
