from __future__ import annotations

from uuid import uuid4

from connectors.base import ConnectorResult, require_receiver
from shared.state import utc_now


class UiConnector:
    identity = "ui"

    def handle(self, message: dict) -> ConnectorResult:
        require_receiver(message, self.identity)
        return ConnectorResult(
            self.identity,
            {
                "schema_version": "message.v1",
                "message_id": f"msg_{uuid4().hex}",
                "nonce": f"nonce_{uuid4().hex}",
                "timestamp": utc_now(),
                "idempotency_key": f"idem_{message['task_id']}_ui_ack",
                "sender": "ui",
                "receiver": message["sender"],
                "message_type": "task.received",
                "task_id": message["task_id"],
                "payload": {"status": "displayed"},
                "in_reply_to": message["message_id"],
            },
        )
