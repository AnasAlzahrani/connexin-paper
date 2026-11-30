import json
import os
from pathlib import Path
import subprocess
import urllib.request


GATEWAY_WORKFLOW_URL = "http://localhost:18080/run-ticket-workflow"
EXPECTED_DELIVERED_EVENTS = [
    ("gateway", "worker", "ticket_triage_request"),
    ("worker", "reviewer", "ticket_triage_draft"),
    ("reviewer", "gateway", "ticket_triage_result"),
]
EXPECTED_BUS_PATH = [
    "gateway->message_bus->worker",
    "worker->message_bus->reviewer",
    "reviewer->message_bus->gateway",
]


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


def info(message: str) -> None:
    print_result("INFO", message)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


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
    if result.returncode == 0:
        return json.loads(result.stdout)

    info("could not read ledger from running message_bus; falling back to logs/message_ledger.jsonl")
    try:
        ledger_events = []
        with open("logs/message_ledger.jsonl", "r", encoding="utf-8") as ledger_file:
            for line in ledger_file:
                line = line.strip()
                if line:
                    ledger_events.append(json.loads(line))
        return ledger_events
    except OSError as exc:
        fail(f"could not read ledger from message_bus or log file: {exc}")
    except json.JSONDecodeError as exc:
        fail(f"could not parse ledger log file: {exc}")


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


def delivered_key(event: dict) -> tuple[str | None, str | None, str | None]:
    return (
        event.get("sender"),
        event.get("receiver"),
        event.get("message_type"),
    )


def event_sort_key(event: dict) -> str:
    return str(event.get("sent_at") or event.get("ack_at") or "")


def main() -> int:
    token = load_gateway_token()
    ticket = {
        "title": "Payment issue blocks checkout",
        "description": "Customer reports urgent payment failure and checkout is down.",
        "category": "billing",
    }
    response = post_gateway_ticket(ticket, token)
    trace_id = response.get("trace_id")
    task_id = response.get("task_id")
    final_result = response.get("result", {}).get("result", {})

    require(response.get("status") == "completed", "gateway returned completed workflow status")
    require(bool(trace_id), "gateway response contains trace_id")
    require(bool(task_id), "gateway response contains task_id")
    require(bool(final_result), "gateway response contains final reviewed result")
    require(response.get("message_bus_path") == EXPECTED_BUS_PATH, "gateway response records Message Bus path")

    ledger = compose_get_ledger()
    trace_events = [
        event
        for event in ledger
        if event.get("trace_id") == trace_id and event.get("task_id") == task_id
    ]
    require(bool(trace_events), "ledger contains events for workflow trace_id/task_id")

    require(
        all(event.get("trace_id") == trace_id for event in trace_events),
        "all filtered workflow events keep the same trace_id",
    )
    require(
        all(event.get("task_id") == task_id for event in trace_events),
        "all filtered workflow events keep the same task_id",
    )
    require(
        not any(event.get("status") == "denied" for event in trace_events),
        "no denied event is part of the successful workflow trace",
    )

    delivered_events = [
        event for event in trace_events if event.get("status") == "delivered"
    ]
    delivered_keys = {delivered_key(event) for event in delivered_events}
    missing = [event for event in EXPECTED_DELIVERED_EVENTS if event not in delivered_keys]
    require(not missing, f"ledger contains expected delivered workflow events: {EXPECTED_DELIVERED_EVENTS}")

    ordered_delivered = sorted(delivered_events, key=event_sort_key)
    ordered_keys = [delivered_key(event) for event in ordered_delivered]
    expected_positions = [
        ordered_keys.index(expected_event)
        for expected_event in EXPECTED_DELIVERED_EVENTS
        if expected_event in ordered_keys
    ]
    require(expected_positions == sorted(expected_positions), "delivered workflow events preserve expected path order")

    ack_keys = {
        delivered_key(event)
        for event in trace_events
        if event.get("status") == "acked"
    }
    require(
        set(EXPECTED_DELIVERED_EVENTS).issubset(ack_keys),
        "ledger contains ack events for all workflow messages",
    )

    result_events = [
        event
        for event in delivered_events
        if delivered_key(event) == ("reviewer", "gateway", "ticket_triage_result")
    ]
    require(bool(result_events), "ledger contains reviewer -> gateway result event")
    require(final_result.get("status") in {"approved", "adjusted"}, "final result has reviewed status")
    require(final_result.get("priority") in {"low", "medium", "high"}, "final result has reviewed priority")
    require(bool(final_result.get("recommended_action")), "final result has recommended action")
    info("ledger stores workflow event metadata, not payload bodies; exact final payload comparison is not available")

    require(direct_worker_to_reviewer_is_blocked(), "direct worker -> reviewer network route remains blocked")

    print_result("PASS", "workflow trace validation completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
