import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4
from safety import review_payload, verify_review, run_once, valid_identity, validate_ticket as validate_ticket_contract


ROLE = os.environ.get("LAB_ROLE", "unknown")
HOST = "0.0.0.0"
PORT = int(os.environ.get("LAB_PORT", "8080"))
MESSAGE_BUS_URL = os.environ.get("MESSAGE_BUS_URL", "http://message_bus:8080")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://gateway:8080")
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
LUNA_MODEL = "openai/gpt-5.6-luna"
MAX_BODY = 8192
NONCE_TTL = 60
AUDIT_FILE = Path(os.environ.get("LAB_AUDIT_FILE", "/tmp/connexin-luna-lab-audit.jsonl"))
STATE_DIRECTORY = Path(os.environ.get("LAB_STATE_DIRECTORY", "/var/lib/connexin-lab/worker"))

MESSAGES: dict[str, list[dict[str, Any]]] = {}
LEDGER: list[dict[str, Any]] = []
REPLAY_CACHE: dict[str, float] = {}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_secret(path_env: str) -> str:
    path = os.environ.get(path_env, "")
    if not path:
        raise RuntimeError(f"{path_env} not configured")
    value = Path(path).read_text(encoding="utf-8").strip()
    if not value:
        raise RuntimeError(f"{path_env} empty")
    return value


def audit(event: str, **fields: Any) -> None:
    safe = {"timestamp": now_iso(), "role": ROLE, "event": event, **fields}
    line = json.dumps(safe, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    try:
        AUDIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with AUDIT_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
    print(line, flush=True)


def canonical_json(data: Any) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign_payload(secret: str, data: Any) -> str:
    return hmac.new(secret.encode("utf-8"), canonical_json(data), hashlib.sha256).hexdigest()


def verify_signature(secret: str, data: Any, supplied: str) -> bool:
    expected = sign_payload(secret, data)
    return hmac.compare_digest(expected, supplied)


def json_response(handler: BaseHTTPRequestHandler, status: int, payload: dict[str, Any], headers: dict[str, str] | None = None) -> None:
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("content-type", "application/json")
    handler.send_header("content-length", str(len(body)))
    for key, value in (headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(body)


def http_json(method: str, url: str, payload: dict[str, Any] | None = None, headers: dict[str, str] | None = None, timeout: float = 8.0) -> tuple[int, dict[str, Any]]:
    data = canonical_json(payload) if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"content-type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            return response.status, json.loads(raw.decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            body = {"status": "error", "reason": "non_json_error"}
        return exc.code, body


def normalize_text(value: object) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def normalize_json_text(data: Any) -> Any:
    if isinstance(data, dict):
        return {key: normalize_json_text(value) for key, value in data.items()}
    if isinstance(data, list):
        return [normalize_json_text(value) for value in data]
    if isinstance(data, str):
        return normalize_text(data)
    return data


def require_complete_sentence(label: str, value: object) -> None:
    text = normalize_text(value)
    if text and text[-1] not in ".!?":
        raise RuntimeError(f"{label} is not a complete sentence")


def luna_json(prompt: str, schema_name: str, schema: dict[str, Any]) -> dict[str, Any]:
    api_key = read_secret("OPENROUTER_API_KEY_FILE")
    request = {
        "model": LUNA_MODEL,
        "messages": [
            {"role": "system", "content": "Return only bounded JSON matching the supplied schema. No hidden reasoning."},
            {"role": "user", "content": prompt[:1800]},
        ],
        "provider": {
            "zdr": True,
            "data_collection": "deny",
            "require_parameters": True,
            "allow_fallbacks": False,
            "only": ["azure"],
        },
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": schema_name,
                "strict": True,
                "schema": schema,
            },
        },
        "max_completion_tokens": 512,
    }
    req = urllib.request.Request(
        OPENROUTER_URL,
        data=json.dumps(request).encode("utf-8"),
        method="POST",
        headers={"content-type": "application/json", "authorization": f"Bearer {api_key}"},
    )
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=20.0) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"OpenRouter request failed with HTTP {exc.code}") from exc
    latency_ms = round((time.monotonic() - started) * 1000, 3)
    raw_choice = body.get("choices", [{}])[0]
    finish_reason = raw_choice.get("finish_reason")
    if finish_reason != "stop":
        raise RuntimeError(f"OpenRouter response truncated or incomplete: finish_reason={finish_reason}")
    choice = raw_choice.get("message", {})
    content = choice.get("content")
    if not isinstance(content, str):
        raise RuntimeError("OpenRouter returned missing content")
    parsed = normalize_json_text(json.loads(content))
    usage = body.get("usage", {})
    parsed["_luna_meta"] = {
        "model": body.get("model"),
        "requested_model": LUNA_MODEL,
        "finish_reason": finish_reason,
        "latency_ms": latency_ms,
        "usage": {
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
        },
    }
    if parsed["_luna_meta"]["model"] != LUNA_MODEL:
        raise RuntimeError("Luna model mismatch")
    return parsed


