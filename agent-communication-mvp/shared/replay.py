from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from shared.errors import ReplayRejected


def parse_timestamp(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


@dataclass
class ReplayGuard:
    max_skew_seconds: int = 300
    message_ids: set[str] = field(default_factory=set)
    nonces: set[str] = field(default_factory=set)
    idempotency_keys: set[str] = field(default_factory=set)

    def check(self, message: dict) -> None:
        message_id = str(message.get("message_id", ""))
        nonce = str(message.get("nonce", ""))
        idempotency_key = str(message.get("idempotency_key", ""))
        timestamp = str(message.get("timestamp", ""))
        if not message_id or not nonce or not idempotency_key or not timestamp:
            raise ReplayRejected("message_id, nonce, timestamp, and idempotency_key are required")

        created_at = parse_timestamp(timestamp)
        now = datetime.now(UTC)
        if abs(now - created_at) > timedelta(seconds=self.max_skew_seconds):
            raise ReplayRejected("timestamp outside allowed replay window")
        if message_id in self.message_ids:
            raise ReplayRejected("message_id replayed")
        if nonce in self.nonces:
            raise ReplayRejected("nonce replayed")
        if idempotency_key in self.idempotency_keys:
            raise ReplayRejected("idempotency_key replayed")

        self.message_ids.add(message_id)
        self.nonces.add(nonce)
        self.idempotency_keys.add(idempotency_key)
