#!/usr/bin/env python3
import os
import json
import platform
import shutil
import socket
import stat
import subprocess
from pathlib import Path

from portable_common import compose_args, compose_environment


ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env.portable"
COMPOSE_FILE = ROOT / "docker-compose.portable.yml"
REQUIRED = [
    COMPOSE_FILE,
    ROOT / "gateway" / "Dockerfile",
    ROOT / "message_bus" / "Dockerfile",
    ROOT / "agent_alpha" / "Dockerfile",
    ROOT / "agent_beta" / "Dockerfile",
    ROOT / "a2a_external_edge" / "Dockerfile",
    ROOT / "policies" / "agent_capabilities.json",
]

def result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    result("PASS", message)


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, shell=False, check=False)


def env_values() -> dict[str, str]:
    values: dict[str, str] = {}
    if not ENV_FILE.exists():
        return values
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        if not line or line.strip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def docker_info() -> dict:
    proc = run(["docker", "info", "--format", "json"])
    if proc.returncode != 0:
        return {}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {}


def is_rootless(info: dict) -> bool:
    if info.get("SecurityOptions") and any("rootless" in str(item).lower() for item in info.get("SecurityOptions", [])):
        return True
    return bool(info.get("Rootless"))


def port_available(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def main() -> int:
    require(shutil.which("docker") is not None, "docker command exists")
    docker = run(["docker", "version", "--format", "{{.Server.Version}}"])
    require(docker.returncode == 0, "Docker daemon is reachable")
    context = run(["docker", "context", "show"])
    require(context.returncode == 0, "Docker context is readable")
    info = docker_info()
    require(bool(info), "Docker info is readable")
    if is_rootless(info):
        result("INFO", "Docker daemon mode: rootless")
        if shutil.which("loginctl") is not None:
            linger = run(["loginctl", "show-user", str(os.getuid()), "-p", "Linger"])
            if linger.returncode == 0:
                result("INFO", f"linger status detected: {linger.stdout.strip()}")
            else:
                result("INFO", "linger status not available")
        result("INFO", "rootless Docker may not enforce all resource controls such as I/O throttling")
    else:
        result("INFO", "Docker daemon mode: rootful or not reported as rootless")
    compose = run(["docker", "compose", "version"])
    require(compose.returncode == 0, "Docker Compose plugin is available")
    require(COMPOSE_FILE.exists(), "portable Compose file exists")
    for path in REQUIRED:
        require(path.exists(), f"required file exists: {path.relative_to(ROOT)}")

    machine = platform.machine().lower()
    require(machine in {"x86_64", "amd64", "aarch64", "arm64"}, f"host architecture is recognized: {machine}")
    disk = shutil.disk_usage(ROOT)
    require(disk.free > 2 * 1024 * 1024 * 1024, "at least 2 GiB disk free")

    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        line = next((item for item in meminfo.read_text(encoding="utf-8").splitlines() if item.startswith("MemTotal:")), "")
        kb = int(line.split()[1]) if line else 0
        require(kb > 512 * 1024, "at least 512 MiB memory detected")

    if ENV_FILE.exists():
        require(stat.S_IMODE(ENV_FILE.stat().st_mode) == 0o600, ".env.portable mode is 600")
        values = env_values()
        port = int(values.get("CONNEXIN_A2A_HOST_PORT", "19090"))
        require(port_available(port), f"configured loopback port is available: {port}")
        for key in ("A2A_EDGE_ALLOWED_TOKEN_FILE", "A2A_EDGE_FORBIDDEN_TOKEN_FILE", "CONNEXIN_GATEWAY_TOKEN_FILE"):
            secret_path = ROOT / values.get(key, "")
            require(secret_path.exists(), f"secret file exists for {key}")
            secret_stat = secret_path.stat()
            mode = stat.S_IMODE(secret_stat.st_mode)
            require(secret_path.is_file() and not secret_path.is_symlink(), f"secret file is regular and not symlink for {key}")
            require(mode in {0o640, 0o440}, f"secret file mode permits root-group read only for {key}")
    else:
        result("INFO", ".env.portable does not exist yet; run scripts/init_deployment.py")

    config_env = os.environ.copy()
    if not ENV_FILE.exists():
        config_env.update(
            {
                "CONNEXIN_PUBLIC_A2A_URL": "https://example.invalid/a2a",
                "A2A_EDGE_ALLOWED_TOKEN_FILE": "./.env.portable.example",
                "A2A_EDGE_FORBIDDEN_TOKEN_FILE": "./.env.portable.example",
                "CONNEXIN_GATEWAY_TOKEN_FILE": "./.env.portable.example",
            }
        )
    else:
        config_env = compose_environment(require_secrets=True)
    config = subprocess.run(
        compose_args("config", "--quiet"),
        cwd=ROOT,
        env=config_env,
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    require(config.returncode == 0, "portable Compose configuration resolves")
    result("PASS", "portable preflight completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
