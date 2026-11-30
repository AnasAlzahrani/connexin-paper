from __future__ import annotations

from uuid import uuid4

from shared.state import utc_now


class CoordinatorAgent:
    identity = "coordinator"
    name = "Coordinator Agent"
    responsibilities = ("task intake", "pipeline coordination", "final response")
    tools = ("control_plane", "notifications", "future_protocol_adapter")

    def task_ack(self, task_id: str, question: str) -> dict:
        return {
            "schema_version": "message.v1",
            "message_id": f"msg_{uuid4().hex}",
            "nonce": f"nonce_{uuid4().hex}",
            "timestamp": utc_now(),
            "idempotency_key": f"idem_{task_id}_coordinator_ack",
            "sender": "coordinator",
            "receiver": "ui",
            "message_type": "task.ack",
            "task_id": task_id,
            "payload": {"acknowledgement": "Coordinator received the task", "question": question},
        }

    def analytics_request(self, task_id: str, question: str) -> dict:
        return {
            "schema_version": "message.v1",
            "message_id": f"msg_{uuid4().hex}",
            "nonce": f"nonce_{uuid4().hex}",
            "timestamp": utc_now(),
            "idempotency_key": f"idem_{task_id}_analytics",
            "sender": "coordinator",
            "receiver": "analytics",
            "message_type": "analytics.request",
            "task_id": task_id,
            "payload": {"question": question},
        }

    def final_response(self, task_id: str, review: dict) -> dict:
        return {
            "schema_version": "message.v1",
            "message_id": f"msg_{uuid4().hex}",
            "nonce": f"nonce_{uuid4().hex}",
            "timestamp": utc_now(),
            "idempotency_key": f"idem_{task_id}_ui_result",
            "sender": "coordinator",
            "receiver": "ui",
            "message_type": "task.result",
            "task_id": task_id,
            "payload": {"review": review},
        }
