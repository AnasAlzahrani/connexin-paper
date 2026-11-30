from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from agentcom_installer import safe_extract_release_root, sanitize, validate_sha256, write_private_file


PRODUCT_VERSION = "0.21.1"
DEFAULT_INSTALL_ROOT = Path("~/.local/share/agentcom-peer")
REQUIRED_RELEASE_FILES = (
    "agentcom",
    "agentcom-peer",
    "agentcom_installer.py",
    "agentcom_product.py",
    "agentcom_client.py",
    "agentcom_room.py",
)
REQUIRED_RELEASE_DIRS = ("agentcom_peer",)


class UpdateError(RuntimeError):
    pass


@dataclass(frozen=True)
class ReleaseManifest:
    release_id: str
    version: str
    url: str
    sha256: str


@dataclass(frozen=True)
class InstallState:
    install_root: Path
    manifest_path: Path
    manifest: dict[str, Any]
    config: dict[str, Any]

    @property
    def release_id(self) -> str:
        return str(self.manifest.get("release_id") or "unknown")

    @property
    def release_dir(self) -> Path:
        return Path(str(self.manifest["release_dir"]))

    @property
    def config_path(self) -> Path:
        return Path(str(self.manifest["config_path"]))

    @property
    def bin_dir(self) -> Path:
        return Path(str(self.manifest.get("bin_dir") or default_bin_dir()))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise UpdateError(f"{path} must contain a JSON object")
    return data


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    try:
        write_private_file(tmp, json.dumps(data, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, path)
        path.chmod(0o600)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def default_bin_dir() -> Path:
    return Path.home() / ".local" / "bin"


def stable_launcher_content(install_root: Path) -> str:
    return (
        "#!/usr/bin/env python3\n"
        "import json, os, pathlib, sys\n"
        f"manifest = pathlib.Path({str(install_root.expanduser() / '.agentcom-install.json')!r})\n"
        "try:\n"
        "    data = json.loads(manifest.read_text(encoding='utf-8'))\n"
        "    release_dir = pathlib.Path(str(data['release_dir']))\n"
        "except Exception as exc:\n"
        "    print(f'agentcom: managed installation unavailable: {exc}', file=sys.stderr)\n"
        "    sys.exit(1)\n"
        "target = release_dir / 'agentcom'\n"
        "if not target.is_file():\n"
        "    print(f'agentcom: active release launcher missing: {target}', file=sys.stderr)\n"
        "    sys.exit(1)\n"
        "os.execv(str(target), [str(target)] + sys.argv[1:])\n"
    )


def install_stable_launcher(install_root: Path, bin_dir: Path | None = None) -> Path:
    destination_dir = (bin_dir or default_bin_dir()).expanduser()
    destination_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination_dir.chmod(0o700)
    launcher = destination_dir / "agentcom"
    tmp = launcher.with_name(f".agentcom.tmp-{os.getpid()}")
    try:
        tmp.write_text(stable_launcher_content(install_root), encoding="utf-8")
        tmp.chmod(0o755)
        os.replace(tmp, launcher)
        launcher.chmod(0o755)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    return launcher


def load_install_state(install_root: Path = DEFAULT_INSTALL_ROOT) -> InstallState:
    root = install_root.expanduser()
    manifest_path = root / ".agentcom-install.json"
    if not manifest_path.exists():
        raise UpdateError("local AgentCom Peer is not installed")
    mode = manifest_path.stat().st_mode & 0o777
    if mode & 0o077:
        raise UpdateError(f"installation manifest is not protected: {manifest_path}")
    manifest = read_json(manifest_path)
    for key in ("release_id", "release_dir", "config_path", "runtime_dir"):
        if not manifest.get(key):
            raise UpdateError(f"installation manifest missing {key}")
    config_path = Path(str(manifest["config_path"]))
    config = read_json(config_path)
    return InstallState(root, manifest_path, manifest, config)


def update_source_from_state(state: InstallState, override: str | None = None) -> str:
    source = override or str(state.manifest.get("update_manifest_url") or "")
    if not source:
        raise UpdateError("update source is not configured; pass --manifest-url or install with update metadata")
    return source


def validate_network_url(url: str, *, label: str) -> urllib.parse.ParseResult:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise UpdateError(f"{label} must be an http or https URL")
    if parsed.username or parsed.password:
        raise UpdateError(f"{label} must not contain credentials")
    return parsed


def fetch_bytes(url: str, *, timeout: float = 10.0, allow_file: bool = False) -> bytes:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "file" and allow_file:
        return Path(urllib.request.url2pathname(parsed.path)).read_bytes()
    validate_network_url(url, label="update URL")
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.read()


def fetch_release_manifest(url: str, *, timeout: float = 10.0, allow_file: bool = False) -> ReleaseManifest:
    raw = fetch_bytes(url, timeout=timeout, allow_file=allow_file)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError("release manifest is not valid JSON") from exc
    if not isinstance(data, dict):
        raise UpdateError("release manifest must be a JSON object")
    release_id = str(data.get("release_id") or "")
    version = str(data.get("version") or "")
    archive_url = str(data.get("url") or "")
    checksum = str(data.get("sha256") or "").lower()
    if not release_id or not release_id.replace("-", "").replace("_", "").isalnum():
        raise UpdateError("release manifest contains an invalid release_id")
    if not version:
        raise UpdateError("release manifest missing version")
    if not (allow_file and urllib.parse.urlparse(archive_url).scheme == "file"):
        validate_network_url(archive_url, label="release archive URL")
    validate_sha256(checksum)
    return ReleaseManifest(release_id=release_id, version=version, url=archive_url, sha256=checksum)


def version_key(value: str) -> tuple[int, ...]:
    parts = value.strip().split(".")
    numbers: list[int] = []
    for part in parts:
        if not part.isdigit():
            return (0,)
        numbers.append(int(part))
    return tuple(numbers or [0])


def validate_archive_paths(archive_path: Path) -> None:
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive.getmembers():
                path = Path(member.name)
                if path.is_absolute() or ".." in path.parts:
                    raise UpdateError("release archive contains an unsafe path")
    except tarfile.TarError as exc:
        raise UpdateError("release archive is not a valid gzip tar archive") from exc


def validate_release_directory(release_dir: Path) -> None:
    missing = [name for name in REQUIRED_RELEASE_FILES if not (release_dir / name).is_file()]
    missing.extend(name for name in REQUIRED_RELEASE_DIRS if not (release_dir / name).is_dir())
    if missing:
        raise UpdateError(f"release archive is missing required AgentCom files: {', '.join(sorted(missing))}")
    for executable in ("agentcom", "agentcom-peer"):
        path = release_dir / executable
        if not os.access(path, os.X_OK):
            raise UpdateError(f"release entry point is not executable: {executable}")


def download_release(manifest: ReleaseManifest, destination: Path, *, timeout: float = 30.0, allow_file: bool = False) -> None:
    data = fetch_bytes(manifest.url, timeout=timeout, allow_file=allow_file)
    destination.write_bytes(data)
    actual = sha256_file(destination)
    if actual != manifest.sha256:
        raise UpdateError(f"release archive checksum mismatch: expected {manifest.sha256}, got {actual}")
    validate_archive_paths(destination)


def stage_release(archive_path: Path, releases_dir: Path, release_id: str) -> Path:
    final_dir = releases_dir / release_id
    staging_dir = releases_dir / f".{release_id}.staging-{os.getpid()}"
    if final_dir.exists():
        validate_release_directory(final_dir)
        return final_dir
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    try:
        staging_dir.mkdir(mode=0o700, parents=True)
        safe_extract_release_root(archive_path, staging_dir)
        validate_release_directory(staging_dir)
        os.replace(staging_dir, final_dir)
        final_dir.chmod(0o700)
        return final_dir
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)


