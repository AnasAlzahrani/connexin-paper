#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
SERVICES = {
    "external-edge": "a2a_external_edge",
    "gateway": "gateway",
    "message-bus": "message_bus",
    "worker": "agent_alpha",
    "reviewer": "agent_beta",
}
CHANNELS = {"stable", "beta"}
EDITIONS = {"runtime", "admin"}
VERSION_RE = re.compile(r"^[0-9]+[.][0-9]+[.][0-9]+(?:[-][A-Za-z0-9_.-]+)?$")
SAFE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,253}$")


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run(args: list[str], timeout: int = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, shell=False, check=False, timeout=timeout)


def canonical_json(data: dict[str, Any]) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def manifest_checksum(manifest: dict[str, Any]) -> str:
    payload = {k: v for k, v in manifest.items() if k != "integrity"}
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def validate_args(args: argparse.Namespace) -> None:
    require(VERSION_RE.fullmatch(args.version) is not None, "release version format valid")
    require(args.channel in CHANNELS, "release channel valid")
    require(args.edition in EDITIONS, "release edition valid")
    require(SAFE_RE.fullmatch(args.registry) is not None and "/" not in args.registry, "registry coordinate valid")
    require(SAFE_RE.fullmatch(args.namespace) is not None, "image namespace valid")


def git_dirty() -> bool:
    if not (ROOT / ".git").exists():
        return False
    status = run(["git", "status", "--porcelain"])
    if status.returncode != 0:
        return True
    return bool(status.stdout.strip())


def image_ref(registry: str, namespace: str, service: str, digest: str) -> str:
    return f"{registry}/{namespace}/{service}@{digest}"


def inspect_digest(tag: str) -> str:
    proc = run(["docker", "image", "inspect", tag, "--format", "{{json .RepoDigests}}"])
    if proc.returncode != 0:
        fail(f"could not inspect image digest for {tag}")
    try:
        digests = json.loads(proc.stdout)
    except json.JSONDecodeError:
        fail(f"could not parse image digests for {tag}")
    if not digests:
        image_id = run(["docker", "image", "inspect", tag, "--format", "{{.Id}}"])
        require(image_id.returncode == 0 and image_id.stdout.strip().startswith("sha256:"), f"local image ID available for {tag}")
        return image_id.stdout.strip()
    digest = str(digests[0]).split("@", 1)[1]
    require(digest.startswith("sha256:"), f"registry digest available for {tag}")
    return digest


def fake_digest(seed: str) -> str:
    return "sha256:" + hashlib.sha256(seed.encode("utf-8")).hexdigest()


def generate_manifest(args: argparse.Namespace, digests: dict[str, str]) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "name": "connexin",
        "version": args.version,
        "channel": args.channel,
        "edition": args.edition,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source": {
            "repository": "private",
            "dirty_allowed": bool(args.allow_dirty),
        },
        "images": {},
        "platforms": args.platforms.split(","),
    }
    for service, digest in digests.items():
        manifest["images"][service] = {
            "ref": image_ref(args.registry, args.namespace, service, digest),
            "digest": digest,
            "platforms": args.platforms.split(","),
        }
    manifest["integrity"] = {"sha256": manifest_checksum(manifest)}
    return manifest


def write_artifacts(args: argparse.Namespace, manifest: dict[str, Any]) -> None:
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / f"connexin-release-{args.version}-{args.channel}-{args.edition}.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    checksum = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    checksum_path = manifest_path.with_suffix(manifest_path.suffix + ".sha256")
    checksum_path.write_text(f"{checksum}  {manifest_path.name}\n", encoding="utf-8")
    print_result("PASS", f"release manifest written: {manifest_path}")
    print_result("PASS", f"release manifest checksum written: {checksum_path}")


def build_images(args: argparse.Namespace) -> dict[str, str]:
    digests: dict[str, str] = {}
    for service, context in SERVICES.items():
        tag = f"{args.registry}/{args.namespace}/{service}:{args.version}-{args.channel}-{args.edition}"
        context_path = ROOT / context
        require(context_path.exists(), f"build context exists for {service}")
        if args.dry_run:
            digests[service] = fake_digest(f"{tag}-{context}")
            print_result("INFO", f"dry-run image: {tag}")
            continue
        build = run(["docker", "build", "-t", tag, str(context_path)])
        require(build.returncode == 0, f"built image for {service}")
        if args.push:
            push = run(["docker", "push", tag], timeout=900)
            require(push.returncode == 0, f"pushed image for {service}")
        digests[service] = inspect_digest(tag)
    return digests


def write_sbom_note(args: argparse.Namespace) -> None:
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    sbom_path = out / f"connexin-sbom-{args.version}.txt"
    if shutil.which("syft"):
        sbom_path.write_text("SBOM generation available through syft; run per image in the private CI workflow.\n", encoding="utf-8")
    else:
        sbom_path.write_text("SBOM not generated locally because syft is not installed.\n", encoding="utf-8")
    print_result("INFO", f"SBOM status recorded: {sbom_path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Maintainer release manifest builder for Connexin")
    parser.add_argument("--registry", required=True)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--channel", choices=sorted(CHANNELS), required=True)
    parser.add_argument("--edition", choices=sorted(EDITIONS), default="runtime")
    parser.add_argument("--platforms", default="linux/amd64,linux/arm64")
    parser.add_argument("--output-dir", default="distribution/releases")
    parser.add_argument("--dry-run", action="store_true", help="create a local manifest with deterministic fake digests")
    parser.add_argument("--push", action="store_true", help="push versioned images after building")
    parser.add_argument("--allow-dirty", action="store_true", help="allow dirty Git state for development-only release rehearsal")
    args = parser.parse_args()

    validate_args(args)
    if git_dirty() and not args.allow_dirty:
        fail("Git working tree is dirty; use --allow-dirty only for development rehearsal")
    if args.push and args.dry_run:
        fail("--push cannot be combined with --dry-run")
    if args.push:
        print_result("INFO", "registry push requires maintainer-provided authentication outside this tool")
    digests = build_images(args)
    manifest = generate_manifest(args, digests)
    write_artifacts(args, manifest)
    write_sbom_note(args)
    print_result("PASS", "maintainer release tooling completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
