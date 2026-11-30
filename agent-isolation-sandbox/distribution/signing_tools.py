#!/usr/bin/env python3
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


MINISIGN_KEY_RE = re.compile(r"^[A-Za-z0-9+/=]{40,256}$")


def fail(message: str) -> None:
    print(f"FAIL: {message}")
    raise SystemExit(1)


def result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    result("PASS", message)


def has_control(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def reject_world_writable_parent(path: Path) -> None:
    current = path.parent
    if current.exists() and safe_mode(current) & 0o002:
        fail(f"parent directory is world-writable: {current}")


def require_regular_not_symlink(path: Path, label: str) -> None:
    require(path.exists(), f"{label} exists")
    require(path.is_file(), f"{label} is a regular file")
    require(not path.is_symlink(), f"{label} is not a symlink")


def require_interactive_tty() -> None:
    if os.environ.get("CONNEXIN_SIGNING_TEST_ALLOW_NO_TTY") == "1":
        result("INFO", "noninteractive signing allowed only for explicit local signing tests")
        return
    require(sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty(), "interactive controlling TTY is available for Minisign password entry")


def validate_signature_file(signature: Path) -> None:
    require_regular_not_symlink(signature, "signature output")
    mode = safe_mode(signature)
    require(not (mode & 0o022), "signature output is not group- or world-writable")
    require(signature.stat().st_size > 0, "signature output is nonempty")


def minisign_sign(message: Path, secret_key: Path, signature: Path) -> None:
    require_interactive_tty()
    require_regular_not_symlink(message, "message to sign")
    require_regular_not_symlink(secret_key, "Minisign secret key")
    require(shutil.which("minisign") is not None, "Minisign command is available")
    if signature.exists() and not signature.is_symlink():
        previous = signature.read_bytes()
    else:
        previous = None
    if signature.is_symlink():
        fail("signature output path is a symlink")
    proc = subprocess.run(
        ["minisign", "-Sm", str(message), "-s", str(secret_key), "-x", str(signature)],
        cwd=Path.cwd(),
        shell=False,
        check=False,
    )
    if proc.returncode != 0:
        if previous is None:
            signature.unlink(missing_ok=True)
        else:
            signature.write_bytes(previous)
        fail("Minisign signing failed")
    validate_signature_file(signature)


def minisign_verify(message: Path, signature: Path, public_key: str) -> None:
    require(shutil.which("minisign") is not None, "Minisign command is available for verification")
    proc = subprocess.run(
        ["minisign", "-Vm", str(message), "-x", str(signature), "-P", public_key],
        cwd=Path.cwd(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        shell=False,
        check=False,
    )
    require(proc.returncode == 0, "Minisign signature verifies")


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


def minisign_public_key_value(canonical_key: str) -> str:
    return [line for line in canonical_key.splitlines() if line and not line.startswith("untrusted comment:")][0]


def validate_public_key_file(path: Path) -> tuple[str, str]:
    require_regular_not_symlink(path, "Minisign public key")
    reject_world_writable_parent(path)
    canonical = canonical_minisign_public_key(path.read_text(encoding="utf-8"))
    return canonical, hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_secret_key_file(path: Path) -> None:
    require_regular_not_symlink(path, "Minisign secret key")
    reject_world_writable_parent(path)
    require(path.stat().st_uid == os.getuid(), "Minisign secret key is owned by the current operator")
    require(safe_mode(path) == 0o600, "Minisign secret key mode is exactly 0600")
    require(path.stat().st_size > 0, "Minisign secret key is nonempty")


def fsync_file(path: Path) -> None:
    with path.open("rb") as handle:
        os.fsync(handle.fileno())


def backup_secret_key(secret_key: Path) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for counter in range(100):
        suffix = f".{counter}" if counter else ""
        backup = secret_key.with_name(f"{secret_key.name}.{timestamp}{suffix}.bak")
        try:
            fd = os.open(str(backup), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as dst, secret_key.open("rb") as src:
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        os.chown(backup, secret_key.stat().st_uid, secret_key.stat().st_gid)
        backup.chmod(0o600)
        fsync_file(backup)
        result("PASS", f"protected backup created: {backup}")
        return backup
    fail("could not create exclusive private-key backup")


def restore_secret_key(secret_key: Path, backup: Path) -> None:
    temp = secret_key.with_name(f".{secret_key.name}.restore-{os.getpid()}")
    with os.fdopen(os.open(str(temp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as dst, backup.open("rb") as src:
        shutil.copyfileobj(src, dst)
        dst.flush()
        os.fsync(dst.fileno())
    os.replace(temp, secret_key)
    secret_key.chmod(0o600)
    require(secret_key.stat().st_size > 0, "restored Minisign secret key is nonempty")


def minisign_change_password(secret_key: Path, public_key: Path) -> None:
    validate_secret_key_file(secret_key)
    _, before_fingerprint = validate_public_key_file(public_key)
    result("INFO", f"public_key_sha256_before: {before_fingerprint}")
    backup = backup_secret_key(secret_key)
    require_interactive_tty()
    try:
        proc = subprocess.run(["minisign", "-C", "-s", str(secret_key)], shell=False, check=False)
    except BaseException:
        restore_secret_key(secret_key, backup)
        raise
    if proc.returncode != 0:
        restore_secret_key(secret_key, backup)
        fail("Minisign password change failed; private key restored from backup")
    validate_secret_key_file(secret_key)
    secret_key.chmod(0o600)
    _, after_fingerprint = validate_public_key_file(public_key)
    require(before_fingerprint == after_fingerprint, "public-key fingerprint unchanged after password change")
    result("PASS", "Minisign signing-key password changed")
    result("INFO", f"backup_path: {backup}")
