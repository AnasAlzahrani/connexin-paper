from __future__ import annotations

import json
import os
import re
import stat
import threading
import time
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from functools import wraps


DEFAULT_ROOM_STORE = Path("~/.local/share/agentcom/rooms")
IDENTITY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
ROOM_STATES = {"OPEN", "COMPLETED", "STOPPED", "FAILED"}
INVITATION_STATES = {"PENDING", "APPROVED", "REJECTED", "EXPIRED"}
TASK_STATES = {"CREATED", "ASSIGNED", "PENDING", "ACCEPTED", "WORKING", "NEEDS_INPUT", "BLOCKED", "COMPLETED", "FAILED", "REJECTED", "CANCELED"}
TASK_TERMINAL_STATES = {"COMPLETED", "FAILED", "REJECTED", "CANCELED"}
DEFAULT_TASK_DELIVERY_TIMEOUT_SECONDS = 900
TASK_TRANSITIONS = {
    "CREATED": {"ASSIGNED", "CANCELED"},
    "PENDING": {"ACCEPTED", "WORKING", "BLOCKED", "COMPLETED", "FAILED", "REJECTED", "CANCELED"},
    "ASSIGNED": {"ACCEPTED", "WORKING", "BLOCKED", "COMPLETED", "FAILED", "REJECTED", "CANCELED"},
    "ACCEPTED": {"WORKING", "NEEDS_INPUT", "FAILED", "CANCELED"},
    "WORKING": {"NEEDS_INPUT", "BLOCKED", "COMPLETED", "FAILED", "CANCELED"},
    "NEEDS_INPUT": {"WORKING", "FAILED", "CANCELED"},
    "BLOCKED": {"WORKING", "FAILED", "CANCELED"},
    "COMPLETED": set(),
    "FAILED": set(),
    "REJECTED": set(),
    "CANCELED": set(),
}
AGENT_STATES = {"Online", "Connecting", "Waiting approval", "Connected", "Ready", "Thinking", "Writing", "Working", "Waiting", "Completed", "Error", "Offline", "Unavailable"}
DISCUSSION_STATES = {"CREATED", "RUNNING", "WAITING_FOR_AGENT", "COMPLETED", "STOPPED", "TIMED_OUT", "ERROR"}


