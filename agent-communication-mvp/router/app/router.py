from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from shared.errors import RouteDenied


ALLOWED_ROUTES = {
    ("ui", "coordinator", "task.submit"),
    ("coordinator", "analytics", "analytics.request"),
    ("analytics", "reviewer", "review.request"),
    ("reviewer", "coordinator", "review.result"),
    ("coordinator", "ui", "task.result"),
}


@dataclass
class RouteDecision:
    sender: str
    receiver: str
    message_type: str
    allowed: bool
    reason: str


@dataclass
class TransportRouter:
    allowed_routes: set[tuple[str, str, str]] = field(default_factory=lambda: set(ALLOWED_ROUTES))
    decisions: list[RouteDecision] = field(default_factory=list)

    def authorize(self, sender: str, receiver: str, message_type: str) -> RouteDecision:
        allowed = (sender, receiver, message_type) in self.allowed_routes
        decision = RouteDecision(
            sender=sender,
            receiver=receiver,
            message_type=message_type,
            allowed=allowed,
            reason="allowlisted" if allowed else "default_deny",
        )
        self.decisions.append(decision)
        if not allowed:
            raise RouteDenied(f"route denied: {sender} -> {receiver} ({message_type})")
        return decision

    def route(self, message: dict[str, Any]) -> RouteDecision:
        return self.authorize(
            sender=str(message.get("sender")),
            receiver=str(message.get("receiver")),
            message_type=str(message.get("message_type")),
        )
