#!/usr/bin/env python3
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "distribution" / "maintainer" / "build_delivery_kit.py"
EXPECTED_FINGERPRINT = "01903e88ed0553050b7aabcc145aa0aa6177990275c106784a27b0d4bedff349"
VERSION = "0.3.1-beta.1"


def print_result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    print_result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    print_result("PASS", message)


def run(args: list[str], env: dict[str, str], *, cwd: Path | None = None, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd or ROOT, env=env, capture_output=True, text=True, shell=False, check=False, timeout=timeout)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_fake_minisign(bin_dir: Path, expected_cli_hash: str, expected_cli_sig_hash: str) -> None:
    minisign = bin_dir / "minisign"
    minisign.write_text(
        f"""#!/usr/bin/env python3
import hashlib
import sys
from pathlib import Path

args = sys.argv[1:]
try:
    message = Path(args[args.index("-Vm") + 1])
    signature = Path(args[args.index("-x") + 1])
    public_key = args[args.index("-P") + 1]
except (ValueError, IndexError):
    raise SystemExit(1)

def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

if not public_key.startswith("R"):
    raise SystemExit(1)
if message.name.endswith(".pyz"):
    if sha256(message) != {expected_cli_hash!r}:
        raise SystemExit(1)
    if sha256(signature) != {expected_cli_sig_hash!r}:
        raise SystemExit(1)
    raise SystemExit(0)
if message.name == "manifest.json" and signature.exists():
    raise SystemExit(0)
raise SystemExit(1)
""",
        encoding="utf-8",
    )
    minisign.chmod(0o755)


def write_fake_docker(bin_dir: Path, log_path: Path) -> None:
    docker = bin_dir / "docker"
    docker.write_text(
        f"""#!/usr/bin/env python3
import json
import sys
from pathlib import Path

Path({str(log_path)!r}).parent.mkdir(parents=True, exist_ok=True)
with Path({str(log_path)!r}).open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
raise SystemExit(0)
""",
        encoding="utf-8",
    )
    docker.chmod(0o755)


def extract_archive(archive: Path, dest: Path) -> Path:
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(dest)
    entries = [path for path in dest.iterdir() if path.is_dir()]
    require(len(entries) == 1, "delivery archive extracts to one directory")
    return entries[0]


def copy_tree(src: Path, dest: Path) -> Path:
    shutil.copytree(src, dest)
    return dest


def installer_env(temp: Path, fake_bin: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{fake_bin}:{env.get('PATH', '')}",
            "HOME": str(temp / "home"),
            "XDG_CONFIG_HOME": str(temp / "config"),
            "XDG_DATA_HOME": str(temp / "data"),
            "XDG_CACHE_HOME": str(temp / "cache"),
            "XDG_BIN_HOME": str(temp / "bin"),
        }
    )
    return env


def run_installer(kit: Path, env: dict[str, str], *extra: str) -> subprocess.CompletedProcess[str]:
    return run([str(kit / "install-connexin"), "--expected-key-sha256", EXPECTED_FINGERPRINT, *extra], env, cwd=kit, timeout=600)


def assert_no_forbidden_commands(paths: list[Path]) -> None:
    forbidden = ["sudo", "sudo docker", "curl", "wget", "docker prune", "firewall", "systemctl", "tailscale", "shell=True", "os.system", "eval("]
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for item in forbidden:
            require(item not in text, f"forbidden command string absent from {path.relative_to(ROOT)}: {item}")


def assert_no_private_material(kit: Path) -> None:
    patterns = ["PRIVATE KEY", "BEGIN OPENSSH PRIVATE KEY", "CONNEXIN_GATEWAY_TOKEN=", "Authorization: Bearer "]
    checked = 0
    for path in kit.rglob("*"):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        checked += 1
        for pattern in patterns:
            require(pattern not in text, f"private/secret pattern absent from {path.relative_to(kit)}")
    require(checked > 0, "delivery kit text files scanned for private/secret patterns")


