import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request
from uuid import uuid4


REQUIRED_OLD_FIELDS = {
    "total_events",
    "delivered_messages",
    "denied_messages",
    "acked_messages",
    "delivery_success_rate",
    "denied_rate",
    "trace_ids",
}
REQUIRED_NEW_FIELDS = {
    "route_counts",
    "delivered_by_route",
    "denied_by_route",
    "message_type_counts",
    "denial_reasons",
    "policy_decision_latency_ms",
}


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    sys.exit(1)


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


def http_post_json(url: str, payload: dict, token: str) -> tuple[int, dict]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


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


def compose_get_metrics() -> dict:
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        "message_bus",
        "python3",
        "-c",
        (
            "import urllib.request; "
            "resp = urllib.request.urlopen('http://127.0.0.1:8080/metrics', timeout=5); "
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


def assert_denied(payload: dict, expected_reason: str) -> None:
    status_code, response = compose_post_publish(payload)
    if status_code != 403:
        fail(f"expected HTTP 403 for {expected_reason}, got {status_code}")
    if response.get("status") != "denied":
        fail(f"expected denied status for {expected_reason}")
    if response.get("reason") != expected_reason:
        fail(f"expected reason {expected_reason}, got {response.get('reason')}")
    print_result("PASS", f"generated denied event with reason {expected_reason}")


def main() -> int:
    token = load_gateway_token()
    status_code, run_test = http_post_json("http://localhost:18080/run-test", {}, token)
    if status_code != 200 or run_test.get("publish_status") != "delivered":
        fail("gateway run-test did not generate a delivered event")
    print_result("PASS", "generated delivered event through gateway run-test")

    assert_denied(build_payload("worker", "gateway", "invalid_route_test"), "route_not_allowed")
    assert_denied(build_payload("gateway", "worker", "not_allowed_type"), "message_type_not_allowed")
    assert_denied(build_payload("unknown_agent", "worker", "test_message"), "unknown_sender")
    assert_denied(build_payload("gateway", "unknown_agent", "test_message"), "unknown_receiver")

    metrics = compose_get_metrics()
    missing_old_fields = sorted(REQUIRED_OLD_FIELDS - set(metrics))
    if missing_old_fields:
        fail(f"metrics missing existing fields: {missing_old_fields}")
    print_result("PASS", "existing metrics fields are present")

    missing_new_fields = sorted(REQUIRED_NEW_FIELDS - set(metrics))
    if missing_new_fields:
        fail(f"metrics missing advanced fields: {missing_new_fields}")
    print_result("PASS", "advanced metrics fields are present")

    latency = metrics.get("policy_decision_latency_ms")
    if not isinstance(latency, dict):
        fail("policy_decision_latency_ms must be an object")
    if latency.get("count", 0) < 1:
        fail("policy_decision_latency_ms.count must be at least 1")
    print_result("PASS", "policy decision latency metrics are populated")

    for field in ("route_counts", "delivered_by_route", "denied_by_route", "message_type_counts", "denial_reasons"):
        if not isinstance(metrics.get(field), dict):
            fail(f"{field} must be an object")
    print_result("PASS", "breakdown metrics are objects")

    if metrics["denial_reasons"].get("route_not_allowed", 0) < 1:
        fail("denial_reasons does not include route_not_allowed")
    if metrics["denial_reasons"].get("message_type_not_allowed", 0) < 1:
        fail("denial_reasons does not include message_type_not_allowed")
    if metrics["denial_reasons"].get("unknown_sender", 0) < 1:
        fail("denial_reasons does not include unknown_sender")
    if metrics["denial_reasons"].get("unknown_receiver", 0) < 1:
        fail("denial_reasons does not include unknown_receiver")
    print_result("PASS", "denial reason metrics include expected reasons")

    print_result("PASS", "metrics validation completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
