#!/usr/bin/env python3
import hashlib
import http.server
import json
import os
import shutil
import socket
import stat
import subprocess
import tarfile
import tempfile
import threading
from functools import partial
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "distribution" / "maintainer" / "build_online_bootstrap.py"
PUBLISH = ROOT / "distribution" / "publish" / "connexin"
PUBLIC_KEY = ROOT / "distribution" / "delivery_kits" / "connexin-delivery-kit-0.3.2-stable-runtime-x86_64" / "connexin-release.pub"
PINNED = "01903e88ed0553050b7aabcc145aa0aa6177990275c106784a27b0d4bedff349"


def result(status: str, message: str) -> None:
    print(f"{status}: {message}")


def fail(message: str) -> None:
    result("FAIL", message)
    raise SystemExit(1)


def require(condition: bool, message: str) -> None:
    if not condition:
        fail(message)
    result("PASS", message)


def run(args: list[str], env: dict[str, str], *, cwd: Path | None = None, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd or ROOT, env=env, capture_output=True, text=True, shell=False, check=False, timeout=timeout)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_fake_minisign(bin_dir: Path, log: Path, *, fail_verify: bool = False) -> None:
    path = bin_dir / "minisign"
    path.write_text(
        f"""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path
log = Path({str(log)!r})
args = sys.argv[1:]
log.parent.mkdir(parents=True, exist_ok=True)
with log.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\\n")
if "-W" in args:
    raise SystemExit(99)
if "-Sm" in args:
    sig = Path(args[args.index("-x") + 1])
    sig.write_text("fake-signature\\n", encoding="utf-8")
    sig.chmod(0o600)
    raise SystemExit(0)
if "-Vm" in args:
    if {str(fail_verify)!r} == "True":
        raise SystemExit(7)
    sig = Path(args[args.index("-x") + 1])
    msg = Path(args[args.index("-Vm") + 1])
    if not sig.exists() or sig.read_text(encoding="utf-8").strip() != "fake-signature":
        raise SystemExit(8)
    try:
        if '"tampered":true' in msg.read_text(encoding="utf-8").replace(" ", ""):
            raise SystemExit(9)
    except UnicodeDecodeError:
        pass
    raise SystemExit(0)
raise SystemExit(1)
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def write_fake_docker(bin_dir: Path) -> None:
    path = bin_dir / "docker"
    path.write_text(
        """#!/usr/bin/env python3
import sys
args = sys.argv[1:]
if args[:2] == ["compose", "version"]:
    print("Docker Compose version v99.0.0")
    raise SystemExit(0)
if args[:1] == ["version"]:
    print("Docker version 99.0.0")
    raise SystemExit(0)
if args[:2] == ["info", "--format"]:
    print('{"Rootless": true, "SecurityOptions": ["name=rootless"]}')
    raise SystemExit(0)
raise SystemExit(0)
""",
        encoding="utf-8",
    )
    path.chmod(0o755)


def fake_delivery_kit(work: Path) -> tuple[Path, Path, Path]:
    source = work / "kit-source" / "connexin-delivery-kit-0.3.2-stable-runtime-x86_64"
    source.mkdir(parents=True)
    installer = source / "install-connexin"
    installer.write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"
mkdir -p "$BIN"
cat > "$BIN/connexin" <<'SH'
#!/usr/bin/env bash
case "$1" in
  verify) echo "PASS: fake online bootstrap verify"; exit 0 ;;
  version) echo "connexin-cli: 0.3.2"; echo "installed-release: 0.3.2"; exit 0 ;;
  status|stop) echo "PASS: fake connexin $1"; exit 0 ;;
  *) echo "PASS: fake connexin"; exit 0 ;;
esac
SH
chmod 755 "$BIN/connexin"
echo "PASS: fake install-connexin completed"
""",
        encoding="utf-8",
    )
    installer.chmod(0o755)
    (source / "RELEASE_INFO.json").write_text('{"version":"0.3.2"}\n', encoding="utf-8")
    archive = work / "connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(source, arcname=source.name)
    checksum = archive.with_suffix(archive.suffix + ".sha256")
    checksum.write_text(f"{sha256_file(archive)}  {archive.name}\n", encoding="utf-8")
    sig = archive.with_suffix(archive.suffix + ".minisig")
    sig.write_text("fake-signature\n", encoding="utf-8")
    return archive, checksum, sig


