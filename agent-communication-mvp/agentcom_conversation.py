from __future__ import annotations

import json
import re
import stat
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from agentcom_peer.config import AgentAdapterConfig, _validate_provider_base_url
from agentcom_peer.connector import AgentConnector, AgentConnectorError, AgentRequest, AgentResult, OpenAICompatibleResponsesConnector


IDENTITY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
DEFAULT_CONVERSATION_STORE = Path("~/.local/share/agentcom/conversations")
TERMINAL_STATES = {"COMPLETED", "FAILED", "MAX_TURNS_REACHED"}


class ConversationError(RuntimeError):
    """A safe, operator-facing conversation failure."""


@dataclass(frozen=True)
class ConversationTurn:
    turn_id: str
    turn_number: int
    sender_agent_id: str
    recipient_agent_id: str
    role: str
    text: str
    created_at: str
    parent_turn_id: str | None = None
    status: str = "COMPLETED"
    task_state: str | None = None
    provider: str | None = None
    model: str | None = None
    invocation_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "turn_number": self.turn_number,
            "sender_agent_id": self.sender_agent_id,
            "recipient_agent_id": self.recipient_agent_id,
            "role": self.role,
            "text": self.text,
            "created_at": self.created_at,
            "parent_turn_id": self.parent_turn_id,
            "status": self.status,
            "task_state": self.task_state,
            "provider": self.provider,
            "model": self.model,
            "invocation_id": self.invocation_id,
        }


@dataclass
class ConversationSession:
    conversation_id: str
    local_agent_id: str
    remote_agent_id: str
    topic: str
    max_turns: int
    created_at: str
    status: str = "PENDING"
    turns: list[ConversationTurn] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    failure_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "local_agent_id": self.local_agent_id,
            "remote_agent_id": self.remote_agent_id,
            "topic": self.topic,
            "max_turns": self.max_turns,
            "created_at": self.created_at,
            "status": self.status,
            "turns": [turn.to_dict() for turn in self.turns],
            "events": self.events,
            "failure_reason": self.failure_reason,
        }


class ConversationStore:
    def __init__(self, root: Path = DEFAULT_CONVERSATION_STORE) -> None:
        self.root = root.expanduser()

    def save(self, session: ConversationSession) -> Path:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root.chmod(0o700)
        path = self.path_for(session.conversation_id)
        data = json.dumps(session.to_dict(), indent=2, sort_keys=True) + "\n"
        path.write_text(data, encoding="utf-8")
        path.chmod(0o600)
        return path

    def path_for(self, conversation_id: str) -> Path:
        require_identity(conversation_id, "conversation_id")
        return self.root / f"{conversation_id}.json"


class LocalAgent:
    def __init__(self, agent_id: str, connector: AgentConnector) -> None:
        require_identity(agent_id, "agent_id")
        self.agent_id = agent_id
        self.connector = connector

    def respond(self, *, prompt: str, skill_id: str, conversation_id: str, turn_number: int) -> AgentResult:
        return self.connector.invoke(
            AgentRequest(
                text=prompt,
                skill_id=skill_id,
                sender_peer_id=self.agent_id,
                correlation_id=conversation_id,
                trace_id=f"{conversation_id}:turn:{turn_number}",
            )
        )


RemoteTurnSender = Callable[[str, str], dict[str, Any]]
ConversationEventSink = Callable[[dict[str, Any]], None]
ConversationTurnSink = Callable[[ConversationTurn], None]


