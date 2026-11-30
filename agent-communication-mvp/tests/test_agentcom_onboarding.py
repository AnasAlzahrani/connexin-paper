from __future__ import annotations

import io
import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import unittest
from pathlib import Path
from unittest.mock import patch

from agentcom_peer.cli import main
from agentcom_peer.config import load_config
from agentcom_peer import onboarding
from agentcom_peer.onboarding import preflight_config
from agentcom_peer.server import PeerHTTPServer


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def write_config(base: Path, *, node_id: str = "node-alpha", agent_id: str = "agent-bravo", driver_type: str = "reference") -> tuple[Path, Path]:
    port = free_port()
    secret = base / "peer.credential"
    secret.write_text("operator-secret", encoding="utf-8")
    secret.chmod(0o600)
    config = {
        "node_id": node_id,
        "agent_id": agent_id,
        "peer_id": agent_id,
        "display_name": "Generic Peer",
        "listen_host": "127.0.0.1",
        "listen_port": port,
        "advertised_url": f"http://127.0.0.1:{port}",
        "supported_a2a_version": "1.0",
        "binding": "HTTP+JSON",
        "skills": [{"id": "skill.echo", "name": "Echo", "description": "Echoes test messages"}],
        "capabilities": {"streaming": False, "push_notifications": False, "extended_agent_card": False},
        "driver_type": driver_type,
        "credential_secret_file": str(secret),
        "persistence_path": str(base / "peer.sqlite3"),
        "pairing_policy": {"require_approval": True, "allow_incoming": True, "allow_outgoing": True, "allowed_peer_ids": []},
        "audit": {"enabled": True, "redact_secrets": True},
    }
    path = base / "peer.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path, secret


def write_config_for_host(base: Path, host: str) -> tuple[Path, int]:
    with socket.socket() as sock:
        sock.bind((host, 0))
        port = int(sock.getsockname()[1])
    secret = base / "peer.credential"
    secret.write_text("operator-secret", encoding="utf-8")
    secret.chmod(0o600)
    config = {
        "node_id": "node-alpha",
        "agent_id": "agent-bravo",
        "peer_id": "agent-bravo",
        "display_name": "Generic Peer",
        "listen_host": host,
        "listen_port": port,
        "advertised_url": f"http://{host}:{port}",
        "supported_a2a_version": "1.0",
        "binding": "HTTP+JSON",
        "skills": [{"id": "skill.echo", "name": "Echo", "description": "Echoes test messages"}],
        "capabilities": {"streaming": False, "push_notifications": False, "extended_agent_card": False},
        "driver_type": "reference",
        "credential_secret_file": str(secret),
        "persistence_path": str(base / "peer.sqlite3"),
        "pairing_policy": {"require_approval": True, "allow_incoming": True, "allow_outgoing": True, "allowed_peer_ids": []},
        "audit": {"enabled": True, "redact_secrets": True},
        "hosted_agent_ids": ["agent-bravo"],
    }
    path = base / "peer.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path, port


def make_release(root: Path) -> Path:
    release = root / "release"
    shutil.copytree(Path("agentcom_peer"), release / "agentcom_peer")
    shutil.copy2(Path("agentcom-peer"), release / "agentcom-peer")
    shutil.copy2(Path("agentcom_artifacts.py"), release / "agentcom_artifacts.py")
    shutil.copy2(Path("agentcom_tools.py"), release / "agentcom_tools.py")
    shutil.copy2(Path("agentcom_workflow.py"), release / "agentcom_workflow.py")
    shutil.copy2(Path("agentcom_room.py"), release / "agentcom_room.py")
    (release / "agentcom-peer").chmod(0o755)
    return release


def wait_for_http_health(url: str) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=0.3).read()
            return
        except OSError:
            time.sleep(0.1)
    raise AssertionError(f"health not reachable: {url}")


