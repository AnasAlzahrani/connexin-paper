import json
import os
import time
from collections import OrderedDict
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse

app = FastAPI()

LEDGER_PATH = Path("logs/message_ledger.jsonl")
POLICY_PATH = Path("policies/agent_capabilities.json")

messages: dict[str, dict[str, Any]] = {}
ledger_events: list[dict[str, Any]] = []
policy_agents: dict[str, dict[str, Any]] = {}

# --- Hardening (experiment variant) -------------------------------------
# Identity comes from a per-agent bearer token, never from the request body.
# AGENT_TOKENS is a JSON object {"agent_name": "token", ...} given only to the bus.
TOKEN_TO_AGENT: dict[str, str] = {
    token: name for name, token in json.loads(os.environ.get("AGENT_TOKENS", "{}")).items()
}
OPERATOR_AGENTS = {"gateway"}          # only these may read /ledger and /metrics
REPLAY_WINDOW_S = 30.0
SEEN_NONCES: "OrderedDict[str, float]" = OrderedDict()
MAX_NONCES = 100_000


def authenticate(authorization: str | None) -> str | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    return TOKEN_TO_AGENT.get(authorization[len("Bearer "):].strip())


def check_replay(nonce: str | None, timestamp: str | None) -> str | None:
    if not nonce or not timestamp:
        return "missing_nonce_or_timestamp"
    try:
        ts = float(timestamp)
    except ValueError:
        return "bad_timestamp"
    now = time.time()
    if abs(now - ts) > REPLAY_WINDOW_S:
        return "stale_timestamp"
    while SEEN_NONCES and next(iter(SEEN_NONCES.values())) < now - REPLAY_WINDOW_S:
        SEEN_NONCES.popitem(last=False)
    if nonce in SEEN_NONCES:
        return "replayed_nonce"
    SEEN_NONCES[nonce] = now
    if len(SEEN_NONCES) > MAX_NONCES:
        SEEN_NONCES.popitem(last=False)
    return None


class PublishRequest(BaseModel):
    trace_id: str
    task_id: str
    sender: str
    receiver: str
    message_type: str
    payload: dict[str, Any] = Field(default_factory=dict)


class AckRequest(BaseModel):
    trace_id: str
    task_id: str
    agent: str
    message_id: str


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def append_ledger_event(event: dict[str, Any]) -> None:
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    LEDGER_PATH.touch(exist_ok=True)
    ledger_events.append(event)
    with LEDGER_PATH.open("a", encoding="utf-8") as ledger_file:
        ledger_file.write(json.dumps(event) + "\n")


def load_policy() -> None:
    global policy_agents

    registry = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    agents = registry.get("agents", [])
    policy_agents = {
        agent["name"]: agent
        for agent in agents
        if isinstance(agent, dict) and isinstance(agent.get("name"), str)
    }


