#!/usr/bin/env python3
import os
import stat
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env.portable"
COMPOSE_FILE = ROOT / "docker-compose.portable.yml"

SECRET_FILE_ENVS = (
    "A2A_EDGE_ALLOWED_TOKEN_FILE",
    "A2A_EDGE_FORBIDDEN_TOKEN_FILE",
    "CONNEXIN_GATEWAY_TOKEN_FILE",
)


def env_values() -> dict[str, str]:
    values: dict[str, str] = {}
    if not ENV_FILE.exists():
        return values
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def private_file_ok(path: Path) -> bool:
    mode = stat.S_IMODE(path.stat().st_mode)
    return path.is_file() and not path.is_symlink() and mode in {0o640, 0o440}


def compose_environment(require_secrets: bool = True) -> dict[str, str]:
    values = env_values()
    env = os.environ.copy()
    for file_env in SECRET_FILE_ENVS:
        raw_path = values.get(file_env, "")
        if not raw_path:
            if require_secrets:
                raise RuntimeError(f"{file_env} is required")
            continue
        path = ROOT / raw_path
        if not path.exists():
            if require_secrets:
                raise RuntimeError(f"secret file for {file_env} is missing")
            continue
        if not private_file_ok(path):
            raise RuntimeError(f"secret file for {file_env} must be a regular private file")
        if not path.read_text(encoding="utf-8").strip():
            raise RuntimeError(f"secret file for {file_env} is empty")
    return env


def compose_args(*args: str) -> list[str]:
    return ["docker", "compose", "--env-file", ".env.portable", "-f", "docker-compose.portable.yml", *args]
