import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "docker-compose.a2a-local-simulation.yml"
ENV_FILE = ROOT / ".env.a2a.local"
ENV_EXAMPLE = ROOT / ".env.a2a.local.example"
DOC_FILE = ROOT / "A2A_LOCAL_SIMULATION.md"
ROUTER_FILE = ROOT / "a2a_local" / "transport_router.py"
ROUTER_DOCKERFILE = ROOT / "a2a_local" / "Dockerfile"

SERVICES = {"worker_device", "reviewer_device", "transport_router"}
APP_SERVICES = {"worker_device", "reviewer_device"}
EXPECTED_NETWORKS = {"worker_local_net", "reviewer_local_net"}
FORBIDDEN_SECRET_MARKERS = ("tskey-",)


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run_command(args: list[str], check: bool = False) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or f"command failed: {' '.join(args[:3])}")
    return result


def compose_args() -> list[str]:
    args = ["docker", "compose"]
    if ENV_FILE.exists():
        args.extend(["--env-file", str(ENV_FILE)])
    args.extend(["-f", str(COMPOSE_FILE)])
    return args


def compose_config() -> dict:
    env = os.environ.copy()
    if not ENV_FILE.exists():
        env.update(
            {
                "A2A_WORKER_LOCAL_TOKEN": "<redacted-worker-local-token>",
                "A2A_REVIEWER_LOCAL_TOKEN": "<redacted-reviewer-local-token>",
            }
        )
        args = ["docker", "compose", "-f", str(COMPOSE_FILE), "config", "--format", "json"]
    else:
        args = compose_args() + ["config", "--format", "json"]
    result = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or "docker compose config failed")
    return json.loads(result.stdout)


def service_env(service: dict) -> dict:
    values = service.get("environment", {})
    if isinstance(values, dict):
        return values
    parsed = {}
    for item in values:
        if "=" in item:
            key, value = item.split("=", 1)
            parsed[key] = value
    return parsed


def service_networks(service: dict) -> set[str]:
    values = service.get("networks", {})
    if isinstance(values, dict):
        return set(values)
    return set(values)


def has_no_real_secret(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    return not any(marker in text for marker in FORBIDDEN_SECRET_MARKERS)


def validate_static() -> dict:
    for path in (COMPOSE_FILE, ENV_EXAMPLE, DOC_FILE, ROUTER_FILE, ROUTER_DOCKERFILE):
        require(path.exists(), f"{path.relative_to(ROOT)} exists")
        require(has_no_real_secret(path), f"{path.relative_to(ROOT)} contains no obvious secret values")

    config = compose_config()
    require(config.get("name") == "connexin-a2a-local-simulation", "Compose project name is connexin-a2a-local-simulation")

    services = config.get("services", {})
    networks = config.get("networks", {})
    require(SERVICES.issubset(services), "worker, reviewer, and transport router services exist")
    require(EXPECTED_NETWORKS.issubset(networks), "worker and reviewer simulation networks exist")

    worker = services["worker_device"]
    reviewer = services["reviewer_device"]
    router = services["transport_router"]
    require(service_networks(worker) == {"worker_local_net"}, "worker is attached only to worker_local_net")
    require(service_networks(reviewer) == {"reviewer_local_net"}, "reviewer is attached only to reviewer_local_net")
    require(service_networks(router) == EXPECTED_NETWORKS, "transport router is the only service attached to both networks")

    for name, service in services.items():
        require(service.get("privileged") is not True, f"{name} is not privileged")
        require("ALL" in service.get("cap_drop", []), f"{name} drops all capabilities")
        require("no-new-privileges:true" in service.get("security_opt", []), f"{name} has no-new-privileges")
        require(service.get("read_only") is True, f"{name} has read_only root filesystem")
        require("/tmp" in service.get("tmpfs", []), f"{name} has /tmp tmpfs")
        require(service.get("mem_limit") is not None, f"{name} has memory limit")
        require(service.get("cpus") is not None, f"{name} has CPU limit")
        require(service.get("pids_limit") is not None, f"{name} has PID limit")
        require(not service.get("ports"), f"{name} has no host-published ports")
        mounts = json.dumps(service.get("volumes", []), sort_keys=True)
        require("/var/run/docker.sock" not in mounts, f"{name} does not mount Docker socket")
        require('"/root' not in mounts and '"/etc' not in mounts and '"/home' not in mounts, f"{name} has no sensitive host mounts")

    worker_env = service_env(worker)
    reviewer_env = service_env(reviewer)
    require(urlparse(worker_env.get("A2A_PEER_URL", "")).hostname == "10.241.1.254", "worker calls local router on worker subnet")
    require(urlparse(reviewer_env.get("A2A_PEER_URL", "")).hostname == "10.241.2.254", "reviewer calls local router on reviewer subnet")
    require("reviewer_device" not in worker_env.get("A2A_PEER_URL", ""), "worker peer URL is not Docker reviewer service name")
    require("worker_device" not in reviewer_env.get("A2A_PEER_URL", ""), "reviewer peer URL is not Docker worker service name")
    return config


def container_id(service: str) -> str:
    result = run_command(compose_args() + ["ps", "-q", service], check=True)
    cid = result.stdout.strip()
    require(bool(cid), f"{service} container is running")
    return cid


def inspect_container(cid: str) -> dict:
    result = run_command(["docker", "inspect", cid], check=True)
    return json.loads(result.stdout)[0]


def exec_service(service: str, script: str) -> subprocess.CompletedProcess[str]:
    return run_command(compose_args() + ["exec", "-T", service, "python3", "-c", script])


def exec_json(service: str, script: str) -> dict:
    result = exec_service(service, script)
    if result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or f"{service} exec failed")
    return json.loads(result.stdout)


