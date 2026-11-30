from __future__ import annotations

import io
import json
import os
import argparse
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import agentcom_installer
import agentcom_update
from agentcom_product import command_status, command_update, command_version, main
from agentcom_room import RoomMember, RoomStore


def write_peer(path: Path, *, fail_start: bool = False) -> None:
    start_line = "sys.exit(7)" if fail_start else "pid.write_text('running\\n'); sys.exit(0)"
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import pathlib, sys\n"
        "cmd = sys.argv[1]\n"
        "config = pathlib.Path(sys.argv[-1])\n"
        "pid = config.with_suffix('.pid')\n"
        "if cmd == 'validate': sys.exit(0)\n"
        "if cmd == 'preflight': sys.exit(0)\n"
        "if cmd == 'status': sys.exit(0 if pid.exists() else 1)\n"
        "if cmd == 'start':\n"
        f"    {start_line}\n"
        "if cmd == 'stop':\n"
        "    pid.unlink(missing_ok=True); sys.exit(0)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def write_agentcom_launcher(path: Path, release_id: str) -> None:
    path.write_text(
        "#!/usr/bin/env sh\n"
        "set -eu\n"
        "case \"${1:-}\" in\n"
        "  version)\n"
        "    echo 'AgentCom test'\n"
        f"    echo 'Release: {release_id}'\n"
        "    exit 0\n"
        "    ;;\n"
        "  room)\n"
        "    if [ \"${2:-}\" = '--help' ]; then\n"
        "      echo 'usage: agentcom room'\n"
        "      exit 0\n"
        "    fi\n"
        "    ;;\n"
        "esac\n"
        "echo 'agentcom test launcher'\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def make_release_archive(base: Path, release_id: str, *, fail_start: bool = False, missing_agentcom: bool = False, traversal: bool = False) -> tuple[Path, str]:
    source = base / f"source-{release_id}"
    source.mkdir()
    if not missing_agentcom:
        write_agentcom_launcher(source / "agentcom", release_id)
    write_peer(source / "agentcom-peer", fail_start=fail_start)
    for name in ("agentcom_installer.py", "agentcom_product.py", "agentcom_client.py", "agentcom_room.py"):
        (source / name).write_text(f"# {name}\n", encoding="utf-8")
    (source / "agentcom_peer").mkdir()
    (source / "agentcom_peer" / "__init__.py").write_text("", encoding="utf-8")
    archive = base / f"{release_id}.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        for path in sorted(source.rglob("*")):
            handle.add(path, arcname=str(Path(release_id) / path.relative_to(source)))
        if traversal:
            marker = base / "evil.txt"
            marker.write_text("evil", encoding="utf-8")
            handle.add(marker, arcname="../evil.txt")
    return archive, agentcom_update.sha256_file(archive)


def write_release_manifest(base: Path, release_id: str, version: str, archive: Path, checksum: str) -> Path:
    manifest = base / f"{release_id}.json"
    manifest.write_text(json.dumps({"release_id": release_id, "version": version, "url": archive.as_uri(), "sha256": checksum}), encoding="utf-8")
    return manifest


def make_install(base: Path, *, release_id: str = "old-release", version: str = "0.1.0") -> Path:
    install_root = base / "install"
    release_dir = install_root / "releases" / release_id
    runtime = install_root / "runtime"
    credentials = runtime / "credentials"
    release_dir.mkdir(parents=True)
    credentials.mkdir(parents=True)
    write_peer(release_dir / "agentcom-peer")
    write_agentcom_launcher(release_dir / "agentcom", release_id)
    config = {
        "node_id": "node-alpha",
        "agent_id": "agent-alpha",
        "display_name": "Alpha Agent",
        "listen_host": "127.0.0.1",
        "listen_port": 18443,
        "advertised_url": "http://127.0.0.1:18443",
        "skills": [{"id": "skill.alpha", "description": "Alpha capability"}],
        "agent_adapter": {
            "provider": "openai-compatible",
            "base_url": "https://openrouter.ai/api/v1",
            "model": "openai/gpt-4o-mini",
            "api_key_file": str(credentials / "llm-api.key"),
        },
    }
    config_path = runtime / "peer.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    (config_path.with_suffix(".pid")).write_text("running\n", encoding="utf-8")
    (credentials / "peer.credential").write_text("peer-secret\n", encoding="utf-8")
    (credentials / "llm-api.key").write_text("llm-secret\n", encoding="utf-8")
    for path in (credentials / "peer.credential", credentials / "llm-api.key"):
        path.chmod(0o600)
    manifest = {
        "release_id": release_id,
        "product_version": version,
        "artifact_sha256": "0" * 64,
        "release_dir": str(release_dir),
        "config_path": str(config_path),
        "runtime_dir": str(runtime),
        "config_fingerprint": "fingerprint",
        "bin_dir": str(base / "bin"),
    }
    manifest_path = install_root / ".agentcom-install.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    manifest_path.chmod(0o600)
    return install_root


class AgentComUpdateTests(unittest.TestCase):
    def test_version_command_reports_installed_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_install(Path(tmp))
            args = type("Args", (), {"install_root": root})()
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(command_version(args), 0)
            self.assertIn("AgentCom 0.1.0", out.getvalue())
            self.assertIn("Release: old-release", out.getvalue())

    def test_top_level_version_flags_report_installed_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_install(Path(tmp))
            for flag in ("--version", "-V"):
                out = io.StringIO()
                with redirect_stdout(out):
                    self.assertEqual(main([flag, "--install-root", str(root)]), 0)
                self.assertIn("AgentCom 0.1.0", out.getvalue())
                self.assertIn("Release: old-release", out.getvalue())

    def test_status_command_reports_operator_summary_without_requiring_web(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base)
            store = RoomStore(base / "rooms")
            room = store.create("Status Room", RoomMember("agent-alpha", "Alpha Agent", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:18443")
            room.members["agent-beta"] = RoomMember("agent-beta", "Beta", "Reviews.", "Connected")
            store.save(room)
            args = argparse.Namespace(install_root=root, room_store=base / "rooms")
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(command_status(args), 0)
            text = out.getvalue()
            self.assertIn("AgentCom 0.1.0", text)
            self.assertIn("Agent:", text)
            self.assertIn("Rooms: 1", text)
            self.assertIn("Connected Agents: 1", text)
            self.assertIn("Active Tasks: 0", text)
            self.assertIn("agentcom web", text)

    def test_update_check_no_update_is_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base)
            archive, checksum = make_release_archive(base, "old-release")
            manifest = write_release_manifest(base, "old-release", "0.1.0", archive, checksum)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = agentcom_update.apply_update(install_root=root, manifest_url=manifest.as_uri(), check_only=True, allow_file=True)
            self.assertEqual(rc, 0)
            self.assertIn("AgentCom is up to date.", out.getvalue())
            self.assertFalse((base / "bin" / "agentcom").exists())

    def test_update_check_update_available_does_not_download_or_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base)
            archive, checksum = make_release_archive(base, "new-release")
            manifest = write_release_manifest(base, "new-release", "0.2.0", archive, checksum)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = agentcom_update.apply_update(install_root=root, manifest_url=manifest.as_uri(), check_only=True, allow_file=True)
            self.assertEqual(rc, 0)
            self.assertIn("Update available.", out.getvalue())
            self.assertFalse((root / "releases" / "new-release").exists())
            self.assertTrue((root / "runtime" / "peer.pid").exists())

    def test_default_rejects_update_before_download(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base)
            archive, checksum = make_release_archive(base, "new-release")
            manifest = write_release_manifest(base, "new-release", "0.2.0", archive, checksum)
            rc = agentcom_update.apply_update(install_root=root, manifest_url=manifest.as_uri(), input_fn=lambda _: "", allow_file=True)
            self.assertEqual(rc, 1)
            self.assertFalse((root / "releases" / "new-release").exists())

    def test_successful_update_preserves_state_and_installs_product_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base)
            archive, checksum = make_release_archive(base, "new-release")
            manifest = write_release_manifest(base, "new-release", "0.2.0", archive, checksum)
            rc = agentcom_update.apply_update(install_root=root, manifest_url=manifest.as_uri(), approve=True, allow_file=True)
            self.assertEqual(rc, 0)
            saved = json.loads((root / ".agentcom-install.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["release_id"], "new-release")
            self.assertEqual(saved["previous_release_id"], "old-release")
            self.assertTrue((root / "releases" / "new-release" / "agentcom").exists())
            config = json.loads((root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["agent_id"], "agent-alpha")
            self.assertEqual(config["advertised_url"], "http://127.0.0.1:18443")
            self.assertEqual(config["agent_adapter"]["model"], "openai/gpt-4o-mini")
            self.assertEqual((root / "runtime" / "credentials" / "peer.credential").read_text(encoding="utf-8"), "peer-secret\n")
            self.assertEqual((root / "runtime" / "credentials" / "llm-api.key").read_text(encoding="utf-8"), "llm-secret\n")
            self.assertTrue((root / "runtime" / "peer.pid").exists())
            launcher = base / "bin" / "agentcom"
            self.assertTrue(launcher.exists())
            self.assertTrue(os.access(launcher, os.X_OK))
            env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            version = subprocess.run([str(launcher), "version"], cwd="/tmp", env=env, text=True, capture_output=True, check=False)
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertIn("Release: new-release", version.stdout)
            self.assertNotIn("peer-secret", version.stdout + version.stderr)
            self.assertNotIn("llm-secret", version.stdout + version.stderr)
            room = subprocess.run([str(launcher), "room", "--help"], cwd="/tmp", env=env, text=True, capture_output=True, check=False)
            self.assertEqual(room.returncode, 0, room.stderr)
            self.assertIn("usage: agentcom room", room.stdout)

    def test_product_update_command_uses_same_updater(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base)
            archive, checksum = make_release_archive(base, "new-release")
            manifest = write_release_manifest(base, "new-release", "0.2.0", archive, checksum)
            args = argparse.Namespace(install_root=root, manifest_url=manifest.as_uri(), check=False, approve=True, allow_file_update_source=True)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(command_update(args), 0)
            self.assertIn("AgentCom updated.", out.getvalue())
            self.assertEqual(json.loads((root / ".agentcom-install.json").read_text(encoding="utf-8"))["release_id"], "new-release")

    def test_health_failure_rolls_back_to_previous_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base)
            archive, checksum = make_release_archive(base, "bad-release", fail_start=True)
            manifest = write_release_manifest(base, "bad-release", "0.2.0", archive, checksum)
            with self.assertRaisesRegex(agentcom_update.UpdateError, "ROLLED BACK"):
                agentcom_update.apply_update(install_root=root, manifest_url=manifest.as_uri(), approve=True, allow_file=True)
            saved = json.loads((root / ".agentcom-install.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["release_id"], "old-release")
            self.assertTrue((root / "runtime" / "peer.pid").exists())
            self.assertTrue((root / "releases" / "bad-release").exists())
            launcher = base / "bin" / "agentcom"
            self.assertTrue(launcher.exists())
            version = subprocess.run([str(launcher), "version"], cwd="/tmp", text=True, capture_output=True, check=False)
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertIn("Release: old-release", version.stdout)

    def test_checksum_mismatch_malformed_traversal_and_missing_files_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base)
            archive, checksum = make_release_archive(base, "new-release")
            bad_manifest = write_release_manifest(base, "new-release", "0.2.0", archive, "0" * 64)
            with self.assertRaisesRegex(agentcom_update.UpdateError, "checksum mismatch"):
                agentcom_update.apply_update(install_root=root, manifest_url=bad_manifest.as_uri(), approve=True, allow_file=True)

            traversal_archive, traversal_checksum = make_release_archive(base, "traversal-release", traversal=True)
            traversal_manifest = write_release_manifest(base, "traversal-release", "0.2.0", traversal_archive, traversal_checksum)
            with self.assertRaisesRegex(agentcom_update.UpdateError, "unsafe path"):
                agentcom_update.apply_update(install_root=root, manifest_url=traversal_manifest.as_uri(), approve=True, allow_file=True)

            missing_archive, missing_checksum = make_release_archive(base, "missing-release", missing_agentcom=True)
            missing_manifest = write_release_manifest(base, "missing-release", "0.2.0", missing_archive, missing_checksum)
            with self.assertRaisesRegex(agentcom_update.UpdateError, "missing required AgentCom files"):
                agentcom_update.apply_update(install_root=root, manifest_url=missing_manifest.as_uri(), approve=True, allow_file=True)

            self.assertEqual(json.loads((root / ".agentcom-install.json").read_text(encoding="utf-8"))["release_id"], "old-release")

    def test_downgrade_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base, version="0.2.0")
            archive, checksum = make_release_archive(base, "older-release")
            manifest = write_release_manifest(base, "older-release", "0.1.0", archive, checksum)
            with self.assertRaisesRegex(agentcom_update.UpdateError, "downgrade refused"):
                agentcom_update.apply_update(install_root=root, manifest_url=manifest.as_uri(), approve=True, allow_file=True)

    def test_release_manifest_rejects_unsafe_schemes_without_test_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_release_archive(base, "new-release")
            manifest = write_release_manifest(base, "new-release", "0.2.0", archive, checksum)
            with self.assertRaisesRegex(agentcom_update.UpdateError, "http or https"):
                agentcom_update.fetch_release_manifest(manifest.as_uri())

    def test_build_release_archive_contains_current_product_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "current.tar.gz"
            checksum = agentcom_update.build_release_archive(Path.cwd(), archive, "agentcom-current")
            self.assertRegex(checksum, r"^[0-9a-f]{64}$")
            names = set(tarfile.open(archive, "r:gz").getnames())
            for name in (
                "agentcom-current/agentcom",
                "agentcom-current/agentcom-peer",
                "agentcom-current/agentcom_product.py",
                "agentcom-current/agentcom_web.py",
                "agentcom-current/agentcom_room.py",
                "agentcom-current/agentcom_update.py",
                "agentcom-current/agentcom_peer/__init__.py",
                "agentcom-current/ui/index.html",
                "agentcom-current/ui/static/web-app.js",
                "agentcom-current/ui/static/styles.css",
            ):
                self.assertIn(name, names)
            self.assertFalse(any("__pycache__" in name or name.endswith(".pyc") for name in names))

    def test_public_install_script_uses_supplied_release_and_update_manifest(self) -> None:
        release = agentcom_update.ReleaseManifest(
            release_id="agentcom-current",
            version="0.18.4",
            url="https://dist.example/agentcom-current.tar.gz",
            sha256="a" * 64,
        )
        script = agentcom_update.render_public_install_script(
            release=release,
            update_manifest_url="https://dist.example/latest.json",
            installer_body="echo installer",
            pairing_url="https://pairing.example",
            pairing_ca_sha256="b" * 64,
            pairing_timeout=60,
        )
        self.assertIn("AGENTCOM_RELEASE_URL=https://dist.example/agentcom-current.tar.gz", script)
        self.assertIn("AGENTCOM_RELEASE_SHA256=" + "a" * 64, script)
        self.assertIn("AGENTCOM_RELEASE_ID=agentcom-current", script)
        self.assertIn("AGENTCOM_UPDATE_MANIFEST_URL=https://dist.example/latest.json", script)
        self.assertIn("AGENTCOM_PAIRING_URL=https://pairing.example", script)
        self.assertNotIn("agentcom-07023b4", script)

    def test_public_install_script_rejects_unsafe_release_url(self) -> None:
        release = agentcom_update.ReleaseManifest(
            release_id="agentcom-current",
            version="0.18.4",
            url="file:///tmp/agentcom-current.tar.gz",
            sha256="a" * 64,
        )
        with self.assertRaisesRegex(agentcom_update.UpdateError, "http or https"):
            agentcom_update.render_public_install_script(
                release=release,
                update_manifest_url="https://dist.example/latest.json",
                installer_body="echo installer",
            )

    def test_packaged_agentcom_runs_from_arbitrary_cwd_without_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "current.tar.gz"
            agentcom_update.build_release_archive(Path.cwd(), archive, "agentcom-current")
            release_dir = agentcom_update.stage_release(archive, base / "extract", "agentcom-current")
            env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            env["HOME"] = str(base / "home")
            result = subprocess.run(
                [str(release_dir / "agentcom"), "version"],
                cwd="/tmp",
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("AgentCom 0.21.1", result.stdout)
            self.assertIn("Release: uninstalled", result.stdout)
            self.assertNotIn("No module named agentcom_product", result.stderr)
            for flag in ("--version", "-V"):
                flagged = subprocess.run(
                    [str(release_dir / "agentcom"), flag],
                    cwd="/tmp",
                    env=env,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(flagged.returncode, 0, flagged.stderr)
                self.assertIn("AgentCom 0.21.1", flagged.stdout)
                self.assertIn("Release: uninstalled", flagged.stdout)

    def test_top_level_agentcom_routes_product_commands_and_keeps_legacy_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            launcher = base / "agentcom"
            launcher.write_text((Path.cwd() / "agentcom").read_text(encoding="utf-8"), encoding="utf-8")
            launcher.chmod(0o755)
            (base / "agentcom_product.py").write_text(
                "import sys\nprint('PRODUCT:' + ' '.join(sys.argv[1:]))\n",
                encoding="utf-8",
            )
            (base / "agentcom_tui.py").write_text(
                "import sys\nprint('TUI:' + ' '.join(sys.argv[1:]))\n",
                encoding="utf-8",
            )
            no_args = subprocess.run([str(launcher)], cwd="/tmp", text=True, capture_output=True, check=False)
            self.assertEqual(no_args.returncode, 0, no_args.stderr)
            self.assertEqual(no_args.stdout.strip(), "PRODUCT:workspace")

            for command in ("discover", "connect", "disconnect", "credentials", "connections", "llm", "room", "version", "status", "update", "workspace", "web"):
                result = subprocess.run([str(launcher), command, "arg"], cwd="/tmp", text=True, capture_output=True, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), f"PRODUCT:{command} arg")

            legacy = subprocess.run([str(launcher), "--conversation-demo"], cwd="/tmp", text=True, capture_output=True, check=False)
            self.assertEqual(legacy.returncode, 0, legacy.stderr)
            self.assertEqual(legacy.stdout.strip(), "TUI:--conversation-demo")

    def test_packaged_agentcom_disconnect_routes_to_product_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "current.tar.gz"
            agentcom_update.build_release_archive(Path.cwd(), archive, "agentcom-current")
            release_dir = agentcom_update.stage_release(archive, base / "extract", "agentcom-current")
            env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            env["HOME"] = str(base / "home")
            result = subprocess.run(
                [str(release_dir / "agentcom"), "disconnect", "Alpha"],
                cwd="/tmp",
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("unknown Agent: Alpha", result.stderr)
            self.assertNotIn("unrecognized arguments", result.stderr)

    def test_fresh_managed_install_exposes_agentcom_in_configured_bin_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "install"
            archive, checksum = make_release_archive(base, "fresh-release")
            credential = base / "server.credential"
            credential.write_text("server-secret\n", encoding="utf-8")
            credential.chmod(0o600)
            rc = agentcom_installer.run(
                [
                    "--release-archive",
                    str(archive),
                    "--release-sha256",
                    checksum,
                    "--release-id",
                    "fresh-release",
                    "--product-version",
                    "0.2.0",
                    "--install-root",
                    str(root),
                    "--bin-dir",
                    str(base / "bin"),
                    "--listen-host",
                    "127.0.0.1",
                    "--listen-port",
                    "18443",
                    "--advertised-url",
                    "http://127.0.0.1:18443",
                    "--node-id",
                    "node-alpha",
                    "--agent-id",
                    "agent-alpha",
                    "--display-name",
                    "Alpha Agent",
                    "--skill-id",
                    "skill.alpha",
                    "--credential-file",
                    str(credential),
                    "--approve",
                ]
            )
            self.assertEqual(rc, 0)
            launcher = base / "bin" / "agentcom"
            self.assertTrue(launcher.exists())
            result = subprocess.run([str(launcher), "version"], cwd="/tmp", text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Release: fresh-release", result.stdout)
            self.assertNotIn("server-secret", result.stdout + result.stderr)

    def test_legacy_bootstrap_upgrade_path_preserves_existing_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = make_install(base)
            archive, checksum = make_release_archive(base, "new-release")
            rc = agentcom_installer.run(
                [
                    "--release-archive",
                    str(archive),
                    "--release-sha256",
                    checksum,
                    "--release-id",
                    "new-release",
                    "--product-version",
                    "0.2.0",
                    "--install-root",
                    str(root),
                    "--upgrade",
                    "--approve-upgrade",
                ]
            )
            self.assertEqual(rc, 0)
            saved = json.loads((root / ".agentcom-install.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["release_id"], "new-release")
            self.assertEqual(json.loads((root / "runtime" / "peer.json").read_text(encoding="utf-8"))["agent_id"], "agent-alpha")
            launcher = base / "bin" / "agentcom"
            self.assertTrue(launcher.exists())
            result = subprocess.run([str(launcher), "room", "--help"], cwd="/tmp", text=True, capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("usage: agentcom room", result.stdout)


if __name__ == "__main__":
    unittest.main()
