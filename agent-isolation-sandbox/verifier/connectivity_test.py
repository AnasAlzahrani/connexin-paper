import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request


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


def http_get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as response:
        return json.loads(response.read().decode("utf-8"))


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
            "import json, urllib.request; "
            f"resp = urllib.request.urlopen('http://127.0.0.1:8080{path}', timeout=5); "
            "print(resp.read().decode())"
        ),
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return json.loads(result.stdout)


def main() -> int:
    token = load_gateway_token()
    health = http_get_json("http://localhost:18080/health")
    if health.get("service") != "gateway" or health.get("status") != "online":
        fail("gateway health check returned an unexpected response")
    print_result("PASS", "gateway health endpoint is reachable")

    status_code, run_test = http_post_json("http://localhost:18080/run-test", {}, token)
    if status_code != 200:
        fail("gateway run-test did not return HTTP 200")
    if not run_test.get("trace_id"):
        fail("gateway run-test response is missing trace_id")
    if not run_test.get("task_id"):
        fail("gateway run-test response is missing task_id")
    if run_test.get("publish_status") != "delivered":
        fail("gateway run-test did not deliver the message")
    print_result("PASS", "gateway run-test delivered a message to message_bus")

    ledger = compose_exec_json("message_bus", "/ledger")
    delivered_event_found = any(
        event.get("sender") == "gateway"
        and event.get("receiver") == "worker"
        and event.get("status") == "delivered"
        and event.get("trace_id") == run_test["trace_id"]
        for event in ledger
    )
    if not delivered_event_found:
        fail("ledger does not contain the expected delivered event")
    print_result("PASS", "ledger records the delivered gateway to worker event")

    metrics = compose_exec_json("message_bus", "/metrics")
    if metrics.get("delivered_messages", 0) < 1:
        fail("metrics did not record any delivered messages")
    if metrics.get("delivery_success_rate", 0) <= 0:
        fail("metrics delivery_success_rate is not greater than zero")
    print_result("PASS", "metrics report delivered messages and a positive success rate")

    print_result("PASS", "connectivity verification completed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        fail(str(exc))
