from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from uuid import uuid4

from router.app.router import RouteDecision
from shared.errors import ReplayRejected, RouteDenied
from shared.replay import parse_timestamp
from shared.state import TASK_STATES, TaskRecord, utc_now


AGENT_REGISTRY = [
    {"identity": "coordinator", "name": "Coordinator Agent", "stage": "intake_finalization", "tools": ["control_plane", "notifications", "future_protocol_adapter"]},
    {"identity": "analytics", "name": "Analytics Agent", "stage": "analysis", "tools": ["synthetic_data_generator", "metadata_builder"]},
    {"identity": "reviewer", "name": "Reviewer Agent", "stage": "review", "tools": ["review_checklist"]},
]

INTERACTION_STATUSES = (
    "sent",
    "routed",
    "delivered",
    "received",
    "processing",
    "responded",
    "failed",
    "rejected",
)

INTERACTION_TRANSITIONS = {
    "sent": {"routed", "failed", "rejected"},
    "routed": {"delivered", "failed", "rejected"},
    "delivered": {"received", "failed", "rejected"},
    "received": {"processing", "failed", "rejected"},
    "processing": {"responded", "failed", "rejected"},
    "responded": set(),
    "failed": set(),
    "rejected": set(),
}

MAX_STORED_PAYLOAD_CHARS = 4000
SECRET_KEYS = ("secret", "token", "password", "api_key", "apikey", "authorization")


