from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from shared.errors import InvalidTaskTransition


TASK_STATES = (
    "submitted",
    "coordinator_received",
    "analytics_requested",
    "analytics_completed",
    "review_requested",
    "review_completed",
    "completed",
    "failed",
)

ALLOWED_TRANSITIONS = {
    "submitted": {"coordinator_received", "failed"},
    "coordinator_received": {"analytics_requested", "failed"},
    "analytics_requested": {"analytics_completed", "failed"},
    "analytics_completed": {"review_requested", "failed"},
    "review_requested": {"review_completed", "failed"},
    "review_completed": {"completed", "failed"},
    "completed": set(),
    "failed": set(),
}


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


@dataclass
class TaskRecord:
    question: str
    task_id: str = field(default_factory=lambda: f"task_{uuid4().hex}")
    state: str = "submitted"
    pipeline: list[str] = field(default_factory=list)
    artifact: dict[str, Any] | None = None
    review: dict[str, Any] | None = None
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def transition(self, next_state: str) -> None:
        if next_state not in ALLOWED_TRANSITIONS.get(self.state, set()):
            raise InvalidTaskTransition(f"cannot transition {self.state} -> {next_state}")
        self.state = next_state
        self.updated_at = utc_now()
        self.pipeline.append(next_state)