def validate_live() -> None:
    cids = {service: container_id(service) for service in SERVICES}
    inspections = {service: inspect_container(cid) for service, cid in cids.items()}

    worker_networks = inspections["worker_device"]["NetworkSettings"]["Networks"]
    reviewer_networks = inspections["reviewer_device"]["NetworkSettings"]["Networks"]
    router_networks = inspections["transport_router"]["NetworkSettings"]["Networks"]
    worker_ip = worker_networks[next(iter(worker_networks))]["IPAddress"]
    reviewer_ip = reviewer_networks[next(iter(reviewer_networks))]["IPAddress"]

    require(worker_ip == "10.241.1.10", "worker has expected private IP 10.241.1.10")
    require(reviewer_ip == "10.241.2.10", "reviewer has expected private IP 10.241.2.10")
    require(worker_ip.split(".")[:3] != reviewer_ip.split(".")[:3], "worker and reviewer are on different subnets")
    require(set(worker_networks).isdisjoint(set(reviewer_networks)), "worker and reviewer share no Docker network")
    require(set(router_networks) == set(worker_networks) | set(reviewer_networks), "router bridges only the two simulation networks")

    for service in APP_SERVICES | {"transport_router"}:
        uid = exec_service(service, "import os; print(os.getuid())")
        require(uid.returncode == 0 and uid.stdout.strip() != "0", f"{service} runs as non-root")

    direct_worker = exec_json(
        "worker_device",
        """
import json, socket
from urllib import request
result = {"dns": None, "http_by_name": None, "http_by_ip": None}
try:
    socket.gethostbyname("reviewer_device")
    result["dns"] = "resolved"
except Exception:
    result["dns"] = "blocked"
for key, url in (("http_by_name", "http://reviewer_device:19082/health"), ("http_by_ip", "http://10.241.2.10:19082/health")):
    try:
        request.urlopen(url, timeout=2)
        result[key] = "reachable"
    except Exception:
        result[key] = "blocked"
print(json.dumps(result))
""",
    )
    require(all(value == "blocked" for value in direct_worker.values()), "worker cannot resolve or reach reviewer directly")

    direct_reviewer = exec_json(
        "reviewer_device",
        """
import json, socket
from urllib import request
result = {"dns": None, "http_by_name": None, "http_by_ip": None}
try:
    socket.gethostbyname("worker_device")
    result["dns"] = "resolved"
except Exception:
    result["dns"] = "blocked"
for key, url in (("http_by_name", "http://worker_device:19081/health"), ("http_by_ip", "http://10.241.1.10:19081/health")):
    try:
        request.urlopen(url, timeout=2)
        result[key] = "reachable"
    except Exception:
        result[key] = "blocked"
print(json.dumps(result))
""",
    )
    require(all(value == "blocked" for value in direct_reviewer.values()), "reviewer cannot resolve or reach worker directly")

    worker_card = exec_json(
        "worker_device",
        """
import json
from urllib import request
with request.urlopen("http://10.241.1.254:18080/route/reviewer/.well-known/agent-card.json?sender=worker", timeout=5) as response:
    print(json.dumps({"status": response.status, "latency": response.headers.get("X-Transport-Latency-Ms"), "body": json.loads(response.read().decode())}))
""",
    )
    require(worker_card["status"] == 200 and worker_card["body"].get("name") == "connexin-reviewer-local", "worker fetches reviewer Agent Card through router")

    reviewer_card = exec_json(
        "reviewer_device",
        """
import json
from urllib import request
with request.urlopen("http://10.241.2.254:18080/route/worker/.well-known/agent-card.json?sender=reviewer", timeout=5) as response:
    print(json.dumps({"status": response.status, "latency": response.headers.get("X-Transport-Latency-Ms"), "body": json.loads(response.read().decode())}))
""",
    )
    require(reviewer_card["status"] == 200 and reviewer_card["body"].get("name") == "connexin-worker-local", "reviewer fetches worker Agent Card through router")

    auth_result = exec_json(
        "worker_device",
        """
import json, os
from urllib import error, request
payload = json.dumps({"method":"message/send","trace_id":"auth-trace","task_id":"auth-task","sender":"connexin-worker-local","receiver":"connexin-reviewer-local"}).encode()
url = "http://10.241.1.254:18080/route/reviewer/a2a"
def post(headers):
    req = request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with request.urlopen(req, timeout=5) as response:
            return response.status
    except error.HTTPError as exc:
        return exc.code
print(json.dumps({
    "missing": post({"Content-Type":"application/json"}),
    "wrong": post({"Content-Type":"application/json", "Authorization":"Bearer wrong-token"}),
}))
""",
    )
    require(auth_result["missing"] == 401, "missing Bearer token returns 401")
    require(auth_result["wrong"] == 401, "wrong Bearer token returns 401")

    exact_worker_to_reviewer = exec_json(
        "worker_device",
        """
import json, os
from urllib import request
sent = {
    "method": "message/send",
    "trace_id": "local-sim-worker-to-reviewer-trace",
    "task_id": "local-sim-worker-to-reviewer-task",
    "sender": "connexin-worker-local",
    "receiver": "connexin-reviewer-local",
    "message_type": "connectivity_probe",
    "payload": {"probe": "trace_task_equality"},
}
req = request.Request(
    "http://10.241.1.254:18080/route/reviewer/a2a",
    data=json.dumps(sent).encode(),
    headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + os.environ["A2A_PEER_TOKEN"],
    },
    method="POST",
)
with request.urlopen(req, timeout=10) as response:
    body = json.loads(response.read().decode())
    print(json.dumps({
        "sent_trace_id": sent["trace_id"],
        "sent_task_id": sent["task_id"],
        "returned_trace_id": body.get("trace_id"),
        "returned_task_id": body.get("task_id"),
        "status": body.get("status"),
        "latency_ms": response.headers.get("X-Transport-Latency-Ms"),
    }))
""",
    )
    exact_reviewer_to_worker = exec_json(
        "reviewer_device",
        """
import json, os
from urllib import request
sent = {
    "method": "message/send",
    "trace_id": "local-sim-reviewer-to-worker-trace",
    "task_id": "local-sim-reviewer-to-worker-task",
    "sender": "connexin-reviewer-local",
    "receiver": "connexin-worker-local",
    "message_type": "connectivity_probe",
    "payload": {"probe": "trace_task_equality"},
}
req = request.Request(
    "http://10.241.2.254:18080/route/worker/a2a",
    data=json.dumps(sent).encode(),
    headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + os.environ["A2A_PEER_TOKEN"],
    },
    method="POST",
)
with request.urlopen(req, timeout=10) as response:
    body = json.loads(response.read().decode())
    print(json.dumps({
        "sent_trace_id": sent["trace_id"],
        "sent_task_id": sent["task_id"],
        "returned_trace_id": body.get("trace_id"),
        "returned_task_id": body.get("task_id"),
        "status": body.get("status"),
        "latency_ms": response.headers.get("X-Transport-Latency-Ms"),
    }))
""",
    )

    for label, result in (
        ("worker -> reviewer", exact_worker_to_reviewer),
        ("reviewer -> worker", exact_reviewer_to_worker),
    ):
        require(result.get("status") == "delivered", f"{label} exact-ID A2A message/send succeeds")
        require(result.get("returned_trace_id") == result.get("sent_trace_id"), f"{label} returned trace_id exactly equals sent trace_id")
        require(result.get("returned_task_id") == result.get("sent_task_id"), f"{label} returned task_id exactly equals sent task_id")
        require(result.get("latency_ms") is not None, f"{label} exact-ID transport latency is recorded")

    worker_to_reviewer = exec_json(
        "worker_device",
        """
import json
from urllib import request
req = request.Request("http://127.0.0.1:19081/probe/peer", headers={"Authorization":"Bearer " + __import__("os").environ["A2A_AGENT_TOKEN"]})
with request.urlopen(req, timeout=10) as response:
    print(json.dumps(json.loads(response.read().decode())))
""",
    )
    reviewer_to_worker = exec_json(
        "reviewer_device",
        """
import json
from urllib import request
req = request.Request("http://127.0.0.1:19082/probe/peer", headers={"Authorization":"Bearer " + __import__("os").environ["A2A_AGENT_TOKEN"]})
with request.urlopen(req, timeout=10) as response:
    print(json.dumps(json.loads(response.read().decode())))
""",
    )

    for label, result in (("worker -> reviewer", worker_to_reviewer), ("reviewer -> worker", reviewer_to_worker)):
        peer = result.get("peer_response", {})
        require(result.get("status") == "completed", f"{label} probe status is completed")
        require(peer.get("status") == "delivered", f"{label} A2A message/send succeeds")
        require(peer.get("trace_id") is not None, f"{label} trace_id is present")
        require(peer.get("task_id") is not None, f"{label} task_id is present")
        require(result.get("latency_ms") is not None, f"{label} latency_ms is recorded")
        print_result("INFO", f"{label} latency_ms={result.get('latency_ms')}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--static-only", action="store_true")
    args = parser.parse_args()

    validate_static()
    if args.static_only:
        print_result("PASS", "A2A local simulation static validation completed")
        return 0

    require(ENV_FILE.exists(), ".env.a2a.local exists for live validation")
    validate_live()
    print_result("PASS", "A2A local simulation live validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