class ConversationRunner:
    def __init__(
        self,
        *,
        local_agent: LocalAgent,
        remote_sender: RemoteTurnSender,
        local_agent_id: str,
        remote_agent_id: str,
        remote_skill_id: str,
        store: ConversationStore | None = None,
        per_turn_timeout_seconds: float = 60.0,
        total_timeout_seconds: float = 180.0,
        max_context_chars: int = 6000,
        event_sink: ConversationEventSink | None = None,
        turn_sink: ConversationTurnSink | None = None,
    ) -> None:
        require_identity(local_agent_id, "local_agent_id")
        require_identity(remote_agent_id, "remote_agent_id")
        require_identity(remote_skill_id, "remote_skill_id")
        if per_turn_timeout_seconds <= 0 or total_timeout_seconds <= 0:
            raise ValueError("conversation timeouts must be positive")
        if max_context_chars <= 0:
            raise ValueError("max_context_chars must be positive")
        self.local_agent = local_agent
        self.remote_sender = remote_sender
        self.local_agent_id = local_agent_id
        self.remote_agent_id = remote_agent_id
        self.remote_skill_id = remote_skill_id
        self.store = store or ConversationStore()
        self.per_turn_timeout_seconds = per_turn_timeout_seconds
        self.total_timeout_seconds = total_timeout_seconds
        self.max_context_chars = max_context_chars
        self.event_sink = event_sink
        self.turn_sink = turn_sink

    def run(self, *, topic: str, max_turns: int = 4, conversation_id: str | None = None) -> ConversationSession:
        if not isinstance(topic, str) or not topic.strip():
            raise ValueError("topic is required")
        if not 1 <= max_turns <= 20:
            raise ValueError("max_turns must be between 1 and 20")
        conversation_id = conversation_id or f"conv_{uuid4().hex}"
        require_identity(conversation_id, "conversation_id")
        session = ConversationSession(
            conversation_id=conversation_id,
            local_agent_id=self.local_agent_id,
            remote_agent_id=self.remote_agent_id,
            topic=topic.strip(),
            max_turns=max_turns,
            created_at=utc_now(),
            status="RUNNING",
        )
        started = time.monotonic()
        self._event(session, "CONVERSATION_STARTED", turn_number=0, agent_id=self.local_agent_id)
        self.store.save(session)
        try:
            for turn_number in range(1, max_turns + 1):
                if time.monotonic() - started > self.total_timeout_seconds:
                    raise ConversationError("conversation total timeout expired")
                if turn_number % 2 == 1:
                    turn = self._local_turn(session, turn_number)
                else:
                    turn = self._remote_turn(session, turn_number)
                session.turns.append(turn)
                self._event(session, "TURN_COMPLETED", turn_number=turn_number, agent_id=turn.sender_agent_id)
                if self.turn_sink is not None:
                    self.turn_sink(turn)
                self.store.save(session)
            session.status = "COMPLETED"
            self._event(session, "CONVERSATION_COMPLETED", turn_number=len(session.turns), agent_id=self.remote_agent_id)
        except Exception as exc:
            session.status = "FAILED"
            session.failure_reason = safe_error(exc)
            self._event(session, "CONVERSATION_FAILED", turn_number=len(session.turns) + 1, agent_id=self.local_agent_id, reason=session.failure_reason)
            self.store.save(session)
            raise
        self.store.save(session)
        return session

    def _local_turn(self, session: ConversationSession, turn_number: int) -> ConversationTurn:
        self._event(session, "TURN_STARTED", turn_number=turn_number, agent_id=self.local_agent_id)
        prompt = self._prompt(session, turn_number, "Coordinator", "Produce the coordinator turn. Be concise and make progress.")
        self._event(session, "LOCAL_AGENT_INVOCATION_STARTED", turn_number=turn_number, agent_id=self.local_agent_id)
        result = self._bounded_call(lambda: self.local_agent.respond(prompt=prompt, skill_id=self.remote_skill_id, conversation_id=session.conversation_id, turn_number=turn_number))
        self._event(
            session,
            "LOCAL_AGENT_INVOCATION_COMPLETED",
            turn_number=turn_number,
            agent_id=self.local_agent_id,
            provider=result.provider,
            model=result.model,
            invocation_id=result.invocation_id or "unavailable",
        )
        return ConversationTurn(
            turn_id=f"turn_{uuid4().hex}",
            turn_number=turn_number,
            sender_agent_id=self.local_agent_id,
            recipient_agent_id=self.remote_agent_id,
            role="Coordinator",
            text=result.text,
            created_at=utc_now(),
            parent_turn_id=session.turns[-1].turn_id if session.turns else None,
            provider=result.provider,
            model=result.model,
            invocation_id=result.invocation_id,
        )

    def _remote_turn(self, session: ConversationSession, turn_number: int) -> ConversationTurn:
        self._event(session, "TURN_STARTED", turn_number=turn_number, agent_id=self.remote_agent_id)
        prompt = self._prompt(session, turn_number, "Reviewer", "Produce the reviewer turn. Critique risks and end with a concise recommendation.")
        self._event(session, "REMOTE_A2A_SENT", turn_number=turn_number, agent_id=self.local_agent_id)
        response = self._bounded_call(lambda: self.remote_sender(prompt, session.conversation_id))
        task = response.get("task") if isinstance(response, dict) else None
        if not isinstance(task, dict):
            raise ConversationError("remote A2A response did not contain a task")
        status = task.get("status") if isinstance(task.get("status"), dict) else {}
        task_state = str(status.get("state") or "")
        if task_state != "TASK_STATE_COMPLETED":
            raise ConversationError(f"remote agent returned non-completed task state: {task_state or '<missing>'}")
        message = status.get("message") if isinstance(status.get("message"), dict) else {}
        text = extract_message_text(message)
        if not text:
            raise ConversationError("remote agent returned an empty response")
        metadata = task.get("metadata", {}).get("agentcom", {}) if isinstance(task.get("metadata"), dict) else {}
        self._event(session, "REMOTE_A2A_COMPLETED", turn_number=turn_number, agent_id=self.remote_agent_id, task_state=task_state, task_id=task.get("id"))
        return ConversationTurn(
            turn_id=f"turn_{uuid4().hex}",
            turn_number=turn_number,
            sender_agent_id=self.remote_agent_id,
            recipient_agent_id=self.local_agent_id,
            role="Reviewer",
            text=text,
            created_at=utc_now(),
            parent_turn_id=session.turns[-1].turn_id if session.turns else None,
            task_state=task_state,
            provider=str(metadata.get("adapter") or "remote"),
            model=str(metadata.get("model") or "unavailable"),
        )

    def _bounded_call(self, callback: Callable[[], Any]) -> Any:
        start = time.monotonic()
        result = callback()
        if time.monotonic() - start > self.per_turn_timeout_seconds:
            raise ConversationError("conversation turn timeout expired")
        return result

    def _prompt(self, session: ConversationSession, turn_number: int, role: str, instruction: str) -> str:
        transcript = bounded_transcript(session.turns, self.max_context_chars)
        remaining = session.max_turns - turn_number
        return (
            f"Conversation id: {session.conversation_id}\n"
            f"Role: {role}\n"
            f"Turn: {turn_number} of {session.max_turns}\n"
            f"Remaining turns after this: {remaining}\n"
            f"Topic: {session.topic}\n\n"
            f"Bounded transcript so far:\n{transcript or '<none>'}\n\n"
            f"{instruction}\n"
            "Do not claim hidden actions. Keep the response under 140 words."
        )

    def _event(self, session: ConversationSession, event: str, *, turn_number: int, agent_id: str, **details: Any) -> None:
        entry = {
            "event": event,
            "conversation_id": session.conversation_id,
            "turn_number": turn_number,
            "agent_id": agent_id,
            "created_at": utc_now(),
            "details": {key: value for key, value in details.items() if value is not None},
        }
        session.events.append(entry)
        if self.event_sink is not None:
            self.event_sink(entry)


