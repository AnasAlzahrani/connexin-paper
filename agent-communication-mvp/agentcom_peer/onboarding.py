from __future__ import annotations

import json
import os
import platform
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from agentcom_peer.config import PeerConfig, load_config, read_secret_file, validate_config
from agentcom_peer.server import STARTUP_PHASE_ENV


@dataclass(frozen=True)
class PreflightCheck:
    status: str
    name: str
    detail: str


def pid_path(config: PeerConfig) -> Path:
    return config.persistence_path.with_name(f"{config.persistence_path.name}.pid")


def _local_health_url(config: PeerConfig) -> str:
    host = config.listen_host
    if host in {"0.0.0.0", "::"}:
        host = "127.0.0.1"
    scheme = urlparse(config.advertised_url).scheme
    if scheme == "https":
        return f"http://{host}:{config.listen_port}/health"
    return f"http://{host}:{config.listen_port}/health"


def _check_runtime() -> list[PreflightCheck]:
    checks = [
        PreflightCheck(
            "PASS" if sys.version_info >= (3, 12) else "FAIL",
            "Python runtime",
            f"{platform.python_version()} at {sys.executable}",
        ),
        PreflightCheck(
            "PASS" if platform.system() in {"Linux", "Darwin", "Windows"} else "WARNING",
            "Operating system",
            f"{platform.system()} {platform.machine() or 'unknown-architecture'}",
        ),
    ]
    try:
        __import__("jsonschema")

        checks.append(PreflightCheck("PASS", "Required runtime modules", "jsonschema is importable"))
    except ImportError as exc:
        checks.append(PreflightCheck("FAIL", "Required runtime modules", f"jsonschema unavailable: {exc}"))
    return checks


def _check_port(config: PeerConfig) -> PreflightCheck:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((config.listen_host, config.listen_port))
    except OSError as exc:
        return PreflightCheck("FAIL", "Listen port availability", f"{config.listen_host}:{config.listen_port} unavailable: {exc}")
    return PreflightCheck("PASS", "Listen port availability", f"{config.listen_host}:{config.listen_port} is available")


def _check_data_path(config: PeerConfig) -> list[PreflightCheck]:
    parent = config.persistence_path.parent
    checks: list[PreflightCheck] = []
    if not parent.exists():
        checks.append(PreflightCheck("FAIL", "Persistence path", f"parent directory does not exist: {parent}"))
    elif not parent.is_dir() or not os.access(parent, os.W_OK):
        checks.append(PreflightCheck("FAIL", "Persistence path", f"parent directory is not writable: {parent}"))
    else:
        detail = f"writable directory: {parent}"
        if config.persistence_path.exists():
            detail += "; existing database will be preserved"
            checks.append(PreflightCheck("WARNING", "Persistence path", detail))
        else:
            checks.append(PreflightCheck("PASS", "Persistence path", detail))
    return checks


def _check_credentials(config: PeerConfig) -> PreflightCheck:
    try:
        read_secret_file(config.credential_secret_file)
    except (OSError, ValueError) as exc:
        return PreflightCheck("FAIL", "Credential file", str(exc))
    return PreflightCheck("PASS", "Credential file", f"present with protected permissions: {config.credential_secret_file}")


def _check_runtime_conflict(config: PeerConfig) -> PreflightCheck:
    path = pid_path(config)
    if not path.exists():
        return PreflightCheck("PASS", "Managed process state", f"no active pid file: {path}")
    try:
        pid = int(path.read_text(encoding="ascii").strip())
        os.kill(pid, 0)
    except (OSError, ValueError) as exc:
        return PreflightCheck("WARNING", "Managed process state", f"stale or unreadable pid file: {path} ({exc})")
    return PreflightCheck("FAIL", "Managed process state", f"peer process {pid} is already running")


