from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from uuid import uuid4

from agentcom_peer.constants import MESSAGE_LIFECYCLE, PAIRING_STATES
from agentcom_peer.errors import ReplayedMessage, UnapprovedConnection
from agentcom_peer.time import parse_timestamp, utc_now


SECRET_KEYS = ("authorization", "bearer", "secret", "token", "password", "api_key", "apikey", "credential")


class PeerStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS connections (
                request_id TEXT PRIMARY KEY,
                local_peer_id TEXT NOT NULL,
                remote_peer_id TEXT NOT NULL,
                remote_url TEXT NOT NULL,
                direction TEXT NOT NULL,
                state TEXT NOT NULL,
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
            CREATE TABLE IF NOT EXISTS messages (
                message_id TEXT PRIMARY KEY,
                correlation_id TEXT NOT NULL,
                trace_id TEXT NOT NULL,
                sender_peer_id TEXT NOT NULL,
                receiver_peer_id TEXT NOT NULL,
                skill_id TEXT NOT NULL,
                lifecycle_state TEXT NOT NULL,
                ack_id TEXT,
                in_reply_to TEXT,
                request_json TEXT NOT NULL,
                response_json TEXT,
                status_history_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                error_code TEXT,
                error_message TEXT
            );
            CREATE TABLE IF NOT EXISTS audit (
                audit_id TEXT PRIMARY KEY,
                event TEXT NOT NULL,
                peer_id TEXT NOT NULL,
                remote_peer_id TEXT,
                correlation_id TEXT,
                trace_id TEXT,
                message_id TEXT,
                redacted_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tasks (
                task_id TEXT PRIMARY KEY,
                context_id TEXT NOT NULL,
                state TEXT NOT NULL,
                task_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def redact(self, value: Any) -> Any:
        if isinstance(value, dict):
            redacted = {}
            for key, item in value.items():
                if any(secret in str(key).lower() for secret in SECRET_KEYS):
                    redacted[key] = "[REDACTED]"
                else:
                    redacted[key] = self.redact(item)
            return redacted
        if isinstance(value, list):
            return [self.redact(item) for item in value]
        return value

    def audit(
        self,
        event: str,
        peer_id: str,
        details: dict[str, Any],
        remote_peer_id: str | None = None,
        correlation_id: str | None = None,
        trace_id: str | None = None,
        message_id: str | None = None,
    ) -> str:
        audit_id = f"audit_{uuid4().hex}"
        self.conn.execute(
            "INSERT INTO audit VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                audit_id,
                event,
                peer_id,
                remote_peer_id,
                correlation_id,
                trace_id,
                message_id,
                json.dumps(self.redact(details), sort_keys=True),
                utc_now(),
            ),
        )
        self.conn.commit()
        return audit_id

    def audit_records(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM audit ORDER BY rowid").fetchall()
        return [
            {
                "audit_id": row["audit_id"],
                "event": row["event"],
                "peer_id": row["peer_id"],
                "remote_peer_id": row["remote_peer_id"],
                "correlation_id": row["correlation_id"],
                "trace_id": row["trace_id"],
                "message_id": row["message_id"],
                "details": json.loads(row["redacted_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def request_connection(
        self,
        local_peer_id: str,
        remote_peer_id: str,
        remote_url: str,
        direction: str,
        request_id: str | None = None,
    ) -> str:
        existing = self.conn.execute(
            """
            SELECT request_id FROM connections
            WHERE local_peer_id = ? AND remote_peer_id = ? AND direction = ? AND state IN ('requested', 'approved')
            ORDER BY rowid DESC LIMIT 1
            """,
            (local_peer_id, remote_peer_id, direction),
        ).fetchone()
        if existing:
            return str(existing["request_id"])
        new_request_id = request_id or f"conn_{uuid4().hex}"
        self.conn.execute(
            "INSERT INTO connections VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
            (new_request_id, local_peer_id, remote_peer_id, remote_url, direction, "requested", utc_now()),
        )
        self.conn.commit()
        self.audit(
            "pairing.requested",
            local_peer_id,
            {"request_id": new_request_id, "state": "requested", "direction": direction, "remote_url": remote_url},
            remote_peer_id=remote_peer_id,
        )
        return new_request_id

    def decide_connection(self, request_id: str, approve: bool) -> None:
        state = "approved" if approve else "rejected"
        if state not in PAIRING_STATES:
            raise ValueError(f"invalid pairing state: {state}")
        row = self.conn.execute("SELECT * FROM connections WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            raise ValueError(f"unknown connection request: {request_id}")
        self.conn.execute("UPDATE connections SET state = ?, decided_at = ? WHERE request_id = ?", (state, utc_now(), request_id))
        self.conn.commit()
        self.audit(
            f"pairing.{state}",
            row["local_peer_id"],
            {"request_id": request_id, "state": state, "direction": row["direction"]},
            remote_peer_id=row["remote_peer_id"],
        )

    def connection(self, request_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM connections WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            return None
        return {
            "request_id": row["request_id"],
            "local_peer_id": row["local_peer_id"],
            "remote_peer_id": row["remote_peer_id"],
            "remote_url": row["remote_url"],
            "direction": row["direction"],
            "state": row["state"],
            "created_at": row["created_at"],
            "decided_at": row["decided_at"],
        }

    def ensure_approved_connection(
        self,
        local_peer_id: str,
        remote_peer_id: str,
        remote_url: str,
        direction: str,
        request_id: str | None = None,
    ) -> str:
        row = self.conn.execute(
            """
            SELECT * FROM connections
            WHERE local_peer_id = ? AND remote_peer_id = ? AND state IN ('requested', 'approved')
            ORDER BY rowid DESC LIMIT 1
            """,
            (local_peer_id, remote_peer_id),
        ).fetchone()
        decided_at = utc_now()
        if row is not None:
            self.conn.execute(
                "UPDATE connections SET state = 'approved', remote_url = ?, decided_at = ? WHERE request_id = ?",
                (remote_url, decided_at, row["request_id"]),
            )
            approved_request_id = str(row["request_id"])
        else:
            approved_request_id = request_id or f"conn_{uuid4().hex}"
            self.conn.execute(
                "INSERT INTO connections VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (approved_request_id, local_peer_id, remote_peer_id, remote_url, direction, "approved", utc_now(), decided_at),
            )
        self.conn.commit()
        self.audit(
            "pairing.approved",
            local_peer_id,
            {"request_id": approved_request_id, "state": "approved", "direction": direction},
            remote_peer_id=remote_peer_id,
        )
        return approved_request_id

    def disconnect_connection(self, local_peer_id: str, remote_peer_id: str) -> dict[str, Any]:
        rows = self.conn.execute(
            """
            SELECT * FROM connections
            WHERE local_peer_id = ? AND remote_peer_id = ? AND state IN ('requested', 'approved')
            ORDER BY rowid
            """,
            (local_peer_id, remote_peer_id),
        ).fetchall()
        if not rows:
            return {"remote_peer_id": remote_peer_id, "state": "disconnected", "changed": 0}
        decided_at = utc_now()
        request_ids = [str(row["request_id"]) for row in rows]
        self.conn.executemany(
            "UPDATE connections SET state = 'disconnected', decided_at = ? WHERE request_id = ?",
            [(decided_at, request_id) for request_id in request_ids],
        )
        self.conn.commit()
        self.audit(
            "pairing.disconnected",
            local_peer_id,
            {"request_ids": request_ids, "state": "disconnected"},
            remote_peer_id=remote_peer_id,
        )
        return {"remote_peer_id": remote_peer_id, "state": "disconnected", "changed": len(request_ids)}

    def approved_connection_exists(self, local_peer_id: str, remote_peer_id: str) -> bool:
        row = self.conn.execute(
            """
            SELECT 1 FROM connections
            WHERE local_peer_id = ? AND remote_peer_id = ? AND state = 'approved'
            LIMIT 1
            """,
            (local_peer_id, remote_peer_id),
        ).fetchone()
        return row is not None

    def require_approved_connection(self, local_peer_id: str, remote_peer_id: str) -> None:
        if not self.approved_connection_exists(local_peer_id, remote_peer_id):
            raise UnapprovedConnection(f"connection is not approved: {remote_peer_id} -> {local_peer_id}")

    def connections(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM connections ORDER BY rowid").fetchall()
        return [
            {
                "request_id": row["request_id"],
                "local_peer_id": row["local_peer_id"],
                "remote_peer_id": row["remote_peer_id"],
                "remote_url": row["remote_url"],
                "direction": row["direction"],
                "state": row["state"],
                "operator_status": "WAITING FOR APPROVAL" if row["state"] == "requested" else row["state"].upper(),
                "created_at": row["created_at"],
                "decided_at": row["decided_at"],
            }
            for row in rows
        ]

    def check_and_record_replay(self, message: dict[str, Any], max_skew_seconds: int = 300) -> None:
        from datetime import UTC, datetime, timedelta

        message_id = str(message.get("message_id", ""))
        nonce = str(message.get("nonce", ""))
        idempotency_key = str(message.get("idempotency_key", ""))
        timestamp = str(message.get("timestamp", ""))
        if not message_id or not nonce or not idempotency_key or not timestamp:
            raise ReplayedMessage("message_id, nonce, idempotency_key, and timestamp are required for replay protection")
        created_at = parse_timestamp(timestamp)
        if abs(datetime.now(UTC) - created_at) > timedelta(seconds=max_skew_seconds):
            raise ReplayedMessage("timestamp outside allowed replay window")
        try:
            self.conn.execute(
                "INSERT INTO replay_records VALUES (?, ?, ?, ?, ?)",
                (message_id, nonce, idempotency_key, timestamp, utc_now()),
            )
            self.conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ReplayedMessage("message_id, nonce, or idempotency_key replayed") from exc

    def create_message(self, message: dict[str, Any], lifecycle_state: str = "sent") -> None:
        if lifecycle_state not in MESSAGE_LIFECYCLE:
            raise ValueError(f"invalid lifecycle state: {lifecycle_state}")
        now = utc_now()
        history = [{"state": lifecycle_state, "at": now}]
        self.conn.execute(
            "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, ?, ?, ?, NULL, NULL)",
            (
                message["message_id"],
                message["correlation_id"],
                message["trace_id"],
                message["sender_peer_id"],
                message["receiver_peer_id"],
                message["skill_id"],
                lifecycle_state,
                message.get("in_reply_to"),
                json.dumps(self.redact(message), sort_keys=True),
                json.dumps(history),
                now,
                now,
            ),
        )
        self.conn.commit()

    def transition_message(
        self,
        message_id: str,
        lifecycle_state: str,
        response: dict[str, Any] | None = None,
        ack_id: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        if lifecycle_state not in MESSAGE_LIFECYCLE:
            raise ValueError(f"invalid lifecycle state: {lifecycle_state}")
        row = self.conn.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,)).fetchone()
        if row is None:
            raise ValueError(f"unknown message: {message_id}")
        history = json.loads(row["status_history_json"])
        history.append({"state": lifecycle_state, "at": utc_now()})
        updates = {
            "lifecycle_state": lifecycle_state,
            "status_history_json": json.dumps(history),
            "updated_at": utc_now(),
            "ack_id": ack_id or row["ack_id"],
            "error_code": error_code,
            "error_message": error_message,
        }
        if response is not None:
            updates["response_json"] = json.dumps(self.redact(response), sort_keys=True)
        assignments = ", ".join(f"{key} = ?" for key in updates)
        self.conn.execute(f"UPDATE messages SET {assignments} WHERE message_id = ?", (*updates.values(), message_id))
        self.conn.commit()

    def save_task(self, task: dict[str, Any]) -> None:
        task_id = str(task["id"])
        context_id = str(task.get("contextId", ""))
        state = str(task.get("status", {}).get("state", "TASK_STATE_COMPLETED"))
        now = utc_now()
        existing = self.conn.execute("SELECT created_at FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        created_at = existing["created_at"] if existing else now
        self.conn.execute(
            """
            INSERT OR REPLACE INTO tasks(task_id, context_id, state, task_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (task_id, context_id, state, json.dumps(self.redact(task), sort_keys=True), created_at, now),
        )
        self.conn.commit()

    def task(self, task_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT task_json FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return json.loads(row["task_json"]) if row else None

    def tasks_for_context(self, context_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT task_json FROM tasks WHERE context_id = ? ORDER BY rowid", (context_id,)).fetchall()
        return [json.loads(row["task_json"]) for row in rows]

    def messages(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM messages ORDER BY rowid").fetchall()
        return [
            {
                "message_id": row["message_id"],
                "correlation_id": row["correlation_id"],
                "trace_id": row["trace_id"],
                "sender_peer_id": row["sender_peer_id"],
                "receiver_peer_id": row["receiver_peer_id"],
                "skill_id": row["skill_id"],
                "lifecycle_state": row["lifecycle_state"],
                "ack_id": row["ack_id"],
                "in_reply_to": row["in_reply_to"],
                "request": json.loads(row["request_json"]),
                "response": json.loads(row["response_json"]) if row["response_json"] else None,
                "status_history": json.loads(row["status_history_json"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "error_code": row["error_code"],
                "error_message": row["error_message"],
            }
            for row in rows
        ]
