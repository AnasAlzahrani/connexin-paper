import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "docker-compose.a2a-connexin-integration.yml"
ENV_FILE = ROOT / ".env.a2a.connexin"
ENV_EXAMPLE = ROOT / ".env.a2a.connexin.example"
DOC_FILE = ROOT / "A2A_CONNEXIN_INTEGRATION.md"
CLIENT_FILE = ROOT / "a2a_connexin_peer" / "manual_client.py"
DOCKERFILE = ROOT / "a2a_connexin_peer" / "Dockerfile"

PROJECT = "connexin-a2a-connexin-integration"
SERVICE = "external_peer"
BASELINE_SERVICES = {"gateway", "message_bus", "worker", "reviewer"}
BASELINE_NETWORKS = {"agent-isolation-sandbox_gateway_net", "agent-isolation-sandbox_alpha_net", "agent-isolation-sandbox_beta_net"}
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


def run(args: list[str], check: bool = False) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or f"command failed: {' '.join(args[:3])}")
    return result


def compose_args() -> list[str]:
    return ["docker", "compose", "--env-file", str(ENV_FILE), "-f", str(COMPOSE_FILE)]


def compose_config() -> dict:
    env = os.environ.copy()
    if ENV_FILE.exists():
        args = compose_args() + ["config", "--format", "json"]
    else:
        env["CONNEXIN_GATEWAY_TOKEN"] = "<redacted-connexin-gateway-token>"
        args = ["docker", "compose", "-f", str(COMPOSE_FILE), "config", "--format", "json"]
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


