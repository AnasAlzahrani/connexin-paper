#!/usr/bin/env python3
import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "distribution"
sys.path.insert(0, str(DIST))
from signing_tools import minisign_sign, minisign_public_key_value, minisign_verify, validate_public_key_file, validate_signature_file  # noqa: E402
SERVICE_BUILD_SPECS = {
    "external-edge": {
        "context": "a2a_external_edge",
        "dockerfile": "a2a_external_edge/Dockerfile",
    },
    "gateway": {
        "context": "gateway",
        "dockerfile": "gateway/Dockerfile",
    },
    "message-bus": {
        "context": ".",
        "dockerfile": "message_bus/Dockerfile",
    },
    "worker": {
        "context": "agent_alpha",
        "dockerfile": "agent_alpha/Dockerfile",
    },
    "reviewer": {
        "context": "agent_beta",
        "dockerfile": "agent_beta/Dockerfile",
    },
}
SCHEMA = "connexin.signed-bundle.v1"
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)[.](0|[1-9][0-9]*)[.](0|[1-9][0-9]*)(?:[-]([0-9A-Za-z.-]+))?$")
SAFE_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def out(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    out("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    out("PASS", message)


def sanitized_tail(proc: subprocess.CompletedProcess[bytes], limit: int = 3000) -> str:
    text = (proc.stdout + b"\n" + proc.stderr).decode("utf-8", errors="replace")
    redacted = re.sub(r"(?i)(token|secret|password|authorization)([^\n]{0,80})", r"\1=<redacted>", text)
    return redacted[-limit:].strip()


def run(args: list[str], *, input_bytes: bytes | None = None, timeout: int = 600) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(args, cwd=ROOT, input=input_bytes, capture_output=True, shell=False, check=False, timeout=timeout)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def manifest_checksum(manifest: dict[str, Any]) -> str:
    payload = {k: v for k, v in manifest.items() if k != "integrity"}
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def validate_id(name: str, value: str) -> str:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value) or not SAFE_RE.fullmatch(value):
        fail(f"invalid {name}")
    return value


def validate_version(value: str) -> str:
    match = VERSION_RE.fullmatch(value)
    if not match:
        fail("invalid version")
    prerelease = match.group(4)
    if prerelease:
        for ident in prerelease.split("."):
            if not ident or not re.fullmatch(r"[0-9A-Za-z-]+", ident):
                fail("invalid version")
            if ident.isdigit() and len(ident) > 1 and ident.startswith("0"):
                fail("invalid version")
    return value


def docker_image_id(tag: str) -> str:
    proc = run(["docker", "image", "inspect", tag, "--format", "{{.Id}}"])
    require(proc.returncode == 0, f"image ID inspected for {tag}")
    return proc.stdout.decode("utf-8").strip()


def compress_tar(raw_tar: Path, dest: Path) -> None:
    if shutil.which("zstd"):
        proc = run(["zstd", "-q", "-f", str(raw_tar), "-o", str(dest)], timeout=600)
        require(proc.returncode == 0, f"compressed bundle with zstd: {dest.name}")
        return
    with raw_tar.open("rb") as src, gzip.open(dest, "wb") as dst:
        shutil.copyfileobj(src, dst)
    out("PASS", f"compressed bundle with gzip: {dest.name}")


def create_dummy_image_tar(path: Path, service: str, version: str) -> str:
    config_digest = "sha256:" + hashlib.sha256(f"{service}:{version}".encode()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="connexin-dummy-image-") as tmp:
        root = Path(tmp)
        (root / "manifest.json").write_text(json.dumps([{"Config": "config.json", "RepoTags": [f"connexin/{service}:{version}"], "Layers": []}]), encoding="utf-8")
        (root / "config.json").write_text(json.dumps({"id": config_digest, "service": service}), encoding="utf-8")
        with tarfile.open(path, "w") as tar:
            tar.add(root / "manifest.json", arcname="manifest.json")
            tar.add(root / "config.json", arcname="config.json")
    return config_digest


def build_service(service: str, build_spec: dict[str, str], args: argparse.Namespace, release_dir: Path) -> dict[str, Any]:
    arch = args.architecture
    archive_name = f"{service}-{args.version}-{arch}.tar.zst" if shutil.which("zstd") else f"{service}-{args.version}-{arch}.tar.gz"
    archive = release_dir / archive_name
    raw_tar = release_dir / f"{service}-{args.version}-{arch}.tar"
    tag = f"connexin/{service}:{args.version}-{args.channel}-{args.edition}"
    if args.dry_run:
        image_id = create_dummy_image_tar(raw_tar, service, args.version)
    else:
        context = ROOT / build_spec["context"]
        dockerfile = ROOT / build_spec["dockerfile"]
        require(context.exists(), f"build context exists for {service}")
        require(dockerfile.exists(), f"Dockerfile exists for {service}")
        build = run(["docker", "build", "-f", str(dockerfile), "-t", tag, str(context)], timeout=900)
        if build.returncode != 0:
            fail(f"Docker build failed for {service}; sanitized tail: {sanitized_tail(build)}")
        out("PASS", f"built image for {service}")
        save = run(["docker", "image", "save", "-o", str(raw_tar), tag], timeout=900)
        require(save.returncode == 0, f"exported image for {service}")
        image_id = docker_image_id(tag)
    compress_tar(raw_tar, archive)
    raw_tar.unlink(missing_ok=True)
    return {
        "service": service,
        "version": args.version,
        "edition": args.edition,
        "channel": args.channel,
        "architecture": arch,
        "image_tag": tag,
        "archive": archive.name,
        "sha256": sha256_file(archive),
        "size_bytes": archive.stat().st_size,
        "image_id": image_id,
        "compression": "zstd" if archive.suffix == ".zst" else "gzip",
    }


def sign_manifest(manifest_path: Path, args: argparse.Namespace) -> None:
    if args.no_sign:
        out("INFO", "manifest signing skipped only because --no-sign was explicitly set")
        return
    require(args.sign, "production manifest signing explicitly requested")
    sig = manifest_path.with_name("manifest.json.minisig")
    require(shutil.which("minisign") is not None, "Minisign command is available for production signing")
    require(bool(args.minisign_secret_key), "--sign requires --minisign-secret-key")
    require(bool(args.public_key_file), "--sign requires --public-key-file")
    minisign_sign(manifest_path, Path(args.minisign_secret_key), sig)
    validate_signature_file(sig)
    canonical, _ = validate_public_key_file(Path(args.public_key_file))
    minisign_verify(manifest_path, sig, minisign_public_key_value(canonical))
    require(sig.exists(), "manifest signed with Minisign")


def write_release_extras(release_dir: Path, args: argparse.Namespace) -> None:
    public_key = release_dir / "connexin-release-signing.pub"
    if args.public_key_file:
        shutil.copy2(args.public_key_file, public_key)
    else:
        public_key.write_text("LOCAL-DRY-RUN-NOT-A-PRODUCTION-SIGNING-KEY\n", encoding="utf-8")
    fingerprint = hashlib.sha256(public_key.read_bytes()).hexdigest()
    (release_dir / "connexin-release-signing.pub.fingerprint").write_text(f"{fingerprint}\n", encoding="utf-8")
    (release_dir / "RECIPIENT_README.md").write_text(
        f"""# Connexin Offline Release {args.version}

Install with:

```bash
connexin inspect-bundle --bundle connexin-offline-{args.version}-{args.channel}-{args.edition}-{args.architecture}.tar.zst
connexin install --bundle connexin-offline-{args.version}-{args.channel}-{args.edition}-{args.architecture}.tar.zst
```

The deployment remains stopped unless `--start` is supplied.
""",
        encoding="utf-8",
    )
    (release_dir / "recipient-compose.template.yml").write_text(
        "Generated by recipient CLI after verification. Runtime recipient Compose must contain no source build contexts.\n",
        encoding="utf-8",
    )
    (release_dir / "release-metadata.json").write_text(
        json.dumps(
            {
                "version": args.version,
                "channel": args.channel,
                "edition": args.edition,
                "architecture": args.architecture,
                "created_by": "distribution/maintainer/build_signed_bundles.py",
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    artifact_dir = ROOT / "distribution" / "bootstrap" / "artifacts"
    cli_artifacts = sorted(artifact_dir.glob("connexin-cli-*.pyz"))
    if cli_artifacts:
        cli = cli_artifacts[-1]
        shutil.copy2(cli, release_dir / cli.name)
        checksum = cli.with_suffix(cli.suffix + ".sha256")
        if checksum.exists():
            shutil.copy2(checksum, release_dir / checksum.name)


def create_outer_archive(release_dir: Path, args: argparse.Namespace) -> Path:
    outer = release_dir.parent / f"connexin-offline-{args.version}-{args.channel}-{args.edition}-{args.architecture}.tar.zst"
    raw_tar = release_dir.parent / f"connexin-offline-{args.version}-{args.channel}-{args.edition}-{args.architecture}.tar"
    with tarfile.open(raw_tar, "w") as tar:
        for path in sorted(release_dir.iterdir()):
            tar.add(path, arcname=path.name)
    if shutil.which("zstd"):
        proc = run(["zstd", "-q", "-f", str(raw_tar), "-o", str(outer)], timeout=600)
        require(proc.returncode == 0, "outer release archive compressed with zstd")
    else:
        outer = outer.with_suffix(".tar.gz")
        with raw_tar.open("rb") as src, gzip.open(outer, "wb") as dst:
            shutil.copyfileobj(src, dst)
        out("PASS", "outer release archive compressed with gzip")
    raw_tar.unlink(missing_ok=True)
    (outer.with_suffix(outer.suffix + ".sha256")).write_text(f"{sha256_file(outer)}  {outer.name}\n", encoding="utf-8")
    return outer


def main() -> int:
    parser = argparse.ArgumentParser(description="Build signed Connexin Docker image bundles")
    parser.add_argument("--version", required=True)
    parser.add_argument("--channel", choices=["stable", "beta"], required=True)
    parser.add_argument("--edition", choices=["runtime", "admin"], default="runtime")
    parser.add_argument("--architecture", default=os.uname().machine)
    parser.add_argument("--output-root", default="distribution/releases")
    parser.add_argument("--dry-run", action="store_true")
    signing = parser.add_mutually_exclusive_group(required=True)
    signing.add_argument("--sign", action="store_true", help="create a production Minisign-signed release")
    signing.add_argument("--no-sign", action="store_true", help="allow unsigned output only for explicit dry-run/test workflows")
    parser.add_argument("--minisign-secret-key")
    parser.add_argument("--public-key-file")
    args = parser.parse_args()
    args.version = validate_version(args.version)
    require(True, "version format valid")
    validate_id("architecture", args.architecture)
    if args.no_sign and not args.dry_run:
        fail("--no-sign is allowed only with --dry-run for local test workflows")
    if args.sign:
        require(bool(args.minisign_secret_key), "--sign requires --minisign-secret-key")
        require(bool(args.public_key_file), "--sign requires --public-key-file")
    release_dir = Path(args.output_root) / args.version
    release_dir.mkdir(parents=True, exist_ok=True)
    artifacts = {service: build_service(service, build_spec, args, release_dir) for service, build_spec in SERVICE_BUILD_SPECS.items()}
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA,
        "name": "connexin",
        "version": args.version,
        "channel": args.channel,
        "edition": args.edition,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "bundle_kind": "full",
        "artifacts": artifacts,
        "platforms_declared": [args.architecture],
        "platforms_live_tested": [args.architecture] if not args.dry_run else [],
    }
    manifest["integrity"] = {"sha256": manifest_checksum(manifest)}
    manifest_path = release_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    checksum = sha256_file(manifest_path)
    (release_dir / "manifest.json.sha256").write_text(f"{checksum}  manifest.json\n", encoding="utf-8")
    sign_manifest(manifest_path, args)
    write_release_extras(release_dir, args)
    sbom = release_dir / "SBOM.txt"
    sbom.write_text("SBOM not generated locally unless syft or another approved SBOM tool is configured.\n", encoding="utf-8")
    outer = create_outer_archive(release_dir, args)
    out("PASS", f"signed-bundle release directory prepared: {release_dir}")
    out("PASS", f"transferable offline release archive prepared: {outer}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
