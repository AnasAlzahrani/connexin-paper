from __future__ import annotations

from math import isfinite
from uuid import uuid4

from shared.state import utc_now


class ReviewerAgent:
    identity = "reviewer"
    name = "Reviewer Agent"
    responsibilities = ("artifact review", "approval gate")
    tools = ("review_checklist",)

    def review(self, task_id: str, artifact: dict) -> dict:
        candidate = artifact if isinstance(artifact, dict) else {}
        artifact_id = candidate.get("artifact_id")
        record_count = candidate.get("record_count")
        metrics = candidate.get("metrics")
        metrics_valid = isinstance(metrics, dict)
        if metrics_valid:
            values = [metrics.get(key) for key in ("min", "average", "max")]
            try:
                metrics_valid = (all(type(value) in (int, float) and isfinite(value) for value in values)
                                 and values[0] <= values[1] <= values[2])
            except OverflowError:
                metrics_valid = False
        # These are metadata/shape checks, not independent recalculation of the
        # original data. Every advertised check must pass before approval.
        checks = {
            "synthetic_only": candidate.get("source") == "synthetic",
            "metadata_present": isinstance(artifact_id, str) and bool(artifact_id.strip()),
            "record_count_present": type(record_count) is int and record_count > 0,
            "metrics_well_formed": metrics_valid,
        }
        review = {
            "status": "approved" if all(checks.values()) else "rejected",
            "reviewer": self.identity,
            "checks": checks,
            "artifact": artifact,
            "reviewed_at": utc_now(),
        }
        return {
            "schema_version": "message.v1",
            "message_id": f"msg_{uuid4().hex}",
            "nonce": f"nonce_{uuid4().hex}",
            "timestamp": utc_now(),
            "idempotency_key": f"idem_{task_id}_coordinator",
            "sender": "reviewer",
            "receiver": "coordinator",
            "message_type": "review.result",
            "task_id": task_id,
            "payload": {"review": review},
        }