def build_openai_compatible_local_agent(
    *,
    agent_id: str,
    skill_id: str,
    model: str,
    base_url: str,
    api_key_file: Path,
    system_instruction: str,
    timeout_seconds: float,
    max_output_tokens: int,
    max_response_chars: int,
) -> LocalAgent:
    _validate_provider_base_url(base_url)
    config = AgentAdapterConfig(
        provider="openai-compatible",
        skill_id=skill_id,
        model=model,
        api_key_file=api_key_file,
        base_url=base_url,
        system_instruction=system_instruction,
        timeout_seconds=timeout_seconds,
        max_output_tokens=max_output_tokens,
        max_response_chars=max_response_chars,
    )
    return LocalAgent(agent_id, OpenAICompatibleResponsesConnector(config))


def bounded_transcript(turns: list[ConversationTurn], max_chars: int) -> str:
    lines = [f"[{turn.turn_number}] {turn.sender_agent_id} / {turn.role}: {turn.text}" for turn in turns]
    transcript = "\n".join(lines)
    if len(transcript) <= max_chars:
        return transcript
    return transcript[-max_chars:]


def extract_message_text(message: dict[str, Any]) -> str:
    parts = message.get("parts")
    if not isinstance(parts, list):
        return ""
    chunks = [part.get("text", "") for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)]
    return " ".join(chunk.strip() for chunk in chunks if chunk.strip()).strip()


def format_transcript(session: ConversationSession) -> str:
    lines = [f"Conversation: {session.conversation_id}", ""]
    for turn in session.turns:
        lines.append(f"[{turn.turn_number}] {turn.sender_agent_id} / {turn.role}")
        lines.append(turn.text)
        lines.append("")
    lines.append(f"State: {session.status}")
    return "\n".join(lines)


def require_identity(value: str, name: str) -> None:
    if not isinstance(value, str) or not IDENTITY_PATTERN.fullmatch(value):
        raise ValueError(f"{name} must use only letters, digits, '.', '_', ':', or '-' and be 1-128 characters")


def validate_secret_file(path: Path) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError("secret file must not be readable, writable, or executable by group/other")
    if not path.read_text(encoding="utf-8").strip():
        raise ValueError("secret file is empty")


def safe_error(exc: BaseException) -> str:
    if isinstance(exc, (AgentConnectorError, ConversationError, ValueError)):
        return str(exc)
    return exc.__class__.__name__


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