def main() -> int:
    require(BUILDER.exists(), "delivery-kit builder exists")
    installer_src = ROOT / "distribution" / "bootstrap" / "install_connexin.py"
    require(installer_src.exists(), "delivery-kit installer source exists")
    assert_no_forbidden_commands([BUILDER, installer_src])

    cli = ROOT / "distribution" / "bootstrap" / "artifacts" / f"connexin-cli-{VERSION}.pyz"
    cli_sig = cli.with_suffix(cli.suffix + ".minisig")
    expected_cli_hash = sha256_file(cli)
    expected_cli_sig_hash = sha256_file(cli_sig)

    with tempfile.TemporaryDirectory(prefix="connexin-delivery-validation-") as tmp:
        temp = Path(tmp)
        fake_bin = temp / "fake-bin"
        fake_bin.mkdir()
        docker_log = temp / "docker-calls.jsonl"
        write_fake_minisign(fake_bin, expected_cli_hash, expected_cli_sig_hash)
        write_fake_docker(fake_bin, docker_log)
        env = os.environ.copy()
        env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"

        build = run(["python3", str(BUILDER), "--output-dir", str(temp / "kits")], env, timeout=900)
        require(build.returncode == 0, "unsigned local validation delivery kit builds")
        archive = temp / "kits" / f"connexin-delivery-kit-{VERSION}-beta-runtime-x86_64.tar.gz"
        checksum = archive.with_suffix(archive.suffix + ".sha256")
        require(archive.exists(), "delivery archive exists")
        require(checksum.exists(), "delivery archive checksum exists")
        extract_root = temp / "extract"
        extract_root.mkdir(mode=0o700)
        kit = extract_archive(archive, extract_root)

        expected_files = {
            "install-connexin",
            f"connexin-cli-{VERSION}.pyz",
            f"connexin-cli-{VERSION}.pyz.sha256",
            f"connexin-cli-{VERSION}.pyz.minisig",
            f"connexin-offline-{VERSION}-beta-runtime-x86_64.tar.zst",
            f"connexin-offline-{VERSION}-beta-runtime-x86_64.tar.zst.sha256",
            "connexin-release.pub",
            "RELEASE_INFO.json",
            "RECIPIENT_README.md",
        }
        require({path.name for path in kit.iterdir()} == expected_files, "delivery kit contains exact allowlisted files")
        assert_no_private_material(kit)

        ok_env = installer_env(temp / "ok", fake_bin)
        ok = run_installer(kit, ok_env)
        require(ok.returncode == 0, "correct delivery kit installer passes")
        require(not docker_log.exists(), "default bootstrap performs no Docker action")
        installed = Path(ok_env["XDG_BIN_HOME"]) / "connexin"
        require(installed.exists(), "Connexin CLI installed to XDG bin")
        idempotent = run_installer(kit, ok_env)
        require(idempotent.returncode == 0, "installer is idempotent for same CLI and key")

        missing = copy_tree(kit, temp / "missing")
        (missing / "RECIPIENT_README.md").unlink()
        missing_run = run_installer(missing, installer_env(temp / "missing-home", fake_bin))
        require(missing_run.returncode != 0, "missing required file is rejected")

        altered_cli = copy_tree(kit, temp / "altered-cli")
        with (altered_cli / f"connexin-cli-{VERSION}.pyz").open("ab") as handle:
            handle.write(b"x")
        altered_cli_run = run_installer(altered_cli, installer_env(temp / "altered-cli-home", fake_bin))
        require(altered_cli_run.returncode != 0, "altered CLI is rejected")

        altered_sig = copy_tree(kit, temp / "altered-sig")
        with (altered_sig / f"connexin-cli-{VERSION}.pyz.minisig").open("ab") as handle:
            handle.write(b"x")
        altered_sig_run = run_installer(altered_sig, installer_env(temp / "altered-sig-home", fake_bin))
        require(altered_sig_run.returncode != 0, "altered CLI signature is rejected")

        altered_runtime = copy_tree(kit, temp / "altered-runtime")
        with (altered_runtime / f"connexin-offline-{VERSION}-beta-runtime-x86_64.tar.zst").open("ab") as handle:
            handle.write(b"x")
        altered_runtime_run = run_installer(altered_runtime, installer_env(temp / "altered-runtime-home", fake_bin))
        require(altered_runtime_run.returncode != 0, "altered runtime bundle is rejected")

        altered_key = copy_tree(kit, temp / "altered-key")
        (altered_key / "connexin-release.pub").write_text("untrusted comment: altered\nR" + "Z" * 55 + "\n", encoding="utf-8")
        altered_key_run = run_installer(altered_key, installer_env(temp / "altered-key-home", fake_bin))
        require(altered_key_run.returncode != 0, "altered public key is rejected")

        wrong_fp = run([str(kit / "install-connexin"), "--expected-key-sha256", "0" * 64], installer_env(temp / "wrong-fp", fake_bin), cwd=kit)
        require(wrong_fp.returncode != 0, "wrong expected fingerprint is rejected")

        symlink_kit = copy_tree(kit, temp / "symlink-kit")
        (symlink_kit / f"connexin-cli-{VERSION}.pyz").unlink()
        (symlink_kit / f"connexin-cli-{VERSION}.pyz").symlink_to(kit / f"connexin-cli-{VERSION}.pyz")
        symlink_run = run_installer(symlink_kit, installer_env(temp / "symlink-home", fake_bin))
        require(symlink_run.returncode != 0, "symlink input is rejected")

        writable_kit = copy_tree(kit, temp / "writable-kit")
        (writable_kit / "connexin-release.pub").chmod(0o666)
        writable_run = run_installer(writable_kit, installer_env(temp / "writable-home", fake_bin))
        require(writable_run.returncode != 0, "world-writable input is rejected")

        different_home = temp / "different"
        different_env = installer_env(different_home, fake_bin)
        bin_dir = Path(different_env["XDG_BIN_HOME"])
        bin_dir.mkdir(parents=True, mode=0o700)
        existing = bin_dir / "connexin"
        existing.write_text("#!/usr/bin/env python3\nprint('different')\n", encoding="utf-8")
        existing.chmod(0o755)
        different_run = run_installer(kit, different_env)
        require(different_run.returncode != 0, "different existing CLI is not silently overwritten")

        preserve_home = temp / "preserve"
        preserve_env = installer_env(preserve_home, fake_bin)
        preserve_config = Path(preserve_env["XDG_CONFIG_HOME"]) / "connexin"
        preserve_data = Path(preserve_env["XDG_DATA_HOME"]) / "connexin"
        preserve_config.mkdir(parents=True)
        preserve_data.mkdir(parents=True)
        (preserve_config / "existing.conf").write_text("keep\n", encoding="utf-8")
        (preserve_data / "existing.data").write_text("keep\n", encoding="utf-8")
        preserve_failure = run_installer(altered_runtime, preserve_env)
        require(preserve_failure.returncode != 0, "normal failure exits non-zero")
        require((preserve_config / "existing.conf").read_text(encoding="utf-8") == "keep\n", "normal failure preserves recipient configuration")
        require((preserve_data / "existing.data").read_text(encoding="utf-8") == "keep\n", "normal failure preserves recipient data")

    print_result("PASS", "Connexin delivery-kit validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
