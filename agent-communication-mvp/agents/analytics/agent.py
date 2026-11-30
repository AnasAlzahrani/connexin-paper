from __future__ import annotations

from statistics import mean
from uuid import uuid4

from shared.state import utc_now


class AnalyticsAgent:
    identity = "analytics"
    name = "Analytics Agent"
    responsibilities = ("synthetic analytics", "artifact metadata")
    tools = ("synthetic_data_generator", "metadata_builder")

    def analyze(self, task_id: str, question: str) -> dict:
        values = [12, 19, 17, 23, 29, 31, 37]
        artifact = {
            "artifact_id": f"artifact_{uuid4().hex}",
            "artifact_type": "synthetic_weekly_summary",
            "source": "synthetic",
            "record_count": len(values),
            "metrics": {
                "min": min(values),
                "max": max(values),
                "average": round(mean(values), 2),
                "trend": "increasing",
            },
            "question": question,
            "created_at": utc_now(),
        }
        return {
            "schema_version": "message.v1",
            "message_id": f"msg_{uuid4().hex}",
            "nonce": f"nonce_{uuid4().hex}",
            "timestamp": utc_now(),
            "idempotency_key": f"idem_{task_id}_review",
            "sender": "analytics",
            "receiver": "reviewer",
            "message_type": "review.request",
            "task_id": task_id,
            "payload": {"artifact": artifact},
        }
