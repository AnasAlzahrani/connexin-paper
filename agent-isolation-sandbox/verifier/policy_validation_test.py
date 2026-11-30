import json
import subprocess
import sys
from uuid import uuid4


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    sys.exit(1)


def compose_post_publish(payload: dict) -> tuple[int, dict]:
    payload_json = json.dumps(payload)
    script = f"""
import urllib.error
import urllib.request

payload = {payload_json!r}.encode("utf-8")
request = urllib.request.Request(
    "http://127.0.0.1:8080/publish",
    data=payload,
    headers={{"Content-Type": "application/json"}},
    method="POST",
)

try:
    response = urllib.request.urlopen(request, timeout=5)
    print(response.status)
    print(response.read().decode())
except urllib.error.HTTPError as exc:
    print(exc.code)
    print(exc.read().decode())
"""
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "message_bus",
        "python3",
        "-c",
        script,
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())

    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        raise RuntimeError("unexpected publish response format")
    return int(lines[0]), json.loads(lines[1])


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
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return json.loads(result.stdout)


def build_payload(sender: str, receiver: str, message_type: str) -> dict:
    return {
        "trace_id": str(uuid4()),
        "task_id": str(uuid4()),
        "sender": sender,
        "receiver": receiver,
        "message_type": message_type,
        "payload": {},
    }


def assert_denied(
    payload: dict,
    expected_reason: str,
    denied_trace_ids: set[str],
) -> None:
    status_code, response = compose_post_publish(payload)
    if status_code != 403:
        fail(f"expected HTTP 403 for {expected_reason}, got {status_code}")
    if response.get("status") != "denied":
        fail(f"expected denied status for {expected_reason}")
    if response.get("reason") != expected_reason:
        fail(f"expected reason {expected_reason}, got {response.get('reason')}")
    denied_trace_ids.add(payload["trace_id"])
    print_result("PASS", f"denied publish with reason {expected_reason}")


def main() -> int:
    allowed_payload = build_payload("gateway", "worker", "test_message")
    status_code, response = compose_post_publish(allowed_payload)
    if status_code != 200:
        fail(f"allowed route returned HTTP {status_code}")
    if response.get("status") != "delivered":
        fail("allowed route did not return delivered status")
    print_result("PASS", "policy-backed allowed route delivered")

    denied_trace_ids: set[str] = set()
    assert_denied(
        build_payload("worker", "gateway", "invalid_route_test"),
        "route_not_allowed",
        denied_trace_ids,
    )
    assert_denied(
        build_payload("gateway", "worker", "not_allowed_type"),
        "message_type_not_allowed",
        denied_trace_ids,
    )
    assert_denied(
        build_payload("unknown_agent", "worker", "test_message"),
        "unknown_sender",
        denied_trace_ids,
    )
    assert_denied(
        build_payload("gateway", "unknown_agent", "test_message"),
        "unknown_receiver",
        denied_trace_ids,
    )

    ledger = compose_get_ledger()
    missing_denied_events = [
        trace_id
        for trace_id in denied_trace_ids
        if not any(
            event.get("trace_id") == trace_id and event.get("status") == "denied"
            for event in ledger
        )
    ]
    if missing_denied_events:
        fail(f"ledger is missing denied events for traces: {missing_denied_events}")
    print_result("PASS", "ledger records policy-denied events")

    print_result("PASS", "policy validation completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