class AgentComOnboardingTests(unittest.TestCase):
    def test_preflight_is_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, secret = write_config(base)
            before = {path: path.stat().st_mtime_ns for path in base.iterdir()}
            checks = preflight_config(config_path)
            after = {path: path.stat().st_mtime_ns for path in base.iterdir()}
            self.assertEqual(before, after)
            self.assertFalse((base / "peer.sqlite3").exists())
            self.assertTrue(any(check.status == "PASS" and check.name == "Configuration" for check in checks))
            self.assertNotIn("operator-secret", "\n".join(check.detail for check in checks))
            self.assertEqual(secret.read_text(encoding="utf-8"), "operator-secret")

    def test_init_writes_generic_template_without_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "nested" / "peer.json"
            output = io.StringIO()
            errors = io.StringIO()
            result = main(
                [
                    "init",
                    "--config",
                    str(config_path),
                    "--node-id",
                    "node-green",
                    "--agent-id",
                    "agent-lambda",
                    "--display-name",
                    "Meeting Peer",
                    "--advertised-url",
                    "http://127.0.0.1:19191",
                    "--listen-port",
                    "19191",
                    "--skill-id",
                    "skill.inspect",
                ],
                stdout=output,
                stderr=errors,
            )
            self.assertEqual(result, 0, errors.getvalue())
            self.assertTrue(config_path.exists())
            self.assertFalse((config_path.parent / "peer.credential").exists())
            self.assertNotIn("operator-secret", output.getvalue())
            self.assertEqual(load_config(config_path).agent_id, "agent-lambda")

    def test_invalid_configuration_is_clear_and_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, _ = write_config(base, node_id="same", agent_id="same")
            output = io.StringIO()
            errors = io.StringIO()
            result = main(["validate", "--config", str(config_path)], stdout=output, stderr=errors)
            self.assertNotEqual(result, 0)
            self.assertIn("node_id and agent_id must be distinct", errors.getvalue())

    def test_duplicate_hosted_agent_id_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, _ = write_config(base)
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["hosted_agent_ids"] = ["agent-bravo", "agent-bravo"]
            config_path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate agent identities"):
                load_config(config_path)

    def test_insecure_secret_and_tck_driver_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, secret = write_config(base, driver_type="tck")
            checks = preflight_config(config_path)
            details = "\n".join(check.detail for check in checks)
            self.assertIn("unsupported driver type: tck", details)

            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["driver_type"] = "reference"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            secret.chmod(0o644)
            checks = preflight_config(config_path)
            details = "\n".join(check.detail for check in checks)
            self.assertIn("credential secret file must not be readable", details)

    def test_lifecycle_start_status_stop_remove_uses_only_runtime_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, _ = write_config(base)
            output = io.StringIO()
            errors = io.StringIO()
            try:
                result = main(["start", "--config", str(config_path)], stdout=output, stderr=errors)
                self.assertEqual(result, 0, errors.getvalue())
                status_output = io.StringIO()
                self.assertEqual(main(["status", "--config", str(config_path)], stdout=status_output, stderr=errors), 0)
                self.assertIn("PASS", status_output.getvalue())
            finally:
                main(["stop", "--config", str(config_path)], stdout=io.StringIO(), stderr=errors)
            remove_output = io.StringIO()
            self.assertEqual(main(["remove", "--config", str(config_path), "--yes"], stdout=remove_output, stderr=errors), 0)
            self.assertTrue(config_path.exists())
            self.assertFalse((base / "peer.sqlite3").exists())
            self.assertFalse((base / "peer.sqlite3.pid").exists())

    def test_status_reports_running_when_process_exists_but_health_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, _ = write_config(base)
            (base / "peer.sqlite3.pid").write_text(f"{os.getpid()}\n", encoding="ascii")
            with patch.object(onboarding, "_pid_matches", return_value=True), patch.object(onboarding, "_wait_for_health", return_value=False):
                status, message = onboarding.status_peer(config_path)
            self.assertEqual(status, "WARNING")
            self.assertIn("is running but health is unavailable", message)

    def test_installed_release_start_succeeds_from_arbitrary_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            release = make_release(base)
            runtime = base / "runtime"
            outside = base / "outside"
            runtime.mkdir()
            outside.mkdir()
            config_path, port = write_config_for_host(runtime, "127.0.0.1")

            for command in ("validate", "preflight"):
                result = subprocess.run([str(release / "agentcom-peer"), command, "--config", str(config_path)], cwd=outside, text=True, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)

            start = subprocess.run([str(release / "agentcom-peer"), "start", "--config", str(config_path)], cwd=outside, text=True, capture_output=True, timeout=10)
            try:
                self.assertEqual(start.returncode, 0, start.stderr)
                wait_for_http_health(f"http://127.0.0.1:{port}/health")
            finally:
                subprocess.run([str(release / "agentcom-peer"), "stop", "--config", str(config_path)], cwd=outside, text=True, capture_output=True, timeout=10)

    def test_installed_release_start_succeeds_from_release_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            release = make_release(base)
            runtime = base / "runtime"
            runtime.mkdir()
            config_path, port = write_config_for_host(runtime, "127.0.0.1")
            start = subprocess.run([str(release / "agentcom-peer"), "start", "--config", str(config_path)], cwd=release, text=True, capture_output=True, timeout=10)
            try:
                self.assertEqual(start.returncode, 0, start.stderr)
                wait_for_http_health(f"http://127.0.0.1:{port}/health")
            finally:
                subprocess.run([str(release / "agentcom-peer"), "stop", "--config", str(config_path)], cwd=release, text=True, capture_output=True, timeout=10)

    def test_spawn_peer_detaches_from_installing_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            stderr_path = base / "stderr.log"
            config_path = base / "peer.json"
            config_path.write_text("{}", encoding="utf-8")
            with patch.object(onboarding.os, "fork", return_value=12345) as fork:
                pid = onboarding._spawn_peer(config_path, stderr_path)
            self.assertEqual(pid, 12345)
            fork.assert_called_once()

    def test_start_reports_early_child_exit_with_sanitized_stderr_and_cleans_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, _ = write_config(base)
            original_spawn = onboarding._spawn_peer
            try:
                def failing_spawn(_config_path: Path, stderr_path: Path, _phase_path: Path | None = None) -> int:
                    return os.posix_spawn(
                        sys.executable,
                        [sys.executable, "-c", "import sys; print('Authorization: Bearer should-not-print', file=sys.stderr); sys.exit(7)"],
                        os.environ.copy(),
                        file_actions=[
                            (os.POSIX_SPAWN_OPEN, 2, str(stderr_path), os.O_WRONLY | os.O_APPEND, 0o600),
                        ],
                    )

                onboarding._spawn_peer = failing_spawn
                output = io.StringIO()
                errors = io.StringIO()
                result = main(["start", "--config", str(config_path)], stdout=output, stderr=errors)
            finally:
                onboarding._spawn_peer = original_spawn
            self.assertEqual(result, 1)
            message = errors.getvalue()
            self.assertIn("peer process exited before startup reached READY", message)
            self.assertIn("exit code 7", message)
            self.assertIn("startup phases:", message)
            self.assertIn("Bearer <redacted>", message)
            self.assertNotIn("should-not-print", message)
            self.assertFalse((base / "peer.sqlite3.pid").exists())
            self.assertFalse(list(base.glob(".agentcom-peer-start-*.stderr")))

    def test_start_reports_running_unhealthy_timeout_distinctly_and_cleans_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, _ = write_config(base)
            spawned_pid = None
            original_spawn = onboarding._spawn_peer
            original_wait = onboarding._wait_for_ready_or_exit
            try:
                def sleepy_spawn(_config_path: Path, _stderr_path: Path, startup_phase_path: Path | None = None) -> int:
                    nonlocal spawned_pid
                    if startup_phase_path is not None:
                        startup_phase_path.write_text('{"phase": "CONFIG_LOADED"}\n{"phase": "SERVER_CREATING"}\n', encoding="utf-8")
                    spawned_pid = os.posix_spawn(sys.executable, [sys.executable, "-c", "import time; time.sleep(30)"], os.environ.copy())
                    return spawned_pid

                onboarding._spawn_peer = sleepy_spawn
                onboarding._wait_for_ready_or_exit = lambda _pid, _startup_phase_path: ("timeout", None)
                output = io.StringIO()
                errors = io.StringIO()
                result = main(["start", "--config", str(config_path)], stdout=output, stderr=errors)
            finally:
                onboarding._spawn_peer = original_spawn
                onboarding._wait_for_ready_or_exit = original_wait
            self.assertEqual(result, 1)
            self.assertIn("peer process still running but did not reach READY", errors.getvalue())
            self.assertIn("startup phases: CONFIG_LOADED, SERVER_CREATING", errors.getvalue())
            self.assertFalse((base / "peer.sqlite3.pid").exists())
            self.assertFalse(list(base.glob(".agentcom-peer-start-*.stderr")))
            self.assertFalse(list(base.glob(".agentcom-peer-start-*.phases.jsonl")))
            if spawned_pid is not None:
                with self.assertRaises(ProcessLookupError):
                    os.kill(spawned_pid, 0)

    def test_specific_alternate_loopback_bind_still_starts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            try:
                config_path, port = write_config_for_host(base, "127.0.0.2")
            except OSError:
                self.skipTest("alternate loopback address is not available")
            output = io.StringIO()
            errors = io.StringIO()
            try:
                result = main(["start", "--config", str(config_path)], stdout=output, stderr=errors)
                self.assertEqual(result, 0, errors.getvalue())
                wait_for_http_health(f"http://127.0.0.2:{port}/health")
                self.assertFalse(list(base.glob(".agentcom-peer-start-*.phases.jsonl")))
            finally:
                main(["stop", "--config", str(config_path)], stdout=io.StringIO(), stderr=errors)

    def test_managed_start_uses_ready_phase_not_mandatory_self_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            try:
                config_path, _port = write_config_for_host(base, "127.0.0.2")
            except OSError:
                self.skipTest("alternate loopback address is not available")
            output = io.StringIO()
            errors = io.StringIO()
            try:
                with patch("urllib.request.urlopen", side_effect=AssertionError("managed start must not require self HTTP")):
                    result = main(["start", "--config", str(config_path)], stdout=output, stderr=errors)
                self.assertEqual(result, 0, errors.getvalue())
                self.assertIn("startup reached READY", output.getvalue())
                self.assertIn("startup phases:", output.getvalue())
                self.assertIn("READY", output.getvalue())
            finally:
                main(["stop", "--config", str(config_path)], stdout=io.StringIO(), stderr=errors)

    def test_start_fails_when_child_exits_immediately_after_ready(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, _ = write_config(base)
            spawned_pid = None
            original_spawn = onboarding._spawn_peer
            try:
                def ready_then_exit_spawn(_config_path: Path, _stderr_path: Path, startup_phase_path: Path | None = None) -> int:
                    nonlocal spawned_pid
                    script = "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text('{\"phase\":\"READY\"}\\n'); sys.exit(9)"
                    spawned_pid = os.posix_spawn(sys.executable, [sys.executable, "-c", script, str(startup_phase_path)], os.environ.copy())
                    return spawned_pid

                onboarding._spawn_peer = ready_then_exit_spawn
                output = io.StringIO()
                errors = io.StringIO()
                result = main(["start", "--config", str(config_path)], stdout=output, stderr=errors)
            finally:
                onboarding._spawn_peer = original_spawn
            self.assertEqual(result, 1)
            self.assertRegex(errors.getvalue(), "exited (before startup reached READY|immediately after startup reached READY)")
            self.assertFalse((base / "peer.sqlite3.pid").exists())
            self.assertFalse(list(base.glob(".agentcom-peer-start-*.phases.jsonl")))

    def test_ready_wait_reports_exit_during_stabilization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            phases = Path(tmp) / "phases.jsonl"
            phases.write_text('{"phase": "READY"}\n', encoding="utf-8")
            calls = iter([None, "exit code 9"])
            with patch.object(onboarding, "_child_exit_status", side_effect=lambda _pid: next(calls)):
                self.assertEqual(onboarding._wait_for_ready_or_exit(12345, phases), ("exited_after_ready", "exit code 9"))

    def test_server_startup_does_not_call_blocking_reverse_dns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            try:
                config_path, port = write_config_for_host(base, "127.0.0.2")
            except OSError:
                self.skipTest("alternate loopback address is not available")
            config = load_config(config_path)
            phases = base / "startup.jsonl"
            with patch.dict(os.environ, {"AGENTCOM_STARTUP_PHASE_FILE": str(phases)}), patch("socket.getfqdn", side_effect=AssertionError("reverse DNS must not run")):
                server = PeerHTTPServer((config.listen_host, config.listen_port), config)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            try:
                self.assertEqual(server.server_name, "127.0.0.2")
                self.assertEqual(server.server_port, port)
                self.assertEqual(config.advertised_url, f"http://127.0.0.2:{port}")
                thread.start()
                wait_for_http_health(f"http://127.0.0.2:{port}/health")
                recorded = [json.loads(line)["phase"] for line in phases.read_text(encoding="utf-8").splitlines()]
                self.assertIn("SOCKET_BOUND", recorded)
                self.assertIn("STORE_INITIALIZED", recorded)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_overlay_private_bind_name_is_deterministic_without_reverse_dns(self) -> None:
        calls = []

        def fake_server_bind(server: PeerHTTPServer) -> None:
            calls.append(server.server_address)

        with patch.object(socketserver.TCPServer, "server_bind", fake_server_bind), patch("socket.getfqdn", side_effect=AssertionError("reverse DNS must not run")):
            server = PeerHTTPServer.__new__(PeerHTTPServer)
            server.server_address = ("100.117.105.110", 18443)
            PeerHTTPServer.server_bind(server)
        self.assertEqual(calls, [("100.117.105.110", 18443)])
        self.assertEqual(server.server_name, "100.117.105.110")
        self.assertEqual(server.server_port, 18443)

    def test_direct_serve_records_startup_phases_when_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            release = make_release(base)
            runtime = base / "runtime"
            runtime.mkdir()
            config_path, port = write_config_for_host(runtime, "127.0.0.1")
            phases = base / "startup.jsonl"
            env = os.environ.copy()
            env["PYTHONPATH"] = str(release)
            env["AGENTCOM_STARTUP_PHASE_FILE"] = str(phases)
            process = subprocess.Popen([str(release / "agentcom-peer"), "serve", "--config", str(config_path)], cwd=release, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            try:
                wait_for_http_health(f"http://127.0.0.1:{port}/health")
                recorded = [json.loads(line)["phase"] for line in phases.read_text(encoding="utf-8").splitlines()]
                self.assertEqual(
                    recorded,
                    [
                        "CONFIG_LOADED",
                        "SERVER_CREATING",
                        "SOCKET_BOUND",
                        "STORE_INITIALIZING",
                        "STORE_INITIALIZED",
                        "DRIVER_INITIALIZED",
                        "SERVER_CREATED",
                        "READY",
                    ],
                )
            finally:
                process.terminate()
                process.communicate(timeout=5)

    def test_production_source_has_no_deployment_identity_branches(self) -> None:
        source = "\n".join(path.read_text(encoding="utf-8") for path in Path("agentcom_peer").glob("*.py"))
        for forbidden in ("Connexin", "Endoglin", "TGF-B", "Hermes", "thabo"):
            self.assertNotIn(forbidden.lower(), source.lower())

    def test_preflight_detects_port_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path, _ = write_config(base)
            config = json.loads(config_path.read_text(encoding="utf-8"))
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", config["listen_port"]))
                checks = preflight_config(config_path)
            port_check = next(check for check in checks if check.name == "Listen port availability")
            self.assertEqual(port_check.status, "FAIL")


if __name__ == "__main__":
    unittest.main()
