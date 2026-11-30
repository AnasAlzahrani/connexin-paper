from __future__ import annotations

import io
import json
import os
import shutil
import socket
import stat
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import agentcom_installer as installer


def write_secret(path: Path, value: str = "test-secret-value") -> Path:
    path.write_text(value + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def make_archive(base: Path) -> tuple[Path, str]:
    source = base / "source"
    source.mkdir()
    shutil.copytree(Path("agentcom_peer"), source / "agentcom_peer")
    shutil.copy2(Path("agentcom-peer"), source / "agentcom-peer")
    shutil.copy2(Path("agentcom_artifacts.py"), source / "agentcom_artifacts.py")
    shutil.copy2(Path("agentcom_tools.py"), source / "agentcom_tools.py")
    shutil.copy2(Path("agentcom_workflow.py"), source / "agentcom_workflow.py")
    shutil.copy2(Path("agentcom_installer.py"), source / "agentcom_installer.py")
    shutil.copy2(Path("agentcom_room.py"), source / "agentcom_room.py")
    (source / "agentcom-peer").chmod(0o755)
    archive = base / "agentcom-release.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        for path in sorted(source.rglob("*")):
            handle.add(path, arcname=str(Path("agentcom-test") / path.relative_to(source)))
    return archive, installer.sha256_file(archive)


def make_prefixed_archive(base: Path, *, include_installer: bool = True, extra_top_level: bool = False) -> tuple[Path, str]:
    source = base / "prefixed-source"
    source.mkdir()
    if include_installer:
        shutil.copy2(Path("agentcom_installer.py"), source / "agentcom_installer.py")
    shutil.copytree(Path("agentcom_peer"), source / "agentcom_peer")
    shutil.copy2(Path("agentcom-peer"), source / "agentcom-peer")
    shutil.copy2(Path("agentcom_artifacts.py"), source / "agentcom_artifacts.py")
    shutil.copy2(Path("agentcom_tools.py"), source / "agentcom_tools.py")
    shutil.copy2(Path("agentcom_workflow.py"), source / "agentcom_workflow.py")
    shutil.copy2(Path("agentcom_room.py"), source / "agentcom_room.py")
    (source / "agentcom-peer").chmod(0o755)
    archive = base / "agentcom-prefixed.tar.gz"
    with tarfile.open(archive, "w:gz") as handle:
        for path in sorted(source.rglob("*")):
            handle.add(path, arcname=str(Path("agentcom-test") / path.relative_to(source)))
        if extra_top_level:
            marker = base / "unexpected.txt"
            marker.write_text("unexpected", encoding="utf-8")
            handle.add(marker, arcname="unexpected.txt")
    return archive, installer.sha256_file(archive)


def run_bootstrap_with_archive(archive: Path, checksum: str, home: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(
        {
            "HOME": str(home),
            "AGENTCOM_RELEASE_URL": f"file://{archive}",
            "AGENTCOM_RELEASE_SHA256": checksum,
            "AGENTCOM_RELEASE_ID": "agentcom-test",
            "AGENTCOM_PAIRING_URL": "https://127.0.0.1:1",
            "AGENTCOM_PAIRING_CA_SHA256": "a" * 64,
        }
    )
    return subprocess.run(
        [
            "bash",
            "install.sh",
            "--check",
            "--node-id",
            "node-alpha",
            "--agent-id",
            "agent-bravo",
            "--display-name",
            "Agent Bravo",
            "--skill-id",
            "skill.echo",
            "--listen-port",
            str(free_port()),
        ],
        text=True,
        capture_output=True,
        check=False,
        env=env,
    )


def argv(base: Path, archive: Path, checksum: str, credential: Path, install_root: Path) -> list[str]:
    port = str(free_port())
    return [
        "--release-archive",
        str(archive),
        "--release-sha256",
        checksum,
        "--install-root",
        str(install_root),
        "--credential-file",
        str(credential),
        "--node-id",
        "node-alpha",
        "--agent-id",
        "agent-bravo",
        "--display-name",
        "Agent Bravo",
        "--skill-id",
        "skill.echo",
        "--listen-port",
        port,
    ]


def argv_without_credential(base: Path, archive: Path, checksum: str, install_root: Path) -> list[str]:
    values = argv(base, archive, checksum, base / "unused.credential", install_root)
    index = values.index("--credential-file")
    del values[index : index + 2]
    return values


def simplified_argv(archive: Path, checksum: str, credential: Path, install_root: Path) -> list[str]:
    return [
        "--release-archive",
        str(archive),
        "--release-sha256",
        checksum,
        "--install-root",
        str(install_root),
        "--credential-file",
        str(credential),
        "--listen-port",
        str(free_port()),
    ]


def simplified_argv_without_credential(archive: Path, checksum: str, install_root: Path) -> list[str]:
    values = simplified_argv(archive, checksum, Path("unused.credential"), install_root)
    index = values.index("--credential-file")
    del values[index : index + 2]
    return values


class AgentComInstallerTests(unittest.TestCase):
    def test_canonical_release_archive_contains_installer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive, _checksum = make_prefixed_archive(Path(tmp))
            names = tarfile.open(archive, "r:gz").getnames()
            self.assertIn("agentcom-test/agentcom_installer.py", names)

    def test_install_sh_accepts_prefixed_release_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_prefixed_archive(base)
            result = run_bootstrap_with_archive(archive, checksum, base / "home")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertIn("READY_CHECK: no changes made", result.stdout)

    def test_install_sh_finds_installer_inside_release_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_prefixed_archive(base)
            result = run_bootstrap_with_archive(archive, checksum, base / "home")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertNotIn("verified release does not contain agentcom_installer.py", result.stderr)

    def test_install_sh_missing_installer_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_prefixed_archive(base, include_installer=False)
            result = run_bootstrap_with_archive(archive, checksum, base / "home")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("verified release does not contain agentcom_installer.py", result.stderr)

    def test_install_sh_malformed_top_level_layout_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_prefixed_archive(base, extra_top_level=True)
            result = run_bootstrap_with_archive(archive, checksum, base / "home")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unexpected top-level layout", result.stderr)

    def test_install_sh_checksum_mismatch_fails_before_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, _checksum = make_prefixed_archive(base)
            result = run_bootstrap_with_archive(archive, "0" * 64, base / "home")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("release checksum mismatch", result.stderr)
            self.assertNotIn("READY_CHECK", result.stdout)

    def test_install_sh_pairing_check_requires_no_target_prestaging(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            home = base / "home"
            archive, checksum = make_prefixed_archive(base)
            result = run_bootstrap_with_archive(archive, checksum, home)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertFalse((home / ".local" / "share" / "agentcom-peer").exists())
            self.assertNotIn("--credential-file is required", result.stderr)

    def test_openai_compatible_base_url_allows_provider_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            llm_key = write_secret(base / "llm.key", "llm-test-key")
            install_root = base / "install"
            rc = installer.run(
                argv(base, archive, checksum, credential, install_root)
                + [
                    "--agent-adapter",
                    "openai-compatible",
                    "--llm-api-key-file",
                    str(llm_key),
                    "--llm-base-url",
                    "https://openrouter.ai/api/v1",
                    "--llm-model",
                    "openai/gpt-4o-mini",
                    "--check",
                ]
            )
            self.assertEqual(rc, 0)

    def test_openai_compatible_base_url_rejects_query_fragment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            llm_key = write_secret(base / "llm.key", "llm-test-key")
            install_root = base / "install"
            err = io.StringIO()
            with redirect_stderr(err):
                rc = installer.run(
                    argv(base, archive, checksum, credential, install_root)
                    + [
                        "--agent-adapter",
                        "openai-compatible",
                        "--llm-api-key-file",
                        str(llm_key),
                        "--llm-base-url",
                        "https://openrouter.ai/api/v1?debug=true",
                        "--llm-model",
                        "openai/gpt-4o-mini",
                        "--check",
                    ]
                )
            self.assertEqual(rc, 1)
            self.assertIn("LLM base URL must be an HTTP(S) URL without query or fragment", err.getvalue())

    def test_prompt_agent_backend_accepts_existing_protected_key_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            llm_key = write_secret(base / "existing-openrouter.key", "runtime-owned-key")
            install_root = base / "install"
            answers = iter(
                [
                    "Fresh Agent",
                    "Fresh onboarding test agent.",
                    "n",
                    "2",
                    "https://openrouter.ai/api/v1",
                    "openai/gpt-4o-mini",
                    str(llm_key),
                ]
            )
            rc = installer.run(
                simplified_argv(archive, checksum, credential, install_root)
                + ["--approve", "--prompt-agent-backend"],
                input_fn=lambda _prompt: next(answers),
            )
            self.assertEqual(rc, 0)
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["agent_adapter"]["provider"], "openai-compatible")
            self.assertEqual(config["agent_adapter"]["base_url"], "https://openrouter.ai/api/v1")
            self.assertEqual(config["agent_adapter"]["model"], "openai/gpt-4o-mini")
            copied_key = install_root / "runtime" / "credentials" / "llm-api.key"
            self.assertEqual(copied_key.read_text(encoding="utf-8"), "runtime-owned-key\n")
            self.assertEqual(stat.S_IMODE(copied_key.stat().st_mode), 0o600)
            self.assertNotIn("runtime-owned-key", json.dumps(config))

    def test_prompt_agent_backend_hidden_key_fallback_remains_available(self) -> None:
        args = installer.build_parser().parse_args(
            [
                "--release-archive",
                "/tmp/release.tar.gz",
                "--release-sha256",
                "0" * 64,
                "--credential-file",
                "/tmp/peer.credential",
                "--prompt-agent-backend",
            ]
        )
        answers = iter(["2", "https://openrouter.ai/api/v1", "openai/gpt-4o-mini", ""])
        installer.prompt_agent_backend(args, input_fn=lambda _prompt: next(answers))
        self.assertEqual(args.agent_adapter, "openai-compatible")
        self.assertEqual(args.llm_base_url, "https://openrouter.ai/api/v1")
        self.assertEqual(args.llm_model, "openai/gpt-4o-mini")
        self.assertTrue(args.prompt_llm_api_key)
        self.assertIsNone(args.llm_api_key_file)

    def test_default_identity_flow_asks_human_fields_and_generates_internal_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            answers = iter(["Research Assistant", "Searches papers and summarizes evidence.", "n"])
            with patch.object(installer.secrets, "token_hex", return_value="1a2b3c4d"):
                rc = installer.run(simplified_argv(archive, checksum, credential, install_root) + ["--approve"], input_fn=lambda _prompt: next(answers))
            self.assertEqual(rc, 0)
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["display_name"], "Research Assistant")
            self.assertEqual(config["node_id"], "node-1a2b3c4d")
            self.assertEqual(config["agent_id"], "agent-research-assistant-1a2b3c4d")
            self.assertEqual(config["skills"][0]["id"], "skill.research-assistant.1a2b3c4d")
            self.assertEqual(config["skills"][0]["name"], "Research Assistant")
            self.assertEqual(config["skills"][0]["description"], "Searches papers and summarizes evidence.")

    def test_default_identity_flow_supports_unicode_human_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            name = "مساعد الأبحاث"
            description = "يبحث في الأوراق العلمية ويلخص النتائج."
            answers = iter([name, description, "n"])
            with patch.object(installer.secrets, "token_hex", return_value="aabbccdd"):
                rc = installer.run(simplified_argv(archive, checksum, credential, install_root) + ["--approve"], input_fn=lambda _prompt: next(answers))
            self.assertEqual(rc, 0)
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["display_name"], name)
            self.assertEqual(config["agent_id"], "agent-agent-aabbccdd")
            self.assertEqual(config["skills"][0]["description"], description)

    def test_default_identity_flow_handles_punctuation_and_mixed_case(self) -> None:
        generated = installer.generate_identity("Data Analyst: Reports & Recommendations!")
        self.assertRegex(generated["node_id"], installer.IDENTITY_PATTERN)
        self.assertRegex(generated["agent_id"], installer.IDENTITY_PATTERN)
        self.assertRegex(generated["skill_id"], installer.IDENTITY_PATTERN)
        self.assertIn("data-analyst-reports-recommendations", generated["agent_id"])

    def test_same_human_name_gets_distinct_valid_identities(self) -> None:
        with patch.object(installer.secrets, "token_hex", side_effect=["11111111", "22222222"]):
            first = installer.generate_identity("Analytics Agent")
            second = installer.generate_identity("Analytics Agent")
        self.assertNotEqual(first["agent_id"], second["agent_id"])
        self.assertNotEqual(first["node_id"], second["node_id"])

    def test_default_identity_reprompts_on_empty_or_control_character_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            answers = iter(["", "Bad\u0001Name", "Analytics Agent", "Analyzes datasets and produces reports.", "n"])
            rc = installer.run(simplified_argv(archive, checksum, credential, install_root) + ["--approve"], input_fn=lambda _prompt: next(answers))
            self.assertEqual(rc, 0)
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["display_name"], "Analytics Agent")

    def test_advanced_identity_flow_allows_editing_generated_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            answers = iter(["Research Assistant", "Searches technical documentation.", "y", "custom-node", "custom-agent", "skill.custom"])
            rc = installer.run(simplified_argv(archive, checksum, credential, install_root) + ["--approve"], input_fn=lambda _prompt: next(answers))
            self.assertEqual(rc, 0)
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["node_id"], "custom-node")
            self.assertEqual(config["agent_id"], "custom-agent")
            self.assertEqual(config["skills"][0]["id"], "skill.custom")

    def test_explicit_cli_identity_remains_backward_compatible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            values = argv(base, archive, checksum, credential, install_root)
            index = values.index("--display-name")
            del values[index : index + 2]
            rc = installer.run(values + ["--approve"])
            self.assertEqual(rc, 0)
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["display_name"], "agent-bravo")
            self.assertEqual(config["agent_id"], "agent-bravo")

    def test_description_does_not_select_network_or_backend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            answers = iter(["Coordinator Reviewer", "Use OpenRouter and NetBird please.", "n"])
            out = io.StringIO()
            with redirect_stdout(out):
                rc = installer.run(simplified_argv(archive, checksum, credential, install_root) + ["--check"], input_fn=lambda _prompt: next(answers))
            self.assertEqual(rc, 0)
            self.assertIn("Network state: DIRECT_READY", out.getvalue())
            self.assertNotIn("configure optional Agent Connector", out.getvalue())

    def test_agent_card_uses_human_name_and_capability_description(self) -> None:
        from agentcom_peer.a2a import build_agent_card, validate_agent_card
        from agentcom_peer.config import load_config

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            answers = iter(["Analytics Agent", "Analyzes datasets and produces reports.", "n"])
            rc = installer.run(simplified_argv(archive, checksum, credential, install_root) + ["--approve"], input_fn=lambda _prompt: next(answers))
            self.assertEqual(rc, 0)
            config = load_config(install_root / "runtime" / "peer.json")
            card = build_agent_card(config)
            validate_agent_card(card)
            self.assertEqual(card["name"], "Analytics Agent")
            self.assertEqual(card["description"], "Analyzes datasets and produces reports.")
            self.assertEqual(card["skills"][0]["description"], "Analyzes datasets and produces reports.")

    def test_pairing_metadata_contains_human_facing_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            install_root = base / "install"
            state = installer.EnvironmentState(True, True, False, False, False, None, False, None)
            answers = iter(["Research Assistant", "Searches technical documentation and summarizes findings.", "n"])
            payloads: list[dict[str, object]] = []

            def fake_https(method: str, _base_url: str, path: str, **kwargs: object) -> dict[str, object]:
                if method == "POST" and path == "/v1/pairing-requests":
                    payloads.append(kwargs["payload"])  # type: ignore[index]
                    return {}
                return {
                    "status": "APPROVED",
                    "provisioning": {"agentcom_credential": "paired-secret"},
                }

            with (
                patch.object(installer, "inspect_environment", return_value=state),
                patch.object(installer, "https_json", side_effect=fake_https),
                patch.object(installer.time, "sleep", return_value=None),
                patch.object(installer.subprocess, "run", return_value=subprocess.CompletedProcess(["agentcom-peer"], 0, stdout="[PASS]", stderr="")),
            ):
                rc = installer.run(
                    simplified_argv(archive, checksum, base / "unused.credential", install_root)[:-2]
                    + ["--pairing-url", "https://controller.example", "--pairing-ca-sha256", "a" * 64, "--approve"],
                    input_fn=lambda _prompt: next(answers),
                )
            self.assertEqual(rc, 0)
            metadata = payloads[0]["metadata"]  # type: ignore[index]
            self.assertEqual(metadata["display_name"], "Research Assistant")  # type: ignore[index]
            self.assertEqual(metadata["capability_description"], "Searches technical documentation and summarizes findings.")  # type: ignore[index]

    def test_checksum_mismatch_aborts_before_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, _checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            out = io.StringIO()
            err = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = installer.run(argv(base, archive, "0" * 64, credential, install_root) + ["--approve"])
            self.assertEqual(rc, 1)
            self.assertFalse(install_root.exists())
            self.assertIn("checksum mismatch", err.getvalue())

    def test_rejection_causes_zero_mutation_after_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            out = io.StringIO()
            with redirect_stdout(out):
                rc = installer.run(argv(base, archive, checksum, credential, install_root), input_fn=lambda _prompt: "n")
            self.assertEqual(rc, 1)
            self.assertFalse(install_root.exists())
            self.assertIn("Requested changes", out.getvalue())

    def test_check_mode_is_read_only_and_prints_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            out = io.StringIO()
            with redirect_stdout(out):
                rc = installer.run(argv(base, archive, checksum, credential, install_root) + ["--check"])
            self.assertEqual(rc, 0)
            self.assertFalse(install_root.exists())
            self.assertIn("READY_CHECK: no changes made", out.getvalue())

    def test_fresh_install_and_idempotent_same_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            args = argv(base, archive, checksum, credential, install_root) + ["--approve"]
            self.assertEqual(installer.run(args), 0)
            config = install_root / "runtime" / "peer.json"
            managed_credential = install_root / "runtime" / "credentials" / "peer.credential"
            manifest = install_root / ".agentcom-install.json"
            self.assertTrue(config.exists())
            self.assertTrue(manifest.exists())
            self.assertEqual(managed_credential.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("test-secret-value", manifest.read_text(encoding="utf-8"))
            self.assertEqual(installer.run(args), 0)

    def test_idempotent_rerun_succeeds_when_same_release_is_already_running(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            args = argv(base, archive, checksum, credential, install_root) + ["--approve", "--start"]
            try:
                self.assertEqual(installer.run(args), 0)
                self.assertEqual(installer.run(args), 0)
            finally:
                installer.run(["--install-root", str(install_root), "--uninstall"])

    def test_different_release_requires_explicit_upgrade(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            self.assertEqual(installer.run(argv(base, archive, checksum, credential, install_root) + ["--approve"]), 0)
            out = io.StringIO()
            err = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = installer.run(argv(base, archive, checksum, credential, install_root) + ["--approve", "--release-id", "different-release"])
            self.assertEqual(rc, 1)
            self.assertIn("explicit upgrade approval required", err.getvalue())

    def test_unrecognized_existing_installation_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            install_root.mkdir()
            (install_root / "foreign.txt").write_text("not agentcom", encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                rc = installer.run(argv(base, archive, checksum, credential, install_root) + ["--approve"])
            self.assertEqual(rc, 1)
            self.assertIn("unrecognized existing installation", err.getvalue())

    def test_secret_modes_are_enforced_and_not_logged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential", "credential-super-secret")
            credential.chmod(0o644)
            install_root = base / "install"
            err = io.StringIO()
            with redirect_stderr(err):
                rc = installer.run(argv(base, archive, checksum, credential, install_root) + ["--approve"])
            self.assertEqual(rc, 1)
            self.assertIn("mode 0600", err.getvalue())
            self.assertNotIn("credential-super-secret", err.getvalue())

    def test_netbird_missing_requires_protected_setup_key_and_no_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            state = installer.EnvironmentState(True, True, False, False, False, None, False, None)
            with patch.object(installer, "inspect_environment", return_value=state):
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = installer.run(argv(base, archive, checksum, credential, install_root) + ["--network", "netbird", "--allow-netbird-install", "--approve"])
            self.assertEqual(rc, 1)
            self.assertIn("NETBIRD_SETUP_KEY_REQUIRED", err.getvalue())
            self.assertFalse(install_root.exists())

    def test_auto_network_reuses_connected_tailscale_by_default_without_netbird(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            install_root = base / "install"
            state = installer.EnvironmentState(True, True, False, False, False, None, True, "100.88.1.25")
            payloads: list[dict[str, object]] = []

            def fake_https(method: str, _base_url: str, path: str, **kwargs: object) -> dict[str, object]:
                if method == "POST":
                    payloads.append(kwargs["payload"])  # type: ignore[index]
                    return {"status": "PENDING"}
                return {"status": "APPROVED", "provisioning": {"agentcom_credential": "controller-agentcom-secret"}}

            answers = iter(["Knowledge Agent", "Organizes information.", "n", "", "y"])
            with (
                patch.object(installer, "inspect_environment", return_value=state),
                patch.object(installer, "https_json", side_effect=fake_https),
                patch.object(installer, "install_netbird_client") as install_netbird,
                patch.object(installer, "start_netbird_service") as start_netbird,
                patch.object(installer, "enroll_netbird") as enroll_netbird,
                patch.object(installer.subprocess, "run", return_value=subprocess.CompletedProcess(["agentcom-peer"], 0, stdout="[PASS]", stderr="")),
            ):
                rc = installer.run(
                    simplified_argv_without_credential(archive, checksum, install_root)
                    + [
                        "--network",
                        "auto",
                        "--pairing-url",
                        "https://controller.example",
                        "--pairing-ca-sha256",
                        "a" * 64,
                        "--pairing-poll-interval",
                        "0",
                    ],
                    input_fn=lambda _prompt: next(answers),
                )
            self.assertEqual(rc, 0)
            install_netbird.assert_not_called()
            start_netbird.assert_not_called()
            enroll_netbird.assert_not_called()
            metadata = payloads[0]["metadata"]  # type: ignore[index]
            self.assertEqual(metadata["network"], "tailscale")  # type: ignore[index]
            self.assertEqual(metadata["netbird_setup_required"], False)  # type: ignore[index]
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["listen_host"], "100.88.1.25")
            self.assertEqual(config["advertised_url"], f"http://100.88.1.25:{config['listen_port']}")

    def test_auto_network_tailscale_rejection_allows_direct_without_netbird(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            state = installer.EnvironmentState(True, True, False, False, False, None, True, "100.88.1.25")
            answers = iter(["Research Agent", "Searches references.", "n", "n", ""])
            with (
                patch.object(installer, "inspect_environment", return_value=state),
                patch.object(installer, "install_netbird_client") as install_netbird,
            ):
                rc = installer.run(
                    simplified_argv(archive, checksum, credential, install_root)
                    + ["--network", "auto", "--approve"],
                    input_fn=lambda _prompt: next(answers),
                )
            self.assertEqual(rc, 0)
            install_netbird.assert_not_called()
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["listen_host"], "127.0.0.1")

    def test_auto_network_without_tailscale_can_select_netbird(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            install_root = base / "install"
            state = installer.EnvironmentState(True, True, False, False, False, None, False, None)
            seen_paths: list[str] = []

            def fake_https(method: str, _base_url: str, path: str, **kwargs: object) -> dict[str, object]:
                seen_paths.append(method + " " + path)
                if method == "POST" and path == "/v1/pairing-requests":
                    payload = kwargs["payload"]
                    self.assertIn('"network": "netbird"', json.dumps(payload, sort_keys=True))
                    return {"status": "PENDING"}
                if method == "GET":
                    return {
                        "status": "APPROVED",
                        "provisioning": {
                            "agentcom_credential": "controller-agentcom-secret",
                            "netbird_setup_key": "controller-netbird-setup-key",
                            "netbird_setup_key_id": "netbird-key-1",
                        },
                    }
                return {"status": "CONSUMED"}

            answers = iter(["Network Agent", "Connects services.", "n", "", "y"])
            with (
                patch.object(installer, "inspect_environment", return_value=state),
                patch.object(installer, "https_json", side_effect=fake_https),
                patch.object(installer, "install_netbird_client"),
                patch.object(installer, "start_netbird_service"),
                patch.object(installer, "enroll_netbird", return_value="100.96.1.20"),
                patch.object(installer.subprocess, "run", return_value=subprocess.CompletedProcess(["agentcom-peer"], 0, stdout="[PASS]", stderr="")),
            ):
                rc = installer.run(
                    simplified_argv_without_credential(archive, checksum, install_root)
                    + [
                        "--network",
                        "auto",
                        "--allow-netbird-install",
                        "--pairing-url",
                        "https://controller.example",
                        "--pairing-ca-sha256",
                        "a" * 64,
                        "--pairing-poll-interval",
                        "0",
                    ],
                    input_fn=lambda _prompt: next(answers),
                )
            self.assertEqual(rc, 0)
            self.assertTrue(any(item.endswith("/netbird-consumed") for item in seen_paths))

    def test_netbird_check_mode_does_not_install_or_enroll(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            setup_key = write_secret(base / "setup.key", "setup-key-secret")
            install_root = base / "install"
            state = installer.EnvironmentState(True, True, False, False, False, None, False, None)
            with patch.object(installer, "inspect_environment", return_value=state), patch.object(installer, "install_netbird_client") as install_netbird:
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = installer.run(argv(base, archive, checksum, credential, install_root) + ["--network", "netbird", "--allow-netbird-install", "--netbird-setup-key-file", str(setup_key), "--check"])
            self.assertEqual(rc, 0)
            install_netbird.assert_not_called()
            self.assertFalse(install_root.exists())
            self.assertIn("READY_CHECK: no changes made", out.getvalue())

    def test_netbird_ipv4_detection_uses_machine_readable_interface_output(self) -> None:
        output = json.dumps(
            [
                {
                    "ifname": "wt0",
                    "addr_info": [
                        {"family": "inet", "local": "100.96.1.20"},
                    ],
                }
            ]
        )
        with patch.object(installer, "run_command", return_value=subprocess.CompletedProcess(["ip"], 0, stdout=output, stderr="")):
            self.assertEqual(installer.detect_netbird_ipv4(), "100.96.1.20")

    def test_netbird_approved_setup_derives_endpoint_from_detected_ip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            setup_key = write_secret(base / "setup.key", "setup-key-secret")
            install_root = base / "install"
            state = installer.EnvironmentState(True, True, False, False, False, None, False, None)
            calls: list[str] = []

            def fake_install() -> None:
                calls.append("install")

            def fake_start() -> None:
                calls.append("start")

            def fake_enroll(path: Path) -> str:
                calls.append(f"enroll:{path.name}")
                self.assertEqual(path, setup_key)
                return "100.96.1.20"

            with (
                patch.object(installer, "inspect_environment", return_value=state),
                patch.object(installer, "install_netbird_client", side_effect=fake_install),
                patch.object(installer, "start_netbird_service", side_effect=fake_start),
                patch.object(installer, "enroll_netbird", side_effect=fake_enroll),
                patch.object(installer.subprocess, "run", return_value=subprocess.CompletedProcess(["agentcom-peer"], 0, stdout="[PASS]", stderr="")),
            ):
                rc = installer.run(argv(base, archive, checksum, credential, install_root) + ["--network", "netbird", "--allow-netbird-install", "--netbird-setup-key-file", str(setup_key), "--approve"])
            self.assertEqual(rc, 0)
            self.assertEqual(calls, ["install", "start", "enroll:setup.key"])
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["listen_host"], "100.96.1.20")
            self.assertEqual(config["advertised_url"], "http://100.96.1.20:" + str(config["listen_port"]))
            self.assertNotIn("setup-key-secret", (install_root / ".agentcom-install.json").read_text(encoding="utf-8"))

    def test_netbird_setup_key_file_mode_is_enforced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            setup_key = write_secret(base / "setup.key", "setup-key-secret")
            setup_key.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "mode 0600"):
                installer.validate_secret_file(setup_key, "NetBird setup-key")

    def test_pairing_check_mode_does_not_contact_controller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            install_root = base / "install"
            out = io.StringIO()
            with patch.object(installer, "https_json") as https_json, redirect_stdout(out):
                rc = installer.run(
                    argv_without_credential(base, archive, checksum, install_root)
                    + ["--pairing-url", "https://controller.example:18444", "--pairing-ca-sha256", "a" * 64, "--check"]
                )
            self.assertEqual(rc, 0)
            https_json.assert_not_called()
            self.assertFalse(install_root.exists())
            self.assertIn("Credential: controller-assisted provisioning", out.getvalue())

    def test_controller_pairing_provisions_agentcom_credential_without_prestaged_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            install_root = base / "install"
            calls: list[str] = []

            def fake_https(method: str, _base_url: str, path: str, **kwargs: object) -> dict[str, object]:
                calls.append(method + " " + path)
                if method == "POST":
                    payload = kwargs["payload"]
                    self.assertIsInstance(payload, dict)
                    self.assertNotIn("controller-agentcom-secret", json.dumps(payload))
                    return {"status": "PENDING"}
                return {"status": "APPROVED", "provisioning": {"agentcom_credential": "controller-agentcom-secret", "netbird_setup_key": None}}

            out = io.StringIO()
            with (
                patch.object(installer, "https_json", side_effect=fake_https),
                redirect_stdout(out),
            ):
                rc = installer.run(
                    argv_without_credential(base, archive, checksum, install_root)
                    + [
                        "--pairing-url",
                        "https://controller.example:18444",
                        "--pairing-ca-sha256",
                        "a" * 64,
                        "--pairing-poll-interval",
                        "0",
                        "--approve",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(calls[0], "POST /v1/pairing-requests")
            self.assertEqual(calls[1].split()[0], "GET")
            managed_credential = install_root / "runtime" / "credentials" / "peer.credential"
            self.assertEqual(managed_credential.stat().st_mode & 0o777, 0o600)
            self.assertEqual(managed_credential.read_text(encoding="utf-8").strip(), "controller-agentcom-secret")
            rendered = out.getvalue()
            self.assertIn("Pairing approved.", rendered)
            self.assertNotIn("controller-agentcom-secret", rendered)
            self.assertNotIn("controller-agentcom-secret", (install_root / ".agentcom-install.json").read_text(encoding="utf-8"))

    def test_pairing_netbird_provisioning_uses_controller_setup_key_temporarily(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            install_root = base / "install"
            state = installer.EnvironmentState(True, True, False, False, False, None, False, None)
            seen_secret_paths: list[Path] = []

            def fake_https(method: str, _base_url: str, path: str, **kwargs: object) -> dict[str, object]:
                if method == "POST":
                    if path.endswith("/netbird-consumed"):
                        return {"status": "CONSUMED"}
                    payload = kwargs["payload"]
                    self.assertIn('"netbird_setup_required": true', json.dumps(payload, sort_keys=True))
                    return {"status": "PENDING"}
                return {
                    "status": "APPROVED",
                    "provisioning": {
                        "agentcom_credential": "controller-agentcom-secret",
                        "netbird_setup_key": "controller-netbird-setup-key",
                        "netbird_setup_key_id": "netbird-key-1",
                    },
                }

            def fake_enroll(path: Path) -> str:
                seen_secret_paths.append(path)
                self.assertEqual(path.read_text(encoding="utf-8").strip(), "controller-netbird-setup-key")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                return "100.96.1.20"

            with (
                patch.object(installer, "inspect_environment", return_value=state),
                patch.object(installer, "https_json", side_effect=fake_https),
                patch.object(installer, "install_netbird_client"),
                patch.object(installer, "start_netbird_service"),
                patch.object(installer, "enroll_netbird", side_effect=fake_enroll),
                patch.object(installer.subprocess, "run", return_value=subprocess.CompletedProcess(["agentcom-peer"], 0, stdout="[PASS]", stderr="")),
            ):
                rc = installer.run(
                    argv_without_credential(base, archive, checksum, install_root)
                    + [
                        "--network",
                        "netbird",
                        "--allow-netbird-install",
                        "--pairing-url",
                        "https://controller.example:18444",
                        "--pairing-ca-sha256",
                        "a" * 64,
                        "--pairing-poll-interval",
                        "0",
                        "--approve",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(len(seen_secret_paths), 1)
            self.assertFalse(seen_secret_paths[0].exists())
            config = json.loads((install_root / "runtime" / "peer.json").read_text(encoding="utf-8"))
            self.assertEqual(config["listen_host"], "100.96.1.20")
            self.assertNotIn("controller-netbird-setup-key", json.dumps(config))

    def test_pairing_netbird_failure_reports_unused_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            install_root = base / "install"
            state = installer.EnvironmentState(True, True, False, False, False, None, False, None)
            paths: list[str] = []

            def fake_https(method: str, _base_url: str, path: str, **kwargs: object) -> dict[str, object]:
                paths.append(method + " " + path)
                if method == "POST" and path == "/v1/pairing-requests":
                    return {"status": "PENDING"}
                if method == "GET":
                    return {
                        "status": "APPROVED",
                        "provisioning": {
                            "agentcom_credential": "controller-agentcom-secret",
                            "netbird_setup_key": "controller-netbird-setup-key",
                            "netbird_setup_key_id": "netbird-key-1",
                        },
                    }
                return {"status": "UNUSED_DELETE_ATTEMPTED", "deleted": True}

            with (
                patch.object(installer, "inspect_environment", return_value=state),
                patch.object(installer, "https_json", side_effect=fake_https),
                patch.object(installer, "install_netbird_client"),
                patch.object(installer, "start_netbird_service"),
                patch.object(installer, "enroll_netbird", side_effect=ValueError("NETBIRD_ENROLLMENT_FAILED")),
            ):
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = installer.run(
                        argv_without_credential(base, archive, checksum, install_root)
                        + [
                            "--network",
                            "netbird",
                            "--allow-netbird-install",
                            "--pairing-url",
                            "https://controller.example:18444",
                            "--pairing-ca-sha256",
                            "a" * 64,
                            "--pairing-poll-interval",
                            "0",
                            "--approve",
                        ]
                    )
            self.assertEqual(rc, 1)
            self.assertTrue(any(item.endswith("/netbird-unused") for item in paths))
            self.assertFalse(install_root.exists())

    def test_uninstall_removes_only_manifest_owned_installation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive, checksum = make_archive(base)
            credential = write_secret(base / "peer.credential")
            install_root = base / "install"
            unrelated = base / "unrelated.txt"
            unrelated.write_text("keep", encoding="utf-8")
            self.assertEqual(installer.run(argv(base, archive, checksum, credential, install_root) + ["--approve"]), 0)
            self.assertEqual(installer.run(["--install-root", str(install_root), "--uninstall"]), 0)
            self.assertFalse(install_root.exists())
            self.assertTrue(unrelated.exists())

    def test_malformed_archive_aborts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "bad.tar.gz"
            archive.write_text("not an archive", encoding="utf-8")
            checksum = installer.sha256_file(archive)
            with self.assertRaisesRegex(ValueError, "valid gzip tar archive"):
                installer.verify_archive(archive, checksum)


if __name__ == "__main__":
    unittest.main()
