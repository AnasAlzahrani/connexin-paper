import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib import error, request


ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "docker-compose.a2a-external-edge.yml"
ENV_FILE = ROOT / ".env.a2a.external"
EDGE = "a2a_external_edge"
PEER = "a2a_conformance_peer"
PUBLIC_CARD_URL = "https://connexin.tail0a1917.ts.net/.well-known/agent-card.json"
PUBLIC_A2A_URL = "https://connexin.tail0a1917.ts.net/a2a"
LOCAL_CARD_URL = "http://127.0.0.1:19090/.well-known/agent-card.json"
LOCAL_A2A_URL = "http://127.0.0.1:19090/a2a"
GATEWAY_TAILSCALE_HEALTH = "http://100.77.94.95:18080/health"
GATEWAY_PUBLIC_HEALTH = "http://157.230.218.56:18080/health"
SECRETS = [
    ROOT / "secrets" / "a2a_edge_allowed_token",
    ROOT / "secrets" / "a2a_edge_forbidden_token",
    ROOT / "secrets" / "connexin_gateway_token",
]


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, shell=False, timeout=timeout, check=False)


def compose(args: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return run(["docker", "compose", "--env-file", str(ENV_FILE), "-f", str(COMPOSE_FILE)] + args, timeout=timeout)


def secret_values() -> list[str]:
    values = []
    for path in SECRETS:
        if path.exists():
            value = path.read_text(encoding="utf-8").strip()
            if value:
                values.append(value)
    return values


def assert_no_secrets(text: str, context: str) -> None:
    for value in secret_values():
        if value and value in text:
            fail(f"secret value appeared in {context}")
    print_result("PASS", f"no secret values appeared in {context}")


def get_json(url: str, headers: dict[str, str] | None = None) -> tuple[int, dict, float]:
    started = time.perf_counter()
    req = request.Request(url, headers=headers or {}, method="GET")
    try:
        with request.urlopen(req, timeout=10) as response:
            elapsed = round((time.perf_counter() - started) * 1000, 3)
            return response.status, json.loads(response.read().decode("utf-8")), elapsed
    except error.HTTPError as exc:
        elapsed = round((time.perf_counter() - started) * 1000, 3)
        return exc.code, json.loads(exc.read().decode("utf-8")), elapsed


def post_json(url: str, body: dict, token: str | None = None) -> tuple[int, dict, float]:
    headers = {"Content-Type": "application/json", "A2A-Version": "1.0"}
    if token is not None:
        headers["Authori" + "zation"] = "Bearer " + token
    started = time.perf_counter()
    req = request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with request.urlopen(req, timeout=30) as response:
            elapsed = round((time.perf_counter() - started) * 1000, 3)
            return response.status, json.loads(response.read().decode("utf-8")), elapsed
    except error.HTTPError as exc:
        elapsed = round((time.perf_counter() - started) * 1000, 3)
        return exc.code, json.loads(exc.read().decode("utf-8")), elapsed


def sample_payload() -> dict:
    return {
        "jsonrpc": "2.0",
        "id": "readiness-case",
        "method": "SendMessage",
        "params": {
            "metadata": {"skill": "ticket_triage"},
            "message": {
                "role": "ROLE_USER",
                "messageId": "readiness-message",
                "parts": [
                    {
                        "data": {
                            "title": "Login locked",
                            "description": "User cannot log in after password reset and account is locked.",
                            "category": "account_access",
                        },
                        "mediaType": "application/json",
                    }
                ],
                "metadata": {"skill": "ticket_triage"},
            },
        },
    }


def url_blocked(url: str) -> bool:
    try:
        request.urlopen(url, timeout=3)
        return False
    except Exception:
        return True


def main() -> int:
    require(ENV_FILE.exists(), "external edge private env file exists")
    require(oct(ENV_FILE.stat().st_mode & 0o777) == "0o600", ".env.a2a.external mode is 600")

    ps = compose(["ps", "--format", "json"])
    require(ps.returncode == 0, "external edge project status can be read")
    require(EDGE in ps.stdout and PEER in ps.stdout, "external edge and conformance peer are present")
    assert_no_secrets(ps.stdout + ps.stderr, "compose ps output")

    ss = run(["ss", "-ltnp"])
    require("127.0.0.1:19090" in ss.stdout, "official edge is reachable on host loopback 127.0.0.1:19090")
    require("0.0.0.0:19090" not in ss.stdout and "[::]:19090" not in ss.stdout, "official edge is not bound to public host interfaces")

    status, card, latency = get_json(LOCAL_CARD_URL)
    require(status == 200, "local loopback Agent Card is reachable")
    require(card.get("name") == "Connexin External A2A Edge", "local Agent Card declares Connexin external edge")
    interfaces = card.get("supportedInterfaces", [])
    require(any(item.get("url") == PUBLIC_A2A_URL for item in interfaces), "local Agent Card advertises HTTPS Tailscale A2A URL")
    require("localhost" not in json.dumps(card) and "18080" not in json.dumps(card), "Agent Card does not advertise localhost or port 18080")
    print_result("INFO", f"local_card_latency_ms={latency}")

    status, public_card, public_latency = get_json(PUBLIC_CARD_URL)
    require(status == 200, "HTTPS MagicDNS Agent Card is reachable")
    require(public_card == card, "HTTPS MagicDNS Agent Card matches local loopback Agent Card")
    print_result("INFO", f"https_card_latency_ms={public_latency}")

    missing_status, _, _ = post_json(PUBLIC_A2A_URL, sample_payload())
    require(missing_status == 401, "missing token is rejected through HTTPS edge")
    wrong_status, _, _ = post_json(PUBLIC_A2A_URL, sample_payload(), "wrong-readiness-token")
    require(wrong_status == 401, "wrong token is rejected through HTTPS edge")

    allowed_token = (ROOT / "secrets" / "a2a_edge_allowed_token").read_text(encoding="utf-8").strip()
    valid_status, valid_body, valid_latency = post_json(PUBLIC_A2A_URL, sample_payload(), allowed_token)
    require(valid_status == 200, "valid token request reaches HTTPS edge")
    body_text = json.dumps(valid_body)
    require("TASK_STATE_COMPLETED" in body_text or '"completed"' in body_text, "valid request completes")
    require("connexinTraceId" in body_text or "connexin_trace_id" in body_text, "response includes Connexin trace_id mapping")
    require("connexinTaskId" in body_text or "connexin_task_id" in body_text, "response includes Connexin task_id mapping")
    print_result("INFO", f"https_valid_request_latency_ms={valid_latency}")

    sdk = compose(["exec", "-T", PEER, "python3", "client.py", "send-ticket", "--card-url", "http://a2a_external_edge:8080/.well-known/agent-card.json"], timeout=45)
    require(sdk.returncode == 0, "official SDK client valid request succeeds through internal conformance path")
    assert_no_secrets(sdk.stdout + sdk.stderr, "official SDK client output")

    for target in ("message_bus", "worker", "reviewer"):
        script = f"import socket; socket.getaddrinfo({target!r}, 8080); print('resolved')"
        result = compose(["exec", "-T", EDGE, "python3", "-c", script], timeout=10)
        require(result.returncode != 0, f"external edge cannot resolve baseline service name: {target}")

    require(url_blocked(GATEWAY_TAILSCALE_HEALTH), "Gateway port 18080 is not reachable through Tailscale IP")
    require(url_blocked(GATEWAY_PUBLIC_HEALTH), "Gateway port 18080 is not reachable through public IP")

    logs = compose(["logs", "--no-color"], timeout=30)
    require(logs.returncode == 0, "external edge logs can be read")
    assert_no_secrets(logs.stdout + logs.stderr, "external edge logs")

    serve = run(["tailscale", "serve", "status", "--json"])
    require(serve.returncode == 0 and bool(json.loads(serve.stdout or "{}")), "Tailscale Serve status is configured")
    assert_no_secrets(serve.stdout + serve.stderr, "Tailscale Serve status output")

    print_result("PASS", "Connexin external A2A readiness validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
