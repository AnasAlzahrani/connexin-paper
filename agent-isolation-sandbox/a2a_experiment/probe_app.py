import hmac
import json
import os
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib import error, request
from uuid import uuid4


AGENT_NAME = os.environ.get("A2A_AGENT_NAME", "connexin-unknown-a2a")
AGENT_ROLE = os.environ.get("A2A_AGENT_ROLE", "infrastructure_connectivity_probe")
AGENT_TOKEN = os.environ.get("A2A_AGENT_TOKEN", "")
AGENT_PORT = int(os.environ.get("A2A_PORT", "19080"))
ALLOWED_SENDERS = {
    value.strip()
    for value in os.environ.get("A2A_ALLOWED_SENDERS", "").split(",")
    if value.strip()
}
ALLOWED_RECEIVERS = {
    value.strip()
    for value in os.environ.get("A2A_ALLOWED_RECEIVERS", "").split(",")
    if value.strip()
}
PEER_URL = os.environ.get("A2A_PEER_URL", "")
PEER_TOKEN = os.environ.get("A2A_PEER_TOKEN", "")
PEER_NAME = os.environ.get("A2A_PEER_NAME", "")
OUTBOUND_HTTP_PROXY = os.environ.get("A2A_OUTBOUND_HTTP_PROXY", "")
PUBLIC_URL = os.environ.get("A2A_PUBLIC_URL", f"http://{AGENT_NAME}:{AGENT_PORT}/a2a")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def json_response(handler: BaseHTTPRequestHandler, status_code: int, body: dict[str, Any]) -> None:
    payload = json.dumps(body, sort_keys=True).encode("utf-8")
    handler.send_response(status_code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def unauthorized(handler: BaseHTTPRequestHandler) -> None:
    json_response(handler, 401, {"status": "denied", "reason": "unauthorized"})


def read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", "0"))
    if length <= 0:
        return {}
    return json.loads(handler.rfile.read(length).decode("utf-8"))


def bearer_token(headers: Any) -> str | None:
    value = headers.get("Authorization")
    prefix = "Bearer "
    if not value or not value.startswith(prefix):
        return None
    return value[len(prefix) :]


def require_auth(handler: BaseHTTPRequestHandler) -> bool:
    if not AGENT_TOKEN:
        unauthorized(handler)
        return False
    supplied = bearer_token(handler.headers)
    if not supplied or not hmac.compare_digest(supplied, AGENT_TOKEN):
        unauthorized(handler)
        return False
    return True


def agent_card() -> dict[str, Any]:
    return {
        "name": AGENT_NAME,
        "description": "Connexin Phase 1 A2A-over-Tailscale infrastructure connectivity probe.",
        "url": PUBLIC_URL,
        "version": "0.1.0",
        "protocolVersion": "1.0.0",
        "defaultInputModes": ["application/json"],
        "defaultOutputModes": ["application/json"],
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
        },
        "securitySchemes": {
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
            }
        },
        "security": [{"BearerAuth": []}],
        "skills": [
            {
                "id": "connectivity_probe",
                "name": "Connectivity Probe",
                "description": "Infrastructure-only A2A connectivity probe; not final agent workflow logic.",
                "inputModes": ["application/json"],
                "outputModes": ["application/json"],
            }
        ],
    }


def receipt_for(message: dict[str, Any], status: str, reason: str | None = None) -> dict[str, Any]:
    return {
        "receipt_id": str(uuid4()),
        "trace_id": message.get("trace_id"),
        "task_id": message.get("task_id"),
        "hop_id": str(uuid4()),
        "sender": message.get("sender"),
        "receiver": message.get("receiver"),
        "handled_by": AGENT_NAME,
        "status": status,
        "reason": reason,
        "received_at": utc_now(),
    }


def validate_a2a_message(message: dict[str, Any]) -> str | None:
    if message.get("method") != "message/send":
        return "unsupported_method"
    sender = message.get("sender")
    receiver = message.get("receiver")
    if sender not in ALLOWED_SENDERS:
        return "sender_not_allowed"
    if receiver != AGENT_NAME:
        return "receiver_mismatch"
    if ALLOWED_RECEIVERS and sender not in ALLOWED_RECEIVERS:
        return "return_route_not_allowed"
    if not message.get("trace_id") or not message.get("task_id"):
        return "missing_trace_or_task"
    return None


def post_peer_probe() -> tuple[int, dict[str, Any], float]:
    if not PEER_URL or not PEER_TOKEN:
        raise RuntimeError("peer URL or token is not configured")

    payload = {
        "method": "message/send",
        "trace_id": str(uuid4()),
        "task_id": str(uuid4()),
        "sender": AGENT_NAME,
        "receiver": PEER_NAME or ("connexin-reviewer-a2a" if "worker" in AGENT_NAME else "connexin-worker-a2a"),
        "message_type": "connectivity_probe",
        "payload": {"probe": "phase1_a2a_tailscale"},
    }
    data = json.dumps(payload).encode("utf-8")
    req = request.Request(
        PEER_URL,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {PEER_TOKEN}",
        },
        method="POST",
    )
    handlers = []
    if OUTBOUND_HTTP_PROXY:
        handlers.append(
            request.ProxyHandler(
                {
                    "http": OUTBOUND_HTTP_PROXY,
                    "https": OUTBOUND_HTTP_PROXY,
                }
            )
        )
    opener = request.build_opener(*handlers)
    started = time.perf_counter()
    try:
        with opener.open(req, timeout=10) as response:
            elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
            return response.status, json.loads(response.read().decode("utf-8")), elapsed_ms
    except error.HTTPError as exc:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
        return exc.code, json.loads(exc.read().decode("utf-8")), elapsed_ms


class ProbeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        if self.path == "/health":
            json_response(self, 200, {"service": AGENT_NAME, "role": AGENT_ROLE, "status": "online"})
            return
        if self.path == "/.well-known/agent-card.json":
            json_response(self, 200, agent_card())
            return
        if self.path == "/probe/peer":
            if not require_auth(self):
                return
            try:
                status_code, peer_body, latency_ms = post_peer_probe()
            except Exception as exc:
                json_response(self, 502, {"status": "failed", "reason": str(exc)})
                return
            json_response(
                self,
                200 if status_code == 200 else 502,
                {
                    "status": "completed" if status_code == 200 else "failed",
                    "peer_status_code": status_code,
                    "latency_ms": latency_ms,
                    "peer_response": peer_body,
                },
            )
            return
        json_response(self, 404, {"status": "not_found"})

    def do_POST(self) -> None:
        if self.path != "/a2a":
            json_response(self, 404, {"status": "not_found"})
            return
        if not require_auth(self):
            return
        try:
            message = read_json(self)
        except json.JSONDecodeError:
            json_response(self, 400, {"status": "denied", "reason": "invalid_json"})
            return

        deny_reason = validate_a2a_message(message)
        if deny_reason:
            json_response(self, 403, receipt_for(message, "denied", deny_reason))
            return

        started = time.perf_counter()
        receipt = receipt_for(message, "delivered")
        receipt["completed_at"] = utc_now()
        receipt["duration_ms"] = round((time.perf_counter() - started) * 1000, 3)
        json_response(self, 200, receipt)


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", AGENT_PORT), ProbeHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