def build_ledger_event(
    *,
    trace_id: str,
    task_id: str,
    sender: str,
    receiver: str,
    message_type: str,
    status: str,
    sent_at: str,
    received_at: str | None = None,
    policy_checked_at: str | None = None,
    policy_decision_ms: float | None = None,
    ack_at: str | None = None,
    duration_ms: float | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    return {
        "event_id": str(uuid4()),
        "trace_id": trace_id,
        "task_id": task_id,
        "sender": sender,
        "receiver": receiver,
        "message_type": message_type,
        "status": status,
        "received_at": received_at,
        "policy_checked_at": policy_checked_at,
        "policy_decision_ms": policy_decision_ms,
        "sent_at": sent_at,
        "ack_at": ack_at,
        "duration_ms": duration_ms,
        "reason": reason,
    }


def validate_publish_policy(request: PublishRequest) -> str | None:
    sender_policy = policy_agents.get(request.sender)
    if sender_policy is None:
        return "unknown_sender"

    if request.receiver not in policy_agents:
        return "unknown_receiver"

    if request.receiver not in sender_policy.get("allowed_receivers", []):
        return "route_not_allowed"

    if request.message_type not in sender_policy.get("allowed_message_types", []):
        return "message_type_not_allowed"

    return None


def route_key(event: dict[str, Any]) -> str:
    return f"{event.get('sender')}->{event.get('receiver')}"


def percentile(values: list[float], percentile_value: int) -> float | None:
    if not values:
        return None
    sorted_values = sorted(values)
    index = round((percentile_value / 100) * (len(sorted_values) - 1))
    return sorted_values[index]


def latency_summary(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {
            "count": 0,
            "avg": None,
            "min": None,
            "max": None,
            "p50": None,
            "p95": None,
        }

    return {
        "count": len(values),
        "avg": round(sum(values) / len(values), 3),
        "min": min(values),
        "max": max(values),
        "p50": median(values),
        "p95": percentile(values, 95),
    }


@app.on_event("startup")
def initialize_ledger_file():
    LEDGER_PATH.parent.mkdir(parents=True, exist_ok=True)
    LEDGER_PATH.touch(exist_ok=True)
    ledger_events.clear()
    with LEDGER_PATH.open("r", encoding="utf-8") as ledger_file:
        for line in ledger_file:
            line = line.strip()
            if not line:
                continue
            try:
                ledger_events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    load_policy()


@app.get("/health")
def health():
    return {"service": "message_bus", "status": "online"}


@app.post("/publish")
def publish_message(
    request: PublishRequest,
    authorization: str | None = Header(default=None),
    x_nonce: str | None = Header(default=None),
    x_timestamp: str | None = Header(default=None),
):
    publish_started = perf_counter()
    received_at = utc_now_iso()

    policy_started = perf_counter()
    identity = authenticate(authorization)
    if identity is None:
        deny_reason = "unauthenticated"
    elif identity != request.sender:
        deny_reason = "sender_identity_mismatch"
    else:
        deny_reason = check_replay(x_nonce, x_timestamp) or validate_publish_policy(request)
    policy_checked_at = utc_now_iso()
    policy_decision_ms = round((perf_counter() - policy_started) * 1000, 3)

    if deny_reason is not None:
        sent_at = utc_now_iso()
        event = build_ledger_event(
            trace_id=request.trace_id,
            task_id=request.task_id,
            sender=request.sender,
            receiver=request.receiver,
            message_type=request.message_type,
            status="denied",
            sent_at=sent_at,
            received_at=received_at,
            policy_checked_at=policy_checked_at,
            policy_decision_ms=policy_decision_ms,
            duration_ms=round((perf_counter() - publish_started) * 1000, 3),
            reason=deny_reason,
        )
        event["authenticated_as"] = identity
        append_ledger_event(event)
        return JSONResponse(
            status_code=403,
            content={
                "status": "denied",
                "reason": deny_reason,
                "sender": request.sender,
                "receiver": request.receiver,
            },
        )

    sent_at = utc_now_iso()
    message_id = str(uuid4())
    message = {
        "message_id": message_id,
        "trace_id": request.trace_id,
        "task_id": request.task_id,
        "sender": request.sender,
        "receiver": request.receiver,
        "message_type": request.message_type,
        "payload": request.payload,
        "sent_at": sent_at,
        "acked": False,
    }
    messages[message_id] = message

    event = build_ledger_event(
        trace_id=request.trace_id,
        task_id=request.task_id,
        sender=request.sender,
        receiver=request.receiver,
        message_type=request.message_type,
        status="delivered",
        sent_at=sent_at,
        received_at=received_at,
        policy_checked_at=policy_checked_at,
        policy_decision_ms=policy_decision_ms,
        duration_ms=round((perf_counter() - publish_started) * 1000, 3),
    )
    event["authenticated_as"] = identity
    append_ledger_event(event)

    return {
        "status": "delivered",
        "trace_id": request.trace_id,
        "task_id": request.task_id,
        "sender": request.sender,
        "receiver": request.receiver,
    }


@app.get("/messages/{agent_name}")
def get_messages(agent_name: str, authorization: str | None = Header(default=None)):
    identity = authenticate(authorization)
    if identity != agent_name:
        append_ledger_event(build_ledger_event(
            trace_id="mailbox-access", task_id="mailbox-access", sender=identity or "unauthenticated",
            receiver=agent_name, message_type="retrieve", status="denied", sent_at=utc_now_iso(),
            reason="mailbox_owner_mismatch"))
        raise HTTPException(status_code=403, detail={"status": "denied", "reason": "mailbox_owner_mismatch"})
    pending_messages = [
        message
        for message in messages.values()
        if message["receiver"] == agent_name and not message["acked"]
    ]
    return {"agent": agent_name, "messages": pending_messages}


@app.post("/ack")
def ack_message(request: AckRequest, authorization: str | None = Header(default=None)):
    identity = authenticate(authorization)
    if identity is None or identity != request.agent:
        append_ledger_event(build_ledger_event(
            trace_id=request.trace_id, task_id=request.task_id, sender=identity or "unauthenticated",
            receiver=request.agent, message_type="ack", status="denied", sent_at=utc_now_iso(),
            reason="ack_identity_mismatch"))
        raise HTTPException(status_code=403, detail={"status": "denied", "reason": "ack_identity_mismatch"})
    message = messages.get(request.message_id)
    if message is None:
        raise HTTPException(
            status_code=404,
            detail={"status": "not_found", "message_id": request.message_id},
        )
    if message["receiver"] != request.agent:
        raise HTTPException(
            status_code=403,
            detail={"status": "denied", "reason": "agent_mismatch"},
        )
    if request.trace_id != message["trace_id"] or request.task_id != message["task_id"]:
        raise HTTPException(
            status_code=400,
            detail={"status": "denied", "reason": "trace_or_task_mismatch"},
        )
    if message["acked"]:
        return {"status": "acked", "message_id": request.message_id}

    message["acked"] = True
    ack_at = utc_now_iso()
    sent_at = datetime.fromisoformat(message["sent_at"])
    ack_time = datetime.fromisoformat(ack_at)
    duration_ms = round((ack_time - sent_at).total_seconds() * 1000, 3)

    event = build_ledger_event(
        trace_id=message["trace_id"],
        task_id=message["task_id"],
        sender=message["sender"],
        receiver=message["receiver"],
        message_type=message["message_type"],
        status="acked",
        sent_at=message["sent_at"],
        ack_at=ack_at,
        duration_ms=duration_ms,
    )
    append_ledger_event(event)

    return {"status": "acked", "message_id": request.message_id}


@app.get("/ledger")
def get_ledger(authorization: str | None = Header(default=None)):
    if authenticate(authorization) not in OPERATOR_AGENTS:
        raise HTTPException(status_code=403, detail={"status": "denied", "reason": "operator_only"})
    return ledger_events


@app.get("/metrics")
def get_metrics(authorization: str | None = Header(default=None)):
    if authenticate(authorization) not in OPERATOR_AGENTS:
        raise HTTPException(status_code=403, detail={"status": "denied", "reason": "operator_only"})
    total_events = len(ledger_events)
    delivered_messages = sum(1 for event in ledger_events if event["status"] == "delivered")
    denied_messages = sum(1 for event in ledger_events if event["status"] == "denied")
    acked_messages = sum(1 for event in ledger_events if event["status"] == "acked")

    delivered_for_rate = delivered_messages + denied_messages
    delivery_success_rate = (
        delivered_messages / delivered_for_rate if delivered_for_rate else 0.0
    )
    denied_rate = denied_messages / delivered_for_rate if delivered_for_rate else 0.0

    ack_durations = [
        event["duration_ms"]
        for event in ledger_events
        if event["status"] == "acked" and event["duration_ms"] is not None
    ]
    average_latency_ms = (
        round(sum(ack_durations) / len(ack_durations), 3) if ack_durations else None
    )

    trace_ids = list(dict.fromkeys(event["trace_id"] for event in ledger_events))
    route_counts = Counter(route_key(event) for event in ledger_events)
    delivered_by_route = Counter(
        route_key(event) for event in ledger_events if event.get("status") == "delivered"
    )
    denied_by_route = Counter(
        route_key(event) for event in ledger_events if event.get("status") == "denied"
    )
    message_type_counts = Counter(event.get("message_type") for event in ledger_events)
    denial_reasons = Counter(
        event.get("reason")
        for event in ledger_events
        if event.get("status") == "denied" and event.get("reason") is not None
    )
    policy_latencies = [
        event["policy_decision_ms"]
        for event in ledger_events
        if isinstance(event.get("policy_decision_ms"), (int, float))
    ]

    return {
        "total_events": total_events,
        "delivered_messages": delivered_messages,
        "denied_messages": denied_messages,
        "acked_messages": acked_messages,
        "delivery_success_rate": delivery_success_rate,
        "denied_rate": denied_rate,
        "average_latency_ms": average_latency_ms,
        "trace_ids": trace_ids,
        "ledger_file_exists": LEDGER_PATH.exists(),
        "route_counts": dict(route_counts),
        "delivered_by_route": dict(delivered_by_route),
        "denied_by_route": dict(denied_by_route),
        "message_type_counts": dict(message_type_counts),
        "denial_reasons": dict(denial_reasons),
        "policy_decision_latency_ms": latency_summary(policy_latencies),
    }
