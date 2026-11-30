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
import tempfile
from pathlib import Path


MINISIGN_KEY_RE = re.compile(r"^[A-Za-z0-9+/=]{40,256}$")
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_KIT_FILE_BYTES = 30 * 1024 * 1024 * 1024


def out(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    out("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    out("PASS", message)


def has_control(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def run(args: list[str], *, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, shell=False, check=False, timeout=timeout)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def reject_world_writable(path: Path) -> None:
    for current in (path, path.parent):
        require(current.exists(), f"path exists: {current}")
        mode = stat.S_IMODE(current.stat().st_mode)
        require(not (mode & 0o002), f"path is not world-writable: {current}")


def require_regular_safe(path: Path, label: str) -> None:
    require(path.exists(), f"{label} exists")
    require(not path.is_symlink(), f"{label} is not a symlink")
    require(path.is_file(), f"{label} is a regular file")
    reject_world_writable(path)
    require(path.stat().st_size <= MAX_KIT_FILE_BYTES, f"{label} size is bounded")


def canonical_minisign_public_key(text: str) -> str:
    if len(text.encode("utf-8")) > 4096:
        fail("Minisign public key file is too large")
    if has_control(text.replace("\n", "")):
        fail("Minisign public key contains control characters")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        fail("Minisign public key file is empty")
    key_lines = [line for line in lines if not line.startswith("untrusted comment:")]
    require(len(key_lines) == 1, "Minisign public key contains one key line")
    key = key_lines[0]
    require(key.startswith("R") and MINISIGN_KEY_RE.fullmatch(key) is not None, "Minisign public key format is valid")
    if any(line.startswith("trusted comment:") for line in lines):
        fail("trusted comments are not valid for a Minisign public key file")
    comments = [line for line in lines if line.startswith("untrusted comment:")]
    return "\n".join(comments[:1] + [key]) + "\n"


def minisign_key_value(canonical_key: str) -> str:
    return [line for line in canonical_key.splitlines() if line and not line.startswith("untrusted comment:")][0]


def read_checksum_file(path: Path, expected_name: str) -> str:
    require_regular_safe(path, f"{expected_name} checksum")
    line = path.read_text(encoding="utf-8").splitlines()[0].strip()
    parts = line.split()
    require(bool(parts) and re.fullmatch(r"[0-9a-f]{64}", parts[0]) is not None, f"{expected_name} checksum format is valid")
    if len(parts) > 1:
        require(Path(parts[-1]).name == expected_name, f"{expected_name} checksum references expected filename")
    return parts[0]


def verify_sha256(path: Path, checksum_path: Path, label: str) -> None:
    expected = read_checksum_file(checksum_path, path.name)
    require(sha256_file(path) == expected, f"{label} SHA-256 matches")


def verify_minisign(path: Path, signature: Path, public_key: Path) -> None:
    require_regular_safe(signature, f"{path.name} Minisign signature")
    require(shutil.which("minisign") is not None, "Minisign command is available")
    canonical_key = canonical_minisign_public_key(public_key.read_text(encoding="utf-8"))
    proc = run(["minisign", "-Vm", str(path), "-x", str(signature), "-P", minisign_key_value(canonical_key)])
    require(proc.returncode == 0, f"{path.name} Minisign signature verifies")


def install_cli(cli: Path, *, update_cli: bool) -> Path:
    bin_home = Path(os.environ.get("XDG_BIN_HOME", Path.home() / ".local" / "bin")).expanduser()
    if bin_home.exists():
        require(bin_home.is_dir() and not bin_home.is_symlink(), "XDG bin directory is a normal directory")
        mode = stat.S_IMODE(bin_home.stat().st_mode)
        require(not (mode & 0o022), "XDG bin directory is not group- or world-writable")
    else:
        bin_home.mkdir(parents=True, mode=0o700)
    dest = bin_home / "connexin"
    if dest.exists():
        require(not dest.is_symlink(), "existing Connexin CLI path is not a symlink")
        require(dest.is_file(), "existing Connexin CLI path is a regular file")
        if sha256_file(dest) == sha256_file(cli):
            dest.chmod(0o755)
            out("PASS", f"same Connexin CLI already installed at {dest}")
            return dest
        require(update_cli, "different existing Connexin CLI requires --update-cli")
    with tempfile.NamedTemporaryFile(prefix=".connexin.", dir=bin_home, delete=False) as handle:
        temp_path = Path(handle.name)
        with cli.open("rb") as src:
            shutil.copyfileobj(src, handle)
    try:
        temp_path.chmod(0o755)
        os.replace(temp_path, dest)
    finally:
        if temp_path.exists():
            temp_path.unlink()
    require(sha256_file(dest) == sha256_file(cli), "installed Connexin CLI hash matches source")
    out("PASS", f"installed Connexin CLI to {dest}")
    return dest


def main() -> int:
    parser = argparse.ArgumentParser(description="Install the Connexin offline recipient CLI from a delivery kit")
    parser.add_argument("--expected-key-sha256", required=True)
    parser.add_argument("--install-release", action="store_true", help="install the included release but leave it stopped unless --start is also supplied")
    parser.add_argument("--start", action="store_true", help="start only with --install-release after all verification passes")
    parser.add_argument("--update-cli", action="store_true", help="allow replacing an existing different Connexin CLI")
    args = parser.parse_args()

    expected_fingerprint = args.expected_key_sha256.lower()
    require(FINGERPRINT_RE.fullmatch(expected_fingerprint) is not None, "expected public-key fingerprint format is valid")
    require(not (args.start and not args.install_release), "--start requires --install-release")

    kit = Path(__file__).resolve().parent
    reject_world_writable(kit)
    info_path = kit / "RELEASE_INFO.json"
    require_regular_safe(info_path, "release info")
    info = json.loads(info_path.read_text(encoding="utf-8"))

    cli_name = info["cli"]["artifact"]
    runtime_name = info["runtime_bundle"]["artifact"]
    public_key_name = info["public_key"]
    cli = kit / cli_name
    runtime = kit / runtime_name
    public_key = kit / public_key_name
    cli_checksum = kit / f"{cli_name}.sha256"
    cli_signature = kit / f"{cli_name}.minisig"
    runtime_checksum = kit / f"{runtime_name}.sha256"
    readme = kit / "RECIPIENT_README.md"

    for label, path in (
        ("Connexin CLI artifact", cli),
        ("runtime bundle", runtime),
        ("public key", public_key),
        ("recipient README", readme),
    ):
        require_regular_safe(path, label)

    canonical_key = canonical_minisign_public_key(public_key.read_text(encoding="utf-8"))
    actual_fingerprint = hashlib.sha256(canonical_key.encode("utf-8")).hexdigest()
    require(actual_fingerprint == expected_fingerprint, "public-key fingerprint matches expected value")

    verify_sha256(cli, cli_checksum, "Connexin CLI")
    verify_minisign(cli, cli_signature, public_key)
    verify_sha256(runtime, runtime_checksum, "runtime bundle")

    installed_cli = install_cli(cli, update_cli=args.update_cli)
    enroll = run([str(installed_cli), "trust-key", "--file", str(public_key)])
    sys.stdout.write(enroll.stdout)
    require(enroll.returncode == 0, "trusted public key enrolled through Connexin CLI")
    inspect = run([str(installed_cli), "inspect-bundle", "--bundle", str(runtime)], timeout=300)
    sys.stdout.write(inspect.stdout)
    require(inspect.returncode == 0, "included signed runtime bundle inspected successfully")

    if args.install_release:
        command = [str(installed_cli), "install", "--bundle", str(runtime)]
        if args.start:
            command.append("--start")
        install = run(command, timeout=900)
        sys.stdout.write(install.stdout)
        require(install.returncode == 0, "included Connexin release installed")
        if args.start:
            out("PASS", "Connexin release started after explicit --start")
        else:
            out("INFO", "Connexin release installed and left stopped")
    else:
        out("INFO", "default bootstrap completed without Docker image loading or container startup")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
