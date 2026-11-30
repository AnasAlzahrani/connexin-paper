#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "distribution"
sys.path.insert(0, str(DIST))
from signing_tools import minisign_sign, minisign_public_key_value, minisign_verify, validate_public_key_file, validate_signature_file  # noqa: E402
VERSION_RE = re.compile(r"^(0|[1-9][0-9]*)[.](0|[1-9][0-9]*)[.](0|[1-9][0-9]*)(?:[-]([0-9A-Za-z.-]+))?$")
SAFE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
EXPECTED_PUBLIC_KEY_FINGERPRINT = "01903e88ed0553050b7aabcc145aa0aa6177990275c106784a27b0d4bedff349"
DEFAULT_VERSION = "0.3.1-beta.1"
DEFAULT_CHANNEL = "beta"
DEFAULT_EDITION = "runtime"
DEFAULT_ARCH = "x86_64"


def out(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    out("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    out("PASS", message)


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, shell=False, check=False, timeout=180)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def reject_unsafe_source(path: Path, label: str) -> None:
    require(path.exists(), f"{label} exists")
    require(path.is_file(), f"{label} is a regular file")
    require(not path.is_symlink(), f"{label} is not a symlink")
    for current in (path, path.parent):
        mode = stat.S_IMODE(current.stat().st_mode)
        require(not (mode & 0o002), f"{label} path is not world-writable: {current}")


def validate_segment(name: str, value: str, pattern: re.Pattern[str] = SAFE_RE) -> str:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value) or not pattern.fullmatch(value):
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


def copy_file(src: Path, dest: Path, mode: int = 0o644) -> None:
    reject_unsafe_source(src, src.name)
    shutil.copy2(src, dest)
    dest.chmod(mode)


def recipient_readme(version: str, fingerprint: str, runtime_bundle: str) -> str:
    return f"""# Connexin Offline Delivery Kit {version}

This kit contains the signed Connexin recipient CLI, signed runtime bundle,
checksums, public signing key, and local installer.

Before extraction, verify the outer delivery archive SHA-256 and Minisign
signature if this kit was production-signed. The trusted public-key fingerprint
must be confirmed through an independent trusted channel:

```text
{fingerprint}
```

Install only the CLI, enroll trust, and inspect the included runtime bundle:

```bash
./install-connexin --expected-key-sha256 {fingerprint}
```

Optionally install the included runtime bundle and leave it stopped:

```bash
./install-connexin --expected-key-sha256 {fingerprint} --install-release
```

Start only when explicitly intended:

```bash
./install-connexin --expected-key-sha256 {fingerprint} --install-release --start
```

The default installer path does not load Docker images, create containers,
modify networks, or start Connexin. The runtime bundle included here is:

```text
{runtime_bundle}
```
"""


def deterministic_tar(source_dir: Path, output: Path) -> None:
    with tarfile.open(output, "w:gz", format=tarfile.PAX_FORMAT) as tar:
        for path in [source_dir] + sorted(source_dir.rglob("*")):
            rel = Path(source_dir.name) / path.relative_to(source_dir)
            info = tar.gettarinfo(str(path), arcname=str(rel))
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = 0
            if path.is_file():
                with path.open("rb") as handle:
                    tar.addfile(info, handle)
            elif path.is_dir():
                tar.addfile(info)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a Connexin offline delivery kit")
    parser.add_argument("--version", default=DEFAULT_VERSION)
    parser.add_argument("--channel", default=DEFAULT_CHANNEL)
    parser.add_argument("--edition", default=DEFAULT_EDITION)
    parser.add_argument("--architecture", default=DEFAULT_ARCH)
    parser.add_argument("--output-dir", default="distribution/delivery_kits")
    parser.add_argument("--public-key-file", default="/root/.config/connexin-signing/connexin-release.pub")
    parser.add_argument("--sign", action="store_true")
    parser.add_argument("--minisign-secret-key")
    args = parser.parse_args()

    version = validate_version(args.version)
    channel = validate_segment("channel", args.channel)
    edition = validate_segment("edition", args.edition)
    architecture = validate_segment("architecture", args.architecture)

    runtime_name = f"connexin-offline-{version}-{channel}-{edition}-{architecture}.tar.zst"
    cli_name = f"connexin-cli-{version}.pyz"
    runtime = ROOT / "distribution" / "releases" / runtime_name
    runtime_sha = runtime.with_suffix(runtime.suffix + ".sha256")
    cli = ROOT / "distribution" / "bootstrap" / "artifacts" / cli_name
    cli_sha = cli.with_suffix(cli.suffix + ".sha256")
    cli_sig = cli.with_suffix(cli.suffix + ".minisig")
    public_key = Path(args.public_key_file)
    installer_src = ROOT / "distribution" / "bootstrap" / "install_connexin.py"

    files = {
        "install-connexin": installer_src,
        cli_name: cli,
        f"{cli_name}.sha256": cli_sha,
        f"{cli_name}.minisig": cli_sig,
        runtime_name: runtime,
        f"{runtime_name}.sha256": runtime_sha,
        "connexin-release.pub": public_key,
    }

    out_dir = ROOT / args.output_dir
    stage = out_dir / f"connexin-delivery-kit-{version}-{channel}-{edition}-{architecture}"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    for dest_name, src in files.items():
        mode = 0o755 if dest_name == "install-connexin" else 0o644
        copy_file(src, stage / dest_name, mode)

    release_info = {
        "schema": "connexin.delivery-kit.v1",
        "version": version,
        "channel": channel,
        "edition": edition,
        "architecture": architecture,
        "signed_outer": bool(args.sign),
        "public_key": "connexin-release.pub",
        "public_key_sha256": EXPECTED_PUBLIC_KEY_FINGERPRINT,
        "cli": {
            "artifact": cli_name,
            "sha256": sha256_file(cli),
            "signature": f"{cli_name}.minisig",
        },
        "runtime_bundle": {
            "artifact": runtime_name,
            "sha256": sha256_file(runtime),
        },
        "installer": "install-connexin",
    }
    (stage / "RELEASE_INFO.json").write_text(json.dumps(release_info, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (stage / "RECIPIENT_README.md").write_text(recipient_readme(version, EXPECTED_PUBLIC_KEY_FINGERPRINT, runtime_name), encoding="utf-8")

    archive = out_dir / f"{stage.name}.tar.gz"
    checksum = archive.with_suffix(archive.suffix + ".sha256")
    if archive.exists():
        archive.unlink()
    deterministic_tar(stage, archive)
    checksum.write_text(f"{sha256_file(archive)}  {archive.name}\n", encoding="utf-8")
    if args.sign:
        if not args.minisign_secret_key:
            fail("--sign requires --minisign-secret-key")
        require(shutil.which("minisign") is not None, "Minisign command is available for outer kit signing")
        signature = archive.with_suffix(archive.suffix + ".minisig")
        minisign_sign(archive, Path(args.minisign_secret_key), signature)
        validate_signature_file(signature)
        canonical, _ = validate_public_key_file(public_key)
        minisign_verify(archive, signature, minisign_public_key_value(canonical))
        require(signature.exists(), "outer delivery archive Minisign signature created")
    else:
        out("INFO", "unsigned local validation kit built; do not transfer as production")
    out("PASS", f"delivery kit archive created: {archive}")
    out("PASS", f"delivery kit checksum created: {checksum}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