def preflight_config(path: str | Path) -> list[PreflightCheck]:
    checks = _check_runtime()
    try:
        config = validate_config(path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        checks.append(PreflightCheck("FAIL", "Configuration", str(exc)))
        return checks
    checks.extend(
        [
            PreflightCheck("PASS", "Configuration", f"valid for node_id={config.node_id}, agent_id={config.agent_id}"),
            PreflightCheck("PASS", "Advertised endpoint", f"{config.advertised_url} ({config.binding} {config.supported_a2a_version})"),
            _check_port(config),
            *_check_data_path(config),
            _check_credentials(config),
            _check_runtime_conflict(config),
        ]
    )
    scheme = urlparse(config.advertised_url).scheme
    if scheme == "https":
        checks.append(PreflightCheck("WARNING", "TLS boundary", "the Peer serves HTTP; use a separately managed TLS terminator before public exposure"))
    else:
        checks.append(PreflightCheck("WARNING", "Network exposure", "bearer authentication is not a substitute for TLS on an untrusted network"))
    checks.append(PreflightCheck("PASS", "Remote connectivity assumptions", "no remote hosts were contacted; endpoint syntax and local binding were checked"))
    return checks


def preflight_passes(checks: list[PreflightCheck]) -> bool:
    return not any(check.status == "FAIL" for check in checks)


def format_preflight(checks: list[PreflightCheck]) -> str:
    return "\n".join(f"[{check.status}] {check.name}: {check.detail}" for check in checks)


def initialize_template(
    path: str | Path,
    *,
    node_id: str,
    agent_id: str,
    display_name: str,
    advertised_url: str,
    listen_host: str,
    listen_port: int,
    skill_id: str,
    credential_secret_file: str = "./peer.credential",
    persistence_path: str = "./peer.sqlite3",
    force: bool = False,
) -> Path:
    config_path = Path(path).resolve()
    if config_path.exists() and not force:
        raise FileExistsError(f"configuration already exists: {config_path}; use --force to replace it")
    config_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "node_id": node_id,
        "agent_id": agent_id,
        "peer_id": agent_id,
        "display_name": display_name,
        "listen_host": listen_host,
        "listen_port": listen_port,
        "advertised_url": advertised_url,
        "supported_a2a_version": "1.0",
        "binding": "HTTP+JSON",
        "skills": [
            {
                "id": skill_id,
                "name": "Replace with skill name",
                "description": "Replace with a truthful capability description",
                "tags": [],
                "input_modes": ["text/plain"],
                "output_modes": ["text/plain"],
            }
        ],
        "capabilities": {"streaming": False, "push_notifications": False, "extended_agent_card": False},
        "driver_type": "reference",
        "hosted_agent_ids": [agent_id],
        "credential_secret_file": credential_secret_file,
        "persistence_path": persistence_path,
        "pairing_policy": {"require_approval": True, "allow_incoming": True, "allow_outgoing": True, "allowed_peer_ids": []},
        "audit": {"enabled": True, "redact_secrets": True},
    }
    config_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    config_path.chmod(0o600)
    return config_path


def _pid_matches(pid: int, config_path: Path) -> bool:
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    if proc_cmdline.exists():
        try:
            command = proc_cmdline.read_bytes().decode("utf-8", errors="replace").replace("\x00", " ")
        except OSError:
            return False
        return "agentcom_peer.cli" in command and str(config_path.resolve()) in command
    return True


