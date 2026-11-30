import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "docker-compose.a2a-tailscale.yml"
ENV_EXAMPLE = ROOT / ".env.a2a.example"
APP_FILE = ROOT / "a2a_experiment" / "probe_app.py"
DOC_FILE = ROOT / "A2A_TAILSCALE_PHASE1_SPIKE.md"


REQUIRED_FILES = (
    COMPOSE_FILE,
    ENV_EXAMPLE,
    APP_FILE,
    ROOT / "a2a_experiment" / "Dockerfile",
    DOC_FILE,
)
REQUIRED_SERVICES = {
    "worker_tailscale",
    "worker_a2a",
    "reviewer_tailscale",
    "reviewer_a2a",
}
FORBIDDEN_SECRET_PREFIXES = ("tskey-",)
TAILSCALE_IDENTITIES = {"connexin-worker-a2a", "connexin-reviewer-a2a"}


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def no_real_secrets_in_file(path: Path) -> bool:
    text = read_text(path)
    return not any(prefix in text for prefix in FORBIDDEN_SECRET_PREFIXES)


def compose_config_json() -> dict:
    env = os.environ.copy()
    env.update(
        {
            "TS_AUTHKEY_WORKER_A2A": "<redacted-worker-auth-key>",
            "TS_AUTHKEY_REVIEWER_A2A": "<redacted-reviewer-auth-key>",
            "A2A_WORKER_TOKEN": "<redacted-worker-token>",
            "A2A_REVIEWER_TOKEN": "<redacted-reviewer-token>",
            "A2A_WORKER_URL": "http://connexin-worker-a2a:19081/a2a",
            "A2A_REVIEWER_URL": "http://connexin-reviewer-a2a:19082/a2a",
        }
    )
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            str(COMPOSE_FILE),
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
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


def service_mounts(service: dict) -> str:
    return json.dumps(service.get("volumes", []), sort_keys=True)


def target_host(url: str) -> str:
    return urlparse(url).hostname or ""


def main() -> int:
    for path in REQUIRED_FILES:
        require(path.exists(), f"{path.relative_to(ROOT)} exists")
        require(no_real_secrets_in_file(path), f"{path.relative_to(ROOT)} contains no obvious secret values")

    config = compose_config_json()
    require(config.get("name") == "connexin-a2a-experiment", "Compose project name is connexin-a2a-experiment")

    services = config.get("services", {})
    require(REQUIRED_SERVICES.issubset(services), "all Phase 1 services are present")

    networks = config.get("networks", {})
    require("worker_a2a_net" in networks, "worker isolated Docker network exists")
    require("reviewer_a2a_net" in networks, "reviewer isolated Docker network exists")

    worker_ts = services["worker_tailscale"]
    reviewer_ts = services["reviewer_tailscale"]
    worker_app = services["worker_a2a"]
    reviewer_app = services["reviewer_a2a"]

    require(worker_app.get("network_mode") == "service:worker_tailscale", "worker app shares only worker Tailscale namespace")
    require(reviewer_app.get("network_mode") == "service:reviewer_tailscale", "reviewer app shares only reviewer Tailscale namespace")
    require(service_networks(worker_ts) == {"worker_a2a_net"}, "worker sidecar is only on worker_a2a_net")
    require(service_networks(reviewer_ts) == {"reviewer_a2a_net"}, "reviewer sidecar is only on reviewer_a2a_net")

    for name, service in services.items():
        require(service.get("privileged") is not True, f"{name} is not privileged")
        require("ALL" in service.get("cap_drop", []), f"{name} drops all Linux capabilities")
        require("no-new-privileges:true" in service.get("security_opt", []), f"{name} has no-new-privileges")
        require(service.get("read_only") is True, f"{name} has read_only root filesystem")
        require(not service.get("ports"), f"{name} has no host-published ports")

    for name, service in (("worker_tailscale", worker_ts), ("reviewer_tailscale", reviewer_ts)):
        env_values = service_env(service)
        require(env_values.get("TS_USERSPACE") == "true", f"{name} uses Tailscale userspace networking")
        require(env_values.get("TS_STATE_DIR") == "/var/lib/tailscale", f"{name} uses persistent TS_STATE_DIR")
        require(env_values.get("TS_AUTH_ONCE") == "true", f"{name} uses stable auth-once identity behavior")
        has_http_proxy = bool(env_values.get("TS_OUTBOUND_HTTP_PROXY_LISTEN"))
        has_socks_proxy = bool(env_values.get("TS_SOCKS5_SERVER"))
        require(has_http_proxy or has_socks_proxy, f"{name} has explicit outbound userspace proxy")
        has_dest_forward = env_values.get("TS_DEST_IP") == "127.0.0.1"
        has_serve_config = bool(env_values.get("TS_SERVE_CONFIG"))
        require(has_dest_forward or has_serve_config, f"{name} has explicit inbound userspace forwarding")
        require("/var/lib/tailscale" in service_mounts(service), f"{name} has persistent Tailscale state volume")
        require("NET_ADMIN" not in service.get("cap_add", []), f"{name} does not add NET_ADMIN")
        devices = json.dumps(service.get("devices", []))
        require("/dev/net/tun" not in devices, f"{name} does not mount /dev/net/tun")

    worker_env = service_env(worker_app)
    reviewer_env = service_env(reviewer_app)
    require(worker_env.get("A2A_OUTBOUND_HTTP_PROXY") == "http://127.0.0.1:1055", "worker app uses its sidecar HTTP proxy")
    require(reviewer_env.get("A2A_OUTBOUND_HTTP_PROXY") == "http://127.0.0.1:1055", "reviewer app uses its sidecar HTTP proxy")
    require("NO_PROXY" not in worker_env and "no_proxy" not in worker_env, "worker app does not bypass peer proxy with NO_PROXY")
    require("NO_PROXY" not in reviewer_env and "no_proxy" not in reviewer_env, "reviewer app does not bypass peer proxy with NO_PROXY")

    service_names = set(services)
    worker_peer_host = target_host(worker_env.get("A2A_PEER_URL", ""))
    reviewer_peer_host = target_host(reviewer_env.get("A2A_PEER_URL", ""))
    require(worker_peer_host == "connexin-reviewer-a2a", "worker target URL uses reviewer Tailscale identity")
    require(reviewer_peer_host == "connexin-worker-a2a", "reviewer target URL uses worker Tailscale identity")
    require(worker_peer_host in TAILSCALE_IDENTITIES, "worker target URL uses MagicDNS/Tailscale identity")
    require(reviewer_peer_host in TAILSCALE_IDENTITIES, "reviewer target URL uses MagicDNS/Tailscale identity")
    require(worker_peer_host not in service_names, "worker target URL does not use a Docker service name")
    require(reviewer_peer_host not in service_names, "reviewer target URL does not use a Docker service name")

    print_result("INFO", "live Tailscale connectivity is not run in Phase 1 file validation")
    print_result("PASS", "A2A Tailscale Phase 1 static validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
