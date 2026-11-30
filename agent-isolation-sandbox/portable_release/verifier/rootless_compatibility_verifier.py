#!/usr/bin/env python3
import json
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run(args: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, shell=False, check=False, timeout=timeout)


def docker_info() -> dict:
    proc = run(["docker", "info", "--format", "json"], ROOT)
    require(proc.returncode == 0, "Docker info is readable")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        fail("Docker info JSON is parseable")


def rootless_mode(info: dict) -> bool:
    options = [str(item).lower() for item in info.get("SecurityOptions", [])]
    return bool(info.get("Rootless")) or any("rootless" in item for item in options)


def write_compose(path: Path) -> None:
    path.write_text(
        """name: ${COMPOSE_PROJECT_NAME}

services:
  secret_reader:
    image: python:3.12-slim
    user: "10001:0"
    command:
      - python3
      - -c
      - "from pathlib import Path; value=Path('/run/secrets/test_secret').read_text().strip(); raise SystemExit(0 if value else 1)"
    secrets:
      - test_secret
    network_mode: none
    read_only: true
    tmpfs:
      - /tmp
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    cap_add:
      - DAC_OVERRIDE
      - FOWNER
    mem_limit: 64m
    cpus: 0.25
    pids_limit: 32

  ledger_init:
    image: python:3.12-slim
    user: "0:0"
    command:
      - python3
      - -c
      - "import os; os.makedirs('/app/logs', exist_ok=True); path='/app/logs/message_ledger.jsonl'; open(path, 'a').close(); os.chmod('/app/logs', 0o770); os.chmod(path, 0o660)"
    volumes:
      - ledger:/app/logs
    network_mode: none
    read_only: true
    tmpfs:
      - /tmp
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    mem_limit: 64m
    cpus: 0.25
    pids_limit: 32

  ledger_writer:
    image: python:3.12-slim
    user: "10001:0"
    command:
      - python3
      - -c
      - "from pathlib import Path; p=Path('/app/logs/message_ledger.jsonl'); p.write_text(p.read_text() + 'persisted' + chr(10)); raise SystemExit(0 if p.read_text().count('persisted') >= 1 else 1)"
    volumes:
      - ledger:/app/logs
    network_mode: none
    read_only: true
    tmpfs:
      - /tmp
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    depends_on:
      ledger_init:
        condition: service_completed_successfully
    mem_limit: 64m
    cpus: 0.25
    pids_limit: 32

  ledger_reader:
    image: python:3.12-slim
    user: "10001:0"
    command:
      - python3
      - -c
      - "from pathlib import Path; p=Path('/app/logs/message_ledger.jsonl'); raise SystemExit(0 if p.exists() and 'persisted' in p.read_text() else 1)"
    volumes:
      - ledger:/app/logs
    network_mode: none
    read_only: true
    tmpfs:
      - /tmp
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    mem_limit: 64m
    cpus: 0.25
    pids_limit: 32

secrets:
  test_secret:
    file: ./test_secret

volumes:
  ledger:
""",
        encoding="utf-8",
    )


def main() -> int:
    require(shutil.which("docker") is not None, "docker command exists")
    require(run(["docker", "compose", "version"], ROOT).returncode == 0, "Docker Compose plugin is available")
    info = docker_info()
    print_result("INFO", "Docker daemon mode: rootless" if rootless_mode(info) else "Docker daemon mode: rootful or not reported as rootless")

    with tempfile.TemporaryDirectory(prefix="connexin-rootless-compat-") as tmp:
        root = Path(tmp)
        compose = root / "compose.yml"
        write_compose(compose)
        secret_value = secrets.token_urlsafe(32)
        secret_file = root / "test_secret"
        secret_file.write_text(secret_value + "\n", encoding="utf-8")
        secret_file.chmod(0o640)
        env = os.environ.copy()
        env["COMPOSE_PROJECT_NAME"] = f"connexin-rootless-compat-{secrets.token_hex(4)}"

        config = run(["docker", "compose", "-f", str(compose), "config"], root, env=env)
        require(config.returncode == 0, "disposable Compose configuration resolves")
        require(secret_value not in config.stdout + config.stderr, "Compose config output does not contain secret value")

        secret_reader = run(["docker", "compose", "-f", str(compose), "run", "--rm", "secret_reader"], root, env=env, timeout=180)
        require(secret_reader.returncode == 0, "UID 10001 can read private file-backed Compose secret")

        writer = run(["docker", "compose", "-f", str(compose), "up", "--abort-on-container-exit", "--exit-code-from", "ledger_writer", "ledger_writer"], root, env=env, timeout=180)
        require(writer.returncode == 0, "UID 10001 can write initialized named ledger volume")

        down = run(["docker", "compose", "-f", str(compose), "down"], root, env=env, timeout=120)
        require(down.returncode == 0, "normal Compose down completed without deleting named volume")

        reader = run(["docker", "compose", "-f", str(compose), "run", "--rm", "ledger_reader"], root, env=env, timeout=180)
        require(reader.returncode == 0, "named ledger volume data persisted after normal down")

        cleanup = run(["docker", "compose", "-f", str(compose), "down", "-v"], root, env=env, timeout=120)
        require(cleanup.returncode == 0, "disposable compatibility project cleaned up")

    print_result("PASS", "rootless/rootful compatibility verifier completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
