import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib import error, request


ROUTER_PORT = int(os.environ.get("ROUTER_PORT", "18080"))

AGENTS = {
    "worker": {
        "name": os.environ.get("WORKER_AGENT_NAME", "connexin-worker-local"),
        "base_url": os.environ.get("WORKER_AGENT_URL", "http://10.241.1.10:19081"),
    },
    "reviewer": {
        "name": os.environ.get("REVIEWER_AGENT_NAME", "connexin-reviewer-local"),
        "base_url": os.environ.get("REVIEWER_AGENT_URL", "http://10.241.2.10:19082"),
    },
}

ALIASES = {
    "worker": "worker",
    "reviewer": "reviewer",
    AGENTS["worker"]["name"]: "worker",
    AGENTS["reviewer"]["name"]: "reviewer",
}

ALLOWED_ROUTES = {
    ("worker", "reviewer"),
    ("reviewer", "worker"),
}


def json_response(handler: BaseHTTPRequestHandler, status_code: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> None:
    payload = json.dumps(body, sort_keys=True).encode("utf-8")
    handler.send_response(status_code)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(payload)))
    for key, value in (headers or {}).items():
        handler.send_header(key, value)
    handler.end_headers()
    handler.wfile.write(payload)


def parse_route(path: str) -> tuple[str | None, str | None]:
    if not path.startswith("/route/"):
        return None, None
    remainder = path[len("/route/") :]
    destination, separator, target_path = remainder.partition("/")
    if not separator:
        return destination, "/"
    return destination, "/" + target_path


def canonical_agent(value: str | None) -> str | None:
    if not value:
        return None
    return ALIASES.get(value)


def deny(handler: BaseHTTPRequestHandler, reason: str, status_code: int = 403) -> None:
    json_response(handler, status_code, {"status": "denied", "reason": reason})


def should_forward(sender: str | None, destination: str | None) -> tuple[bool, str | None, str | None, str | None]:
    sender_key = canonical_agent(sender)
    destination_key = canonical_agent(destination)
    if not sender_key:
        return False, "unknown_sender", None, None
    if not destination_key:
        return False, "unknown_destination", None, None
    if sender_key == destination_key:
        return False, "self_route_denied", None, None
    if (sender_key, destination_key) not in ALLOWED_ROUTES:
        return False, "route_not_allowed", None, None
    return True, None, sender_key, destination_key


def forward_request(
    method: str,
    target_url: str,
    body: bytes | None,
    headers: dict[str, str],
) -> tuple[int, bytes, str, float]:
    forwarded = request.Request(target_url, data=body, headers=headers, method=method)
    started = time.perf_counter()
    try:
        with request.urlopen(forwarded, timeout=10) as response:
            latency_ms = round((time.perf_counter() - started) * 1000, 3)
            return response.status, response.read(), response.headers.get("Content-Type", "application/json"), latency_ms
    except error.HTTPError as exc:
        latency_ms = round((time.perf_counter() - started) * 1000, 3)
        return exc.code, exc.read(), exc.headers.get("Content-Type", "application/json"), latency_ms


class RouterHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        if self.path == "/health":
            json_response(self, 200, {"service": "a2a_local_transport_router", "status": "online"})
            return

        route_path, _, query = self.path.partition("?")
        destination, target_path = parse_route(route_path)
        if not destination or not target_path:
            deny(self, "unknown_destination", 404)
            return

        params = dict(item.split("=", 1) for item in query.split("&") if "=" in item)
        allowed, reason, _, destination_key = should_forward(params.get("sender"), destination)
        if not allowed:
            deny(self, reason or "route_not_allowed")
            return

        target_url = AGENTS[destination_key]["base_url"] + target_path
        status_code, payload, content_type, latency_ms = forward_request(
            "GET",
            target_url,
            None,
            {"Accept": "application/json"},
        )
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Transport-Latency-Ms", str(latency_ms))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        destination, target_path = parse_route(self.path)
        if not destination or not target_path:
            deny(self, "unknown_destination", 404)
            return

        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length > 0 else b""
        try:
            parsed = json.loads(body.decode("utf-8")) if body else {}
        except json.JSONDecodeError:
            deny(self, "invalid_json", 400)
            return

        sender = parsed.get("sender")
        receiver = parsed.get("receiver")
        allowed, reason, _, destination_key = should_forward(sender, destination)
        if not allowed:
            deny(self, reason or "route_not_allowed")
            return
        if canonical_agent(receiver) != destination_key:
            deny(self, "receiver_destination_mismatch")
            return

        headers = {
            "Content-Type": self.headers.get("Content-Type", "application/json"),
            "Accept": "application/json",
        }
        authorization = self.headers.get("Authorization")
        if authorization:
            headers["Authorization"] = authorization

        target_url = AGENTS[destination_key]["base_url"] + target_path
        status_code, payload, content_type, latency_ms = forward_request("POST", target_url, body, headers)
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Transport-Latency-Ms", str(latency_ms))
        self.end_headers()
        self.wfile.write(payload)


def main() -> None:
    server = ThreadingHTTPServer(("0.0.0.0", ROUTER_PORT), RouterHandler)
    server.serve_forever()


if __name__ == "__main__":
    main()
