#!/usr/bin/env python3
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tarfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "distribution" / "connexin"
SERVICES = ("external-edge", "gateway", "message-bus", "worker", "reviewer")
SIGNED_BUNDLE_BUILDER = ROOT / "distribution" / "maintainer" / "build_signed_bundles.py"
VALID_MINISIGN_PUBLIC_KEY = "R" + "A" * 55
DIFFERENT_MINISIGN_PUBLIC_KEY = "R" + "B" * 55


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run(args: list[str], env: dict[str, str], input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=ROOT,
        env=env,
        input=input_text,
        capture_output=True,
        text=True,
        shell=False,
        check=False,
        timeout=120,
    )


def canonical_json(data: dict) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def manifest_checksum(manifest: dict) -> str:
    payload = {k: v for k, v in manifest.items() if k != "integrity"}
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def fake_digest(seed: str) -> str:
    return "sha256:" + hashlib.sha256(seed.encode("utf-8")).hexdigest()


def write_manifest(path: Path, version: str, channel: str = "stable") -> None:
    registry = "registry.example.invalid"
    namespace = "connexin"
    manifest = {
        "schema_version": "1.0",
        "name": "connexin",
        "version": version,
        "channel": channel,
        "edition": "runtime",
        "created_at": "2026-07-26T00:00:00Z",
        "images": {},
    }
    for service in SERVICES:
        digest = fake_digest(f"{version}-{service}")
        manifest["images"][service] = {
            "ref": f"{registry}/{namespace}/{service}@{digest}",
            "digest": digest,
            "platforms": ["linux/amd64", "linux/arm64"],
        }
    manifest["integrity"] = {"sha256": manifest_checksum(manifest)}
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_signed_bundle(bundle_dir: Path, version: str = "2.0.0-test") -> Path:
    bundle_dir.mkdir(parents=True, exist_ok=True)
    artifacts = {}
    for service in SERVICES:
        archive = bundle_dir / f"{service}-{version}-x86_64.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            marker = bundle_dir / f"{service}.txt"
            marker.write_text(f"{service}:{version}\n", encoding="utf-8")
            tar.add(marker, arcname=f"{service}.txt")
            marker.unlink()
        artifacts[service] = {
            "service": service,
            "version": version,
            "edition": "runtime",
            "channel": "stable",
            "architecture": "x86_64",
            "archive": archive.name,
            "sha256": sha256_path(archive),
            "size_bytes": archive.stat().st_size,
            "image_id": fake_digest(f"{version}-{service}-image"),
            "compression": "gzip",
        }
    manifest = {
        "schema_version": "connexin.signed-bundle.v1",
        "name": "connexin",
        "version": version,
        "channel": "stable",
        "edition": "runtime",
        "created_at": "2026-07-26T00:00:00Z",
        "artifacts": artifacts,
    }
    manifest["integrity"] = {"sha256": manifest_checksum(manifest)}
    manifest_path = bundle_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (bundle_dir / "manifest.json.sha256").write_text(f"{sha256_path(manifest_path)}  manifest.json\n", encoding="utf-8")
    (bundle_dir / "manifest.json.minisig").write_text("local-test-signature\n", encoding="utf-8")
    return manifest_path


def write_outer_bundle(bundle_dir: Path, output: Path) -> None:
    with tarfile.open(output, "w:gz") as tar:
        for path in sorted(bundle_dir.iterdir()):
            tar.add(path, arcname=path.name)


def sha256_path(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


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
if args[:1] == ["login"] and args[-1:] == ["--help"]:
    print("login help")
    raise SystemExit(0)
if args[:1] == ["pull"]:
    print("pulled")
    raise SystemExit(0)
if args[:1] == ["load"]:
    sys.stdin.buffer.read()
    print("Loaded image")
    raise SystemExit(0)
if args[:1] == ["compose"]:
    if "config" in args:
        raise SystemExit(0)
    if "ps" in args:
        print("NAME STATUS")
        raise SystemExit(0)
    if "up" in args or "down" in args:
        raise SystemExit(0)
raise SystemExit(0)
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)