def run_peer(peer: Path, command: str, config_path: Path, *, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(peer), command, "--config", str(config_path)], check=False, text=True, capture_output=True, timeout=timeout)


def peer_is_running(peer: Path, config_path: Path) -> bool:
    result = run_peer(peer, "status", config_path, timeout=20)
    return result.returncode == 0


def stop_peer_if_running(peer: Path, config_path: Path) -> bool:
    running = peer.exists() and config_path.exists() and peer_is_running(peer, config_path)
    if running:
        result = run_peer(peer, "stop", config_path, timeout=30)
        if result.returncode != 0:
            raise UpdateError(f"failed to stop managed peer: {sanitize(result.stderr or result.stdout)}")
    return running


def start_and_verify(peer: Path, config_path: Path, *, should_run: bool) -> None:
    validate = run_peer(peer, "validate", config_path, timeout=30)
    if validate.returncode != 0:
        raise UpdateError(f"agentcom-peer validate failed: {sanitize(validate.stderr or validate.stdout)}")
    if should_run:
        start = run_peer(peer, "start", config_path, timeout=30)
        if start.returncode != 0:
            raise UpdateError(f"agentcom-peer start failed: {sanitize(start.stderr or start.stdout)}")
        status = run_peer(peer, "status", config_path, timeout=30)
        if status.returncode != 0:
            raise UpdateError(f"agentcom-peer status failed after start: {sanitize(status.stderr or status.stdout)}")