def _wait_for_health(config: PeerConfig, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(_local_health_url(config), timeout=0.5):
                return True
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    return False


def _package_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _spawn_environment(startup_phase_path: Path | None = None) -> dict[str, str]:
    env = os.environ.copy()
    root = str(_package_root())
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = root if not existing else os.pathsep.join([root, existing])
    if startup_phase_path is not None:
        env[STARTUP_PHASE_ENV] = str(startup_phase_path)
    return env


def _spawn_peer(config_path: Path, stderr_path: Path, startup_phase_path: Path | None = None) -> int:
    argv = [sys.executable, "-m", "agentcom_peer.cli", "serve", "--config", str(config_path)]
    env = _spawn_environment(startup_phase_path)
    if hasattr(os, "fork") and hasattr(os, "setsid"):
        devnull = os.open(os.devnull, os.O_RDWR)
        stderr_fd = os.open(stderr_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            pid = os.fork()
            if pid == 0:
                try:
                    os.chdir(str(_package_root()))
                    os.setsid()
                    os.dup2(devnull, 0)
                    os.dup2(devnull, 1)
                    os.dup2(stderr_fd, 2)
                    os.close(devnull)
                    os.close(stderr_fd)
                    os.execve(sys.executable, argv, env)
                except BaseException:
                    os._exit(127)
            return pid
        finally:
            os.close(devnull)
            os.close(stderr_fd)
    with stderr_path.open("ab") as stderr_handle:
        process = subprocess.Popen(
            argv,
            cwd=str(_package_root()),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr_handle,
            close_fds=True,
            start_new_session=True,
        )
    return process.pid


def _decode_exit_status(status: int) -> str:
    if os.WIFEXITED(status):
        return f"exit code {os.WEXITSTATUS(status)}"
    if os.WIFSIGNALED(status):
        return f"signal {os.WTERMSIG(status)}"
    return f"status {status}"


def _child_exit_status(pid: int) -> str | None:
    try:
        waited_pid, status = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:
        return "already exited"
    if waited_pid == pid:
        return _decode_exit_status(status)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "already exited"
    except OSError:
        return "already exited"
    return None


def _startup_phase_reached(path: Path, phase: str) -> bool:
    return phase in _startup_phases(path)


def _stabilize_ready_child(pid: int, duration: float = 0.25) -> tuple[bool, str | None]:
    deadline = time.monotonic() + duration
    while time.monotonic() < deadline:
        exit_status = _child_exit_status(pid)
        if exit_status is not None:
            return False, exit_status
        time.sleep(0.05)
    exit_status = _child_exit_status(pid)
    if exit_status is not None:
        return False, exit_status
    return True, None


def _wait_for_ready_or_exit(pid: int, startup_phase_path: Path, timeout: float = 5.0) -> tuple[str, str | None]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        exit_status = _child_exit_status(pid)
        if exit_status is not None:
            return "exited", exit_status
        if _startup_phase_reached(startup_phase_path, "READY"):
            stable, ready_exit_status = _stabilize_ready_child(pid)
            return ("ready", None) if stable else ("exited_after_ready", ready_exit_status)
        time.sleep(0.1)
    return "timeout", None


def _startup_temp_path(config: PeerConfig, suffix: str) -> Path:
    fd, raw_path = tempfile.mkstemp(prefix=".agentcom-peer-start-", suffix=suffix, dir=config.persistence_path.parent)
    os.fchmod(fd, 0o600)
    os.close(fd)
    return Path(raw_path)


def _startup_stderr_path(config: PeerConfig) -> Path:
    return _startup_temp_path(config, ".stderr")


def _startup_phase_path(config: PeerConfig) -> Path:
    return _startup_temp_path(config, ".phases.jsonl")


def _sanitize_startup_stderr(path: Path, limit: int = 2000) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    content = content[-limit:]
    content = re.sub(r"Bearer\s+[A-Za-z0-9._~+/=-]+", "Bearer <redacted>", content)
    content = re.sub(r"(?i)(credential|secret|token)([=:]\s*)(\S+)", r"\1\2<redacted>", content)
    return content.strip()


def _startup_phases(path: Path, limit: int = 20) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    phases: list[str] = []
    for line in lines[-limit:]:
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        phase = item.get("phase")
        if isinstance(phase, str) and phase and phase not in phases:
            phases.append(phase)
    return phases


def _format_startup_phase_detail(path: Path) -> str:
    phases = _startup_phases(path)
    return f"; startup phases: {', '.join(phases)}" if phases else "; startup phases: none recorded"


def _wait_for_exit(pid: int, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            waited_pid, _ = os.waitpid(pid, os.WNOHANG)
            if waited_pid == pid:
                return True
        except ChildProcessError:
            pass
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            return True
        time.sleep(0.05)
    return False


def start_peer(path: str | Path) -> tuple[bool, str]:
    config_path = Path(path).resolve()
    checks = preflight_config(config_path)
    if not preflight_passes(checks):
        return False, format_preflight(checks)
    config = load_config(config_path)
    stderr_path = _startup_stderr_path(config)
    startup_phase_path = _startup_phase_path(config)
    pid: int | None = None
    pid_file = pid_path(config)
    try:
        pid = _spawn_peer(config_path, stderr_path, startup_phase_path)
        pid_file.write_text(f"{pid}\n", encoding="ascii")
        pid_file.chmod(0o600)
        startup_state, exit_status = _wait_for_ready_or_exit(pid, startup_phase_path)
        if startup_state == "ready":
            phase_detail = _format_startup_phase_detail(startup_phase_path)
            startup_phase_path.unlink(missing_ok=True)
            return True, f"peer started with pid {pid}; startup reached READY{phase_detail}; network health {_local_health_url(config)}"
        stderr = _sanitize_startup_stderr(stderr_path)
        phase_detail = _format_startup_phase_detail(startup_phase_path)
        if startup_state == "exited":
            pid_file.unlink(missing_ok=True)
            detail = f"; stderr: {stderr}" if stderr else ""
            return False, f"peer process exited before startup reached READY ({exit_status}){phase_detail}{detail}"
        if startup_state == "exited_after_ready":
            pid_file.unlink(missing_ok=True)
            detail = f"; stderr: {stderr}" if stderr else ""
            return False, f"peer process exited immediately after startup reached READY ({exit_status}){phase_detail}{detail}"
        if startup_state == "timeout":
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            _wait_for_exit(pid)
            pid_file.unlink(missing_ok=True)
            detail = f"; stderr: {stderr}" if stderr else ""
            return False, f"peer process still running but did not reach READY before readiness timeout{phase_detail}{detail}"
    except Exception:
        if pid is not None:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            _wait_for_exit(pid)
        pid_file.unlink(missing_ok=True)
        raise
    finally:
        stderr_path.unlink(missing_ok=True)
        startup_phase_path.unlink(missing_ok=True)
    return False, "peer startup reached an unexpected state"


def status_peer(path: str | Path) -> tuple[str, str]:
    config = load_config(path)
    pid_file = pid_path(config)
    if not pid_file.exists():
        return "WARNING", "peer is not managed by agentcom-peer start"
    try:
        pid = int(pid_file.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return "FAIL", f"invalid pid file: {pid_file}"
    if not _pid_matches(pid, Path(path)):
        return "FAIL", f"pid file does not identify an AgentCom Peer process: {pid_file}"
    try:
        os.kill(pid, 0)
    except OSError:
        return "WARNING", f"peer process {pid} is not running"
    if _wait_for_health(config, timeout=1.5):
        return "PASS", f"peer is healthy with pid {pid}"
    return "WARNING", f"peer process {pid} is running but health is unavailable"


def stop_peer(path: str | Path) -> tuple[bool, str]:
    config = load_config(path)
    pid_file = pid_path(config)
    if not pid_file.exists():
        return True, "peer is not running"
    try:
        pid = int(pid_file.read_text(encoding="ascii").strip())
    except (OSError, ValueError) as exc:
        return False, f"invalid pid file: {pid_file}: {exc}"
    if not _pid_matches(pid, Path(path)):
        return False, f"refusing to signal unrelated process from {pid_file}"
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError as exc:
        return False, f"could not stop peer process {pid}: {exc}"
    if _wait_for_exit(pid):
        pid_file.unlink(missing_ok=True)
        return True, f"peer stopped with pid {pid}"
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError as exc:
        return False, f"peer did not stop cleanly: {exc}"
    pid_file.unlink(missing_ok=True)
    return True, f"peer stopped with pid {pid} after SIGTERM timeout"


def remove_runtime(path: str | Path) -> tuple[bool, str]:
    config = load_config(path)
    active_pid = pid_path(config)
    if active_pid.exists():
        try:
            pid = int(active_pid.read_text(encoding="ascii").strip())
            os.kill(pid, 0)
        except (OSError, ValueError):
            pass
        else:
            return False, f"refusing to remove runtime resources while peer process {pid} is running; stop it first"
    removed: list[str] = []
    for candidate in (config.persistence_path, Path(f"{config.persistence_path}-wal"), Path(f"{config.persistence_path}-shm"), active_pid):
        if candidate.exists():
            if candidate.is_dir():
                return False, f"refusing to remove directory: {candidate}"
            candidate.unlink()
            removed.append(str(candidate))
    return True, "removed AgentCom runtime resources: " + (", ".join(removed) if removed else "none")
