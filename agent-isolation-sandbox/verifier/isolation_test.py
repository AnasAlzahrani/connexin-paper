import json
import subprocess
import sys
import urllib.error


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    sys.exit(1)


def compose_http_get(service: str, url: str) -> subprocess.CompletedProcess[str]:
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        service,
        "python3",
        "-c",
        (
            "import urllib.request; "
            f"resp = urllib.request.urlopen('{url}', timeout=5); "
            "print(resp.status)"
        ),
    ]
    return subprocess.run(command, capture_output=True, text=True, check=False)


def compose_http_post(service: str, path: str, payload: dict) -> tuple[int, dict]:
    payload_json = json.dumps(payload)
    script = f"""
import urllib.error
import urllib.request

payload = {payload_json!r}.encode("utf-8")
request = urllib.request.Request(
    "http://127.0.0.1:8080{path}",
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
        service,
        "python3",
        "-c",
        script,
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())

    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        raise RuntimeError("unexpected response format from docker compose exec")
    return int(lines[0]), json.loads(lines[1])


def compose_exec_json(service: str, path: str) -> dict | list:
    command = [
        "docker",
        "compose",
        "exec",
        "-T",
        service,
        "python3",
        "-c",
        (
            "import urllib.request; "
            f"resp = urllib.request.urlopen('http://127.0.0.1:8080{path}', timeout=5); "
            "print(resp.read().decode())"
        ),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return json.loads(result.stdout)


def main() -> int:
    worker_to_reviewer = compose_http_get("worker", "http://reviewer:8080/health")
    if worker_to_reviewer.returncode == 0:
        fail("worker reached reviewer directly")
    print_result("PASS", "worker cannot reach reviewer directly")

    reviewer_to_worker = compose_http_get("reviewer", "http://worker:8080/health")
    if reviewer_to_worker.returncode == 0:
        fail("reviewer reached worker directly")
    print_result("PASS", "reviewer cannot reach worker directly")

    worker_to_bus = compose_http_get("worker", "http://message_bus:8080/health")
    if worker_to_bus.returncode != 0:
        fail("worker could not reach message_bus")
    print_result("PASS", "worker can reach message_bus")

    invalid_payload = {
        "trace_id": "invalid-route-trace",
        "task_id": "invalid-route-task",
        "sender": "worker",
        "receiver": "gateway",
        "message_type": "invalid_route_test",
        "payload": {},
    }
    status_code, response = compose_http_post("message_bus", "/publish", invalid_payload)
    if status_code != 403:
        fail("invalid publish route did not return HTTP 403")
    if response.get("status") != "denied":
        fail("invalid publish route did not return denied status")
    print_result("PASS", "message_bus denies invalid worker to gateway route")

    ledger = compose_exec_json("message_bus", "/ledger")
    denied_event_found = any(
        event.get("sender") == "worker"
        and event.get("receiver") == "gateway"
        and event.get("status") == "denied"
        and event.get("reason") == "route_not_allowed"
        for event in ledger
    )
    if not denied_event_found:
        fail("ledger does not contain the denied invalid route event")
    print_result("PASS", "ledger records denied route attempts")

    print_result("PASS", "isolation verification completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