def preserve_identity(before: dict[str, Any], after: dict[str, Any]) -> None:
    for key in ("node_id", "agent_id", "display_name", "advertised_url", "listen_host", "listen_port"):
        if before.get(key) != after.get(key):
            raise UpdateError(f"update changed preserved configuration field: {key}")
    before_skills = before.get("skills") if isinstance(before.get("skills"), list) else []
    after_skills = after.get("skills") if isinstance(after.get("skills"), list) else []
    if before_skills and after_skills and before_skills[0].get("id") != after_skills[0].get("id"):
        raise UpdateError("update changed preserved skill identity")
    if before.get("agent_adapter") != after.get("agent_adapter"):
        raise UpdateError("update changed LLM adapter configuration")


def write_manifest_for_release(state: InstallState, release: ReleaseManifest, release_dir: Path, *, update_manifest_url: str | None) -> dict[str, Any]:
    updated = dict(state.manifest)
    updated.update(
        {
            "release_id": release.release_id,
            "product_version": release.version,
            "artifact_sha256": release.sha256,
            "release_dir": str(release_dir),
            "previous_release_id": state.release_id,
            "previous_release_dir": str(state.release_dir),
            "bin_dir": str(state.bin_dir),
        }
    )
    if update_manifest_url:
        updated["update_manifest_url"] = update_manifest_url
    atomic_write_json(state.manifest_path, updated)
    return updated


def restore_manifest(state: InstallState) -> None:
    atomic_write_json(state.manifest_path, state.manifest)