class ControlPlane:
    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()
        self.seed_registry()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS agents (
                identity TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                stage TEXT NOT NULL,
                tools_json TEXT NOT NULL,
                present INTEGER NOT NULL DEFAULT 0,
                last_seen TEXT
            );
            CREATE TABLE IF NOT EXISTS connection_requests (
                request_id TEXT PRIMARY KEY,
                requester TEXT NOT NULL,
                target TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                decided_at TEXT
            );
            CREATE TABLE IF NOT EXISTS replay_records (
                message_id TEXT PRIMARY KEY,
                nonce TEXT NOT NULL UNIQUE,
                idempotency_key TEXT NOT NULL UNIQUE,
                timestamp TEXT NOT NULL,
                recorded_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS route_audit (
                audit_id TEXT PRIMARY KEY,
                task_id TEXT,
                sender TEXT NOT NULL,
                receiver TEXT NOT NULL,
                message_type TEXT NOT NULL,
                allowed INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS interactions (
                interaction_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                trace_id TEXT NOT NULL,
                message_id TEXT NOT NULL,
                in_reply_to TEXT,
                sender TEXT NOT NULL,
                receiver TEXT NOT NULL,
                message_type TEXT NOT NULL,
                request_summary TEXT NOT NULL,
                response_summary TEXT,
                delivery_status TEXT NOT NULL,
                sent_at TEXT NOT NULL,
                routed_at TEXT,
                received_at TEXT,
                responded_at TEXT,
                latency_ms INTEGER,
                artifact_references_json TEXT NOT NULL,
                error TEXT,
                request_json TEXT NOT NULL,
                response_json TEXT,
                status_history_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                state TEXT NOT NULL,
                question TEXT NOT NULL,
                pipeline_json TEXT NOT NULL,
                artifact_json TEXT,
                review_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS notifications (
                notification_id TEXT PRIMARY KEY,
                task_id TEXT,
                event TEXT NOT NULL,
                data_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def _redact_payload(self, value: Any) -> Any:
        if isinstance(value, dict):
            redacted = {}
            for key, item in value.items():
                if any(secret in str(key).lower() for secret in SECRET_KEYS):
                    redacted[key] = "[REDACTED]"
                else:
                    redacted[key] = self._redact_payload(item)
            return redacted
        if isinstance(value, list):
            return [self._redact_payload(item) for item in value]
        return value

    def _safe_json(self, value: Any) -> str:
        text = json.dumps(self._redact_payload(value), sort_keys=True)
        if len(text) > MAX_STORED_PAYLOAD_CHARS:
            return text[:MAX_STORED_PAYLOAD_CHARS] + "...[truncated]"
        return text

    def _summarize_message(self, message: dict[str, Any]) -> str:
        payload = self._redact_payload(message.get("payload", {}))
        message_type = message.get("message_type", "message")
        if "question" in payload:
            return f"{message_type}: {payload['question']}"
        if "artifact" in payload:
            artifact = payload["artifact"]
            return f"{message_type}: artifact {artifact.get('artifact_id', 'unknown')} from {artifact.get('source', 'unknown')}"
        if "review" in payload:
            review = payload["review"]
            return f"{message_type}: review {review.get('status', 'unknown')}"
        return f"{message_type}: {self._safe_json(payload)}"

    def _artifact_references(self, message: dict[str, Any] | None) -> list[dict[str, Any]]:
        if not message:
            return []
        payload = message.get("payload", {})
        artifacts = []
        artifact = payload.get("artifact")
        if isinstance(artifact, dict):
            artifacts.append(
                {
                    "artifact_id": artifact.get("artifact_id"),
                    "artifact_type": artifact.get("artifact_type"),
                    "source": artifact.get("source"),
                    "record_count": artifact.get("record_count"),
                }
            )
        review = payload.get("review")
        if isinstance(review, dict) and isinstance(review.get("artifact"), dict):
            artifact = review["artifact"]
            artifacts.append(
                {
                    "artifact_id": artifact.get("artifact_id"),
                    "artifact_type": artifact.get("artifact_type"),
                    "source": artifact.get("source"),
                    "record_count": artifact.get("record_count"),
                }
            )
        return artifacts

    def seed_registry(self) -> None:
        for agent in AGENT_REGISTRY:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO agents(identity, name, stage, tools_json, present, last_seen)
                VALUES (?, ?, ?, ?, 0, NULL)
                """,
                (agent["identity"], agent["name"], agent["stage"], json.dumps(agent["tools"])),
            )
        self.conn.commit()

    def mark_present(self, identity: str) -> None:
        self.conn.execute("UPDATE agents SET present = 1, last_seen = ? WHERE identity = ?", (utc_now(), identity))
        self.conn.commit()

    def registry(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM agents ORDER BY identity").fetchall()
        return [
            {
                "identity": row["identity"],
                "name": row["name"],
                "stage": row["stage"],
                "tools": json.loads(row["tools_json"]),
                "present": bool(row["present"]),
                "last_seen": row["last_seen"],
            }
            for row in rows
        ]

    def request_connection(self, requester: str, target: str) -> str:
        row = self.conn.execute(
            """
            SELECT request_id FROM connection_requests
            WHERE requester = ? AND target = ? AND status = 'approved'
            ORDER BY rowid DESC LIMIT 1
            """,
            (requester, target),
        ).fetchone()
        if row is not None:
            return str(row["request_id"])
        request_id = f"conn_{uuid4().hex}"
        self.conn.execute(
            "INSERT INTO connection_requests VALUES (?, ?, ?, ?, ?, NULL)",
            (request_id, requester, target, "requested", utc_now()),
        )
        self.notify(None, "connection.requested", {"request_id": request_id, "requester": requester, "target": target})
        self.conn.commit()
        return request_id

    def decide_connection(self, request_id: str, approved: bool) -> None:
        status = "approved" if approved else "denied"
        row = self.conn.execute("SELECT requester, target FROM connection_requests WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            raise ValueError(f"unknown connection request: {request_id}")
        cursor = self.conn.execute(
            "UPDATE connection_requests SET status = ?, decided_at = ? WHERE request_id = ?",
            (status, utc_now(), request_id),
        )
        if cursor.rowcount == 0:
            raise ValueError(f"unknown connection request: {request_id}")
        self.notify(None, f"connection.{status}", {"request_id": request_id, "requester": row["requester"], "target": row["target"]})
        self.conn.commit()

    def connection_requests(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM connection_requests ORDER BY rowid").fetchall()
        return [
            {
                "request_id": row["request_id"],
                "requester": row["requester"],
                "target": row["target"],
                "status": row["status"],
                "created_at": row["created_at"],
                "decided_at": row["decided_at"],
                "identity_status": "SIMULATED LOCAL EVENT",
                "source_environment": "local synthetic demo",
            }
            for row in rows
        ]

    def approved_connection_exists(self, requester: str, target: str) -> bool:
        row = self.conn.execute(
            """
            SELECT 1 FROM connection_requests
            WHERE requester = ? AND target = ? AND status = 'approved'
            LIMIT 1
            """,
            (requester, target),
        ).fetchone()
        return row is not None

    def require_approved_connection(self, requester: str, target: str) -> None:
        if not self.approved_connection_exists(requester, target):
            raise RouteDenied(f"connection not approved: {requester} -> {target}")

    def check_and_record_replay(self, message: dict[str, Any], max_skew_seconds: int) -> None:
        from datetime import UTC, datetime, timedelta

        message_id = str(message.get("message_id", ""))
        nonce = str(message.get("nonce", ""))
        idempotency_key = str(message.get("idempotency_key", ""))
        timestamp = str(message.get("timestamp", ""))
        if not message_id or not nonce or not idempotency_key or not timestamp:
            raise ReplayRejected("message_id, nonce, timestamp, and idempotency_key are required")

        created_at = parse_timestamp(timestamp)
        if abs(datetime.now(UTC) - created_at) > timedelta(seconds=max_skew_seconds):
            raise ReplayRejected("timestamp outside allowed replay window")

        try:
            self.conn.execute(
                """
                INSERT INTO replay_records(message_id, nonce, idempotency_key, timestamp, recorded_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (message_id, nonce, idempotency_key, timestamp, utc_now()),
            )
            self.conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ReplayRejected("message_id, nonce, or idempotency_key replayed") from exc

    def record_route_decision(self, task_id: str | None, decision: RouteDecision) -> None:
        self.conn.execute(
            """
            INSERT INTO route_audit VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"route_{uuid4().hex}",
                task_id,
                decision.sender,
                decision.receiver,
                decision.message_type,
                1 if decision.allowed else 0,
                decision.reason,
                utc_now(),
            ),
        )
        self.conn.commit()
        if not decision.allowed:
            self.notify(
                task_id,
                "route.denied",
                {
                    "sender": decision.sender,
                    "receiver": decision.receiver,
                    "message_type": decision.message_type,
                    "reason": decision.reason,
                    "identity_status": "SIMULATED LOCAL EVENT",
                },
            )

    def route_audit(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM route_audit ORDER BY rowid").fetchall()
        return [
            {
                "audit_id": row["audit_id"],
                "task_id": row["task_id"],
                "sender": row["sender"],
                "receiver": row["receiver"],
                "message_type": row["message_type"],
                "allowed": bool(row["allowed"]),
                "reason": row["reason"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def create_interaction(self, message: dict[str, Any], trace_id: str, in_reply_to: str | None = None) -> str:
        interaction_id = f"interaction_{uuid4().hex}"
        now = utc_now()
        status_entry = {"status": "sent", "at": now}
        self.conn.execute(
            """
            INSERT INTO interactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, NULL, NULL, NULL, ?, NULL, ?, NULL, ?)
            """,
            (
                interaction_id,
                message["task_id"],
                trace_id,
                message["message_id"],
                in_reply_to or message.get("in_reply_to"),
                message["sender"],
                message["receiver"],
                message["message_type"],
                self._summarize_message(message),
                "sent",
                now,
                json.dumps(self._artifact_references(message)),
                self._safe_json(message),
                json.dumps([status_entry]),
            ),
        )
        self.conn.commit()
        self.notify(
            message["task_id"],
            "interaction.status_changed",
            {
                "interaction_id": interaction_id,
                "status": "sent",
                "sender": message["sender"],
                "receiver": message["receiver"],
                "message_type": message["message_type"],
                "request_summary": self._summarize_message(message),
                "response_summary": None,
                "error": None,
            },
        )
        return interaction_id

    def transition_interaction(
        self,
        interaction_id: str,
        status: str,
        response: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        row = self.conn.execute("SELECT * FROM interactions WHERE interaction_id = ?", (interaction_id,)).fetchone()
        if row is None:
            raise ValueError(f"unknown interaction: {interaction_id}")
        current = row["delivery_status"]
        if status not in INTERACTION_TRANSITIONS.get(current, set()):
            raise ValueError(f"cannot transition interaction {current} -> {status}")

        now = utc_now()
        history = json.loads(row["status_history_json"])
        history.append({"status": status, "at": now})
        updates = {
            "delivery_status": status,
            "status_history_json": json.dumps(history),
            "error": error,
        }
        if status == "routed":
            updates["routed_at"] = now
        if status == "received":
            updates["received_at"] = now
        if status == "responded":
            updates["responded_at"] = now
            if row["sent_at"]:
                sent = parse_timestamp(row["sent_at"])
                responded = parse_timestamp(now)
                updates["latency_ms"] = int((responded - sent).total_seconds() * 1000)
            if response is not None:
                response_with_correlation = dict(response)
                response_with_correlation["in_reply_to"] = row["message_id"]
                updates["response_summary"] = self._summarize_message(response_with_correlation)
                updates["response_json"] = self._safe_json(response_with_correlation)
                updates["artifact_references_json"] = json.dumps(self._artifact_references(response_with_correlation))

        assignments = ", ".join(f"{key} = ?" for key in updates)
        self.conn.execute(
            f"UPDATE interactions SET {assignments} WHERE interaction_id = ?",
            (*updates.values(), interaction_id),
        )
        self.conn.commit()
        self.notify(
            row["task_id"],
            "interaction.status_changed",
            {
                "interaction_id": interaction_id,
                "status": status,
                "sender": row["sender"],
                "receiver": row["receiver"],
                "message_type": row["message_type"],
                "request_summary": row["request_summary"],
                "response_summary": updates.get("response_summary"),
                "error": error,
            },
        )

    def interactions_for_task(self, task_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM interactions WHERE task_id = ? ORDER BY sent_at, rowid", (task_id,)).fetchall()
        return [self._interaction_to_dict(row) for row in rows]

    def interaction(self, interaction_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM interactions WHERE interaction_id = ?", (interaction_id,)).fetchone()
        return self._interaction_to_dict(row) if row is not None else None

    def conversation_trace(self, task_id: str) -> list[dict[str, Any]]:
        return self.interactions_for_task(task_id)

    def _interaction_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "interaction_id": row["interaction_id"],
            "task_id": row["task_id"],
            "trace_id": row["trace_id"],
            "message_id": row["message_id"],
            "in_reply_to": row["in_reply_to"],
            "sender": row["sender"],
            "receiver": row["receiver"],
            "message_type": row["message_type"],
            "request_summary": row["request_summary"],
            "response_summary": row["response_summary"],
            "delivery_status": row["delivery_status"],
            "sent_at": row["sent_at"],
            "routed_at": row["routed_at"],
            "received_at": row["received_at"],
            "responded_at": row["responded_at"],
            "latency_ms": row["latency_ms"],
            "artifact_references": json.loads(row["artifact_references_json"]),
            "error": row["error"],
            "request": json.loads(row["request_json"]),
            "response": json.loads(row["response_json"]) if row["response_json"] else None,
            "status_history": json.loads(row["status_history_json"]),
        }

    def create_task(self, question: str) -> TaskRecord:
        task = TaskRecord(question=question)
        self._save_task(task)
        self.notify(task.task_id, "task.created", {"state": task.state})
        return task

    def _save_task(self, task: TaskRecord) -> None:
        if task.state not in TASK_STATES:
            raise ValueError(f"unknown task state: {task.state}")
        self.conn.execute(
            """
            INSERT OR REPLACE INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task.task_id,
                task.state,
                task.question,
                json.dumps(task.pipeline),
                json.dumps(task.artifact) if task.artifact is not None else None,
                json.dumps(task.review) if task.review is not None else None,
                task.created_at,
                task.updated_at,
            ),
        )
        self.conn.commit()

    def save_task(self, task: TaskRecord) -> None:
        self._save_task(task)
        self.notify(task.task_id, "task.state_changed", {"state": task.state, "pipeline": task.pipeline})

    def notify(self, task_id: str | None, event: str, data: dict[str, Any]) -> str:
        notification_id = f"note_{uuid4().hex}"
        self.conn.execute(
            "INSERT INTO notifications VALUES (?, ?, ?, ?, ?)",
            (notification_id, task_id, event, json.dumps(data), utc_now()),
        )
        self.conn.commit()
        return notification_id

    def notification(self, notification_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM notifications WHERE notification_id = ?", (notification_id,)).fetchone()
        if row is None:
            return None
        return {
            "notification_id": row["notification_id"],
            "task_id": row["task_id"],
            "event": row["event"],
            "data": json.loads(row["data_json"]),
            "created_at": row["created_at"],
        }

    def notifications_since(self, after_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM notifications ORDER BY rowid"
        rows = self.conn.execute(query).fetchall()
        notes = [
            {
                "notification_id": row["notification_id"],
                "task_id": row["task_id"],
                "event": row["event"],
                "data": json.loads(row["data_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
        if after_id is None:
            return notes
        for index, note in enumerate(notes):
            if note["notification_id"] == after_id:
                return notes[index + 1 :]
        return notes

    def task_to_dict(self, task: TaskRecord) -> dict[str, Any]:
        return {
            "task_id": task.task_id,
            "state": task.state,
            "question": task.question,
            "pipeline": task.pipeline,
            "artifact": task.artifact,
            "review": task.review,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
        }
