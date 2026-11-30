import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from uuid import uuid4


ROOT = Path(__file__).resolve().parent.parent
WRAPPER = ROOT / "a2a-local"
DOC = ROOT / "A2A_LOCAL_DEMO.md"
ENV_FILE = ROOT / ".env.a2a.local"
COMPOSE_FILE = ROOT / "docker-compose.a2a-local-simulation.yml"
SERVICES = ("worker_device", "reviewer_device", "transport_router")


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run(args: list[str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, input=input_text, capture_output=True, text=True, check=False)


def compose_args() -> list[str]:
    return ["docker", "compose", "--env-file", str(ENV_FILE), "-f", str(COMPOSE_FILE)]


def read_source() -> str:
    return WRAPPER.read_text(encoding="utf-8")


def check_static() -> None:
    require(WRAPPER.exists(), "a2a-local wrapper exists")
    require(os.access(WRAPPER, os.X_OK), "a2a-local wrapper is executable")
    require(DOC.exists(), "A2A_LOCAL_DEMO.md exists")
    require(ENV_FILE.exists(), ".env.a2a.local exists")
    mode = stat.S_IMODE(ENV_FILE.stat().st_mode)
    require(mode == 0o600, ".env.a2a.local mode is 600")

    source = read_source()
    require("shell=True" not in source, "wrapper does not use shell=True")
    require("os.system" not in source, "wrapper does not use os.system")
    require("eval(" not in source, "wrapper does not use eval")
    require("PROJECT_NAME = \"connexin-a2a-local-simulation\"" in source, "wrapper is scoped to local simulation project")
    require("docker-compose.a2a-local-simulation.yml" in source, "wrapper uses fixed local simulation Compose file")
    require("docker-compose.a2a-connexin-integration.yml" not in source, "wrapper does not control Connexin integration experiment")
    require("a2a-external-edge" not in source, "wrapper does not control external edge experiment")
    require("A2A request sent through transport_router; waiting for response." in source, "demo uses honest wait message")
    require("Worker is thinking" not in source, "demo has no fake worker thinking message")
    require("Reviewer is reviewing" not in source, "demo has no fake reviewer reviewing message")
    require("time.sleep" not in source, "demo has no simulated delays")
    require(".env.a2a.local" in source and ".read_text" not in source, "wrapper does not read private env file contents")
    require("Authorization" not in source, "wrapper contains no literal Authorization header")


def require_running() -> None:
    for service in SERVICES:
        result = run(compose_args() + ["ps", "-q", service])
        require(result.returncode == 0 and bool(result.stdout.strip()), f"{service} container is running")


def check_commands() -> None:
    help_result = run([str(WRAPPER), "help"])
    require(help_result.returncode == 0, "help command succeeds")
    require("No Tailscale" in help_result.stdout, "help states local-only scope")

    status_result = run([str(WRAPPER), "status"])
    require(status_result.returncode == 0, "status command succeeds")
    require("worker_device" in status_result.stdout and "reviewer_device" in status_result.stdout, "status shows simulation services")

    topology_result = run([str(WRAPPER), "topology"])
    require(topology_result.returncode == 0, "topology command succeeds")
    require("10.241.1.10" in topology_result.stdout, "topology reports live worker IP")
    require("10.241.2.10" in topology_result.stdout, "topology reports live reviewer IP")
    require("worker_device and reviewer_device share a network: no" in topology_result.stdout, "topology proves worker/reviewer network separation")

    cards_result = run([str(WRAPPER), "cards"])
    require(cards_result.returncode == 0, "cards command succeeds")
    require("=== worker_device Agent Card ===" in cards_result.stdout, "cards output labels worker_device card")
    require("=== reviewer_device Agent Card ===" in cards_result.stdout, "cards output labels reviewer_device card")
    require("container_ip: 10.241.1.10" in cards_result.stdout, "cards output reports worker endpoint IP")
    require("container_ip: 10.241.2.10" in cards_result.stdout, "cards output reports reviewer endpoint IP")
    require("internal_a2a_port: 19081" in cards_result.stdout, "cards output reports worker endpoint port")
    require("internal_a2a_port: 19082" in cards_result.stdout, "cards output reports reviewer endpoint port")
    require("agent_name: connexin-worker-local" in cards_result.stdout, "cards output reports worker agent name")
    require("agent_name: connexin-reviewer-local" in cards_result.stdout, "cards output reports reviewer agent name")
    require("PASS: Agent Cards were obtained from two different endpoints and ports" in cards_result.stdout, "cards command proves different endpoints and ports")
    require("Authorization" not in cards_result.stdout, "cards output does not print Authorization headers")


def check_cancel_paths() -> None:
    cancel_direction = run([str(WRAPPER), "demo"], input_text="3\n")
    require(cancel_direction.returncode == 0, "demo direction cancel succeeds")
    require("A2A request sent through transport_router" not in cancel_direction.stdout, "direction cancel sends no A2A request")

    cancel_send = run([str(WRAPPER), "demo"], input_text="1\nn\n")
    require(cancel_send.returncode == 0, "demo send cancel succeeds")
    require("Direct path: BLOCKED" in cancel_send.stdout, "demo performs direct-path check before send")
    require("A2A request sent through transport_router" not in cancel_send.stdout, "send cancel sends no A2A request")


def exec_json(service: str, script: str, payload: dict | None = None) -> dict:
    result = run(compose_args() + ["exec", "-T", service, "python3", "-c", script], input_text=json.dumps(payload) if payload is not None else None)
    if result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or f"{service} exec failed")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        fail(f"{service} returned invalid JSON: {exc}")
    raise AssertionError("unreachable")