def utc_timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def parse_utc_timestamp(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def require_identity(value: str, label: str = "identity") -> str:
    if not isinstance(value, str) or not IDENTITY_PATTERN.fullmatch(value):
        raise ValueError(f"{label} must be a safe AgentCom identifier")
    return value


def require_text(value: str, label: str, *, limit: int = 4000) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text")
    cleaned = value.replace("\x00", "").strip()
    if not cleaned:
        raise ValueError(f"{label} is required")
    if len(cleaned) > limit:
        raise ValueError(f"{label} is too long")
    return cleaned


def write_private_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{uuid4().hex[:12]}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True, ensure_ascii=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    tmp.chmod(0o600)
    os.replace(tmp, path)
    path.chmod(0o600)


def serialized_room_mutation(function):
    @wraps(function)
    def wrapped(self, *args, **kwargs):
        with self._mutation_lock:
            return function(self, *args, **kwargs)

    return wrapped


def _read_json(path: Path) -> dict[str, Any]:
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError(f"room state is not protected: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("room state must be a JSON object")
    return data


@dataclass(frozen=True)
class RoomMember:
    agent_id: str
    display_name: str
    capability: str
    state: str = "Waiting"
    model_provider: str = ""
    model_name: str = ""

    def to_dict(self) -> dict[str, Any]:
        require_identity(self.agent_id, "agent_id")
        if self.state not in AGENT_STATES:
            raise ValueError(f"unsupported agent state: {self.state}")
        return {
            "agent_id": self.agent_id,
            "display_name": require_text(self.display_name, "display_name", limit=200),
            "capability": require_text(self.capability or "Agent", "capability", limit=1000),
            "state": self.state,
            "model_provider": require_text(self.model_provider, "model_provider", limit=120) if self.model_provider else "",
            "model_name": require_text(self.model_name, "model_name", limit=200) if self.model_name else "",
        }


@dataclass(frozen=True)
class RoomInvitation:
    invitation_id: str
    room_id: str
    invited_agent_id: str
    invited_by_agent_id: str
    state: str = "PENDING"
    created_at: str = field(default_factory=utc_timestamp)
    decided_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        require_identity(self.invitation_id, "invitation_id")
        require_identity(self.room_id, "room_id")
        require_identity(self.invited_agent_id, "invited_agent_id")
        require_identity(self.invited_by_agent_id, "invited_by_agent_id")
        if self.state not in INVITATION_STATES:
            raise ValueError(f"unsupported invitation state: {self.state}")
        return {
            "invitation_id": self.invitation_id,
            "room_id": self.room_id,
            "invited_agent_id": self.invited_agent_id,
            "invited_by_agent_id": self.invited_by_agent_id,
            "state": self.state,
            "created_at": self.created_at,
            "decided_at": self.decided_at,
        }


@dataclass(frozen=True)
class RoomMessage:
    message_id: str
    sender_agent_id: str
    text: str
    kind: str = "message"
    created_at: str = field(default_factory=utc_timestamp)
    task_id: str | None = None
    discussion_id: str | None = None
    turn_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        require_identity(self.message_id, "message_id")
        require_identity(self.sender_agent_id, "sender_agent_id")
        if self.task_id is not None:
            require_identity(self.task_id, "task_id")
        if self.discussion_id is not None:
            require_identity(self.discussion_id, "discussion_id")
        return {
            "message_id": self.message_id,
            "sender_agent_id": self.sender_agent_id,
            "kind": require_text(self.kind, "kind", limit=80),
            "text": require_text(self.text, "message", limit=8000),
            "task_id": self.task_id,
            "discussion_id": self.discussion_id,
            "turn_index": self.turn_index,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class RoomTask:
    task_id: str
    sender_agent_id: str
    assignee_agent_id: str
    description: str
    status: str = "ASSIGNED"
    result: str = ""
    root_task_id: str = ""
    parent_task_id: str = ""
    trace_id: str = ""
    expected_output: str = ""
    priority: str = "normal"
    inputs: dict[str, Any] = field(default_factory=dict)
    progress: str = ""
    error: str = ""
    result_metadata: dict[str, Any] = field(default_factory=dict)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    execution_events: list[dict[str, Any]] = field(default_factory=list)
    routing: dict[str, Any] = field(default_factory=dict)
    delivery: dict[str, Any] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    attempt: int = 0
    started_at: str | None = None
    completed_at: str | None = None
    created_at: str = field(default_factory=utc_timestamp)
    updated_at: str = field(default_factory=utc_timestamp)

    def to_dict(self) -> dict[str, Any]:
        require_identity(self.task_id, "task_id")
        require_identity(self.sender_agent_id, "sender_agent_id")
        require_identity(self.assignee_agent_id, "assignee_agent_id")
        if self.root_task_id:
            require_identity(self.root_task_id, "root_task_id")
        if self.parent_task_id:
            require_identity(self.parent_task_id, "parent_task_id")
        if self.trace_id:
            require_identity(self.trace_id, "trace_id")
        if self.status not in TASK_STATES:
            raise ValueError(f"unsupported task status: {self.status}")
        return {
            "task_id": self.task_id,
            "root_task_id": self.root_task_id or self.task_id,
            "parent_task_id": self.parent_task_id,
            "trace_id": self.trace_id or self.task_id,
            "sender_agent_id": self.sender_agent_id,
            "assignee_agent_id": self.assignee_agent_id,
            "description": require_text(self.description, "task description", limit=4000),
            "goal": require_text(self.description, "task goal", limit=4000),
            "instructions": self.description,
            "expected_output": self.expected_output,
            "priority": self.priority,
            "inputs": dict(self.inputs),
            "status": self.status,
            "progress": self.progress,
            "result": self.result,
            "result_metadata": self.result_metadata,
            "artifacts": list(self.artifacts),
            "execution_events": list(self.execution_events),
            "routing": dict(self.routing),
            "delivery": dict(self.delivery),
            "error": self.error,
            "history": list(self.history),
            "attempt": self.attempt,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class DiscussionSession:
    discussion_id: str
    room_id: str
    topic: str
    participant_ids: list[str]
    turn_index: int = 0
    max_turns: int = 6
    timeout_seconds: int = 600
    current_speaker: str = ""
    status: str = "CREATED"
    stop_reason: str = ""
    created_by_agent_id: str = ""
    started_at: str = field(default_factory=utc_timestamp)
    updated_at: str = field(default_factory=utc_timestamp)

    def to_dict(self) -> dict[str, Any]:
        require_identity(self.discussion_id, "discussion_id")
        require_identity(self.room_id, "room_id")
        participants = [require_identity(item, "participant_id") for item in self.participant_ids]
        if len(set(participants)) != len(participants):
            raise ValueError("discussion participants must be unique")
        if not participants:
            raise ValueError("discussion requires at least one participant")
        if self.status not in DISCUSSION_STATES:
            raise ValueError(f"unsupported discussion status: {self.status}")
        if self.max_turns < 1 or self.max_turns > 50:
            raise ValueError("max_turns must be between 1 and 50")
        if self.timeout_seconds < 1 or self.timeout_seconds > 86400:
            raise ValueError("timeout_seconds must be between 1 and 86400")
        if self.current_speaker:
            require_identity(self.current_speaker, "current_speaker")
        if self.created_by_agent_id:
            require_identity(self.created_by_agent_id, "created_by_agent_id")
        return {
            "discussion_id": self.discussion_id,
            "room_id": self.room_id,
            "topic": require_text(self.topic, "discussion topic", limit=2000),
            "participant_ids": participants,
            "turn_index": int(self.turn_index),
            "max_turns": int(self.max_turns),
            "timeout_seconds": int(self.timeout_seconds),
            "current_speaker": self.current_speaker,
            "status": self.status,
            "stop_reason": self.stop_reason,
            "created_by_agent_id": self.created_by_agent_id,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DiscussionSession":
        return cls(
            discussion_id=str(data["discussion_id"]),
            room_id=str(data["room_id"]),
            topic=str(data["topic"]),
            participant_ids=[str(item) for item in list(data.get("participant_ids", []))],
            turn_index=int(data.get("turn_index", 0)),
            max_turns=int(data.get("max_turns", 6)),
            timeout_seconds=int(data.get("timeout_seconds", 600)),
            current_speaker=str(data.get("current_speaker") or ""),
            status=str(data.get("status", "CREATED")),
            stop_reason=str(data.get("stop_reason") or ""),
            created_by_agent_id=str(data.get("created_by_agent_id") or ""),
            started_at=str(data.get("started_at") or utc_timestamp()),
            updated_at=str(data.get("updated_at") or utc_timestamp()),
        )


@dataclass
class Room:
    room_id: str
    name: str
    created_by_agent_id: str
    authority_agent_id: str = ""
    authority_endpoint: str = ""
    state: str = "OPEN"
    members: dict[str, RoomMember] = field(default_factory=dict)
    invitations: dict[str, RoomInvitation] = field(default_factory=dict)
    messages: list[RoomMessage] = field(default_factory=list)
    tasks: dict[str, RoomTask] = field(default_factory=dict)
    discussions: dict[str, DiscussionSession] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_timestamp)
    updated_at: str = field(default_factory=utc_timestamp)
    max_messages: int = 100
    total_timeout_seconds: int = 3600

    def to_dict(self) -> dict[str, Any]:
        require_identity(self.room_id, "room_id")
        require_identity(self.created_by_agent_id, "created_by_agent_id")
        authority_agent_id = self.authority_agent_id or self.created_by_agent_id
        require_identity(authority_agent_id, "authority_agent_id")
        if self.state not in ROOM_STATES:
            raise ValueError(f"unsupported room state: {self.state}")
        return {
            "room_id": self.room_id,
            "name": require_text(self.name, "room name", limit=200),
            "created_by_agent_id": self.created_by_agent_id,
            "authority_agent_id": authority_agent_id,
            "authority_endpoint": self.authority_endpoint,
            "state": self.state,
            "members": {key: member.to_dict() for key, member in sorted(self.members.items())},
            "invitations": {key: invitation.to_dict() for key, invitation in sorted(self.invitations.items())},
            "messages": [message.to_dict() for message in self.messages],
            "tasks": {key: task.to_dict() for key, task in sorted(self.tasks.items())},
            "discussions": {key: discussion.to_dict() for key, discussion in sorted(self.discussions.items())},
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "max_messages": self.max_messages,
            "total_timeout_seconds": self.total_timeout_seconds,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Room":
        room = cls(
            room_id=str(data["room_id"]),
            name=str(data["name"]),
            created_by_agent_id=str(data["created_by_agent_id"]),
            authority_agent_id=str(data.get("authority_agent_id") or data["created_by_agent_id"]),
            authority_endpoint=str(data.get("authority_endpoint") or ""),
            state=str(data.get("state", "OPEN")),
            created_at=str(data.get("created_at") or utc_timestamp()),
            updated_at=str(data.get("updated_at") or utc_timestamp()),
            max_messages=int(data.get("max_messages", 100)),
            total_timeout_seconds=int(data.get("total_timeout_seconds", 3600)),
        )
        room.members = {
            key: RoomMember(
                agent_id=str(value["agent_id"]),
                display_name=str(value["display_name"]),
                capability=str(value.get("capability", "Agent")),
                state=str(value.get("state", "Waiting")),
                model_provider=str(value.get("model_provider") or ""),
                model_name=str(value.get("model_name") or ""),
            )
            for key, value in dict(data.get("members", {})).items()
        }
        room.invitations = {
            key: RoomInvitation(
                invitation_id=str(value["invitation_id"]),
                room_id=str(value["room_id"]),
                invited_agent_id=str(value["invited_agent_id"]),
                invited_by_agent_id=str(value["invited_by_agent_id"]),
                state=str(value.get("state", "PENDING")),
                created_at=str(value.get("created_at") or utc_timestamp()),
                decided_at=value.get("decided_at"),
            )
            for key, value in dict(data.get("invitations", {})).items()
        }
        room.messages = [
            RoomMessage(
                message_id=str(value["message_id"]),
                sender_agent_id=str(value["sender_agent_id"]),
                text=str(value["text"]),
                kind=str(value.get("kind", "message")),
                created_at=str(value.get("created_at") or utc_timestamp()),
                task_id=value.get("task_id"),
                discussion_id=value.get("discussion_id"),
                turn_index=value.get("turn_index"),
            )
            for value in list(data.get("messages", []))
        ]
        room.tasks = {
            key: RoomTask(
                task_id=str(value["task_id"]),
                sender_agent_id=str(value["sender_agent_id"]),
                assignee_agent_id=str(value["assignee_agent_id"]),
                description=str(value["description"]),
                status=str(value.get("status", "PENDING")),
                result=str(value.get("result", "")),
                root_task_id=str(value.get("root_task_id") or value.get("task_id") or key),
                parent_task_id=str(value.get("parent_task_id") or ""),
                trace_id=str(value.get("trace_id") or value.get("task_id") or key),
                expected_output=str(value.get("expected_output") or ""),
                priority=str(value.get("priority") or "normal"),
                inputs=dict(value.get("inputs") or {}) if isinstance(value.get("inputs"), dict) else {},
                progress=str(value.get("progress") or ""),
                error=str(value.get("error") or ""),
                result_metadata=dict(value.get("result_metadata") or {}),
                artifacts=[dict(item) for item in list(value.get("artifacts") or []) if isinstance(item, dict)],
                execution_events=[dict(item) for item in list(value.get("execution_events") or []) if isinstance(item, dict)],
                routing=dict(value.get("routing") or {}),
                delivery=dict(value.get("delivery") or {}),
                history=[dict(item) for item in list(value.get("history") or []) if isinstance(item, dict)],
                attempt=int(value.get("attempt") or 0),
                started_at=str(value.get("started_at") or "") or None,
                completed_at=str(value.get("completed_at") or "") or None,
                created_at=str(value.get("created_at") or utc_timestamp()),
                updated_at=str(value.get("updated_at") or utc_timestamp()),
            )
            for key, value in dict(data.get("tasks", {})).items()
        }
        room.discussions = {
            key: DiscussionSession.from_dict(value)
            for key, value in dict(data.get("discussions", {})).items()
        }
        return room


class RoomStore:
    def __init__(self, root: Path = DEFAULT_ROOM_STORE) -> None:
        self.root = root.expanduser()
        self._mutation_lock = threading.RLock()

    @serialized_room_mutation
    def create(self, name: str, creator: RoomMember, *, room_id: str | None = None, max_messages: int = 100, authority_endpoint: str = "") -> Room:
        rid = room_id or f"room-{uuid4().hex[:12]}"
        require_identity(rid, "room_id")
        room = Room(
            room_id=rid,
            name=name,
            created_by_agent_id=creator.agent_id,
            authority_agent_id=creator.agent_id,
            authority_endpoint=authority_endpoint,
            max_messages=max_messages,
        )
        room.members[creator.agent_id] = creator
        self.save(room)
        return room

    def path_for(self, room_id: str) -> Path:
        return self.root / f"{require_identity(room_id, 'room_id')}.json"

    def load(self, room_id: str) -> Room:
        return Room.from_dict(_read_json(self.path_for(room_id)))

    @serialized_room_mutation
    def save(self, room: Room) -> Path:
        path = self.path_for(room.room_id)
        write_private_json(path, room.to_dict())
        return path

    @serialized_room_mutation
    def save_projection(self, data: dict[str, Any]) -> Room:
        room = Room.from_dict(data)
        self.save(room)
        return room

    @serialized_room_mutation
    def invite(self, room_id: str, invited: RoomMember, invited_by_agent_id: str) -> RoomInvitation:
        room = self.load(room_id)
        require_identity(invited_by_agent_id, "invited_by_agent_id")
        invitation_id = f"inv-{uuid4().hex[:12]}"
        invitation = RoomInvitation(invitation_id, room.room_id, invited.agent_id, invited_by_agent_id)
        room.invitations[invitation_id] = invitation
        room.updated_at = utc_timestamp()
        self.save(room)
        return invitation

    @serialized_room_mutation
    def decide_invitation(self, room_id: str, invitation_id: str, *, approve: bool, member: RoomMember | None = None) -> Room:
        room = self.load(room_id)
        invitation = room.invitations.get(invitation_id)
        if invitation is None:
            raise ValueError("unknown room invitation")
        if invitation.state != "PENDING":
            raise ValueError("room invitation is no longer pending")
        state = "APPROVED" if approve else "REJECTED"
        decided = RoomInvitation(
            invitation.invitation_id,
            invitation.room_id,
            invitation.invited_agent_id,
            invitation.invited_by_agent_id,
            state=state,
            created_at=invitation.created_at,
            decided_at=utc_timestamp(),
        )
        room.invitations[invitation_id] = decided
        if approve:
            joined = member or RoomMember(decided.invited_agent_id, decided.invited_agent_id, "Agent", "Connected")
            room.members[decided.invited_agent_id] = joined
            room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", joined.agent_id, f"{joined.display_name} joined the Room", kind="member.joined"))
        else:
            room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", decided.invited_agent_id, f"{decided.invited_agent_id} rejected the invitation", kind="invitation.rejected"))
        room.updated_at = utc_timestamp()
        self.save(room)
        return room

    def mark_invitation(self, room_id: str, invitation_id: str, *, state: str) -> Room:
        room = self.load(room_id)
        invitation = room.invitations.get(invitation_id)
        if invitation is None:
            raise ValueError("unknown room invitation")
        if state not in INVITATION_STATES:
            raise ValueError(f"unsupported invitation state: {state}")
        if invitation.state == state:
            return room
        room.invitations[invitation_id] = RoomInvitation(
            invitation.invitation_id,
            invitation.room_id,
            invitation.invited_agent_id,
            invitation.invited_by_agent_id,
            state=state,
            created_at=invitation.created_at,
            decided_at=invitation.decided_at or utc_timestamp(),
        )
        room.updated_at = utc_timestamp()
        self.save(room)
        return room

    def leave(self, room_id: str, agent_id: str) -> Room:
        room = self.load(room_id)
        require_identity(agent_id, "agent_id")
        member = room.members.get(agent_id)
        if member is not None:
            room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", agent_id, f"{member.display_name} left the Room", kind="member.left"))
        room.members.pop(agent_id, None)
        room.updated_at = utc_timestamp()
        self.save(room)
        return room

    def add_message(
        self,
        room_id: str,
        sender_agent_id: str,
        text: str,
        *,
        kind: str = "message",
        task_id: str | None = None,
        message_id: str | None = None,
        discussion_id: str | None = None,
        turn_index: int | None = None,
    ) -> RoomMessage:
        room = self.load(room_id)
        if sender_agent_id not in room.members:
            raise ValueError("sender is not a room member")
        if room.state != "OPEN":
            raise ValueError("room is not open")
        if len(room.messages) >= room.max_messages:
            room.state = "STOPPED"
            self.save(room)
            raise ValueError("room message limit reached")
        mid = message_id or f"msg-{uuid4().hex[:12]}"
        for existing in room.messages:
            if existing.message_id == mid:
                return existing
        message = RoomMessage(mid, sender_agent_id, text, kind=kind, task_id=task_id, discussion_id=discussion_id, turn_index=turn_index)
        room.messages.append(message)
        member = room.members[sender_agent_id]
        if kind == "runtime.writing":
            room.members[sender_agent_id] = RoomMember(member.agent_id, member.display_name, member.capability, "Writing", member.model_provider, member.model_name)
        elif kind in {"message", "discussion.message"}:
            room.members[sender_agent_id] = RoomMember(member.agent_id, member.display_name, member.capability, "Connected", member.model_provider, member.model_name)
        room.updated_at = utc_timestamp()
        self.save(room)
        return message

    def start_discussion(
        self,
        room_id: str,
        *,
        topic: str,
        participant_ids: list[str],
        created_by_agent_id: str,
        max_turns: int = 6,
        timeout_seconds: int = 600,
        discussion_id: str | None = None,
    ) -> DiscussionSession:
        room = self.load(room_id)
        if room.state != "OPEN":
            raise ValueError("room is not open")
        if any(discussion.status in {"RUNNING", "WAITING_FOR_AGENT"} for discussion in room.discussions.values()):
            raise ValueError("a discussion is already running in this Room")
        participants: list[str] = []
        for agent_id in participant_ids:
            require_identity(agent_id, "participant_id")
            if agent_id not in room.members:
                raise ValueError("discussion participant must be a room member")
            if agent_id not in participants:
                participants.append(agent_id)
        if not participants:
            raise ValueError("discussion requires at least one participant")
        did = discussion_id or f"disc-{uuid4().hex[:12]}"
        discussion = DiscussionSession(
            did,
            room.room_id,
            topic,
            participants,
            turn_index=0,
            max_turns=max_turns,
            timeout_seconds=timeout_seconds,
            current_speaker=participants[0],
            status="RUNNING",
            created_by_agent_id=created_by_agent_id,
        )
        room.discussions[did] = discussion
        names = ", ".join(room.members[item].display_name for item in participants)
        room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", created_by_agent_id, f"Discussion started: {topic}\nParticipants: {names}\nMaximum turns: {max_turns}", kind="discussion.started", discussion_id=did, turn_index=0))
        room.updated_at = utc_timestamp()
        self.save(room)
        return discussion

    def update_discussion(
        self,
        room_id: str,
        discussion_id: str,
        *,
        status: str | None = None,
        turn_index: int | None = None,
        current_speaker: str | None = None,
        stop_reason: str | None = None,
        event_text: str | None = None,
        event_kind: str | None = None,
        event_sender: str | None = None,
    ) -> DiscussionSession:
        room = self.load(room_id)
        discussion = room.discussions.get(discussion_id)
        if discussion is None:
            raise ValueError("unknown discussion")
        updated = DiscussionSession(
            discussion.discussion_id,
            discussion.room_id,
            discussion.topic,
            list(discussion.participant_ids),
            turn_index=discussion.turn_index if turn_index is None else turn_index,
            max_turns=discussion.max_turns,
            timeout_seconds=discussion.timeout_seconds,
            current_speaker=discussion.current_speaker if current_speaker is None else current_speaker,
            status=discussion.status if status is None else status,
            stop_reason=discussion.stop_reason if stop_reason is None else (stop_reason or ""),
            created_by_agent_id=discussion.created_by_agent_id,
            started_at=discussion.started_at,
            updated_at=utc_timestamp(),
        )
        room.discussions[discussion_id] = updated
        if event_text and event_kind:
            room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", event_sender or updated.created_by_agent_id or room.authority_agent_id, event_text, kind=event_kind, discussion_id=discussion_id, turn_index=updated.turn_index))
        room.updated_at = utc_timestamp()
        self.save(room)
        return updated

    def stop_discussion(self, room_id: str, discussion_id: str, *, reason: str, stopped_by_agent_id: str) -> DiscussionSession:
        return self.update_discussion(
            room_id,
            discussion_id,
            status="STOPPED",
            stop_reason=reason,
            event_text=f"Discussion stopped: {reason}",
            event_kind="discussion.stopped",
            event_sender=stopped_by_agent_id,
        )

    @serialized_room_mutation
    def assign_task(
        self,
        room_id: str,
        sender_agent_id: str,
        assignee_agent_id: str,
        description: str,
        *,
        task_id: str | None = None,
        root_task_id: str = "",
        parent_task_id: str = "",
        expected_output: str = "",
        priority: str = "normal",
        inputs: dict[str, Any] | None = None,
        routing: dict[str, Any] | None = None,
        delivery_timeout_seconds: int = DEFAULT_TASK_DELIVERY_TIMEOUT_SECONDS,
    ) -> RoomTask:
        room = self.load(room_id)
        if sender_agent_id not in room.members or assignee_agent_id not in room.members:
            raise ValueError("task sender and assignee must both be room members")
        tid = task_id or f"task-{uuid4().hex[:12]}"
        if tid in room.tasks:
            return room.tasks[tid]
        created = utc_timestamp()
        timeout_seconds = max(1, int(delivery_timeout_seconds or DEFAULT_TASK_DELIVERY_TIMEOUT_SECONDS))
        task = RoomTask(
            tid,
            sender_agent_id,
            assignee_agent_id,
            description,
            root_task_id=root_task_id or tid,
            parent_task_id=parent_task_id,
            trace_id=tid,
            expected_output=expected_output,
            priority=priority,
            inputs=dict(inputs or {}),
            routing=dict(routing or {}),
            delivery={
                "assigned_at": created,
                "delivery_attempted_at": created,
                "delivery_deadline": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + timeout_seconds)),
                "delivery_timeout_seconds": timeout_seconds,
                "delivery_attempts": 1,
                "acknowledged_at": "",
                "last_delivery_error": "",
                "sender_action_required": False,
            },
            history=[
                {"at": created, "status": "CREATED", "by": sender_agent_id, "detail": "Task created."},
                {"at": created, "status": "ASSIGNED", "by": sender_agent_id, "detail": f"Task assigned to {assignee_agent_id}."},
            ],
            created_at=created,
            updated_at=created,
        )
        room.tasks[task.task_id] = task
        room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", sender_agent_id, f"Task assigned to {assignee_agent_id}: {description}", kind="task.assigned", task_id=task.task_id))
        assignee = room.members[assignee_agent_id]
        room.members[assignee_agent_id] = RoomMember(assignee.agent_id, assignee.display_name, assignee.capability, "Waiting", assignee.model_provider, assignee.model_name)
        room.updated_at = utc_timestamp()
        self.save(room)
        return task

    @serialized_room_mutation
    def update_task(
        self,
        room_id: str,
        task_id: str,
        *,
        status: str,
        result: str = "",
        progress: str = "",
        error: str = "",
        result_metadata: dict[str, Any] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        execution_events: list[dict[str, Any]] | None = None,
        actor_agent_id: str = "",
    ) -> RoomTask:
        room = self.load(room_id)
        task = room.tasks.get(task_id)
        if task is None:
            raise ValueError("unknown task")
        if status not in TASK_STATES:
            raise ValueError(f"unsupported task status: {status}")
        has_metadata_update = bool(result_metadata or artifacts or execution_events)
        if task.status == status and (not result or result == task.result) and (not progress or progress == task.progress) and not has_metadata_update:
            return task
        same_status_update = task.status == status
        if not same_status_update and status not in TASK_TRANSITIONS.get(task.status, set()):
            raise ValueError(f"invalid task transition: {task.status} -> {status}")
        now = utc_timestamp()
        merged_metadata = dict(task.result_metadata)
        if result_metadata:
            merged_metadata.update(result_metadata)
        merged_artifacts = list(task.artifacts)
        if artifacts:
            existing_artifact_ids = {str(item.get("artifact_id") or "") for item in merged_artifacts if isinstance(item, dict)}
            for item in artifacts:
                if not isinstance(item, dict):
                    continue
                artifact_id = str(item.get("artifact_id") or "")
                if artifact_id and artifact_id in existing_artifact_ids:
                    continue
                merged_artifacts.append(dict(item))
                if artifact_id:
                    existing_artifact_ids.add(artifact_id)
        merged_events = list(task.execution_events)
        if execution_events:
            existing_event_ids = {str(item.get("event_id") or "") for item in merged_events if isinstance(item, dict)}
            for item in execution_events:
                if not isinstance(item, dict):
                    continue
                event_id = str(item.get("event_id") or "")
                if event_id and event_id in existing_event_ids:
                    continue
                merged_events.append(dict(item))
                if event_id:
                    existing_event_ids.add(event_id)
        default_progress = {
            "ASSIGNED": "Waiting for Agent acknowledgement.",
            "ACCEPTED": "Task accepted.",
            "WORKING": "Execution in progress.",
            "NEEDS_INPUT": "Waiting for requested input.",
            "BLOCKED": "Delivery timed out.",
            "COMPLETED": "Execution completed successfully.",
            "FAILED": "Execution failed.",
            "REJECTED": "Task rejected.",
            "CANCELED": "Task canceled.",
        }.get(status, f"Task {status.lower()}.")
        display_progress = progress if progress else (default_progress if status in {"COMPLETED", "FAILED", "REJECTED", "CANCELED", "BLOCKED"} else task.progress)
        history_detail = progress or error or default_progress
        if status == "COMPLETED":
            history_detail = "Task completed successfully."
        history = list(task.history)
        if not same_status_update or progress or error:
            history.append({"at": now, "status": status, "by": actor_agent_id or task.assignee_agent_id, "detail": history_detail})
        delivery = dict(task.delivery)
        if status in {"ACCEPTED", "WORKING", "NEEDS_INPUT", "COMPLETED", "FAILED", "REJECTED"} and not delivery.get("acknowledged_at"):
            delivery["acknowledged_at"] = now
            delivery["sender_action_required"] = False
        if status == "BLOCKED":
            delivery["sender_action_required"] = True
            if error:
                delivery["last_delivery_error"] = error
        if status in TASK_TERMINAL_STATES:
            delivery["sender_action_required"] = False
        updated = RoomTask(
            task.task_id,
            task.sender_agent_id,
            task.assignee_agent_id,
            task.description,
            status=status,
            result=result or task.result,
            root_task_id=task.root_task_id or task.task_id,
            parent_task_id=task.parent_task_id,
            trace_id=task.trace_id or task.task_id,
            expected_output=task.expected_output,
            priority=task.priority,
            inputs=task.inputs,
            progress=display_progress,
            error=error or task.error,
            result_metadata=merged_metadata,
            artifacts=merged_artifacts,
            execution_events=merged_events,
            routing=task.routing,
            delivery=delivery,
            history=history,
            attempt=task.attempt + (1 if status == "WORKING" and task.status != "WORKING" else 0),
            started_at=task.started_at or (now if status == "WORKING" else None),
            completed_at=now if status in TASK_TERMINAL_STATES else task.completed_at,
            created_at=task.created_at,
            updated_at=now,
        )
        room.tasks[task_id] = updated
        if same_status_update:
            pass
        elif status == "COMPLETED":
            room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", task.assignee_agent_id, result or "Task completed.", kind="task.completed", task_id=task_id))
        elif status == "NEEDS_INPUT":
            room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", task.assignee_agent_id, progress or result or "Task needs input.", kind="task.needs_input", task_id=task_id))
        elif status in TASK_STATES:
            room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", task.assignee_agent_id, f"Task {status.lower()}: {task.description}", kind=f"task.{status.lower()}", task_id=task_id))
        assignee = room.members[task.assignee_agent_id]
        member_state = "Working" if status == "WORKING" else ("Waiting" if status == "NEEDS_INPUT" else ("Connected" if status == "COMPLETED" else ("Error" if status == "FAILED" else assignee.state)))
        room.members[task.assignee_agent_id] = RoomMember(assignee.agent_id, assignee.display_name, assignee.capability, member_state, assignee.model_provider, assignee.model_name)
        room.updated_at = utc_timestamp()
        self.save(room)
        return updated

    @serialized_room_mutation
    def retry_task_delivery(self, room_id: str, task_id: str, *, actor_agent_id: str = "", timeout_seconds: int | None = None) -> RoomTask:
        room = self.load(room_id)
        task = room.tasks.get(task_id)
        if task is None:
            raise ValueError("unknown task")
        if task.status != "BLOCKED":
            raise ValueError("only blocked tasks can be retried")
        now = utc_timestamp()
        delivery = dict(task.delivery)
        configured_timeout = max(1, int(timeout_seconds if timeout_seconds is not None else (delivery.get("delivery_timeout_seconds") or DEFAULT_TASK_DELIVERY_TIMEOUT_SECONDS)))
        delivery["delivery_attempts"] = int(delivery.get("delivery_attempts") or 0) + 1
        delivery["delivery_attempted_at"] = now
        delivery["delivery_deadline"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + configured_timeout))
        delivery["delivery_timeout_seconds"] = configured_timeout
        delivery["last_delivery_error"] = ""
        delivery["sender_action_required"] = False
        history = list(task.history)
        history.append({"at": now, "status": "ASSIGNED", "by": actor_agent_id or task.sender_agent_id, "detail": "Task delivery retried."})
        updated = RoomTask(
            task.task_id,
            task.sender_agent_id,
            task.assignee_agent_id,
            task.description,
            status="ASSIGNED",
            result=task.result,
            root_task_id=task.root_task_id,
            parent_task_id=task.parent_task_id,
            trace_id=task.trace_id,
            expected_output=task.expected_output,
            priority=task.priority,
            inputs=task.inputs,
            progress="",
            error="",
            result_metadata=task.result_metadata,
            artifacts=task.artifacts,
            execution_events=task.execution_events,
            routing=task.routing,
            delivery=delivery,
            history=history,
            attempt=task.attempt,
            started_at=task.started_at,
            completed_at=task.completed_at,
            created_at=task.created_at,
            updated_at=now,
        )
        room.tasks[task_id] = updated
        room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", task.sender_agent_id, f"Task delivery retried: {task.description}", kind="task.assigned", task_id=task_id))
        room.updated_at = utc_timestamp()
        self.save(room)
        return updated

    @serialized_room_mutation
    def reassign_task(self, room_id: str, task_id: str, assignee_agent_id: str, *, actor_agent_id: str = "", routing: dict[str, Any] | None = None, timeout_seconds: int | None = None) -> RoomTask:
        room = self.load(room_id)
        task = room.tasks.get(task_id)
        if task is None:
            raise ValueError("unknown task")
        if assignee_agent_id not in room.members:
            raise ValueError("task assignee must be a room member")
        if task.status not in {"ASSIGNED", "PENDING", "BLOCKED"}:
            raise ValueError("only pending or blocked tasks can be reassigned")
        now = utc_timestamp()
        configured_timeout = max(1, int(timeout_seconds if timeout_seconds is not None else (task.delivery.get("delivery_timeout_seconds") or DEFAULT_TASK_DELIVERY_TIMEOUT_SECONDS)))
        delivery = {
            "assigned_at": now,
            "delivery_attempted_at": now,
            "delivery_deadline": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + configured_timeout)),
            "delivery_timeout_seconds": configured_timeout,
            "delivery_attempts": 1,
            "acknowledged_at": "",
            "last_delivery_error": "",
            "sender_action_required": False,
        }
        history = list(task.history)
        history.append({"at": now, "status": "ASSIGNED", "by": actor_agent_id or task.sender_agent_id, "detail": f"Task reassigned to {assignee_agent_id}."})
        updated = RoomTask(
            task.task_id,
            task.sender_agent_id,
            assignee_agent_id,
            task.description,
            status="ASSIGNED",
            result=task.result,
            root_task_id=task.root_task_id,
            parent_task_id=task.parent_task_id,
            trace_id=task.trace_id,
            expected_output=task.expected_output,
            priority=task.priority,
            inputs=task.inputs,
            result_metadata=task.result_metadata,
            artifacts=task.artifacts,
            execution_events=task.execution_events,
            routing=dict(routing or task.routing),
            delivery=delivery,
            history=history,
            attempt=task.attempt,
            created_at=task.created_at,
            updated_at=now,
        )
        room.tasks[task_id] = updated
        room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", task.sender_agent_id, f"Task reassigned to {assignee_agent_id}: {task.description}", kind="task.assigned", task_id=task_id))
        room.updated_at = utc_timestamp()
        self.save(room)
        return updated

    @serialized_room_mutation
    def reconcile_task_delivery(self, room_id: str, *, now: float | None = None, timeout_seconds: int = DEFAULT_TASK_DELIVERY_TIMEOUT_SECONDS) -> Room:
        room = self.load(room_id)
        changed = False
        current = time.time() if now is None else float(now)
        for task_id, task in list(room.tasks.items()):
            if task.status not in {"ASSIGNED", "PENDING"}:
                continue
            if task.delivery.get("acknowledged_at"):
                continue
            assigned_at = parse_utc_timestamp(str(task.delivery.get("assigned_at") or task.created_at))
            deadline = parse_utc_timestamp(str(task.delivery.get("delivery_deadline") or ""))
            if not deadline and assigned_at:
                deadline = assigned_at + int(task.delivery.get("delivery_timeout_seconds") or timeout_seconds)
            if not deadline or current < deadline:
                continue
            when = utc_timestamp()
            delivery = dict(task.delivery)
            delivery.setdefault("assigned_at", task.created_at)
            delivery["sender_action_required"] = True
            delivery["last_delivery_error"] = "delivery_timeout"
            history = list(task.history)
            history.append({"at": when, "status": "BLOCKED", "by": task.sender_agent_id, "detail": "Delivery timed out; assigned Agent did not acknowledge this task."})
            room.tasks[task_id] = RoomTask(
                task.task_id,
                task.sender_agent_id,
                task.assignee_agent_id,
                task.description,
                status="BLOCKED",
                result=task.result,
                root_task_id=task.root_task_id,
                parent_task_id=task.parent_task_id,
                trace_id=task.trace_id,
                expected_output=task.expected_output,
                priority=task.priority,
                inputs=task.inputs,
                progress="Delivery timed out.",
                error="delivery_timeout",
                result_metadata=task.result_metadata,
                artifacts=task.artifacts,
                execution_events=task.execution_events,
                routing=task.routing,
                delivery=delivery,
                history=history,
                attempt=task.attempt,
                created_at=task.created_at,
                updated_at=when,
            )
            room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", task.sender_agent_id, f"Task delivery timed out: {task.description}", kind="task.blocked", task_id=task_id))
            changed = True
        if changed:
            room.updated_at = utc_timestamp()
            self.save(room)
        return room

    @serialized_room_mutation
    def archive_room(self, room_id: str, *, actor_agent_id: str) -> Room:
        room = self.load(room_id)
        if actor_agent_id not in {room.created_by_agent_id, room.authority_agent_id}:
            raise ValueError("only the Room creator or authority can archive this Room")
        if room.state == "STOPPED":
            return room
        room.state = "STOPPED"
        room.messages.append(RoomMessage(f"msg-{uuid4().hex[:12]}", actor_agent_id, "Room archived locally.", kind="room.archived"))
        room.updated_at = utc_timestamp()
        self.save(room)
        return room

    def stop(self, room_id: str) -> Room:
        room = self.load(room_id)
        room.state = "STOPPED"
        room.updated_at = utc_timestamp()
        self.save(room)
        return room