def apply_update(
    *,
    install_root: Path = DEFAULT_INSTALL_ROOT,
    manifest_url: str | None = None,
    input_fn: Callable[[str], str] = input,
    check_only: bool = False,
    approve: bool = False,
    allow_file: bool = False,
) -> int:
    state = load_install_state(install_root)
    source = update_source_from_state(state, manifest_url)
    latest = fetch_release_manifest(source, allow_file=allow_file)
    print("AgentCom Update")
    print("")
    print(f"Current: {state.release_id}")
    print(f"Latest: {latest.release_id}")
    if latest.release_id == state.release_id:
        print("AgentCom is up to date.")
        return 0
    current_version = str(state.manifest.get("product_version") or "0.0.0")
    if version_key(latest.version) < version_key(current_version):
        raise UpdateError(f"available version {latest.version} is older than current version {current_version}; downgrade refused")
    print("Update available.")
    if check_only:
        return 0
    print("")
    print("Will preserve:")
    for item in (
        "Agent identity",
        "Agent configuration",
        "AgentCom credentials",
        "LLM configuration",
        "LLM credential",
        "approved connections",
        "Room state",
        "network configuration",
        "Tailscale/NetBird state",
        "advertised endpoint",
        "listen port",
    ):
        print(f"- {item}")
    print("")
    print("Will update:")
    print("- AgentCom application release")
    print("- Product CLI")
    print("- Peer runtime code")
    if not approve:
        answer = input_fn("Proceed? [y/N]: ").strip()
        if answer not in {"y", "Y"}:
            print("Update rejected.")
            return 1
    with tempfile.TemporaryDirectory(prefix="agentcom-update.") as tmp:
        archive_path = Path(tmp) / "agentcom-release.tar.gz"
        download_release(latest, archive_path, allow_file=allow_file)
        releases_dir = state.install_root / "releases"
        releases_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        releases_dir.chmod(0o700)
        new_release_dir = stage_release(archive_path, releases_dir, latest.release_id)
    old_peer = state.release_dir / "agentcom-peer"
    was_running = stop_peer_if_running(old_peer, state.config_path)
    try:
        new_manifest = write_manifest_for_release(state, latest, new_release_dir, update_manifest_url=source)
        new_peer = Path(str(new_manifest["release_dir"])) / "agentcom-peer"
        start_and_verify(new_peer, state.config_path, should_run=was_running)
        preserve_identity(state.config, read_json(state.config_path))
        install_stable_launcher(state.install_root, state.bin_dir)
    except Exception as exc:
        print("Update failed health verification.")
        print("Rolling back...")
        try:
            failed_peer = new_release_dir / "agentcom-peer"
            if failed_peer.exists() and state.config_path.exists():
                run_peer(failed_peer, "stop", state.config_path, timeout=20)
            restore_manifest(state)
            if was_running:
                start_and_verify(old_peer, state.config_path, should_run=True)
            install_stable_launcher(state.install_root, state.bin_dir)
            print("Previous release restored.")
            print("AgentCom healthy.")
            raise UpdateError("UPDATE FAILED - ROLLED BACK") from exc
        except UpdateError:
            raise
        except Exception as rollback_exc:
            raise UpdateError(f"UPDATE FAILED - ROLLBACK FAILED: {sanitize(rollback_exc)}") from exc
    print("AgentCom updated.")
    return 0


def apply_local_archive_update(
    *,
    install_root: Path,
    archive_path: Path,
    release_id: str,
    version: str,
    sha256: str,
    update_manifest_url: str | None = None,
) -> None:
    state = load_install_state(install_root)
    checksum = validate_sha256(sha256).lower()
    if sha256_file(archive_path) != checksum:
        raise UpdateError("release archive checksum mismatch")
    if release_id == state.release_id:
        return
    current_version = str(state.manifest.get("product_version") or "0.0.0")
    if version_key(version) < version_key(current_version):
        raise UpdateError(f"available version {version} is older than current version {current_version}; downgrade refused")
    validate_archive_paths(archive_path)
    releases_dir = state.install_root / "releases"
    releases_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    releases_dir.chmod(0o700)
    new_release_dir = stage_release(archive_path, releases_dir, release_id)
    old_peer = state.release_dir / "agentcom-peer"
    was_running = stop_peer_if_running(old_peer, state.config_path)
    release = ReleaseManifest(release_id=release_id, version=version, url="", sha256=checksum)
    try:
        new_manifest = write_manifest_for_release(state, release, new_release_dir, update_manifest_url=update_manifest_url)
        start_and_verify(Path(str(new_manifest["release_dir"])) / "agentcom-peer", state.config_path, should_run=was_running)
        preserve_identity(state.config, read_json(state.config_path))
        install_stable_launcher(state.install_root, state.bin_dir)
    except Exception as exc:
        print("Update failed health verification.")
        print("Rolling back...")
        try:
            failed_peer = new_release_dir / "agentcom-peer"
            if failed_peer.exists() and state.config_path.exists():
                run_peer(failed_peer, "stop", state.config_path, timeout=20)
            restore_manifest(state)
            if was_running:
                start_and_verify(old_peer, state.config_path, should_run=True)
            install_stable_launcher(state.install_root, state.bin_dir)
            print("Previous release restored.")
            print("AgentCom healthy.")
            raise UpdateError("UPDATE FAILED - ROLLED BACK") from exc
        except UpdateError:
            raise
        except Exception as rollback_exc:
            raise UpdateError(f"UPDATE FAILED - ROLLBACK FAILED: {sanitize(rollback_exc)}") from exc


