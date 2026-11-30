#!/usr/bin/env python3
import hashlib
import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "distribution" / "connexin"
BOOTSTRAP = ROOT / "distribution" / "bootstrap" / "build_bootstrap.py"
SERVICES = ("external-edge", "gateway", "message-bus", "worker", "reviewer")


def result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    result("PASS", message)


def run(args: list[str], env: dict[str, str], *, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True, shell=False, check=False, timeout=timeout)


def digest(seed: str) -> str:
    return "sha256:" + hashlib.sha256(seed.encode("utf-8")).hexdigest()


def canonical_json(data: dict) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def manifest_checksum(manifest: dict) -> str:
    payload = {key: value for key, value in manifest.items() if key != "integrity"}
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def write_manifest(path: Path, version: str) -> None:
    images = {}
    for service in SERVICES:
        service_digest = digest(f"{version}:{service}")
        images[service] = {
            "ref": f"connexin/{service}:{version}-beta-runtime",
            "digest": service_digest,
        }
    manifest = {
        "schema_version": "1.0",
        "name": "connexin",
        "version": version,
        "channel": "beta",
        "edition": "runtime",
        "created_at": "2026-07-28T00:00:00Z",
        "images": images,
    }
    manifest["integrity"] = {"sha256": manifest_checksum(manifest)}
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_fake_docker(bin_dir: Path, log_path: Path) -> None:
    docker = bin_dir / "docker"
    docker.write_text(
        f"""#!/usr/bin/env python3
import json
import sys
from pathlib import Path

log = Path({str(log_path)!r})
args = sys.argv[1:]
log.parent.mkdir(parents=True, exist_ok=True)
with log.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\\n")

if args[:1] == ["version"]:
    print("Docker version 99.0.0")
    raise SystemExit(0)
if args[:2] == ["compose", "version"]:
    print("Docker Compose version v99.0.0")
    raise SystemExit(0)
if args[:2] == ["info", "--format"]:
    print(json.dumps({{"SecurityOptions": ["name=rootless"], "Rootless": True}}))
    raise SystemExit(0)
if args[:1] == ["pull"]:
    raise SystemExit(0)
if args[:1] == ["compose"]:
    if "config" in args:
        raise SystemExit(0)
    if "ps" in args:
        raise SystemExit(0)
    if "up" in args or "down" in args:
        raise SystemExit(0)
raise SystemExit(0)
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)


def install_env(temp: Path, fake_bin: Path, version: str, port: str) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_bin}:{env.get('PATH', '')}",
            "XDG_CONFIG_HOME": str(temp / f"config-{port}"),
            "XDG_DATA_HOME": str(temp / f"data-{port}"),
            "XDG_CACHE_HOME": str(temp / f"cache-{port}"),
            "CONNEXIN_REGISTRY": "registry.example.invalid",
            "CONNEXIN_IMAGE_NAMESPACE": "connexin",
            "CONNEXIN_RELEASE_CHANNEL": "beta",
            "CONNEXIN_RELEASE_VERSION": version,
            "CONNEXIN_NODE_ID": f"rollback-validation-{port}",
            "CONNEXIN_PUBLIC_A2A_URL": f"http://127.0.0.1:{port}/a2a",
            "CONNEXIN_INSECURE_SKIP_PULL": "1",
            "CONNEXIN_INSECURE_SKIP_LIVE_READINESS": "1",
        }
    )
    return env


def exercise_update(temp: Path, fake_bin: Path, current: str, target: str, expect_success: bool, label: str, port: str) -> None:
    current_manifest = temp / f"{label}-current.json"
    target_manifest = temp / f"{label}-target.json"
    write_manifest(current_manifest, current)
    write_manifest(target_manifest, target)
    env = install_env(temp, fake_bin, current, port)
    install = run([str(CLI), "install", "--manifest", str(current_manifest), "--port", port], env)
    require(install.returncode == 0, f"{label}: current version installs")
    update = run([str(CLI), "update", "--manifest", str(target_manifest)], env)
    if expect_success:
        require(update.returncode == 0, f"{label}: update accepted")
        installed = read_json(Path(env["XDG_DATA_HOME"]) / "connexin" / "current-release.json")["version"]
        require(installed == target, f"{label}: installed metadata moved to target")
    else:
        require(update.returncode != 0 and "downgrade rejected" in (update.stdout + update.stderr), f"{label}: downgrade rejected")
        installed = read_json(Path(env["XDG_DATA_HOME"]) / "connexin" / "current-release.json")["version"]
        require(installed == current, f"{label}: installed metadata remains current after rejection")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="connexin-version-rollback-validation-") as tmp:
        temp = Path(tmp)
        artifact_dir = temp / "artifacts"
        first = "8.8.1-version-test"
        second = "8.8.2-version-test"

        build1 = run(["python3", str(BOOTSTRAP), "--version", first, "--output-dir", str(artifact_dir)], os.environ.copy())
        require(build1.returncode == 0, "first CLI artifact builds")
        build2 = run(["python3", str(BOOTSTRAP), "--version", second, "--output-dir", str(artifact_dir)], os.environ.copy())
        require(build2.returncode == 0, "second CLI artifact builds")
        cli1 = artifact_dir / f"connexin-cli-{first}.pyz"
        cli2 = artifact_dir / f"connexin-cli-{second}.pyz"
        version1 = run(["python3", str(cli1), "version"], os.environ.copy())
        version2 = run(["python3", str(cli2), "version"], os.environ.copy())
        require(version1.returncode == 0 and f"connexin-cli: {first}" in version1.stdout, "first generated CLI reports exact embedded version")
        require(version2.returncode == 0 and f"connexin-cli: {second}" in version2.stdout, "second generated CLI reports exact embedded version")
        dev_version = run([str(CLI), "version"], os.environ.copy())
        require(dev_version.returncode == 0 and "connexin-cli: 0.3.1-dev" in dev_version.stdout, "source-tree CLI reports development version")

        fake_bin = temp / "bin"
        fake_bin.mkdir()
        docker_log = temp / "docker.jsonl"
        write_fake_docker(fake_bin, docker_log)
        manifest1 = temp / "manifest-1.json"
        manifest2 = temp / "manifest-2.json"
        write_manifest(manifest1, first)
        write_manifest(manifest2, second)

        env = install_env(temp, fake_bin, first, "19391")
        install = run([str(CLI), "install", "--manifest", str(manifest1), "--port", "19391"], env)
        if install.returncode != 0:
            result("INFO", "disposable install diagnostic follows")
            print((install.stdout + install.stderr)[-3000:])
        require(install.returncode == 0, "disposable install of first local version succeeds")
        data_root = Path(env["XDG_DATA_HOME"]) / "connexin"
        config_root = Path(env["XDG_CONFIG_HOME"]) / "connexin"
        current_manifest = data_root / "current-release.json"
        previous_manifest = data_root / "previous-release.json"
        compose_file = data_root / "docker-compose.yml"
        secret_dir = config_root / "secrets"
        ledger_marker = data_root / "ledger-marker"
        ledger_marker.write_text("preserve-ledger-marker\n", encoding="utf-8")
        secret_hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in secret_dir.iterdir() if path.is_file()}
        require(read_json(current_manifest)["version"] == first, "installed metadata records first version")

        update = run([str(CLI), "update", "--manifest", str(manifest2)], env)
        require(update.returncode == 0, "disposable update to second local version succeeds")
        verify_after_update = run([str(CLI), "verify"], env)
        require(verify_after_update.returncode == 0, "live verification after update succeeds in disposable mode")
        require(read_json(current_manifest)["version"] == second, "installed metadata records second version after update")
        require(previous_manifest.exists() and read_json(previous_manifest)["version"] == first, "previous metadata records first version after update")
        require(second in compose_file.read_text(encoding="utf-8"), "Compose image references update to second version")
        require(secret_hashes == {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in secret_dir.iterdir() if path.is_file()}, "application secrets are preserved across update")
        require(ledger_marker.read_text(encoding="utf-8") == "preserve-ledger-marker\n", "ledger/data marker is preserved across update")

        rollback = run([str(CLI), "rollback"], env)
        require(rollback.returncode == 0, "explicit rollback succeeds")
        require(read_json(current_manifest)["version"] == first, "installed metadata returns to first version after rollback")
        require(first in compose_file.read_text(encoding="utf-8"), "Compose image references return to first version")
        require(secret_hashes == {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in secret_dir.iterdir() if path.is_file()}, "application secrets are preserved across rollback")
        require(ledger_marker.read_text(encoding="utf-8") == "preserve-ledger-marker\n", "ledger/data marker is preserved across rollback")

        calls = [json.loads(line) for line in docker_log.read_text(encoding="utf-8").splitlines()]
        project_paths = [arg for call in calls for arg in call if str(data_root) in str(arg)]
        require(bool(project_paths), "disposable Docker calls use recipient-local project paths")
        require(not any("/root/agent-isolation-sandbox/docker-compose.yml" in str(arg) for call in calls for arg in call), "baseline Compose is not referenced by disposable rollback test")

        exercise_update(temp, fake_bin, "0.3.1-beta.3", "0.3.1", True, "beta3-to-stable", "19392")
        exercise_update(temp, fake_bin, "0.3.1", "0.3.1-beta.3", False, "stable-to-beta3", "19393")
        exercise_update(temp, fake_bin, "0.3.1-beta.2", "0.3.1-beta.3", True, "beta2-to-beta3", "19394")
        exercise_update(temp, fake_bin, "0.3.1-beta.3", "0.3.1-beta.2", False, "beta3-to-beta2", "19395")
        exercise_update(temp, fake_bin, "0.3.1", "0.3.2-beta.1", True, "stable-to-next-beta", "19396")
        exercise_update(temp, fake_bin, "0.3.2-beta.1", "0.3.1", False, "next-beta-to-previous-stable", "19397")
        exercise_update(temp, fake_bin, "0.3.9", "0.3.10", True, "numeric-patch-order", "19398")
        bad_manifest = temp / "bad-version.json"
        bad_manifest.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "name": "connexin",
                    "version": "0.3.1-beta.01",
                    "channel": "beta",
                    "edition": "runtime",
                    "images": {},
                    "integrity": {"sha256": "sha256:" + "0" * 64},
                }
            ),
            encoding="utf-8",
        )
        bad = run([str(CLI), "install", "--manifest", str(bad_manifest), "--port", "19399"], install_env(temp, fake_bin, "0.3.1-beta.01", "19399"))
        require(bad.returncode != 0, "malformed prerelease versions fail closed")

    result("PASS", "Connexin version and rollback validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
