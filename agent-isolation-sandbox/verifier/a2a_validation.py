import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request


GATEWAY_URL = "http://localhost:18080"
TOKEN_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN"
EXPECTED_EVENTS = {
    ("gateway", "worker", "ticket_triage_request"),
    ("worker", "reviewer", "ticket_triage_draft"),
    ("reviewer", "gateway", "ticket_triage_result"),
}


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def load_gateway_token() -> str:
    token = os.environ.get(TOKEN_ENV_VAR)
    if token:
        return token

    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{TOKEN_ENV_VAR}="):
                token = line.split("=", 1)[1].strip()
                if token and not token.startswith("<"):
                    return token

    fail(f"{TOKEN_ENV_VAR} is required for A2A validation")


def request_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    token: str | None = None,
) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"

    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        return exc.code, json.loads(body) if body else {}


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def compose_get_ledger() -> list[dict]:
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "message_bus",
        "python3",
        "-c",
        (
            "import json, urllib.request; "
            "resp = urllib.request.urlopen('http://127.0.0.1:8080/ledger', timeout=5); "
            "print(resp.read().decode())"
        ),
    ]
    result = run_command(command)
    if result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or "could not read ledger")
    return json.loads(result.stdout)


def direct_worker_to_reviewer_is_blocked() -> bool:
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "worker",
        "python3",
        "-c",
        (
            "import urllib.request; "
            "urllib.request.urlopen('http://reviewer:8080/health', timeout=5); "
            "print('reachable')"
        ),
    ]
    result = run_command(command)
    return result.returncode != 0


def a2a_payload() -> dict:
    return {
        "id": "a2a-validation-ticket",
        "method": "message/send",
        "params": {
            "metadata": {"skill": "ticket_triage"},
            "message": {
                "parts": [
                    {
                        "kind": "data",
                        "data": {
                            "title": "Login locked after password reset",
                            "description": "User reports urgent login failure and a locked account.",
                            "category": "account_access",
                        },
                    }
                ]
            },
        },
    }


def main() -> int:
    token = load_gateway_token()

    status_code, card = request_json(f"{GATEWAY_URL}/.well-known/agent-card.json")
    require(status_code == 200, "Agent Card is reachable without auth")
    require(card.get("name") == "Connexin", "Agent Card declares Connexin identity")
    skills = card.get("skills", [])
    require(
        any(skill.get("id") == "ticket_triage" for skill in skills if isinstance(skill, dict)),
        "Agent Card declares ticket_triage skill",
    )
    security_schemes = card.get("securitySchemes", {})
    bearer = security_schemes.get("BearerAuth", {})
    require(
        bearer.get("type") == "http" and bearer.get("scheme") == "bearer",
        "Agent Card declares Bearer auth",
    )

    status_code, _ = request_json(f"{GATEWAY_URL}/a2a", method="POST", payload=a2a_payload())
    require(status_code == 401, "A2A rejects missing token")

    status_code, _ = request_json(
        f"{GATEWAY_URL}/a2a",
        method="POST",
        payload=a2a_payload(),
        token="invalid-token-for-a2a-validation",
    )
    require(status_code == 401, "A2A rejects wrong token")

    status_code, response = request_json(
        f"{GATEWAY_URL}/a2a",
        method="POST",
        payload=a2a_payload(),
        token=token,
    )
    require(status_code == 200, "A2A accepts valid Bearer token")
    require(response.get("status") == "completed", "A2A message/send completed")
    require(bool(response.get("trace_id")), "A2A response includes trace_id")
    require(bool(response.get("task_id")), "A2A response includes task_id")
    result = response.get("result", {}).get("result", {})
    require(result.get("status") in {"approved", "adjusted"}, "A2A response includes reviewed status")
    require(result.get("priority") in {"low", "medium", "high"}, "A2A response includes reviewed priority")
    require(bool(result.get("recommended_action")), "A2A response includes reviewed recommended action")

    ledger = compose_get_ledger()
    trace_events = [
        event
        for event in ledger
        if event.get("trace_id") == response.get("trace_id")
        and event.get("task_id") == response.get("task_id")
        and event.get("status") == "delivered"
    ]
    actual_events = {
        (event.get("sender"), event.get("receiver"), event.get("message_type"))
        for event in trace_events
    }
    require(EXPECTED_EVENTS.issubset(actual_events), "ledger contains A2A ticket workflow events")
    require(direct_worker_to_reviewer_is_blocked(), "direct worker -> reviewer route remains blocked")

    print_result("PASS", "A2A validation completed without printing token values")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