def worker_triage(ticket: dict[str, Any]) -> dict[str, Any]:
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["priority", "recommended_action", "rationale"],
        "properties": {
            "priority": {"type": "string", "enum": ["low", "medium", "high"]},
            "recommended_action": {"type": "string", "maxLength": 360},
            "rationale": {"type": "string", "maxLength": 360},
        },
    }
    prompt = (
        "Analyze this synthetic support ticket. Do not include private data. "
        f"Title: {ticket.get('title','')[:160]}\n"
        f"Description: {ticket.get('description','')[:900]}\n"
        f"Category: {ticket.get('category','')[:80]}"
    )
    return luna_json(prompt, "connexin_luna_ticket_result", schema)


def validate_ticket(ticket: dict[str, Any]) -> dict[str, str]:
    return validate_ticket_contract(ticket)


def publish_and_ack(out: dict, agent: str, message: dict) -> None:
    status, published = http_json("POST", f"{MESSAGE_BUS_URL}/publish", out)
    if status != 200 or published.get("status") != "delivered":
        raise RuntimeError("message_delivery_unconfirmed")
    status, ack = http_json("POST", f"{MESSAGE_BUS_URL}/ack", {"agent": agent, "message_id": message.get("message_id"), "trace_id": message.get("trace_id"), "task_id": message.get("task_id")})
    if status != 200 or ack.get("status") != "acked":
        raise RuntimeError("message_ack_unconfirmed")


def process_one_message(agent: str) -> None:
    status, body = http_json("GET", f"{MESSAGE_BUS_URL}/messages/{agent}")
    if status != 200:
        return
    for message in body.get("messages", []):
        mtype = message.get("message_type")
        trace_id = message.get("trace_id")
        task_id = message.get("task_id")
        if agent == "worker" and mtype == "luna_ticket_request":
            ticket = message.get("payload", {}).get("ticket", {})
            payload = run_once(STATE_DIRECTORY, task_id, trace_id, ticket, LUNA_MODEL, worker_triage)
            luna_meta = payload["luna"]
            out = {
                "trace_id": trace_id,
                "task_id": task_id,
                "sender": "worker",
                "receiver": "reviewer",
                "message_type": "luna_ticket_draft",
                "payload": payload,
            }
            publish_and_ack(out, agent, message)
            audit("luna_worker_result", trace_id=trace_id, task_id=task_id, status=payload["generation"]["status"], model=luna_meta.get("model"), finish_reason=luna_meta.get("finish_reason"), usage=luna_meta.get("usage"))
        if agent == "reviewer" and mtype == "luna_ticket_draft":
            review = review_payload(message.get("payload"), task_id, trace_id, LUNA_MODEL)
            out = {
                "trace_id": trace_id,
                "task_id": task_id,
                "sender": "reviewer",
                "receiver": "gateway",
                "message_type": "luna_ticket_result",
                "payload": review,
            }
            publish_and_ack(out, agent, message)
            audit("reviewer_result", trace_id=trace_id, task_id=task_id, review_status=review["review_status"], review_scope=review["review_scope"], artifact_sha256=review["artifact_sha256"])