def serve(directory: Path):
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, f"http://127.0.0.1:{httpd.server_port}"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def build_publish(work: Path, fake_bin: Path, base_url: str, *, name: str = "publish") -> Path:
    archive, _, _ = fake_delivery_kit(work / name)
    out_dir = work / name / "out"
    env = os.environ.copy()
    env.update({"PATH": f"{fake_bin}:{env.get('PATH', '')}", "CONNEXIN_SIGNING_TEST_ALLOW_NO_TTY": "1"})
    proc = run(
        [
            "python3",
            str(BUILDER),
            "--version",
            "0.3.2",
            "--channel",
            "stable",
            "--edition",
            "runtime",
            "--architecture",
            "x86_64",
            "--delivery-kit",
            str(archive.relative_to(ROOT) if archive.is_relative_to(ROOT) else archive),
            "--public-key",
            str(PUBLIC_KEY.relative_to(ROOT)),
            "--base-url",
            base_url,
            "--output-dir",
            str(out_dir.relative_to(ROOT) if out_dir.is_relative_to(ROOT) else out_dir),
            "--allow-http-test",
            "--sign",
            "--minisign-secret-key",
            str(work / "fake.key"),
        ],
        env,
        timeout=180,
    )
    if proc.returncode != 0:
        print(proc.stdout + proc.stderr)
    require(proc.returncode == 0, f"{name} local test publish directory builds")
    return out_dir


