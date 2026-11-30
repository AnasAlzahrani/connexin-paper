#!/usr/bin/env python3
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP = ROOT / "distribution" / "bootstrap" / "build_bootstrap.py"
BUNDLE = ROOT / "distribution" / "maintainer" / "build_signed_bundles.py"
DELIVERY = ROOT / "distribution" / "maintainer" / "build_delivery_kit.py"
ADMIN = ROOT / "distribution" / "connexin-admin"
PUBLIC_KEY = "R" + "C" * 55


def result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    result("PASS", message)


def run(args: list[str], env: dict[str, str], *, cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd or ROOT, env=env, capture_output=True, text=True, shell=False, check=False, timeout=timeout)


def write_fake_minisign(bin_dir: Path, log_path: Path) -> None:
    path = bin_dir / "minisign"
    path.write_text(
        f"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

log = Path({str(log_path)!r})
args = sys.argv[1:]
log.parent.mkdir(parents=True, exist_ok=True)
with log.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps({{"args": args, "has_password_env": any("PASSWORD" in k.upper() for k in os.environ)}}) + "\\n")

mode = os.environ.get("FAKE_MINISIGN_MODE", "success")
if "-W" in args:
    raise SystemExit(99)
if "-Sm" in args:
    if mode == "fail":
        raise SystemExit(7)
    if mode == "missing-signature":
        raise SystemExit(0)
    try:
        sig = Path(args[args.index("-x") + 1])
    except (ValueError, IndexError):
        msg = Path(args[args.index("-Sm") + 1])
        sig = msg.with_suffix(msg.suffix + ".minisig")
    if sig.is_symlink():
        raise SystemExit(8)
    sig.write_text("fake-signature\\n", encoding="utf-8")
    sig.chmod(0o600)
    raise SystemExit(0)
if "-Vm" in args:
    raise SystemExit(0)
if "-C" in args:
    key = Path(args[args.index("-s") + 1])
    if mode == "change-fail":
        key.write_text("broken\\n", encoding="utf-8")
        raise SystemExit(9)
    key.write_text("changed\\n", encoding="utf-8")
    key.chmod(0o600)
    raise SystemExit(0)