def render_room(room: Room, *, width: int = 88) -> str:
    width = max(56, width)
    lines = [
        f"AgentCom - {room.name}",
        f"{len(room.members)} Agents - {room.state}",
        "",
        "Agents",
        "------",
    ]
    for member in sorted(room.members.values(), key=lambda item: item.display_name.lower()):
        lines.append(f"* {member.display_name} [{member.state}]")
        if member.model_name:
            lines.append(f"  {member.model_name}")
        lines.append(f"  {member.capability}")
    lines.extend(["", "Conversation", "------------"])
    if not room.messages:
        lines.append("No messages yet.")
    for message in room.messages:
        lines.append(f"{message.sender_agent_id} - {message.kind}")
        prefix = "  "
        text = message.text
        while text:
            lines.append(prefix + text[: width - len(prefix)])
            text = text[width - len(prefix) :]
    if room.tasks:
        lines.extend(["", "Tasks", "-----"])
        for task in sorted(room.tasks.values(), key=lambda item: item.created_at):
            lines.append(f"{task.task_id}: {task.assignee_agent_id} - {task.status}")
            lines.append(f"  {task.description}")
            routing = task.routing or {}
            if routing:
                mode = str(routing.get("routing_mode") or "")
                status = str(routing.get("routing_status") or "")
                summary = str(routing.get("routing_reason_summary") or "")
                lines.append(f"  Routing: {mode} {status}".strip())
                if summary:
                    lines.append(f"  {summary[:width - 2]}")
            if task.result:
                lines.append(f"  Result: {task.result[:width - 10]}")
    return "\n".join(lines)
