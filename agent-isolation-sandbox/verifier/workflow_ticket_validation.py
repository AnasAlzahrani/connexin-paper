import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request


GATEWAY_WORKFLOW_URL = "http://localhost:18080/run-ticket-workflow"


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def load_gateway_token() -> str:
    token = os.environ.get("CONNEXIN_GATEWAY_TOKEN")
    if token:
        return token

    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("CONNEXIN_GATEWAY_TOKEN="):
                token = line.split("=", 1)[1].strip()
                if token and not token.startswith("<"):
                    return token

    fail("CONNEXIN_GATEWAY_TOKEN is required for gateway auth validation")


def run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, check=False)


def post_gateway_ticket(payload: dict, token: str) -> dict:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        GATEWAY_WORKFLOW_URL,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode())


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


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def main() -> int:
    token = load_gateway_token()
    ticket = {
        "title": "Login locked after password reset",
        "description": "User reports urgent login failure and a locked account.",
        "category": "account_access",
    }
    response = post_gateway_ticket(ticket, token)

    trace_id = response.get("trace_id")
    task_id = response.get("task_id")
    result = response.get("result", {}).get("result", {})

    require(response.get("status") == "completed", "ticket workflow returned completed status")
    require(bool(trace_id), "ticket workflow response contains trace_id")
    require(bool(task_id), "ticket workflow response contains task_id")
    require(bool(result.get("status")), "ticket workflow result has status")
    require(result.get("priority") in {"low", "medium", "high"}, "ticket workflow result has priority")
    require(bool(result.get("recommended_action")), "ticket workflow result has recommended_action")
    require(result.get("priority") == "high", "rule-based triage assigns high priority for login/locked ticket")

    ledger = compose_get_ledger()
    trace_events = [
        event
        for event in ledger
        if event.get("trace_id") == trace_id and event.get("status") == "delivered"
    ]
    expected_events = {
        ("gateway", "worker", "ticket_triage_request"),
        ("worker", "reviewer", "ticket_triage_draft"),
        ("reviewer", "gateway", "ticket_triage_result"),
    }
    actual_events = {
        (event.get("sender"), event.get("receiver"), event.get("message_type"))
        for event in trace_events
    }
    missing_events = expected_events - actual_events
    require(not missing_events, f"ledger contains ticket workflow events: {sorted(expected_events)}")

    require(direct_worker_to_reviewer_is_blocked(), "direct worker -> reviewer route remains blocked")
    require(
        response.get("message_bus_path")
        == [
            "gateway->message_bus->worker",
            "worker->message_bus->reviewer",
            "reviewer->message_bus->gateway",
        ],
        "workflow response records Message Bus path",
    )

    print_result("PASS", "ticket workflow validation completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