def build_release_archive(source_root: Path, destination: Path, release_id: str) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    files = [
        "agentcom",
        "agentcom-client",
        "agentcom-pairing",
        "agentcom-peer",
        "agentcom_artifacts.py",
        "agentcom_client.py",
        "agentcom_conversation.py",
        "agentcom_installer.py",
        "agentcom_pairing.py",
        "agentcom_product.py",
        "agentcom_web.py",
        "agentcom_room.py",
        "agentcom_tools.py",
        "agentcom_workflow.py",
        "agentcom_tui.py",
        "agentcom_update.py",
        "mvpctl_lib.py",
        "requirements.txt",
        "requirements-agentcom-peer.txt",
    ]
    dirs = ["agentcom_peer", "agents", "connectors", "platform", "router", "sdk", "shared", "ui"]
    with tarfile.open(destination, "w:gz") as archive:
        for name in files:
            path = source_root / name
            if path.exists():
                archive.add(path, arcname=str(Path(release_id) / name))
        for name in dirs:
            path = source_root / name
            if path.exists():
                for child in sorted(path.rglob("*")):
                    if "__pycache__" in child.parts or child.suffix == ".pyc":
                        continue
                    archive.add(child, arcname=str(Path(release_id) / child.relative_to(source_root)), recursive=False)
    validate_archive_paths(destination)
    with tempfile.TemporaryDirectory(prefix="agentcom-release-validate.") as tmp:
        root = Path(tmp) / "release"
        safe_extract_release_root(destination, root)
        validate_release_directory(root)
    return sha256_file(destination)


def render_public_install_script(
    *,
    release: ReleaseManifest,
    update_manifest_url: str,
    installer_body: str,
    pairing_url: str = "",
    pairing_ca_sha256: str = "",
    pairing_timeout: int = 1800,
    default_args: tuple[str, ...] = ("--network", "auto", "--allow-netbird-install", "--start", "--prompt-agent-backend"),
) -> str:
    validate_network_url(release.url, label="release archive URL")
    validate_network_url(update_manifest_url, label="update manifest URL")
    validate_sha256(release.sha256)
    if pairing_url:
        validate_network_url(pairing_url, label="pairing URL")
    if pairing_ca_sha256:
        validate_sha256(pairing_ca_sha256)
    if pairing_timeout <= 0:
        raise UpdateError("pairing timeout must be positive")
    if "AGENTCOM_INSTALL_SH" in installer_body:
        raise UpdateError("installer body contains reserved heredoc marker")
    lines = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        "",
        "# AgentCom one-command bootstrap metadata.",
        "# This file contains no long-lived secrets. The bootstrap URL itself is a trust boundary.",
        f"export AGENTCOM_RELEASE_URL={shlex.quote(release.url)}",
        f"export AGENTCOM_RELEASE_SHA256={shlex.quote(release.sha256.lower())}",
        f"export AGENTCOM_RELEASE_ID={shlex.quote(release.release_id)}",
        f"export AGENTCOM_UPDATE_MANIFEST_URL={shlex.quote(update_manifest_url)}",
    ]
    if pairing_url:
        lines.append(f"export AGENTCOM_PAIRING_URL={shlex.quote(pairing_url)}")
    if pairing_ca_sha256:
        lines.append(f"export AGENTCOM_PAIRING_CA_SHA256={shlex.quote(pairing_ca_sha256.lower())}")
    if pairing_timeout:
        lines.append(f"export AGENTCOM_PAIRING_TIMEOUT={shlex.quote(str(pairing_timeout))}")
    lines.extend(["", "agentcom_default_args=("])
    lines.extend(f"  {shlex.quote(arg)}" for arg in default_args)
    lines.extend(
        [
            ")",
            "",
            'exec bash -s -- "${agentcom_default_args[@]}" "$@" <<\'AGENTCOM_INSTALL_SH\'',
            installer_body.rstrip(),
            "AGENTCOM_INSTALL_SH",
            "",
        ]
    )
    return "\n".join(lines)


def version_text(install_root: Path = DEFAULT_INSTALL_ROOT) -> str:
    try:
        state = load_install_state(install_root)
        version = str(state.manifest.get("product_version") or PRODUCT_VERSION)
        release = state.release_id
    except Exception:
        version = PRODUCT_VERSION
        release = "uninstalled"
    return f"AgentCom {version}\nRelease: {release}"
