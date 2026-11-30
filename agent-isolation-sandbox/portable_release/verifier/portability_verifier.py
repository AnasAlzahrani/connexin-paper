#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path


PORTABLE_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = PORTABLE_ROOT.parent
VERSION = (PORTABLE_ROOT / "PORTABLE_RELEASE_VERSION").read_text(encoding="utf-8").strip()
ARCHIVE = PORTABLE_ROOT / "releases" / f"connexin-portable-{VERSION}.tar.gz"
CHECKSUM = PORTABLE_ROOT / "releases" / f"connexin-portable-{VERSION}.tar.gz.sha256"
MANIFEST = PORTABLE_ROOT / "PORTABLE_RELEASE_MANIFEST.txt"

FORBIDDEN_PATH_PARTS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    "logs",
    "releases",
    "secrets",
}
FORBIDDEN_NAME_EXACT = {
    ".env",
    ".env.portable",
    ".env.a2a.local",
    ".env.a2a.external",
    ".env.a2a.connexin",
}
FORBIDDEN_TEXT_PATTERNS = [
    "tsk" + "ey-",
    "BEGIN " + "OPENSSH PRIVATE KEY",
    "BEGIN " + "RSA PRIVATE KEY",
    "BEGIN " + "PRIVATE KEY",
    "Authorization:" + " Bearer ",
    "/" + "root" + "/",
    "tgf" + "-b",
    "om" + "ar",
    "157" + ".230.",
    "100" + ".77.94.95",
    "100" + ".73.67.74",
    "tail" + "0a1917",
    "connexin" + ".tail",
    "localhost" + "/a2a",
    "http://" + "localhost",
]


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
    return subprocess.run(args, cwd=cwd, env=env, capture_output=True, text=True, shell=False, timeout=timeout, check=False)


def manifest_paths() -> list[str]:
    return [line.strip() for line in MANIFEST.read_text(encoding="utf-8").splitlines() if line.strip()]


def validate_manifest_sources() -> None:
    for rel in manifest_paths():
        source = PORTABLE_ROOT / rel
        if not source.exists():
            source = WORKSPACE_ROOT / rel
        require(source.exists(), f"manifest source exists: {rel}")
    blocked = [rel for rel in manifest_paths() if any(part in FORBIDDEN_PATH_PARTS for part in Path(rel).parts)]
    require(not blocked, "manifest excludes runtime/log/cache/secret paths")


def validate_archive() -> None:
    require(ARCHIVE.exists(), "release archive exists")
    require(CHECKSUM.exists(), "release checksum exists")
    digest = hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()
    require(CHECKSUM.read_text(encoding="utf-8").startswith(digest), "archive checksum matches")
    with tarfile.open(ARCHIVE, "r:gz") as tar:
        members = tar.getmembers()
        names = [member.name for member in members]
        for member in members:
            rel_parts = Path(member.name).parts[1:]
            if member.issym():
                fail(f"archive member is a symlink: {member.name}")
            if any(part in FORBIDDEN_PATH_PARTS for part in rel_parts):
                fail(f"archive includes forbidden path part: {member.name}")
            if any(part in FORBIDDEN_NAME_EXACT for part in rel_parts):
                fail(f"archive includes private env file: {member.name}")
        require(True, "archive members exclude symlinks, runtime paths, caches, and private env files")
        require(any(name.endswith("docker-compose.portable.yml") for name in names), "archive contains portable Compose")
        text_files = [member for member in members if member.isfile()]
        for member in text_files:
            extracted = tar.extractfile(member)
            if extracted is None:
                continue
            data = extracted.read()
            if b"\x00" in data:
                continue
            text = data.decode("utf-8", errors="ignore")
            for pattern in FORBIDDEN_TEXT_PATTERNS:
                if pattern in text:
                    fail(f"archive text includes forbidden target-specific or secret-like pattern in {member.name}")
        require(True, "archive text scan excludes forbidden target-specific and secret-like patterns")


