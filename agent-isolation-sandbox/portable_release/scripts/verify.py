#!/usr/bin/env python3
import json
import subprocess
import time
from pathlib import Path
from urllib import error, request

from portable_common import compose_args, compose_environment


ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env.portable"


def env_values() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if not line or line.strip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, env=compose_environment(require_secrets=False), capture_output=True, text=True, shell=False, check=False)


def url(path: str) -> str:
    port = env_values().get("CONNEXIN_A2A_HOST_PORT", "19090")
    return f"http://127.0.0.1:{port}{path}"


def post(path: str, payload: dict, token: str | None = None) -> tuple[int, dict]:
    headers = {"Content-Type": "application/json", "A2A-Version": "1.0"}
    if token is not None:
        headers["Authori" + "zation"] = "Bearer " + token
    req = request.Request(url(path), data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    try:
        with request.urlopen(req, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(body)
        except json.JSONDecodeError:
            return exc.code, {"raw_error_body_present": bool(body)}


def ticket_payload() -> dict:
    return {
        "jsonrpc": "2.0",
        "id": "portable-verify",
        "method": "SendMessage",
        "params": {
            "metadata": {"skill": "ticket_triage"},
            "message": {
                "role": "ROLE_USER",
                "messageId": "portable-verify-message",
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


def main() -> int:
    require(ENV_FILE.exists(), ".env.portable exists")
    values = env_values()
    ps = run(compose_args("ps", "--format", "json"))
    require(ps.returncode == 0, "Compose project status readable")
    require("external_edge" in ps.stdout and "message_bus" in ps.stdout, "expected services are present")

    with request.urlopen(url("/.well-known/agent-card.json"), timeout=10) as response:
        card = json.loads(response.read().decode("utf-8"))
    require(card.get("name") == "Connexin External A2A Edge", "external Agent Card reachable")
    require(card.get("supportedInterfaces", [{}])[0].get("url") == values["CONNEXIN_PUBLIC_A2A_URL"], "Agent Card uses configured public A2A URL")

    status, _ = post("/a2a", ticket_payload())
    require(status == 401, "missing A2A token rejected")
    status, _ = post("/a2a", ticket_payload(), "wrong-token")
    require(status == 401, "wrong A2A token rejected")

    token_path = ROOT / values["A2A_EDGE_ALLOWED_TOKEN_FILE"]
    token = token_path.read_text(encoding="utf-8").strip()
    started = time.perf_counter()
    status, body = post("/a2a", ticket_payload(), token)
    latency_ms = round((time.perf_counter() - started) * 1000, 3)
    body_text = json.dumps(body)
    require(status == 200, "valid A2A token accepted")
    require("TASK_STATE_COMPLETED" in body_text or "completed" in body_text, "ticket workflow completed")
    print_result("INFO", f"workflow_latency_ms={latency_ms}")

    inspect = run(compose_args("ps", "-q", "external_edge"))
    require(inspect.returncode == 0 and inspect.stdout.strip(), "external_edge container exists")
    for target in ("message_bus", "worker", "reviewer"):
        check = run(compose_args("exec", "-T", "external_edge", "python3", "-c", f"import socket; socket.getaddrinfo({target!r}, 8080)"))
        require(check.returncode != 0, f"external_edge cannot resolve {target}")

    logs = run(compose_args("logs", "--no-color"))
    require(logs.returncode == 0, "logs readable")
    for secret_key in ("A2A_EDGE_ALLOWED_TOKEN_FILE", "A2A_EDGE_FORBIDDEN_TOKEN_FILE", "CONNEXIN_GATEWAY_TOKEN_FILE"):
        secret_value = (ROOT / values[secret_key]).read_text(encoding="utf-8").strip()
        require(secret_value not in logs.stdout + logs.stderr, f"secret value absent from logs for {secret_key}")

    gateway_env = run(compose_args("exec", "-T", "gateway", "python3", "-c", "import os; raise SystemExit(0 if os.environ.get('CONNEXIN_GATEWAY_TOKEN_FILE') and not os.environ.get('CONNEXIN_GATEWAY_TOKEN') else 1)"))
    require(gateway_env.returncode == 0, "gateway uses token file without gateway token environment value")

    uid_checks = {
        "external_edge": "10001",
        "gateway": "10001",
        "message_bus": "10001",
        "worker": "10001",
        "reviewer": "10001",
    }
    for service, expected_uid in uid_checks.items():
        uid = run(compose_args("exec", "-T", service, "id", "-u"))
        require(uid.returncode == 0 and uid.stdout.strip() == expected_uid, f"{service} runs as non-root uid {expected_uid}")

    ledger_count = run(compose_args("exec", "-T", "message_bus", "python3", "-c", "from pathlib import Path; p=Path('/app/logs/message_ledger.jsonl'); raise SystemExit(0 if p.exists() and p.stat().st_size > 0 else 1)"))
    require(ledger_count.returncode == 0, "message_bus wrote ledger data to named volume")

    print_result("PASS", "portable deployment verification completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