def check_direct_blocked() -> None:
    script = """
import json
import sys
from urllib import request
url = sys.stdin.read().strip()
try:
    with request.urlopen(url, timeout=2) as response:
        print(json.dumps({"reachable": True, "status": response.status}))
except Exception as exc:
    print(json.dumps({"reachable": False, "error_type": type(exc).__name__}))
"""
    worker_result = run(compose_args() + ["exec", "-T", "worker_device", "python3", "-c", script], input_text="http://10.241.2.10:19082/health")
    reviewer_result = run(compose_args() + ["exec", "-T", "reviewer_device", "python3", "-c", script], input_text="http://10.241.1.10:19081/health")
    require(worker_result.returncode == 0 and json.loads(worker_result.stdout).get("reachable") is False, "worker direct path to reviewer is blocked")
    require(reviewer_result.returncode == 0 and json.loads(reviewer_result.stdout).get("reachable") is False, "reviewer direct path to worker is blocked")


def check_routed_request() -> None:
    trace_id = str(uuid4())
    task_id = str(uuid4())
    payload = {
        "url": "http://10.241.1.254:18080/route/reviewer/a2a",
        "message": {
            "method": "message/send",
            "trace_id": trace_id,
            "task_id": task_id,
            "sender": "connexin-worker-local",
            "receiver": "connexin-reviewer-local",
            "message_type": "connectivity_probe",
            "payload": {"message": "local demo verifier probe"},
        },
    }
    script = """
import json
import os
import sys
import time
from urllib import request
data = json.loads(sys.stdin.read())
token = os.environ.get("A2A_PEER_TOKEN", "")
encoded = json.dumps(data["message"]).encode("utf-8")
req = request.Request(
    data["url"],
    data=encoded,
    headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
    method="POST",
)
started = time.perf_counter()
with request.urlopen(req, timeout=10) as response:
    body = json.loads(response.read().decode("utf-8"))
    print(json.dumps({"http_status": response.status, "latency_ms": round((time.perf_counter() - started) * 1000, 3), "body": body}))
"""
    result = exec_json("worker_device", script, payload)
    body = result["body"]
    require(result["http_status"] == 200, "routed worker to reviewer request succeeds through transport_router")
    require(body.get("trace_id") == trace_id, "routed response trace_id exactly matches request trace_id")
    require(body.get("task_id") == task_id, "routed response task_id exactly matches request task_id")
    require(result.get("latency_ms") is not None, "routed request latency is measured")


def main() -> int:
    check_static()
    require_running()
    check_commands()
    check_cancel_paths()
    check_direct_blocked()
    check_routed_request()
    print_result("PASS", "A2A local demo validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
