from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any
from uuid import uuid4

from agentcom_peer.time import utc_now


class Driver(ABC):
    @abstractmethod
    def handle_message(self, message: dict[str, Any]) -> dict[str, Any]:
        """Return an A2A-compatible response payload for an approved routed message."""


class ReferenceDriver(Driver):
    """Safe in-process driver for conformance tests only."""

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any]:
        return {
            "message_id": f"msg_{uuid4().hex}",
            "in_reply_to": message["message_id"],
            "correlation_id": message["correlation_id"],
            "trace_id": message["trace_id"],
            "sender_peer_id": message["receiver_peer_id"],
            "receiver_peer_id": message["sender_peer_id"],
            "skill_id": message["skill_id"],
            "timestamp": utc_now(),
            "payload": {
                "status": "ok",
                "driver": "reference",
                "received": message.get("payload", {}),
            },
        }


def build_driver(driver_type: str) -> Driver:
    if driver_type == "reference":
        return ReferenceDriver()
    raise ValueError(f"unsupported driver type: {driver_type}")