def write_fake_minisign(bin_dir: Path) -> None:
    minisign = bin_dir / "minisign"
    minisign.write_text(
        f"""#!/usr/bin/env python3
import sys
from pathlib import Path

args = sys.argv[1:]
try:
    manifest = Path(args[args.index("-Vm") + 1])
    signature = Path(args[args.index("-x") + 1])
    public_key = args[args.index("-P") + 1]
except (ValueError, IndexError):
    raise SystemExit(1)

if public_key != {VALID_MINISIGN_PUBLIC_KEY!r}:
    raise SystemExit(1)
if not signature.exists() or signature.read_text(encoding="utf-8").strip() != "local-test-signature":
    raise SystemExit(1)
if '"tampered": true' in manifest.read_text(encoding="utf-8"):
    raise SystemExit(1)
raise SystemExit(0)
""",
        encoding="utf-8",
    )
    minisign.chmod(0o755)


def assert_no_secret_leak(root: Path, secret_values: list[str]) -> None:
    checked = []
    for path in root.rglob("*"):
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            checked.append(path)
            for value in secret_values:
                require(value not in text, f"secret value absent from {path.relative_to(root)}")
    require(bool(checked), "deployment files scanned for secret values")


def main() -> int:
    require(CLI.exists(), "distribution CLI exists")
    source = CLI.read_text(encoding="utf-8")
    require("shell=True" not in source, "CLI does not use shell=True")
    require("os.system" not in source, "CLI does not use os.system")
    require("eval(" not in source, "CLI does not use eval")
    require(os.access(CLI, os.X_OK), "distribution CLI is executable")
    require(SIGNED_BUNDLE_BUILDER.exists(), "signed-bundle maintainer builder exists")
    spec = importlib.util.spec_from_file_location("build_signed_bundles", SIGNED_BUNDLE_BUILDER)
    require(spec is not None and spec.loader is not None, "signed-bundle builder is importable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    build_specs = module.SERVICE_BUILD_SPECS
    require(build_specs["message-bus"]["context"] == ".", "message-bus Docker build context is repository root")
    require(build_specs["message-bus"]["dockerfile"] == "message_bus/Dockerfile", "message-bus Dockerfile path is explicit")
    require(build_specs["gateway"]["context"] == "gateway", "gateway build context preserved")
    require(build_specs["worker"]["context"] == "agent_alpha", "worker build context preserved")
    require(build_specs["reviewer"]["context"] == "agent_beta", "reviewer build context preserved")
    require(build_specs["external-edge"]["context"] == "a2a_external_edge", "external-edge build context preserved")
    builder_source = SIGNED_BUNDLE_BUILDER.read_text(encoding="utf-8")
    require('"docker", "build", "-f"' in builder_source, "maintainer builder uses explicit Dockerfile argument")
    require("sanitized tail" in builder_source and "sanitized_tail" in builder_source, "failed Docker build reporting is sanitized and actionable")
    gateway_source = (ROOT / "gateway" / "main.py").read_text(encoding="utf-8")
    require("CONNEXIN_GATEWAY_TOKEN_FILE" in gateway_source, "gateway supports file-backed gateway token")
    require("Path(token_file).read_text" in gateway_source, "gateway reads gateway token from file when configured")
    edge_config_source = (ROOT / "a2a_external_edge" / "config.py").read_text(encoding="utf-8")
    require("require_https = profile == \"external\"" in edge_config_source, "external A2A profile still requires HTTPS")
    edge_server_source = (ROOT / "a2a_external_edge" / "server.py").read_text(encoding="utf-8")
    require("release_version()" in edge_server_source, "external edge Agent Card version uses release metadata")

    with tempfile.TemporaryDirectory(prefix="connexin-dist-validation-") as tmp:
        temp = Path(tmp)
        fake_bin = temp / "bin"
        fake_bin.mkdir()
        docker_log = temp / "docker-calls.jsonl"
        write_fake_docker(fake_bin, docker_log)
        write_fake_minisign(fake_bin)

        v1 = temp / "manifest-v1.json"
        v2 = temp / "manifest-v2.json"
        write_manifest(v1, "1.0.0-test")
        write_manifest(v2, "1.0.1-test")

        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{fake_bin}:{env.get('PATH', '')}",
                "XDG_CONFIG_HOME": str(temp / "config"),
                "XDG_DATA_HOME": str(temp / "data"),
                "XDG_CACHE_HOME": str(temp / "cache"),
                "CONNEXIN_INSECURE_SKIP_PULL": "1",
                "CONNEXIN_REGISTRY": "registry.example.invalid",
                "CONNEXIN_IMAGE_NAMESPACE": "connexin",
                "CONNEXIN_RELEASE_CHANNEL": "stable",
                "CONNEXIN_RELEASE_VERSION": "1.0.0-test",
                "CONNEXIN_NODE_ID": "validation-node",
                "CONNEXIN_PUBLIC_A2A_URL": "https://connexin.example.invalid/a2a",
                "CONNEXIN_INSECURE_LOCAL_TEST_SIGNATURE": "1",
                "CONNEXIN_SKIP_IMAGE_ID_VERIFY": "1",
                "CONNEXIN_INSECURE_SKIP_LIVE_READINESS": "1",
            }
        )

        signed_bundle = temp / "signed-bundle"
        write_signed_bundle(signed_bundle)
        public_key = temp / "minisign.pub"
        public_key.write_text(f"untrusted comment: test public key\n{VALID_MINISIGN_PUBLIC_KEY}\n", encoding="utf-8")
        different_key = temp / "different-minisign.pub"
        different_key.write_text(f"untrusted comment: different test public key\n{DIFFERENT_MINISIGN_PUBLIC_KEY}\n", encoding="utf-8")
        malformed_key = temp / "malformed-minisign.pub"
        malformed_key.write_text("not a minisign public key\n", encoding="utf-8")

        trust_env = env.copy()
        trust_env.pop("CONNEXIN_INSECURE_LOCAL_TEST_SIGNATURE", None)
        trust_env["XDG_CONFIG_HOME"] = str(temp / "trust-config")
        trust_env["XDG_DATA_HOME"] = str(temp / "trust-data")
        trust_env["XDG_CACHE_HOME"] = str(temp / "trust-cache")
        no_key = run([str(CLI), "inspect-bundle", "--bundle-dir", str(signed_bundle)], trust_env)
        require(no_key.returncode != 0, "inspect-bundle fails closed when no trusted key is configured")
        enroll = run([str(CLI), "trust-key", "--file", str(public_key)], trust_env)
        require(enroll.returncode == 0 and "trusted_key_sha256" in enroll.stdout, "valid Minisign public key enrollment succeeds")
        status = run([str(CLI), "trust-status"], trust_env)
        require(status.returncode == 0 and "trusted_key_sha256" in status.stdout, "trust-status reports persisted public-key fingerprint")
        enroll_same = run([str(CLI), "trust-key", "--file", str(public_key)], trust_env)
        require(enroll_same.returncode == 0, "same Minisign public key enrollment is idempotent")
        enroll_different = run([str(CLI), "trust-key", "--file", str(different_key)], trust_env)
        require(enroll_different.returncode != 0, "different trusted Minisign public key replacement is rejected")
        enroll_malformed = run([str(CLI), "trust-key", "--file", str(malformed_key)], trust_env)
        require(enroll_malformed.returncode != 0, "malformed Minisign public key is rejected")
        symlink_key = temp / "symlink-minisign.pub"
        symlink_key.symlink_to(public_key)
        enroll_symlink = run([str(CLI), "trust-key", "--file", str(symlink_key)], trust_env)
        require(enroll_symlink.returncode != 0, "symlink Minisign public key is rejected")
        writable_key = temp / "world-writable-minisign.pub"
        writable_key.write_text(f"untrusted comment: writable test public key\n{VALID_MINISIGN_PUBLIC_KEY}\n", encoding="utf-8")
        writable_key.chmod(0o666)
        enroll_writable = run([str(CLI), "trust-key", "--file", str(writable_key)], trust_env)
        require(enroll_writable.returncode != 0, "world-writable Minisign public key source is rejected")
        inspect_persisted = run([str(CLI), "inspect-bundle", "--bundle-dir", str(signed_bundle)], trust_env)
        require(inspect_persisted.returncode == 0 and "2.0.0-test" in inspect_persisted.stdout, "inspect-bundle uses persisted trusted key without environment variable")
        signed_manifest = signed_bundle / "manifest.json"
        original_signed_manifest = signed_manifest.read_text(encoding="utf-8")
        signed_manifest.write_text(original_signed_manifest + "\n", encoding="utf-8")
        altered_signed = run([str(CLI), "inspect-bundle", "--bundle-dir", str(signed_bundle)], trust_env)
        require(altered_signed.returncode != 0, "altered signed manifest is rejected with persisted key")
        signed_manifest.write_text(original_signed_manifest, encoding="utf-8")

        invalid = run([str(CLI), "install", "--version", "bad/version", "--manifest", str(v1)], env)
        require(invalid.returncode != 0, "malformed version rejected")

        offline_required = run([str(CLI), "install"], env)
        require(offline_required.returncode != 0, "install without bundle fails in offline production mode")

        install = run([str(CLI), "install", "--manifest", str(v1), "--port", "19190"], env)
        require(install.returncode == 0, "install command succeeds in offline manifest mode")
        calls_after_install = docker_log.read_text(encoding="utf-8")
        require('"up"' not in calls_after_install, "install does not start by default")

        data_root = Path(env["XDG_DATA_HOME"]) / "connexin"
        config_root = Path(env["XDG_CONFIG_HOME"]) / "connexin"
        compose = data_root / "docker-compose.yml"
        require(compose.exists(), "recipient Compose file generated")
        compose_text = compose.read_text(encoding="utf-8")
        require("build:" not in compose_text, "recipient Compose contains no build contexts")
        require(":latest" not in compose_text, "recipient Compose contains no mutable latest tag")
        require(compose_text.count("@sha256:") >= len(SERVICES), "recipient Compose uses digest-pinned images")
        require("127.0.0.1:" in compose_text, "external edge is loopback-bound by default")
        require("A2A_EDGE_PROFILE: ${A2A_EDGE_PROFILE:-local}" in compose_text, "portable Compose defaults loopback A2A edge profile to local")
        require("CONNEXIN_GATEWAY_TOKEN=" not in compose_text, "portable Compose does not expose gateway token as direct environment value")
        require("CONNEXIN_GATEWAY_TOKEN_FILE: /run/secrets/connexin_gateway_token" in compose_text, "portable Compose passes gateway token by file to gateway and edge")
        require(compose_text.count("connexin_gateway_token") >= 4, "gateway and external_edge mount the same gateway secret")
        require("CONNEXIN_RELEASE_VERSION:" in compose_text, "portable Compose propagates release version metadata")

        secret_values = []
        for path in (config_root / "secrets").iterdir():
            require(path.is_file(), f"secret file exists: {path.name}")
            mode = stat.S_IMODE(path.stat().st_mode)
            require(mode in {0o640, 0o440}, f"secret file mode private: {path.name}")
            secret_values.append(path.read_text(encoding="utf-8").strip())
        assert_no_secret_leak(data_root, secret_values)

        verify = run([str(CLI), "verify"], env)
        require(verify.returncode == 0, "verify command passes")

        start = run([str(CLI), "start"], env)
        require(start.returncode == 0, "start command invokes Compose")
        require('"up"' in docker_log.read_text(encoding="utf-8"), "start uses Compose up")

        update = run([str(CLI), "update", "--manifest", str(v2)], env)
        require(update.returncode == 0, "update to newer manifest succeeds")
        current = json.loads((data_root / "current-release.json").read_text(encoding="utf-8"))
        require(current["version"] == "1.0.1-test", "current manifest updated")

        forced_env = env.copy()
        forced_env["CONNEXIN_TEST_FORCE_VERIFY_FAIL"] = "1"
        rollback_update = run([str(CLI), "update", "--manifest", str(v1)], forced_env)
        require(rollback_update.returncode != 0, "failed update exits non-zero")
        current = json.loads((data_root / "current-release.json").read_text(encoding="utf-8"))
        require(current["version"] == "1.0.1-test", "failed update restored previous release")

        rollback = run([str(CLI), "rollback"], env)
        require(rollback.returncode == 0, "explicit rollback succeeds")
        current = json.loads((data_root / "current-release.json").read_text(encoding="utf-8"))
        require(current["version"] == "1.0.0-test", "rollback restored previous immutable release")

        stop = run([str(CLI), "stop"], env)
        require(stop.returncode == 0, "stop command succeeds")
        require('"-v"' not in docker_log.read_text(encoding="utf-8"), "normal stop does not delete volumes")

        uninstall_cancel = run([str(CLI), "uninstall", "--delete-data"], env, input_text="NO\n")
        require(uninstall_cancel.returncode != 0, "destructive uninstall requires exact confirmation")

        bundle = temp / "bundle"
        write_signed_bundle(bundle)
        outer = temp / "connexin-offline-2.0.0-test-stable-runtime-x86_64.tar.gz"
        write_outer_bundle(bundle, outer)
        bundle_env = env.copy()
        bundle_env["XDG_CONFIG_HOME"] = str(temp / "bundle-config")
        bundle_env["XDG_DATA_HOME"] = str(temp / "bundle-data")
        bundle_env["XDG_CACHE_HOME"] = str(temp / "bundle-cache")
        bundle_install = run([str(CLI), "install", "--bundle-dir", str(bundle), "--port", "19191"], bundle_env)
        require(bundle_install.returncode == 0, "offline signed-bundle install succeeds")
        require('"load"' in docker_log.read_text(encoding="utf-8"), "offline signed-bundle install loads Docker images")
        bundle_compose = Path(bundle_env["XDG_DATA_HOME"]) / "connexin" / "docker-compose.yml"
        require(bundle_compose.exists(), "offline signed-bundle generated Compose")
        require("build:" not in bundle_compose.read_text(encoding="utf-8"), "offline signed-bundle Compose has no build contexts")
        inspect_outer = run([str(CLI), "inspect-bundle", "--bundle", str(outer)], bundle_env)
        require(inspect_outer.returncode == 0 and "2.0.0-test" in inspect_outer.stdout, "inspect-bundle validates outer archive")
        update_missing = run([str(CLI), "update"], bundle_env)
        require(update_missing.returncode != 0, "update without bundle fails in offline production mode")
        outer_env = bundle_env.copy()
        outer_env["XDG_CONFIG_HOME"] = str(temp / "outer-config")
        outer_env["XDG_DATA_HOME"] = str(temp / "outer-data")
        outer_env["XDG_CACHE_HOME"] = str(temp / "outer-cache")
        outer_install = run([str(CLI), "install", "--bundle", str(outer), "--port", "19194"], outer_env)
        require(outer_install.returncode == 0, "offline outer bundle install succeeds")

        bad_manifest = bundle / "manifest.json"
        original_manifest = bad_manifest.read_text(encoding="utf-8")
        bad_manifest.write_text(original_manifest + "\n", encoding="utf-8")
        altered = run([str(CLI), "install", "--bundle-dir", str(bundle), "--port", "19192"], bundle_env)
        require(altered.returncode != 0, "altered manifest is rejected")
        bad_manifest.write_text(original_manifest, encoding="utf-8")
        artifact = next(path for path in bundle.iterdir() if path.name.startswith("gateway-"))
        artifact.write_bytes(artifact.read_bytes() + b"x")
        altered_artifact = run([str(CLI), "install", "--bundle-dir", str(bundle), "--port", "19193"], bundle_env)
        require(altered_artifact.returncode != 0, "altered service bundle is rejected")

    print_result("PASS", "Connexin distribution validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