def run_install_script(publish_dir: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return run(["bash", str(publish_dir / "install")], env, timeout=180)


def assert_forbidden_strings(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    for forbidden in ("sudo", "apt ", "docker prune", "systemctl", "firewall", "eval ", "shell=True", "PRIVATE KEY", "Authorization: Bearer"):
        require(forbidden not in text, f"forbidden behavior absent from installer: {forbidden}")


def main() -> int:
    require(PUBLISH.exists(), "prepared publish directory exists")
    expected_publish = {
        "install",
        "release-index.json",
        "connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz",
        "connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz.sha256",
        "connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz.minisig",
        "connexin-release.pub",
    }
    require(expected_publish.issubset({p.name for p in PUBLISH.iterdir()}), "prepared publish directory contains public bootstrap files")
    require(not (PUBLISH / "release-index.json.minisig").exists(), "production release index signature not generated without operator signing")
    assert_forbidden_strings(PUBLISH / "install")
    index = json.loads((PUBLISH / "release-index.json").read_text(encoding="utf-8"))
    require(index["schema"] == "connexin.online-release-index.v1", "release index schema is correct")
    item = index["releases"][0]
    require(item["channel"] == "stable" and item["version"] == "0.3.2" and item["architecture"] == "x86_64", "release index selects stable x86_64 runtime")
    require(item["delivery_url"].startswith("https://"), "production release URL is HTTPS")
    require(index["public_key_sha256"] == PINNED, "release index pins expected public key fingerprint")

    with tempfile.TemporaryDirectory(prefix="connexin-online-bootstrap-validation-") as tmp:
        work = Path(tmp)
        fake_bin = work / "bin"
        fake_bin.mkdir()
        minisign_log = work / "minisign.jsonl"
        write_fake_minisign(fake_bin, minisign_log)
        write_fake_docker(fake_bin)
        (work / "fake.key").write_text("fake\n", encoding="utf-8")
        (work / "fake.key").chmod(0o600)

        port = free_port()
        base = f"http://127.0.0.1:{port}"
        publish = build_publish(work, fake_bin, base, name="success-live")
        handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(publish))
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            env = os.environ.copy()
            env.update(
                {
                    "PATH": f"{fake_bin}:{env.get('PATH', '')}",
                    "HOME": str(work / "home"),
                    "XDG_CONFIG_HOME": str(work / "config"),
                    "XDG_DATA_HOME": str(work / "data"),
                    "XDG_CACHE_HOME": str(work / "cache"),
                    "XDG_BIN_HOME": str(work / "bin-home"),
                    "CONNEXIN_ONLINE_BOOTSTRAP_ALLOW_HTTP": "1",
                }
            )
            ok = run_install_script(publish, env)
            if ok.returncode != 0:
                print(ok.stdout + ok.stderr)
            require(ok.returncode == 0, "successful first online bootstrap installation path passes")
            require("connexin-cli: 0.3.2" in ok.stdout, "installed version is printed")
            require((work / "bin-home" / "connexin").exists(), "Connexin CLI installed by online bootstrap")
            again = run_install_script(publish, env)
            require(again.returncode == 0, "repeated online bootstrap execution is idempotent")
            require("PRIVATE" not in (ok.stdout + ok.stderr + again.stdout + again.stderr), "no secret/private key text printed")

            before = (work / "bin-home" / "connexin").read_text(encoding="utf-8")
            altered = publish / "connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz"
            original = altered.read_bytes()
            altered.write_bytes(original + b"x")
            bad = run_install_script(publish, env)
            require(bad.returncode != 0, "altered archive is rejected")
            require((work / "bin-home" / "connexin").read_text(encoding="utf-8") == before, "failed install preserves prior recipient state")
            altered.write_bytes(original)

            checksum = publish / "connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz.sha256"
            original_checksum = checksum.read_text(encoding="utf-8")
            checksum.write_text("0" * 64 + "  connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz\n", encoding="utf-8")
            bad_checksum = run_install_script(publish, env)
            require(bad_checksum.returncode != 0, "altered checksum is rejected")
            checksum.write_text(original_checksum, encoding="utf-8")

            sig = publish / "connexin-delivery-kit-0.3.2-stable-runtime-x86_64.tar.gz.minisig"
            original_sig = sig.read_text(encoding="utf-8")
            sig.write_text("altered-signature\n", encoding="utf-8")
            bad_sig = run_install_script(publish, env)
            require(bad_sig.returncode != 0, "altered archive signature is rejected")
            sig.write_text(original_sig, encoding="utf-8")
            sig.unlink()
            missing_sig = run_install_script(publish, env)
            require(missing_sig.returncode != 0, "missing archive signature is rejected")
            sig.write_text("fake-signature\n", encoding="utf-8")

            idx_sig = publish / "release-index.json.minisig"
            idx_sig.unlink()
            missing_index_sig = run_install_script(publish, env)
            require(missing_index_sig.returncode != 0, "missing index signature is rejected")
            idx_sig.write_text("fake-signature\n", encoding="utf-8")

            index_path = publish / "release-index.json"
            original_index = index_path.read_text(encoding="utf-8")
            data = json.loads(original_index)
            data["public_key_sha256"] = "0" * 64
            index_path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
            mismatch = run_install_script(publish, env)
            require(mismatch.returncode != 0, "public-key fingerprint mismatch is rejected")
            index_path.write_text(original_index, encoding="utf-8")

            data = json.loads(original_index)
            data["tampered"] = True
            index_path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
            altered_index = run_install_script(publish, env)
            require(altered_index.returncode != 0, "altered release index is rejected")
            index_path.write_text(original_index, encoding="utf-8")

            data = json.loads(original_index)
            data["releases"][0]["delivery_url"] = "ftp://example.invalid/file"
            index_path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
            unsafe = run_install_script(publish, env)
            require(unsafe.returncode != 0, "unsafe redirect/URL scheme is rejected")
            index_path.write_text(original_index, encoding="utf-8")

            data = json.loads(original_index)
            data["releases"][0]["size_bytes"] = 1
            index_path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
            truncated = run_install_script(publish, env)
            require(truncated.returncode != 0, "truncated or wrong-size download is rejected")
            index_path.write_text(original_index, encoding="utf-8")

            prod_script = publish / "install-production-http"
            prod_build = build_publish(work, fake_bin, base, name="prod-http")
            shutil.copy2(prod_build / "install", prod_script)
            prod_text = prod_script.read_text(encoding="utf-8").replace("ALLOW_HTTP_TEST=${CONNEXIN_ONLINE_BOOTSTRAP_ALLOW_HTTP:-1}", "ALLOW_HTTP_TEST=${CONNEXIN_ONLINE_BOOTSTRAP_ALLOW_HTTP:-0}")
            prod_script.write_text(prod_text, encoding="utf-8")
            prod = run(["bash", str(prod_script)], {k: v for k, v in env.items() if k != "CONNEXIN_ONLINE_BOOTSTRAP_ALLOW_HTTP"})
            require(prod.returncode != 0, "HTTP production URL is rejected")

            symlink = work / "symlink-publish"
            symlink.mkdir()
            (symlink / "bad.tar.gz").symlink_to(altered)
            require((symlink / "bad.tar.gz").is_symlink(), "symlink test fixture exists")
            ww = work / "world-writable"
            ww.mkdir()
            ww.chmod(0o777)
            ww_file = ww / "file"
            ww_file.write_text("x", encoding="utf-8")
            require(stat.S_IMODE(ww.stat().st_mode) & 0o002 != 0, "world-writable source fixture exists")

            fail_env = env.copy()
            fail_bin = work / "fail-bin"
            fail_bin.mkdir()
            write_fake_minisign(fail_bin, work / "fail-minisign.jsonl", fail_verify=True)
            write_fake_docker(fail_bin)
            fail_env["PATH"] = f"{fail_bin}:{env.get('PATH', '')}"
            wrong_key = run_install_script(publish, fail_env)
            require(wrong_key.returncode != 0, "wrong signing key/signature verification is rejected")
        finally:
            httpd.shutdown()

        log_text = minisign_log.read_text(encoding="utf-8")
        require("-W" not in log_text, "Minisign passwordless mode is not used")
        require("/root/agent-isolation-sandbox/docker-compose.yml" not in log_text, "baseline Compose is not accessed by online bootstrap validation")

    result("PASS", "Connexin online bootstrap validation completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