class Handler(BaseHTTPRequestHandler):
    server_version = "connexin-luna-lab"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length", "0"))
        if length < 0 or length > MAX_BODY:
            raise ValueError("request too large")
        raw = self.rfile.read(length)
        value = json.loads(raw.decode("utf-8") or "{}", parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non_finite_json")))
        if not isinstance(value, dict):
            raise ValueError("request_object_required")
        return value

    def do_GET(self) -> None:
        if self.path == "/health":
            json_response(self, 200, {"status": "ok", "role": ROLE, "timestamp": now_iso(), "contract_version": "synthetic-ticket-v2", "review_scope": "synthetic_ticket_contract"})
            return
        if self.path == "/.well-known/agent-card.json" and ROLE == "external_edge":
            json_response(self, 200, {
                "name": "Connexin Luna Lab Edge",
                "description": "Isolated lab A2A endpoint for synthetic dual-Luna demonstration.",
                "url": "http://127.0.0.1:19290/a2a",
                "protocolVersion": "lab-a2a-0.1",
                "capabilities": {"streaming": False, "pushNotifications": False},
                "securitySchemes": {"BearerAuth": {"type": "http", "scheme": "bearer"}, "LabHMAC": {"type": "hmac-sha256"}},
                "skills": [{"id": "synthetic_ticket_triage", "name": "Synthetic Ticket Triage"}],
            })
            return
        if self.path.startswith("/messages/") and ROLE == "message_bus":
            agent = self.path.rsplit("/", 1)[-1]
            json_response(self, 200, {"messages": MESSAGES.get(agent, [])[:10]})
            return
        if self.path == "/ledger" and ROLE == "message_bus":
            json_response(self, 200, {"events": LEDGER[-100:]})
            return
        json_response(self, 404, {"status": "error", "reason": "not_found"})

    def do_POST(self) -> None:
        try:
            if ROLE == "external_edge" and self.path == "/a2a":
                self.handle_external_a2a()
                return
            if ROLE == "gateway" and self.path == "/workflow":
                self.handle_gateway_workflow()
                return
            if ROLE == "message_bus" and self.path == "/publish":
                self.handle_publish()
                return
            if ROLE == "message_bus" and self.path == "/ack":
                self.handle_ack()
                return
            json_response(self, 404, {"status": "error", "reason": "not_found"})
        except ValueError as exc:
            json_response(self, 400, {"status": "error", "reason": str(exc)})
        except Exception as exc:
            audit("handler_error", reason=type(exc).__name__)
            json_response(self, 500, {"status": "error", "reason": "internal_error"})

    def handle_external_a2a(self) -> None:
        auth = self.headers.get("authorization", "")
        expected = read_secret("LAB_BEARER_TOKEN_FILE")
        if not auth.startswith("Bearer "):
            json_response(self, 401, {"status": "denied", "reason": "missing_bearer"})
            return
        if not hmac.compare_digest(auth[7:], expected):
            json_response(self, 403, {"status": "denied", "reason": "invalid_bearer"})
            return
        body = self.read_json()
        sig = self.headers.get("x-lab-signature", "")
        secret = read_secret("LAB_HMAC_SECRET_FILE")
        if not verify_signature(secret, body, sig):
            json_response(self, 403, {"status": "denied", "reason": "invalid_hmac"})
            return
        ts = int(body.get("timestamp", 0))
        if abs(int(time.time()) - ts) > NONCE_TTL:
            json_response(self, 400, {"status": "denied", "reason": "expired_timestamp"})
            return
        nonce = str(body.get("nonce", ""))
        cutoff = time.time() - NONCE_TTL
        for key, value in list(REPLAY_CACHE.items()):
            if value < cutoff:
                REPLAY_CACHE.pop(key, None)
        if not nonce or nonce in REPLAY_CACHE:
            json_response(self, 409, {"status": "denied", "reason": "nonce_replay"})
            return
        REPLAY_CACHE[nonce] = time.time()
        task_id = body.get("task_id")
        trace_id = body.get("trace_id")
        if not valid_identity(task_id) or not valid_identity(trace_id):
            raise ValueError("invalid_job_identity")
        ticket = validate_ticket(body.get("ticket") or {})
        audit("a2a_request_accepted", trace_id=trace_id, task_id=task_id, request_id=body.get("request_id"))
        status, gateway_body = http_json("POST", f"{GATEWAY_URL}/workflow", {"trace_id": trace_id, "task_id": task_id, "ticket": ticket}, timeout=25.0)
        completed = status == 200 and gateway_body.get("status") == "completed"
        response = {
            "status": "completed" if completed else "rejected" if gateway_body.get("status") == "rejected" else "failed",
            "request_id": body.get("request_id"),
            "trace_id": trace_id,
            "task_id": task_id,
            "actors": ["tgfb_luna", "connexin_external_edge", "gateway", "message_bus", "worker_luna", "reviewer"],
            "routes": ["external_edge->gateway", "gateway->message_bus->worker", "worker->message_bus->reviewer", "reviewer->message_bus->gateway"],
            "gateway": gateway_body,
            "timestamp": now_iso(),
        }
        response["signature"] = sign_payload(secret, {k: v for k, v in response.items() if k != "signature"})
        audit("a2a_response_returned", trace_id=trace_id, task_id=task_id, status=response["status"])
        json_response(self, 200 if completed else 422 if response["status"] == "rejected" else 502, response)

    def handle_gateway_workflow(self) -> None:
        body = self.read_json()
        trace_id = body.get("trace_id")
        task_id = body.get("task_id")
        if not valid_identity(task_id) or not valid_identity(trace_id):
            raise ValueError("stable_job_identity_required")
        ticket = validate_ticket(body.get("ticket") or {})
        publish = {
            "trace_id": trace_id,
            "task_id": task_id,
            "sender": "gateway",
            "receiver": "worker",
            "message_type": "luna_ticket_request",
            "payload": {"ticket": ticket},
        }
        status, result = http_json("POST", f"{MESSAGE_BUS_URL}/publish", publish)
        if status != 200 or result.get("status") != "delivered":
            json_response(self, 503, {"status": "failed", "reason": "worker_delivery_unconfirmed"})
            return
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            status, messages = http_json("GET", f"{MESSAGE_BUS_URL}/messages/gateway")
            if status != 200:
                raise RuntimeError("message_bus_unavailable")
            for message in messages.get("messages", []):
                if message.get("trace_id") == trace_id and message.get("task_id") == task_id and message.get("message_type") == "luna_ticket_result":
                    review = message.get("payload")
                    approved = verify_review(review, ticket, task_id, trace_id, LUNA_MODEL)
                    status, ack = http_json("POST", f"{MESSAGE_BUS_URL}/ack", {"agent": "gateway", "message_id": message.get("message_id"), "trace_id": trace_id, "task_id": task_id})
                    if status != 200 or ack.get("status") != "acked":
                        raise RuntimeError("result_ack_unconfirmed")
                    audit("gateway_completed" if approved else "gateway_rejected", trace_id=trace_id, task_id=task_id)
                    json_response(self, 200 if approved else 422, {
                        "status": "completed" if approved else "rejected",
                        "trace_id": trace_id,
                        "task_id": task_id,
                        "workflow": "synthetic_ticket_triage",
                        "result": review,
                    })
                    return
            time.sleep(0.2)
        json_response(self, 504, {"status": "timeout", "trace_id": trace_id, "task_id": task_id})

    def handle_publish(self) -> None:
        body = self.read_json()
        sender = body.get("sender")
        receiver = body.get("receiver")
        mtype = body.get("message_type")
        allowed = {
            ("gateway", "worker", "luna_ticket_request"),
            ("worker", "reviewer", "luna_ticket_draft"),
            ("reviewer", "gateway", "luna_ticket_result"),
        }
        delivered = (sender, receiver, mtype) in allowed
        event = {
            "event_id": str(uuid4()),
            "timestamp": now_iso(),
            "trace_id": body.get("trace_id"),
            "task_id": body.get("task_id"),
            "sender": sender,
            "receiver": receiver,
            "message_type": mtype,
            "status": "delivered" if delivered else "denied",
        }
        LEDGER.append(event)
        audit("message_bus_route", **event)
        if not delivered:
            json_response(self, 403, {"status": "denied", "event": event})
            return
        msg = dict(body)
        msg["message_id"] = event["event_id"]
        MESSAGES.setdefault(str(receiver), []).append(msg)
        json_response(self, 200, {"status": "delivered", "event": event})

    def handle_ack(self) -> None:
        body = self.read_json()
        agent = str(body.get("agent"))
        message_id = str(body.get("message_id"))
        MESSAGES[agent] = [m for m in MESSAGES.get(agent, []) if m.get("message_id") != message_id]
        event = {"event_id": str(uuid4()), "timestamp": now_iso(), "trace_id": body.get("trace_id"), "task_id": body.get("task_id"), "agent": agent, "message_id": message_id, "status": "acked"}
        LEDGER.append(event)
        audit("message_bus_ack", **event)
        json_response(self, 200, {"status": "acked", "event": event})


def main() -> None:
    audit("service_start", port=PORT)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    if ROLE in {"worker", "reviewer"}:
        def poll() -> None:
            while True:
                try:
                    process_one_message(ROLE)
                except Exception as exc:
                    audit("agent_poll_error", reason=type(exc).__name__)
                time.sleep(0.2)

        threading.Thread(target=poll, daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