raise SystemExit(1)
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def write_fake_docker(bin_dir: Path) -> None:
    docker = bin_dir / "docker"
    docker.write_text(
        """#!/usr/bin/env python3
import json
import sys
args=sys.argv[1:]
if args[:2] == ["image", "inspect"]:
    print("sha256:" + "1"*64)
    raise SystemExit(0)
if args[:2] == ["image", "save"]:
    open(args[args.index("-o")+1], "wb").write(b"fake-image")
    raise SystemExit(0)
if args[:1] == ["build"]:
    raise SystemExit(0)
raise SystemExit(0)
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def key_files(temp: Path) -> tuple[Path, Path]:
    key_dir = temp / "keys"
    key_dir.mkdir(mode=0o700)
    secret = key_dir / "test.key"
    public = key_dir / "test.pub"
    secret.write_text("secret-key-content\n", encoding="utf-8")
    secret.chmod(0o600)
    public.write_text(f"untrusted comment: test public key\n{PUBLIC_KEY}\n", encoding="utf-8")
    public.chmod(0o644)
    return secret, public


def base_env(temp: Path, fake_bin: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_bin}:{env.get('PATH', '')}",
            "CONNEXIN_SIGNING_TEST_ALLOW_NO_TTY": "1",
        }
    )
    return env


def assert_no_password_leak(log_path: Path) -> None:
    text = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
    require("PASSWORD" not in text, "password variable names are absent from fake Minisign log")
    require("-W" not in text, "Minisign passwordless flag is never used")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="connexin-signing-validation-") as tmp:
        temp = Path(tmp)
        fake_bin = temp / "bin"
        fake_bin.mkdir()
        log_path = temp / "minisign.jsonl"
        write_fake_minisign(fake_bin, log_path)
        write_fake_docker(fake_bin)
        secret, public = key_files(temp)
        env = base_env(temp, fake_bin)

        no_tty_env = env.copy()
        no_tty_env.pop("CONNEXIN_SIGNING_TEST_ALLOW_NO_TTY", None)
        no_tty = run(["python3", str(BOOTSTRAP), "--version", "9.9.9-test", "--output-dir", str(temp / "no-tty"), "--sign", "--minisign-secret-key", str(secret)], no_tty_env)
        require(no_tty.returncode != 0 and "interactive" in (no_tty.stdout + no_tty.stderr).lower(), "production signing without a TTY fails clearly")

        boot = run(["python3", str(BOOTSTRAP), "--version", "9.9.9-test", "--output-dir", str(temp / "bootstrap"), "--sign", "--minisign-secret-key", str(secret)], env)
        require(boot.returncode == 0, "bootstrap signing accepts successful Minisign exit")
        require((temp / "bootstrap" / "connexin-cli-9.9.9-test.pyz.minisig").exists(), "bootstrap signature output exists")
        fail_env = env.copy()
        fail_env["FAKE_MINISIGN_MODE"] = "fail"
        boot_fail = run(["python3", str(BOOTSTRAP), "--version", "9.9.8-test", "--output-dir", str(temp / "bootstrap-fail"), "--sign", "--minisign-secret-key", str(secret)], fail_env)
        require(boot_fail.returncode != 0, "failed Minisign exit rejects bootstrap build")
        missing_env = env.copy()
        missing_env["FAKE_MINISIGN_MODE"] = "missing-signature"
        boot_missing = run(["python3", str(BOOTSTRAP), "--version", "9.9.7-test", "--output-dir", str(temp / "bootstrap-missing"), "--sign", "--minisign-secret-key", str(secret)], missing_env)
        require(boot_missing.returncode != 0, "missing bootstrap signature output rejects build")
        symlink_out = temp / "bootstrap-symlink"
        symlink_out.mkdir()
        (symlink_out / "connexin-cli-9.9.6-test.pyz.minisig").symlink_to(temp / "target.sig")
        boot_symlink = run(["python3", str(BOOTSTRAP), "--version", "9.9.6-test", "--output-dir", str(symlink_out), "--sign", "--minisign-secret-key", str(secret)], env)
        require(boot_symlink.returncode != 0, "symlinked bootstrap signature output is rejected")

        bundle = run(["python3", str(BUNDLE), "--version", "9.9.9-test", "--channel", "beta", "--edition", "runtime", "--architecture", "x86_64", "--output-root", str(temp / "releases"), "--dry-run", "--sign", "--minisign-secret-key", str(secret), "--public-key-file", str(public)], env)
        require(bundle.returncode == 0, "runtime bundle manifest signing uses safe interactive path")
        require((temp / "releases" / "9.9.9-test" / "manifest.json.minisig").exists(), "runtime bundle signature exists")
        conflict = run(["python3", str(BUNDLE), "--version", "9.9.3-test", "--channel", "beta", "--edition", "runtime", "--architecture", "x86_64", "--output-root", str(temp / "conflict"), "--dry-run", "--sign", "--no-sign"], env)
        require(conflict.returncode != 0, "--sign and --no-sign conflict is rejected")
        missing_sign = run(["python3", str(BUNDLE), "--version", "9.9.2-test", "--channel", "beta", "--edition", "runtime", "--architecture", "x86_64", "--output-root", str(temp / "missing-sign"), "--dry-run", "--minisign-secret-key", str(secret), "--public-key-file", str(public)], env)
        require(missing_sign.returncode != 0, "production signing without --sign is rejected")
        unsigned_production = run(["python3", str(BUNDLE), "--version", "9.9.1-test", "--channel", "beta", "--edition", "runtime", "--architecture", "x86_64", "--output-root", str(temp / "unsigned-production"), "--no-sign"], env)
        require(unsigned_production.returncode != 0, "unsigned production release is rejected")
        existing_release = temp / "releases-existing" / "9.9.8-test"
        existing_release.mkdir(parents=True)
        existing_sig = existing_release / "manifest.json.minisig"
        existing_sig.write_text("previous-signature\n", encoding="utf-8")
        existing_hash = sha256_file(existing_sig)
        bundle_fail = run(["python3", str(BUNDLE), "--version", "9.9.8-test", "--channel", "beta", "--edition", "runtime", "--architecture", "x86_64", "--output-root", str(temp / "releases-existing"), "--dry-run", "--sign", "--minisign-secret-key", str(secret), "--public-key-file", str(public)], fail_env)
        require(bundle_fail.returncode != 0, "nonzero Minisign exit rejects runtime release")
        require(existing_sig.exists() and sha256_file(existing_sig) == existing_hash, "existing signed runtime artifact is preserved on failure")

        delivery = run(["python3", str(DELIVERY), "--version", "0.3.1-beta.1", "--channel", "beta", "--edition", "runtime", "--architecture", "x86_64", "--output-dir", str(temp / "kits"), "--public-key-file", str(public), "--sign", "--minisign-secret-key", str(secret)], env, timeout=900)
        require(delivery.returncode == 0, "delivery-kit signing uses safe interactive path")
        require((temp / "kits" / "connexin-delivery-kit-0.3.1-beta.1-beta-runtime-x86_64.tar.gz.minisig").exists(), "delivery-kit signature exists")
        delivery_fail = run(["python3", str(DELIVERY), "--version", "0.3.1-beta.1", "--channel", "beta", "--edition", "runtime", "--architecture", "x86_64", "--output-dir", str(temp / "kits-fail"), "--public-key-file", str(public), "--sign", "--minisign-secret-key", str(secret)], fail_env, timeout=900)
        require(delivery_fail.returncode != 0, "delivery-kit signing failure rejects completion")

        unsigned = run(["python3", str(BUNDLE), "--version", "9.9.5-test", "--channel", "beta", "--edition", "runtime", "--architecture", "x86_64", "--output-root", str(temp / "unsigned"), "--dry-run", "--no-sign"], no_tty_env)
        require(unsigned.returncode == 0, "explicit dry-run/no-sign mode remains noninteractive")

        missing = run(["python3", str(ADMIN), "signing-key", "change-password", "--secret-key", str(temp / "missing.key"), "--public-key", str(public)], env)
        require(missing.returncode != 0, "password-change rejects missing secret key")
        symlink_key = temp / "keys" / "symlink.key"
        symlink_key.symlink_to(secret)
        symlink = run(["python3", str(ADMIN), "signing-key", "change-password", "--secret-key", str(symlink_key), "--public-key", str(public)], env)
        require(symlink.returncode != 0, "password-change rejects symlink secret key")
        unsafe_secret = temp / "keys" / "unsafe.key"
        unsafe_secret.write_text("unsafe\n", encoding="utf-8")
        unsafe_secret.chmod(0o644)
        unsafe = run(["python3", str(ADMIN), "signing-key", "change-password", "--secret-key", str(unsafe_secret), "--public-key", str(public)], env)
        require(unsafe.returncode != 0, "password-change rejects unsafe secret-key mode")
        unsafe_dir = temp / "unsafe-dir"
        unsafe_dir.mkdir(mode=0o777)
        unsafe_dir.chmod(0o777)
        unsafe_parent_key = unsafe_dir / "key"
        unsafe_parent_pub = unsafe_dir / "pub"
        unsafe_parent_key.write_text("secret\n", encoding="utf-8")
        unsafe_parent_key.chmod(0o600)
        unsafe_parent_pub.write_text(f"untrusted comment: test public key\n{PUBLIC_KEY}\n", encoding="utf-8")
        unsafe_parent = run(["python3", str(ADMIN), "signing-key", "change-password", "--secret-key", str(unsafe_parent_key), "--public-key", str(unsafe_parent_pub)], env)
        require(unsafe_parent.returncode != 0, "password-change rejects unsafe parent directory")

        before_public_hash = sha256_file(public)
        change = run(["python3", str(ADMIN), "signing-key", "change-password", "--secret-key", str(secret), "--public-key", str(public)], env)
        require(change.returncode == 0, "password-change success path passes")
        backups = list(secret.parent.glob("test.key.*.bak"))
        require(bool(backups) and stat.S_IMODE(backups[0].stat().st_mode) == 0o600, "password-change creates private 0600 backup")
        require(sha256_file(public) == before_public_hash, "password-change preserves public-key fingerprint")
        args_logged = [json.loads(line)["args"] for line in log_path.read_text(encoding="utf-8").splitlines()]
        require(any(args[:3] == ["-C", "-s", str(secret)] for args in args_logged), "password-change passes only -C -s <key> to Minisign")
        changed_text = secret.read_text(encoding="utf-8")
        fail_change_env = env.copy()
        fail_change_env["FAKE_MINISIGN_MODE"] = "change-fail"
        failed_change = run(["python3", str(ADMIN), "signing-key", "change-password", "--secret-key", str(secret), "--public-key", str(public)], fail_change_env)
        require(failed_change.returncode != 0, "password-change fake failure exits nonzero")
        require(secret.read_text(encoding="utf-8") == changed_text, "password-change restores backup on failure")
        assert_no_password_leak(log_path)
        output = "\n".join([boot.stdout, boot.stderr, change.stdout, change.stderr, failed_change.stdout, failed_change.stderr])
        require("secret-key-content" not in output and "broken" not in output, "secret-key contents are not exposed in command output")

    result("PASS", "Connexin signing-tool validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