def no_obvious_secret(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    return not any(marker in text for marker in FORBIDDEN_SECRET_MARKERS)


def validate_static() -> None:
    for path in (COMPOSE_FILE, ENV_EXAMPLE, DOC_FILE, CLIENT_FILE, DOCKERFILE):
        require(path.exists(), f"{path.relative_to(ROOT)} exists")
        require(no_obvious_secret(path), f"{path.relative_to(ROOT)} contains no obvious secret values")

    config = compose_config()
    require(config.get("name") == PROJECT, "Compose project name is correct")
    services = config.get("services", {})
    require(set(services) == {SERVICE}, "only external_peer service is defined")
    peer = services[SERVICE]
    networks = service_networks(peer)
    require(networks == {"connexin_a2a_peer_net"}, "external peer uses only its experimental network")
    require(not (networks & BASELINE_NETWORKS), "external peer is not attached to baseline networks")
    require(not peer.get("ports"), "external peer publishes no host ports")
    require(peer.get("network_mode") != "host", "external peer does not use host networking")
    require(peer.get("privileged") is not True, "external peer is not privileged")
    require("ALL" in peer.get("cap_drop", []), "external peer drops all capabilities")
    require("no-new-privileges:true" in peer.get("security_opt", []), "external peer has no-new-privileges")
    require(peer.get("read_only") is True, "external peer has read_only filesystem")
    require("/tmp" in peer.get("tmpfs", []), "external peer has /tmp tmpfs")
    require(peer.get("mem_limit") is not None, "external peer has memory limit")
    require(peer.get("cpus") is not None, "external peer has CPU limit")
    require(peer.get("pids_limit") is not None, "external peer has PID limit")
    mounts = json.dumps(peer.get("volumes", []), sort_keys=True)
    require("/var/run/docker.sock" not in mounts, "external peer does not mount Docker socket")
    require("/root" not in mounts and "/etc" not in mounts and "/home" not in mounts, "external peer has no sensitive host mounts")
    env = service_env(peer)
    require(env.get("CONNEXIN_A2A_BASE_URL") == "http://host.docker.internal:18080", "external peer targets only Gateway host port 18080")
    require("CONNEXIN_GATEWAY_TOKEN" in env, "external peer receives only required Gateway token variable")


def container_id() -> str:
    result = run(compose_args() + ["ps", "-q", SERVICE], check=True)
    cid = result.stdout.strip()
    require(bool(cid), "external_peer container is running")
    return cid


def inspect_container(cid: str) -> dict:
    result = run(["docker", "inspect", cid], check=True)
    return json.loads(result.stdout)[0]


def exec_json(script: str) -> dict:
    result = run(compose_args() + ["exec", "-T", SERVICE, "python3", "-c", script])
    if result.returncode != 0:
        fail(result.stderr.strip() or result.stdout.strip() or "external_peer exec failed")
    return json.loads(result.stdout)


def validate_live() -> None:
    require(ENV_FILE.exists(), ".env.a2a.connexin exists for live validation")
    require(oct(ENV_FILE.stat().st_mode & 0o777) == "0o600", ".env.a2a.connexin has mode 600")
    cid = container_id()
    details = inspect_container(cid)
    networks = set(details["NetworkSettings"]["Networks"])
    require(networks == {f"{PROJECT}_connexin_a2a_peer_net"}, "external peer is only on its project network")
    require(not (networks & BASELINE_NETWORKS), "external peer shares no baseline Docker networks")

    isolation = exec_json(
        """
import json, socket
from urllib import request
names = ["gateway", "message_bus", "worker", "reviewer"]
result = {}
for name in names:
    item = {"dns": "blocked", "http": "blocked"}
    try:
        socket.gethostbyname(name)
        item["dns"] = "resolved"
    except Exception:
        pass
    try:
        request.urlopen(f"http://{name}:8080/health", timeout=2)
        item["http"] = "reachable"
    except Exception:
        pass
    result[name] = item
print(json.dumps(result))
"""
    )
    for name in ("message_bus", "worker", "reviewer"):
        require(isolation[name]["dns"] == "blocked" and isolation[name]["http"] == "blocked", f"external peer cannot resolve or directly reach {name}")
    require(isolation["gateway"]["dns"] == "blocked" and isolation["gateway"]["http"] == "blocked", "external peer does not use baseline gateway Docker service name")

    agent_card = exec_json(
        """
import json
from urllib import request
with request.urlopen("http://host.docker.internal:18080/.well-known/agent-card.json", timeout=10) as response:
    body = json.loads(response.read().decode())
print(json.dumps({"status": response.status, "name": body.get("name"), "skills": [s.get("id") for s in body.get("skills", []) if isinstance(s, dict)]}))
"""
    )
    require(agent_card.get("status") == 200, "Agent Card route is reachable through Gateway host port")
    require(agent_card.get("name") == "Connexin", "Agent Card identifies Connexin")
    require("ticket_triage" in agent_card.get("skills", []), "Agent Card declares ticket_triage skill")

    auth = exec_json(
        """
import json
from urllib import error, request
payload = json.dumps({"method":"message/send","skill":"ticket_triage","params":{"ticket":{"title":"Auth check","description":"Auth check only"}}}).encode()
def post(headers):
    req = request.Request("http://host.docker.internal:18080/a2a", data=payload, headers=headers, method="POST")
    try:
        with request.urlopen(req, timeout=10) as response:
            return response.status
    except error.HTTPError as exc:
        return exc.code
print(json.dumps({
    "missing": post({"Content-Type":"application/json"}),
    "wrong": post({"Content-Type":"application/json", "Authorization":"Bearer wrong-token-for-phase-2b-a"}),
}))
"""
    )
    require(auth.get("missing") == 401, "missing Bearer token returns 401")
    require(auth.get("wrong") == 401, "wrong Bearer token returns 401")

    logs = run(compose_args() + ["logs", "--no-color", SERVICE], check=True)
    log_text = logs.stdout + logs.stderr
    require("Authorization:" not in log_text and "Bearer " not in log_text, "experimental logs contain no Authorization header markers")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--static-only", action="store_true")
    args = parser.parse_args()
    validate_static()
    if args.static_only:
        print_result("PASS", "Phase 2B-A static validation completed")
        return 0
    validate_live()
    print_result("PASS", "Phase 2B-A pre-manual validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