def inspect_base_image_arches() -> dict[str, str]:
    images = {"python:3.12-slim"}
    result: dict[str, str] = {}
    for image in images:
        proc = run(["docker", "buildx", "imagetools", "inspect", image], cwd=WORKSPACE_ROOT, timeout=60)
        if proc.returncode == 0:
            text = proc.stdout
            amd64 = "linux/amd64" in text
            arm64 = "linux/arm64" in text
            result[image] = f"linux/amd64={'yes' if amd64 else 'no'}, linux/arm64={'yes' if arm64 else 'no'}"
        else:
            proc2 = run(["docker", "manifest", "inspect", image], cwd=WORKSPACE_ROOT, timeout=60)
            if proc2.returncode == 0:
                data = json.loads(proc2.stdout)
                manifests = data.get("manifests", [])
                arches = {
                    item.get("platform", {}).get("architecture")
                    for item in manifests
                    if item.get("platform", {}).get("os") == "linux"
                }
                result[image] = f"linux/amd64={'yes' if 'amd64' in arches else 'no'}, linux/arm64={'yes' if 'arm64' in arches else 'no'}"
            else:
                proc3 = run(["docker", "image", "inspect", image], cwd=WORKSPACE_ROOT, timeout=30)
                if proc3.returncode == 0:
                    data = json.loads(proc3.stdout)[0]
                    result[image] = f"local image architecture={data.get('Architecture')}; multi-arch not verified"
                else:
                    result[image] = "not verified"
    return result


def extract_archive() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="connexin-portable-extract-"))
    with tarfile.open(ARCHIVE, "r:gz") as tar:
        tar.extractall(tmp)
    roots = [item for item in tmp.iterdir() if item.is_dir()]
    require(len(roots) == 1, "archive extracts to a single root directory")
    return roots[0]


def write_smoke_env(root: Path, project_name: str, port: int) -> None:
    (root / "secrets").mkdir(mode=0o700, exist_ok=True)
    (root / "output").mkdir(exist_ok=True)
    gateway_token = secrets.token_urlsafe(48)
    values = {
        "a2a_edge_allowed_token": secrets.token_urlsafe(48),
        "a2a_edge_forbidden_token": secrets.token_urlsafe(48),
        "connexin_gateway_token": gateway_token,
    }
    for name, value in values.items():
        path = root / "secrets" / name
        path.write_text(value + "\n", encoding="utf-8")
        path.chmod(0o640)
    env = (root / ".env.portable.example").read_text(encoding="utf-8")
    replacements = {
        "COMPOSE_PROJECT_NAME=connexin-portable": f"COMPOSE_PROJECT_NAME={project_name}",
        "CONNEXIN_NODE_ID=connexin-node": "CONNEXIN_NODE_ID=smoke-node",
        "CONNEXIN_PUBLIC_A2A_URL=https://example.invalid/a2a": f"CONNEXIN_PUBLIC_A2A_URL=http://127.0.0.1:{port}/a2a",
        "CONNEXIN_A2A_HOST_PORT=19090": f"CONNEXIN_A2A_HOST_PORT={port}",
        "A2A_EDGE_PROFILE=external": "A2A_EDGE_PROFILE=local",
    }
    for old, new in replacements.items():
        env = env.replace(old, new)
    (root / ".env.portable").write_text(env, encoding="utf-8")
    (root / ".env.portable").chmod(0o600)


def compose(root: Path, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    return run(["docker", "compose", "--env-file", ".env.portable", "-f", "docker-compose.portable.yml"] + args, cwd=root, env=env, timeout=timeout)


def validate_extracted_config(root: Path) -> None:
    write_smoke_env(root, "connexin-portable-configcheck", 19190)
    config = compose(root, ["config", "--quiet"])
    require(config.returncode == 0, "extracted package Compose resolves using only extracted files")


def run_smoke(root: Path) -> None:
    project = f"connexin-portable-smoke-{secrets.token_hex(4)}"
    port = 19191
    write_smoke_env(root, project, port)
    started = False
    try:
        up = compose(root, ["up", "-d", "--build"], timeout=240)
        require(up.returncode == 0, "isolated smoke project starts")
        started = True
        verify = None
        for _ in range(12):
            verify = run(["python3", "scripts/verify.py"], cwd=root, timeout=180)
            if verify.returncode == 0:
                break
            time.sleep(1)
        if verify is None:
            fail("isolated smoke verification did not run")
        require(verify.returncode == 0, "isolated smoke verification passes")
        require("PASS: portable deployment verification completed" in verify.stdout, "smoke verifier completed")
    finally:
        if started:
            down = compose(root, ["down"], timeout=120)
            require(down.returncode == 0, "isolated smoke project stopped")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    validate_manifest_sources()
    validate_archive()
    arch = inspect_base_image_arches()
    for image, result in arch.items():
        print_result("INFO", f"base image {image}: {result}")
    extracted = extract_archive()
    validate_extracted_config(extracted)
    if args.smoke:
        run_smoke(extracted)
    print_result("PASS", "portable release verifier completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
