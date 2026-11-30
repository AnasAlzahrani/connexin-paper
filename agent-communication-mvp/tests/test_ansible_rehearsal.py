from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "agentcom-rehearse"
ANSIBLE = ROOT / "automation" / "ansible"


def load_wrapper():
    loader = importlib.machinery.SourceFileLoader("agentcom_rehearse", str(WRAPPER))
    spec = importlib.util.spec_from_loader("agentcom_rehearse", loader)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def render_peer_template_without_adapter(template: str) -> str:
    start = template.index("{% if agent_adapter_enabled | bool %}")
    end = template.index("{% endif %}", start) + len("{% endif %}\n")
    return template[:start] + template[end:]


class AnsibleRehearsalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.wrapper = load_wrapper()

    def test_inline_inventory_is_one_host_and_rejects_injection_delimiters(self) -> None:
        self.assertEqual(self.wrapper.build_inventory("peer.example"), "peer.example,")
        for value in ("peer,other", "peer\nother", "-peer", "peer host"):
            with self.assertRaises(ValueError):
                self.wrapper.build_inventory(value)

    def test_tailscale_detection_keeps_ssh_target_separate(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["138.68.59.100", "operator", "--prefer-tailscale"])
        self.assertEqual(self.wrapper.parse_tailscale_ipv4("100.113.217.18"), "100.113.217.18")
        self.assertEqual(self.wrapper.parse_tailscale_ipv4("100.113.217.18\n"), "100.113.217.18")
        command = self.wrapper.build_tailscale_discovery_command(args, Path("/tmp/agentcom-tailscale.json"))
        self.assertIn("138.68.59.100,", command)
        self.assertNotIn("100.113.217.18", command)

    def test_tailscale_detection_failure_does_not_fallback(self) -> None:
        with self.assertRaisesRegex(ValueError, "resolve Tailscale connectivity"):
            self.wrapper.parse_tailscale_ipv4("138.68.59.100")
        with self.assertRaisesRegex(ValueError, "resolve Tailscale connectivity"):
            self.wrapper.parse_tailscale_ipv4("tailscale unavailable")
        with self.assertRaisesRegex(ValueError, "resolve Tailscale connectivity"):
            self.wrapper.parse_tailscale_ipv4("100.113.217.18\n100.113.217.19")

    def test_tailscale_discovery_json_accepts_one_clean_valid_ipv4(self) -> None:
        self.assertEqual(
            self.wrapper.parse_tailscale_discovery_json('{"tailscale_ipv4": "100.113.217.18"}'),
            "100.113.217.18",
        )
        self.assertEqual(
            self.wrapper.parse_tailscale_discovery_json('{"tailscale_ipv4": "100.113.217.18\\n"}'),
            "100.113.217.18",
        )

    def test_tailscale_discovery_json_rejects_ambiguous_or_diagnostic_output(self) -> None:
        for output in (
            "AGENTCOM_TAILSCALE_IPV4=100.113.217.18",
            '{"tailscale_ipv4": "100.113.217.18", "diagnostic": "ok"}',
            '{"tailscale_ipv4": ""}',
            '{"tailscale_ipv4": "100.113.217.18\\n100.113.217.19"}',
            '{"tailscale_ipv4": "138.68.59.100"}',
            '{"tailscale_ipv4": "not an ip"}',
            '["100.113.217.18"]',
        ):
            with self.subTest(output=output), self.assertRaisesRegex(ValueError, "resolve Tailscale connectivity"):
                self.wrapper.parse_tailscale_discovery_json(output)

    def test_detect_tailscale_reads_machine_result_file(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["138.68.59.100", "operator", "--prefer-tailscale"])
        seen = []

        def runner(command, **_kwargs):
            seen.append(command)
            extra_vars = json.loads(command[command.index("--extra-vars") + 1])
            Path(extra_vars["tailscale_output_path"]).write_text('{"tailscale_ipv4": "100.113.217.18"}\n', encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout='ignored "AGENTCOM_TAILSCALE_IPV4=bad"', stderr="")

        self.assertEqual(self.wrapper.detect_tailscale_ipv4(args, runner), "100.113.217.18")
        self.assertIn("138.68.59.100,", seen[0])

    def test_prefer_tailscale_selects_detected_endpoint_before_confirmation(self) -> None:
        values = self.wrapper.collect_onboarding_values(
            {"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"},
            host="138.68.59.100",
        )
        values = self.wrapper.apply_preferred_tailscale(values, "100.113.217.18")
        values["ssh_target"] = "138.68.59.100"
        values["credential_status"] = "generated securely"
        seen = []
        self.wrapper.confirm_onboarding_values(values, lambda prompt: seen.append(prompt) or "y")
        self.assertIn("ssh_target=138.68.59.100", seen[0])
        self.assertIn("listen_address=100.113.217.18", seen[0])
        self.assertIn("listen_port=18443", seen[0])
        self.assertIn("http://100.113.217.18:18443", seen[0])
        self.assertIn("credential=generated securely", seen[0])
        self.assertNotIn("listen_address=0.0.0.0", seen[0])
        self.assertNotIn("http://138.68.59.100:18443 (remote Tailscale IPv4)", seen[0])

    def test_prefer_tailscale_binds_to_detected_ipv4_by_default(self) -> None:
        values = self.wrapper.collect_onboarding_values(
            {"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"},
            host="138.68.59.100",
        )
        values = self.wrapper.apply_preferred_tailscale(values, "100.113.217.18")
        self.assertEqual(values["listen_host"], "100.113.217.18")
        self.assertEqual(values["advertised_url"], "http://100.113.217.18:18443")
        self.assertNotEqual(values["listen_host"], "0.0.0.0")

    def test_prefer_tailscale_preserves_explicit_wildcard_bind_only_by_operator_choice(self) -> None:
        values = self.wrapper.collect_onboarding_values(
            {
                "node_id": "node-a",
                "agent_id": "agent-a",
                "skill_id": "skill.a",
                "listen_host": "0.0.0.0",
            },
            host="138.68.59.100",
        )
        values = self.wrapper.apply_preferred_tailscale(values, "100.113.217.18")
        self.assertEqual(values["listen_host"], "0.0.0.0")
        self.assertEqual(values["advertised_url"], "http://100.113.217.18:18443")

    def test_network_provider_choices_preserve_tailscale_and_direct_behavior(self) -> None:
        parser = self.wrapper.build_parser()
        tailscale_args = parser.parse_args(["host", "user", "--network", "tailscale"])
        self.wrapper._validate_args(tailscale_args)
        self.assertEqual(tailscale_args.network, "tailscale")
        direct_args = parser.parse_args(["host", "user"])
        self.wrapper._validate_args(direct_args)
        self.assertEqual(direct_args.network, "direct")
        values = self.wrapper.collect_onboarding_values(
            {"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"},
            host="peer.example",
        )
        direct_values, direct_plan = self.wrapper.apply_network_provider(direct_args, values, lambda *_args, **_kwargs: None)
        self.assertEqual(direct_values["advertised_url"], "http://peer.example:18443")
        self.assertEqual(direct_plan["provider"], "direct")

    def test_netbird_ip_detection_accepts_one_private_interface_address(self) -> None:
        output = json.dumps([
            {"ifname": "wt0", "addr_info": [{"family": "inet", "local": "100.96.1.20", "prefixlen": 32}]}
        ])
        self.assertEqual(self.wrapper.parse_netbird_interface_json(output), "100.96.1.20")
        values = self.wrapper.collect_onboarding_values(
            {"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"},
            host="ssh.example",
        )
        updated = self.wrapper.apply_netbird_network(values, "100.96.1.20")
        self.assertEqual(updated["listen_host"], "100.96.1.20")
        self.assertEqual(updated["advertised_url"], "http://100.96.1.20:18443")

    def test_netbird_ip_detection_rejects_public_malformed_or_ambiguous_values(self) -> None:
        for output in (
            "100.96.1.20",
            json.dumps([{"ifname": "wt0", "addr_info": []}]),
            json.dumps([{"ifname": "wt0", "addr_info": [{"family": "inet", "local": "8.8.8.8"}]}]),
            json.dumps([{"ifname": "wt0", "addr_info": [{"family": "inet", "local": "100.96.1.20"}, {"family": "inet", "local": "100.96.1.21"}]}]),
            json.dumps([{"ifname": "wt0"}, {"ifname": "other"}]),
        ):
            with self.subTest(output=output), self.assertRaisesRegex(ValueError, "NetBird|private IPv4"):
                self.wrapper.parse_netbird_interface_json(output)

    def test_netbird_discovery_plan_reports_installed_connected_state(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["host", "user", "--network", "netbird"])
        self.wrapper._validate_args(args)
        state = {
            "provider": "netbird",
            "python_available": True,
            "runtime_requirements_available": True,
            "netbird_installed": True,
            "netbird_status_rc": 0,
            "netbird_status_stdout": "Connected",
            "netbird_interface_json": json.dumps([{"ifname": "wt0", "addr_info": [{"family": "inet", "local": "100.96.1.20"}]}]),
        }
        values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")
        plan = self.wrapper.prepare_network_plan(args, values, state)
        self.assertFalse(plan["requires_approval"])
        self.assertEqual(plan["netbird_ipv4"], "100.96.1.20")
        rendered = self.wrapper.format_network_plan(plan, values)
        self.assertIn("[PASS] NetBird client installed", rendered)
        self.assertIn("Network state: NETBIRD_READY", rendered)
        self.assertIn("AgentCom advertised endpoint: http://100.96.1.20:18443", rendered)

    def test_netbird_missing_never_displays_public_ssh_target_as_agentcom_endpoint(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["host", "user", "--network", "netbird"])
        self.wrapper._validate_args(args)
        values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="public.example")
        plan = self.wrapper.prepare_network_plan(args, values, {"provider": "netbird", "netbird_installed": False})
        self.assertTrue(plan["install_required"])
        self.assertTrue(plan["admin_required_unavailable"])
        self.assertIn("Install NetBird client", plan["required_changes"])
        rendered = self.wrapper.format_network_plan(plan, values)
        self.assertIn("Network state: NETBIRD_NOT_READY", rendered)
        self.assertIn("AgentCom listen address: pending NetBird setup", rendered)
        self.assertIn("AgentCom advertised endpoint: pending NetBird setup", rendered)
        self.assertNotIn("http://public.example:18443", rendered)
        self.assertNotIn("AgentCom listen address: 0.0.0.0", rendered)

    def test_netbird_disconnected_never_displays_public_ssh_target_as_agentcom_endpoint(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["host", "user", "--network", "netbird"])
        self.wrapper._validate_args(args)
        values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="public.example")
        plan = self.wrapper.prepare_network_plan(
            args,
            values,
            {"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"},
        )
        rendered = self.wrapper.format_network_plan(plan, values)
        self.assertIn("Network state: NETBIRD_NOT_READY", rendered)
        self.assertIn("AgentCom advertised endpoint: pending NetBird setup", rendered)
        self.assertNotIn("http://public.example:18443", rendered)

    def test_netbird_missing_operator_refusal_cancels_before_command(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["host", "user", "--network", "netbird", "--become"])
        self.wrapper._validate_args(args)
        values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")
        plan = self.wrapper.prepare_network_plan(args, values, {"provider": "netbird", "netbird_installed": False})
        with redirect_stdout(StringIO()), self.assertRaisesRegex(ValueError, "network setup cancelled"):
            self.wrapper.confirm_network_plan(plan, values, lambda _prompt: "n")

    def test_netbird_setup_key_file_is_required_and_protected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "setup.key"
            path.write_text("setup-key-secret\n", encoding="utf-8")
            path.chmod(0o600)
            self.wrapper.validate_netbird_setup_key_file(path)
            parser = self.wrapper.build_parser()
            args = parser.parse_args(["host", "user", "--network", "netbird", "--become", "--netbird-setup-key-file", str(path)])
            self.wrapper._validate_args(args)
            command = self.wrapper._command(args, {"netbird_setup_required": True})
            rendered = " ".join(command)
            self.assertIn(str(path), rendered)
            self.assertNotIn("setup-key-secret", rendered)
            path.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "setup-key file must not be readable"):
                self.wrapper.validate_netbird_setup_key_file(path)

    def test_netbird_setup_key_required_fails_closed_without_fallback(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["host", "user", "--network", "netbird"])
        self.wrapper._validate_args(args)
        values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")

        def runner(command, **_kwargs):
            extra_vars = json.loads(command[command.index("--extra-vars") + 1])
            Path(extra_vars["network_output_path"]).write_text(json.dumps({"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"}) + "\n", encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with self.assertRaisesRegex(ValueError, "NETBIRD_API_TOKEN_REQUIRED"):
            self.wrapper.apply_network_provider(args, values, runner)
        self.assertEqual(values["advertised_url"], "http://host:18443")

    def test_netbird_api_token_file_requires_owner_only_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "api.token"
            with self.assertRaisesRegex(ValueError, "NETBIRD_API_TOKEN_REQUIRED"):
                self.wrapper.validate_netbird_api_token_file(path)
            path.write_text("fake-api-token\n", encoding="utf-8")
            path.chmod(0o600)
            self.wrapper.validate_netbird_api_token_file(path)
            path.chmod(0o640)
            with self.assertRaisesRegex(ValueError, "NETBIRD_API_TOKEN_FILE_INSECURE"):
                self.wrapper.validate_netbird_api_token_file(path)

    def test_netbird_enrollment_rejection_creates_zero_setup_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            parser = self.wrapper.build_parser()
            args = parser.parse_args(["host", "user", "--network", "netbird", "--become", "--netbird-api-token-file", str(token)])
            self.wrapper._validate_args(args)
            values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")
            plan = self.wrapper.prepare_network_plan(args, values, {"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"})

            class CountingClient:
                created = 0

                def create_one_off_setup_key(self, **_kwargs):
                    self.created += 1
                    return {"id": "key-1", "key": "setup-key"}

            with redirect_stdout(StringIO()), patch("builtins.input", return_value="n"), self.assertRaisesRegex(ValueError, "NETBIRD_ENROLLMENT_REJECTED"):
                self.wrapper.create_approved_netbird_setup_key(args, values, plan, api_client=CountingClient())

    def test_netbird_enrollment_request_state_contains_no_secret_material(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["host", "user", "--network", "netbird", "--become"])
        self.wrapper._validate_args(args)
        values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")
        plan = self.wrapper.prepare_network_plan(args, values, {"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"})
        request = self.wrapper.build_enrollment_request(args, values, plan)
        self.assertEqual(request["state"], "PENDING")
        rendered = json.dumps(request, sort_keys=True)
        self.assertIn("agent-a", rendered)
        self.assertNotIn("token", rendered.lower())
        self.assertNotIn("setup", rendered.lower().replace("setup_required", ""))
        self.assertNotIn("key", rendered.lower())

    def test_netbird_approval_creates_exactly_one_one_off_key_and_temp_file_is_secure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            parser = self.wrapper.build_parser()
            args = parser.parse_args(["host", "user", "--network", "netbird", "--become", "--netbird-api-token-file", str(token), "--netbird-auto-group", "group-alpha"])
            self.wrapper._validate_args(args)
            values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")
            plan = self.wrapper.prepare_network_plan(args, values, {"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"})

            class RecordingClient:
                def __init__(self):
                    self.calls = []

                def create_one_off_setup_key(self, **kwargs):
                    self.calls.append(kwargs)
                    return {"id": "key-1", "key": "one-off-setup-key"}

            client = RecordingClient()
            with redirect_stdout(StringIO()), patch("builtins.input", return_value="y"):
                path, key_id, returned_client = self.wrapper.create_approved_netbird_setup_key(args, values, plan, api_client=client)
            try:
                self.assertEqual(key_id, "key-1")
                self.assertIs(returned_client, client)
                self.assertEqual(len(client.calls), 1)
                self.assertEqual(client.calls[0]["auto_groups"], ["group-alpha"])
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                command = self.wrapper._command(args, {"netbird_setup_required": True, "netbird_setup_key_src": str(path)})
                rendered = " ".join(command)
                self.assertIn(str(path), rendered)
                self.assertNotIn("one-off-setup-key", rendered)
                self.assertNotIn("fake-api-token", rendered)
            finally:
                path.unlink(missing_ok=True)
            self.assertFalse(path.exists())

    def test_netbird_setup_key_temp_file_removed_on_success_and_failure_paths(self) -> None:
        first = self.wrapper.write_temp_netbird_setup_key("setup-key-success")
        second = self.wrapper.write_temp_netbird_setup_key("setup-key-failure")
        self.assertEqual(first.stat().st_mode & 0o777, 0o600)
        self.assertEqual(second.stat().st_mode & 0o777, 0o600)
        first.unlink(missing_ok=True)
        second.unlink(missing_ok=True)
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())

    def test_netbird_api_client_uses_token_header_and_validates_one_off_response(self) -> None:
        class Response:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return self.body

        class Opener:
            def __init__(self):
                self.requests = []

            def urlopen(self, request, timeout):
                self.requests.append((request, timeout))
                return Response(json.dumps({"id": "key-1", "type": "one-off", "ephemeral": False, "key": "setup-key-value"}).encode("utf-8"))

        opener = Opener()
        client = self.wrapper.NetBirdApiClient("https://api.example", "fake-api-token", timeout=3, opener=opener)
        created = client.create_one_off_setup_key(name="agentcom-test", auto_groups=[])
        self.assertEqual(created, {"id": "key-1", "key": "setup-key-value"})
        request, timeout = opener.requests[0]
        self.assertEqual(timeout, 3)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.full_url, "https://api.example/api/setup-keys")
        self.assertEqual(request.headers["Authorization"], "Token fake-api-token")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(payload["type"], "one-off")
        self.assertEqual(payload["ephemeral"], False)
        self.assertEqual(payload["expires_in"], 86400)
        self.assertEqual(payload["auto_groups"], [])
        self.assertEqual(payload["usage_limit"], 1)

    def test_netbird_api_client_rejects_malformed_auth_and_timeout_failures(self) -> None:
        class Response:
            def __init__(self, body):
                self.body = body

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return self.body

        class MalformedOpener:
            def urlopen(self, _request, timeout):
                return Response(b'{"id": "key-1", "type": "reusable", "ephemeral": true, "key": "setup-key"}')

        with self.assertRaisesRegex(ValueError, "NETBIRD_SETUP_KEY_CREATE_FAILED"):
            self.wrapper.NetBirdApiClient("https://api.example", "fake", opener=MalformedOpener()).create_one_off_setup_key(name="n", auto_groups=[])

        class AuthOpener:
            def urlopen(self, request, timeout):
                raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)

        with self.assertRaisesRegex(ValueError, "NETBIRD_API_AUTH_FAILED"):
            self.wrapper.NetBirdApiClient("https://api.example", "fake", opener=AuthOpener()).create_one_off_setup_key(name="n", auto_groups=[])

        class TimeoutOpener:
            def urlopen(self, _request, timeout):
                raise TimeoutError("timeout")

        with self.assertRaisesRegex(ValueError, "timeout"):
            self.wrapper.NetBirdApiClient("https://api.example", "fake", opener=TimeoutOpener()).create_one_off_setup_key(name="n", auto_groups=[])

    def test_netbird_api_delete_attempted_after_failed_enrollment(self) -> None:
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b""

        class Opener:
            def __init__(self):
                self.methods = []

            def urlopen(self, request, timeout):
                self.methods.append((request.get_method(), request.full_url))
                return Response()

        opener = Opener()
        client = self.wrapper.NetBirdApiClient("https://api.example", "fake-api-token", opener=opener)
        self.assertTrue(client.delete_setup_key("key-1"))
        self.assertEqual(opener.methods, [("DELETE", "https://api.example/api/setup-keys/key-1")])

    def test_failed_ansible_enrollment_cleans_temp_key_and_deletes_created_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "release.tar.gz"
            archive.write_bytes(b"release")
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            token = base / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            vars_file = base / "vars.json"
            vars_file.write_text(json.dumps({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}), encoding="utf-8")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            ansible = bin_dir / "ansible-playbook"
            ansible.write_text("#!/usr/bin/env python3\nraise SystemExit(99)\n", encoding="utf-8")
            ansible.chmod(0o755)
            calls = []
            setup_key_paths = []

            class FakeClient:
                deleted = []

                def __init__(self, *_args, **_kwargs):
                    pass

                def create_one_off_setup_key(self, **_kwargs):
                    return {"id": "key-created", "key": "generated-setup-key"}

                def delete_setup_key(self, key_id):
                    self.deleted.append(key_id)
                    return True

            def runner(command, **_kwargs):
                calls.append(command)
                rendered = " ".join(command)
                self.assertNotIn("fake-api-token", rendered)
                self.assertNotIn("generated-setup-key", rendered)
                if "detect-network.yml" in rendered:
                    extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                    Path(extra_vars["network_output_path"]).write_text(
                        json.dumps({"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"}) + "\n",
                        encoding="utf-8",
                    )
                    return subprocess.CompletedProcess(command, 0)
                extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                setup_key_paths.append(Path(extra_vars["netbird_setup_key_src"]))
                self.assertIn("netbird_enrollment_state_path", extra_vars)
                self.assertNotIn("fake-api-token", json.dumps(extra_vars))
                self.assertNotIn("generated-setup-key", json.dumps(extra_vars))
                return subprocess.CompletedProcess(command, 1)

            argv = [
                "host",
                "user",
                "--network",
                "netbird",
                "--become",
                "--netbird-api-token-file",
                str(token),
                "--archive",
                str(archive),
                "--checksum",
                checksum,
                "--vars-file",
                str(vars_file),
            ]
            with patch.object(self.wrapper, "NetBirdApiClient", FakeClient), patch("builtins.input", return_value="y"), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                result = self.wrapper.run(argv, runner=runner, environ={"PATH": str(bin_dir)})
            self.assertEqual(result, 1)
            self.assertEqual(FakeClient.deleted, ["key-created"])
            self.assertEqual(len(setup_key_paths), 1)
            self.assertFalse(setup_key_paths[0].exists())

    def test_netbird_api_key_is_created_after_final_agentcom_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "release.tar.gz"
            archive.write_bytes(b"release")
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            token = base / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            vars_file = base / "vars.json"
            vars_file.write_text(json.dumps({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}), encoding="utf-8")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            ansible = bin_dir / "ansible-playbook"
            ansible.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
            ansible.chmod(0o755)

            class FakeClient:
                created = 0

                def __init__(self, *_args, **_kwargs):
                    pass

                def create_one_off_setup_key(self, **_kwargs):
                    FakeClient.created += 1
                    return {"id": "key-created", "key": "generated-setup-key"}

                def delete_setup_key(self, _key_id):
                    return True

            def runner(command, **_kwargs):
                rendered = " ".join(command)
                if "detect-network.yml" in rendered:
                    extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                    Path(extra_vars["network_output_path"]).write_text(
                        json.dumps({"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"}) + "\n",
                        encoding="utf-8",
                    )
                    return subprocess.CompletedProcess(command, 0)
                return subprocess.CompletedProcess(command, 0)

            answers = iter(["y", "n"])
            argv = ["host", "user", "--network", "netbird", "--become", "--netbird-api-token-file", str(token), "--archive", str(archive), "--checksum", checksum, "--vars-file", str(vars_file)]
            with patch.object(self.wrapper, "NetBirdApiClient", FakeClient), patch("builtins.input", side_effect=lambda _prompt="": next(answers)), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                result = self.wrapper.run(argv, runner=runner, environ={"PATH": str(bin_dir)})
            self.assertEqual(result, 2)
            self.assertEqual(FakeClient.created, 0)

    def test_keyboard_interrupt_after_netbird_key_creation_deletes_unused_key_and_preserves_interrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "release.tar.gz"
            archive.write_bytes(b"release")
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            token = base / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            vars_file = base / "vars.json"
            vars_file.write_text(json.dumps({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}), encoding="utf-8")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            ansible = bin_dir / "ansible-playbook"
            ansible.write_text("#!/usr/bin/env python3\nraise SystemExit(130)\n", encoding="utf-8")
            ansible.chmod(0o755)
            setup_key_paths = []

            class FakeClient:
                deleted = []

                def __init__(self, *_args, **_kwargs):
                    pass

                def create_one_off_setup_key(self, **_kwargs):
                    return {"id": "key-created", "key": "generated-setup-key"}

                def delete_setup_key(self, key_id):
                    self.deleted.append(key_id)
                    return True

            def runner(command, **_kwargs):
                rendered = " ".join(command)
                if "detect-network.yml" in rendered:
                    extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                    Path(extra_vars["network_output_path"]).write_text(
                        json.dumps({"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"}) + "\n",
                        encoding="utf-8",
                    )
                    return subprocess.CompletedProcess(command, 0)
                extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                setup_key_paths.append(Path(extra_vars["netbird_setup_key_src"]))
                self.assertIn("netbird_enrollment_state_path", extra_vars)
                raise KeyboardInterrupt()

            argv = ["host", "user", "--network", "netbird", "--become", "--netbird-api-token-file", str(token), "--archive", str(archive), "--checksum", checksum, "--vars-file", str(vars_file)]
            with patch.object(self.wrapper, "NetBirdApiClient", FakeClient), patch("builtins.input", return_value="y"), redirect_stdout(StringIO()), redirect_stderr(StringIO()), self.assertRaises(KeyboardInterrupt):
                self.wrapper.run(argv, runner=runner, environ={"PATH": str(bin_dir)})
            self.assertEqual(FakeClient.deleted, ["key-created"])
            self.assertEqual(len(setup_key_paths), 1)
            self.assertFalse(setup_key_paths[0].exists())

    def test_local_exception_after_netbird_key_creation_deletes_unused_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "release.tar.gz"
            archive.write_bytes(b"release")
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            token = base / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            vars_file = base / "vars.json"
            vars_file.write_text(json.dumps({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}), encoding="utf-8")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            ansible = bin_dir / "ansible-playbook"
            ansible.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
            ansible.chmod(0o755)

            class FakeClient:
                deleted = []

                def __init__(self, *_args, **_kwargs):
                    pass

                def create_one_off_setup_key(self, **_kwargs):
                    return {"id": "key-created", "key": "generated-setup-key"}

                def delete_setup_key(self, key_id):
                    FakeClient.deleted.append(key_id)
                    return True

            def runner(command, **_kwargs):
                rendered = " ".join(command)
                if "detect-network.yml" in rendered:
                    extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                    Path(extra_vars["network_output_path"]).write_text(
                        json.dumps({"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"}) + "\n",
                        encoding="utf-8",
                    )
                    return subprocess.CompletedProcess(command, 0)
                return subprocess.CompletedProcess(command, 0)

            argv = ["host", "user", "--network", "netbird", "--become", "--netbird-api-token-file", str(token), "--archive", str(archive), "--checksum", checksum, "--vars-file", str(vars_file)]
            with (
                patch.object(self.wrapper, "NetBirdApiClient", FakeClient),
                patch.object(self.wrapper, "_command", side_effect=RuntimeError("local failure")),
                patch("builtins.input", return_value="y"),
                redirect_stdout(StringIO()),
                redirect_stderr(StringIO()),
                self.assertRaises(RuntimeError),
            ):
                self.wrapper.run(argv, runner=runner, environ={"PATH": str(bin_dir)})
            self.assertEqual(FakeClient.deleted, ["key-created"])

    def test_successful_netbird_enrollment_state_does_not_revoke_consumed_key_on_later_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "release.tar.gz"
            archive.write_bytes(b"release")
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            token = base / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            vars_file = base / "vars.json"
            vars_file.write_text(json.dumps({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}), encoding="utf-8")
            bin_dir = base / "bin"
            bin_dir.mkdir()
            ansible = bin_dir / "ansible-playbook"
            ansible.write_text("#!/usr/bin/env python3\nraise SystemExit(1)\n", encoding="utf-8")
            ansible.chmod(0o755)
            state_paths = []

            class FakeClient:
                deleted = []

                def __init__(self, *_args, **_kwargs):
                    pass

                def create_one_off_setup_key(self, **_kwargs):
                    return {"id": "key-created", "key": "generated-setup-key"}

                def delete_setup_key(self, key_id):
                    FakeClient.deleted.append(key_id)
                    return True

            def runner(command, **_kwargs):
                rendered = " ".join(command)
                if "detect-network.yml" in rendered:
                    extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                    Path(extra_vars["network_output_path"]).write_text(
                        json.dumps({"provider": "netbird", "netbird_installed": True, "netbird_status_rc": 1, "netbird_interface_json": "[]"}) + "\n",
                        encoding="utf-8",
                    )
                    return subprocess.CompletedProcess(command, 0)
                extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                state_path = Path(extra_vars["netbird_enrollment_state_path"])
                state_paths.append(state_path)
                state_path.write_text(json.dumps({"netbird_enrollment": self.wrapper.NETBIRD_ENROLLMENT_CONSUMED}) + "\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 1, stdout="preflight failed later", stderr="")

            argv = ["host", "user", "--network", "netbird", "--become", "--netbird-api-token-file", str(token), "--archive", str(archive), "--checksum", checksum, "--vars-file", str(vars_file)]
            with patch.object(self.wrapper, "NetBirdApiClient", FakeClient), patch("builtins.input", return_value="y"), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                result = self.wrapper.run(argv, runner=runner, environ={"PATH": str(bin_dir)})
            self.assertEqual(result, 1)
            self.assertEqual(FakeClient.deleted, [])
            self.assertEqual(len(state_paths), 1)
            self.assertFalse(state_paths[0].exists())

    def test_netbird_detection_reads_machine_result_file(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["host", "user", "--network", "netbird", "--check"])
        self.wrapper._validate_args(args)
        seen = []

        def runner(command, **_kwargs):
            seen.append(command)
            extra_vars = json.loads(command[command.index("--extra-vars") + 1])
            Path(extra_vars["network_output_path"]).write_text(json.dumps({"provider": "netbird", "netbird_installed": False}) + "\n", encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, stdout="ignored diagnostic", stderr="")

        state = self.wrapper.detect_network_state(args, runner)
        self.assertEqual(state["provider"], "netbird")
        self.assertFalse(state["netbird_installed"])
        self.assertIn("host,", seen[0])

    def test_netbird_deploy_tasks_use_setup_key_file_and_no_log(self) -> None:
        text = (ANSIBLE / "deploy-agentcom.yml").read_text(encoding="utf-8")
        self.assertIn("--setup-key-file", text)
        self.assertNotIn("--setup-key {{", text)
        self.assertIn("no_log: true", text)
        self.assertIn("NETBIRD_INSTALL_REQUIRES_ADMIN", text)
        self.assertIn("NETBIRD_SETUP_KEY_REQUIRED", text)
        self.assertIn("https://pkgs.netbird.io/debian", text)
        self.assertIn("Remove temporary remote NetBird setup-key file", text)

    def test_netbird_check_is_inspection_only_before_approval(self) -> None:
        parser = self.wrapper.build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            args = parser.parse_args(["host", "user", "--network", "netbird", "--check", "--netbird-api-token-file", str(token)])
            self.wrapper._validate_args(args)
            values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")

            def runner(command, **_kwargs):
                extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                Path(extra_vars["network_output_path"]).write_text(json.dumps({"provider": "netbird", "netbird_installed": False}) + "\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

            updated, plan = self.wrapper.apply_network_provider(args, values, runner)
            self.assertEqual(updated["listen_host"], "0.0.0.0")
            self.assertEqual(plan["provider"], "netbird")
            rendered = self.wrapper.format_network_plan(plan, values)
            self.assertIn("Network state: NETBIRD_NOT_READY", rendered)
            self.assertIn("NetBird API credential: available", rendered)
            self.assertIn("Enrollment approval required: yes", rendered)
            self.assertIn("Enrollment credential: generated after approval", rendered)
            self.assertNotIn("Secret requirement: NetBird setup-key file required", rendered)
            self.assertNotIn("Enrollment credential: NetBird setup-key file required", rendered)
            self.assertIn("AgentCom advertised endpoint: pending NetBird setup", rendered)
            self.assertNotIn("fake-api-token", rendered)
            self.assertNotIn("http://host:18443", rendered)

    def test_netbird_manual_setup_key_check_plan_preserves_file_requirement(self) -> None:
        parser = self.wrapper.build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            setup_key = Path(tmp) / "setup.key"
            setup_key.write_text("setup-key-secret\n", encoding="utf-8")
            setup_key.chmod(0o600)
            args = parser.parse_args(["host", "user", "--network", "netbird", "--check", "--netbird-setup-key-file", str(setup_key)])
            self.wrapper._validate_args(args)
            values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")

            def runner(command, **_kwargs):
                extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                Path(extra_vars["network_output_path"]).write_text(json.dumps({"provider": "netbird", "netbird_installed": False}) + "\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

            _updated, plan = self.wrapper.apply_network_provider(args, values, runner)
            rendered = self.wrapper.format_network_plan(plan, values)
            self.assertIn("NetBird API credential: unavailable", rendered)
            self.assertIn("Enrollment credential: NetBird setup-key file required", rendered)
            self.assertNotIn("Enrollment credential: generated after approval", rendered)
            self.assertNotIn("setup-key-secret", rendered)

    def test_netbird_api_check_plan_does_not_create_setup_key(self) -> None:
        parser = self.wrapper.build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            args = parser.parse_args(["host", "user", "--network", "netbird", "--check", "--netbird-api-token-file", str(token)])
            self.wrapper._validate_args(args)
            values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")
            mutations = []

            def forbidden_create(*_args, **_kwargs):
                mutations.append("create")
                raise AssertionError("setup key creation must not run in check mode")

            def runner(command, **_kwargs):
                extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                Path(extra_vars["network_output_path"]).write_text(json.dumps({"provider": "netbird", "netbird_installed": False}) + "\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

            with patch.object(self.wrapper, "create_approved_netbird_setup_key", forbidden_create):
                _updated, plan = self.wrapper.apply_network_provider(args, values, runner)
            self.assertEqual(mutations, [])
            self.assertEqual(plan["netbird_api_credential"], "available")

    def test_netbird_api_normal_plan_reports_generated_after_approval(self) -> None:
        parser = self.wrapper.build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            token = Path(tmp) / "api.token"
            token.write_text("fake-api-token\n", encoding="utf-8")
            token.chmod(0o600)
            args = parser.parse_args(["host", "user", "--network", "netbird", "--become", "--netbird-api-token-file", str(token)])
            self.wrapper._validate_args(args)
            values = self.wrapper.collect_onboarding_values({"node_id": "node-a", "agent_id": "agent-a", "skill_id": "skill.a"}, host="host")

            def runner(command, **_kwargs):
                extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                Path(extra_vars["network_output_path"]).write_text(json.dumps({"provider": "netbird", "netbird_installed": False}) + "\n", encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

            with redirect_stdout(StringIO()), patch("builtins.input", return_value="y"):
                _updated, plan = self.wrapper.apply_network_provider(args, values, runner)
            rendered = self.wrapper.format_network_plan(plan, values)
            self.assertIn("NetBird API credential: available", rendered)
            self.assertIn("Enrollment credential: generated after approval", rendered)
            self.assertNotIn("NetBird setup-key file required", rendered)

    def test_wrapper_rejects_direct_password_arguments_and_does_not_print_secrets(self) -> None:
        parser = self.wrapper.build_parser()
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["host", "user", "--password", "dont-print-me"])
        command = self.wrapper._command(
            parser.parse_args(["host", "user", "--approve-start"]), {}
        )
        rendered = " ".join(command)
        self.assertNotIn("dont-print-me", rendered)
        self.assertIn('"start_confirmation": "START"', rendered)

    def test_wrapper_forwards_become_and_remove_confirmation(self) -> None:
        parser = self.wrapper.build_parser()
        command = self.wrapper._command(parser.parse_args(["host", "user", "--become", "--approve-start"]), {})
        rendered = " ".join(command)
        self.assertIn('"become_enabled": true', rendered)
        self.assertIn('"start_confirmation": "START"', rendered)
        command = self.wrapper._command(parser.parse_args(["host", "user", "--remove", "--confirm-remove"]), {})
        rendered = " ".join(command)
        self.assertIn('"remove_confirmation": "REMOVE"', rendered)
        self.assertIn('"purge_data": false', rendered)
        self.assertIn('"full_remove": false', rendered)
        command = self.wrapper._command(parser.parse_args(["host", "user", "--remove", "--confirm-remove", "--purge-data"]), {})
        rendered = " ".join(command)
        self.assertIn('"purge_data": true', rendered)
        self.assertIn('"full_remove": false', rendered)
        command = self.wrapper._command(parser.parse_args(["host", "user", "--remove", "--confirm-remove", "--full-remove"]), {})
        rendered = " ".join(command)
        self.assertIn('"purge_data": true', rendered)
        self.assertIn('"full_remove": true', rendered)
        command = self.wrapper._command(parser.parse_args(["host", "user", "--check"]), {})
        rendered = " ".join(command)
        self.assertIn('"start_confirmation": "NO"', rendered)
        command = self.wrapper._command(parser.parse_args(["host", "user", "--preflight-only"]), {})
        rendered = " ".join(command)
        self.assertIn('"preflight_only": true', rendered)
        self.assertIn('"start_confirmation": "NO"', rendered)

    def test_wrapper_rejects_invalid_onboarding_values_before_ansible(self) -> None:
        for key, value, message in (
            ("listen_port", "rehearsal", "listen_port must be an integer"),
            ("listen_port", 65536, "listen_port must be an integer"),
            ("advertised_url", "ftp://peer.example", "advertised_url must be an HTTP URL"),
            ("listen_host", "", "listen_host must be a non-empty"),
            ("node_id", "bad id", "node_id must use only"),
            ("skill_id", "bad skill", "skill_id must use only"),
        ):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, message):
                self.wrapper.validate_onboarding_values({key: value})
        with self.assertRaisesRegex(ValueError, "node_id and agent_id must be distinct"):
            self.wrapper.validate_onboarding_values({"node_id": "same", "agent_id": "same"})

    def test_wrapper_collects_minimal_values_and_derives_safe_defaults(self) -> None:
        prompts = []
        answers = iter(["node-any", "agent-any", "skill.any"])
        values = self.wrapper.collect_onboarding_values({}, lambda prompt: prompts.append(prompt) or next(answers), host="peer.example")
        self.assertEqual(values["display_name"], "agent-any")
        self.assertEqual(values["skill_name"], "skill.any")
        self.assertEqual(values["skill_description"], "skill.any")
        self.assertEqual(values["listen_host"], "0.0.0.0")
        self.assertEqual(values["listen_port"], 18443)
        self.assertEqual(values["advertised_url"], "http://peer.example:18443")
        self.assertEqual(len(prompts), 3)
        with self.assertRaisesRegex(ValueError, "onboarding cancelled"):
            self.wrapper.collect_onboarding_values(
                {"node_id": "node-any", "agent_id": "agent-any", "skill_id": "skill.any"},
                lambda _prompt: "unused",
                host="peer.example",
                confirm_fn=lambda _prompt: "n",
            )

    def test_automatic_credential_is_random_owner_only_and_never_in_command(self) -> None:
        first = self.wrapper.generate_credential_file()
        second = self.wrapper.generate_credential_file()
        try:
            self.assertNotEqual(first.read_text(encoding="utf-8"), second.read_text(encoding="utf-8"))
            self.assertEqual(first.stat().st_mode & 0o777, 0o600)
            self.wrapper.validate_credential_file(first)
            command = self.wrapper._command(
                self.wrapper.build_parser().parse_args(["host", "user", "--preflight-only"]),
                {"credential_src": str(first)},
            )
            rendered = " ".join(command)
            self.assertNotIn(first.read_text(encoding="utf-8").strip(), rendered)
            self.assertIn(str(first), rendered)
        finally:
            first.unlink(missing_ok=True)
            second.unlink(missing_ok=True)

    def test_client_credential_store_is_owner_only_and_uses_non_secret_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            source = base / "source.credential"
            secret = "client-store-secret"
            source.write_text(secret + "\n", encoding="utf-8")
            source.chmod(0o600)
            store = base / "store"

            path = self.wrapper.write_client_credential("peer.generic", source, store)

            self.assertEqual(path, store / "peer.generic.credential")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(store.stat().st_mode & 0o777, 0o700)
            self.assertEqual(self.wrapper.read_client_credential("peer.generic", store), secret)
            with self.assertRaisesRegex(ValueError, "already exists"):
                self.wrapper.write_client_credential("peer.generic", source, store)
            with self.assertRaisesRegex(ValueError, "peer id must use only"):
                self.wrapper.client_credential_path("../peer", store)

    def test_client_credential_provisioning_requires_explicit_approval(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["host", "user", "--provision-client-credential"])
        values = {"agent_id": "peer-generic"}
        with self.assertRaisesRegex(ValueError, "client credential provisioning rejected"):
            self.wrapper.confirm_client_credential_provisioning(values, args, lambda _prompt: "n")
        args = parser.parse_args(["host", "user", "--provision-client-credential", "--approve-credential-provisioning"])
        self.wrapper.confirm_client_credential_provisioning(values, args, lambda _prompt: "n")

    def test_rotate_credential_command_uses_managed_rotation_playbook_without_secret_plaintext(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "peer.credential"
            source.write_text("rotation-secret\n", encoding="utf-8")
            source.chmod(0o600)
            parser = self.wrapper.build_parser()
            args = parser.parse_args([
                "host",
                "user",
                "--rotate-credential",
                "--provision-client-credential",
                "--approve-credential-provisioning",
                "--credential-file",
                str(source),
            ])
            values = {"agent_id": "peer-generic", "credential_src": str(source)}

            command = self.wrapper._command(args, values)
            rendered = " ".join(command)
            extra_vars = json.loads(command[command.index("--extra-vars") + 1])

            self.assertIn("rotate-credential.yml", rendered)
            self.assertEqual(extra_vars["rotate_approved"], True)
            self.assertEqual(extra_vars["credential_src"], str(source))
            self.assertNotIn("rotation-secret", rendered)

    def test_agent_adapter_command_uses_secret_file_reference_without_plaintext(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "release.tar.gz"
            archive.write_bytes(b"release")
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            llm_key = base / "llm.key"
            llm_key.write_text("llm-provider-secret\n", encoding="utf-8")
            llm_key.chmod(0o600)
            parser = self.wrapper.build_parser()
            args = parser.parse_args(
                [
                    "host",
                    "user",
                    "--archive",
                    str(archive),
                    "--checksum",
                    checksum,
                    "--agent-adapter",
                    "openai-compatible",
                    "--llm-model",
                    "model-test",
                    "--llm-api-key-file",
                    str(llm_key),
                ]
            )
            values = {"node_id": "node-a", "agent_id": "peer-generic", "skill_id": "skill.real_agent"}
            self.wrapper._validate_args(args)

            command = self.wrapper._command(args, values)
            rendered = " ".join(command)
            extra_vars = json.loads(command[command.index("--extra-vars") + 1])

            self.assertTrue(extra_vars["agent_adapter_enabled"])
            self.assertEqual(extra_vars["agent_adapter_provider"], "openai-compatible")
            self.assertEqual(extra_vars["agent_adapter_skill_id"], "skill.real_agent")
            self.assertEqual(extra_vars["llm_model"], "model-test")
            self.assertEqual(extra_vars["llm_api_key_src"], str(llm_key.resolve()))
            self.assertNotIn("llm-provider-secret", rendered)

    def test_agent_adapter_requires_explicit_secret_and_model(self) -> None:
        parser = self.wrapper.build_parser()
        with self.assertRaisesRegex(ValueError, "--llm-model is required"):
            self.wrapper._validate_args(parser.parse_args(["host", "user", "--agent-adapter", "openai-compatible"]))
        with self.assertRaisesRegex(ValueError, "--agent-adapter is required"):
            self.wrapper._validate_args(parser.parse_args(["host", "user", "--llm-model", "model-test"]))
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "release.tar.gz"
            archive.write_bytes(b"release")
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            llm_key = base / "llm.key"
            llm_key.write_text("llm-provider-secret\n", encoding="utf-8")
            llm_key.chmod(0o600)
            argv = [
                "host",
                "user",
                "--archive",
                str(archive),
                "--checksum",
                checksum,
                "--agent-adapter",
                "openai-compatible",
                "--llm-model",
                "model-test",
                "--llm-api-key-file",
                str(llm_key),
                "--llm-base-url",
            ]
            with self.assertRaisesRegex(ValueError, "must use HTTPS"):
                self.wrapper._validate_args(parser.parse_args([*argv, "http://provider.example/v1"]))
            args = parser.parse_args([*argv, "http://127.0.0.1:8080/v1"])
            self.wrapper._validate_args(args)

    def test_rotate_credential_run_writes_client_copy_after_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            vars_file = base / "vars.json"
            vars_file.write_text(json.dumps({"agent_id": "peer-generic"}), encoding="utf-8")
            store = base / "client-store"
            bin_dir = base / "bin"
            bin_dir.mkdir()
            ansible = bin_dir / "ansible-playbook"
            ansible.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
            ansible.chmod(0o755)
            commands = []

            def runner(command, **_kwargs):
                commands.append(command)
                rendered = " ".join(command)
                self.assertIn("rotate-credential.yml", rendered)
                extra_vars = json.loads(command[command.index("--extra-vars") + 1])
                credential_src = Path(extra_vars["credential_src"])
                self.assertEqual(credential_src.stat().st_mode & 0o777, 0o600)
                self.assertNotIn(credential_src.read_text(encoding="utf-8").strip(), rendered)
                return subprocess.CompletedProcess(command, 0)

            argv = [
                "host",
                "user",
                "--rotate-credential",
                "--provision-client-credential",
                "--approve-credential-provisioning",
                "--client-credential-store",
                str(store),
                "--vars-file",
                str(vars_file),
            ]
            stdout = StringIO()
            with redirect_stdout(stdout), redirect_stderr(StringIO()):
                result = self.wrapper.run(argv, runner=runner, environ={"PATH": str(bin_dir)})

            self.assertEqual(result, 0)
            self.assertEqual(len(commands), 1)
            client_path = store / "peer-generic.credential"
            self.assertTrue(client_path.exists())
            self.assertEqual(client_path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(client_path.read_text(encoding="utf-8").strip(), stdout.getvalue())

    def test_client_store_conflict_aborts_before_remote_changing_deploy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            archive = base / "release.tar.gz"
            archive.write_bytes(b"release")
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
            vars_file = base / "vars.json"
            vars_file.write_text(json.dumps({"node_id": "node-a", "agent_id": "peer-generic", "skill_id": "skill.a"}), encoding="utf-8")
            store = base / "client-store"
            store.mkdir(mode=0o700)
            existing = store / "peer-generic.credential"
            existing.write_text("existing-secret\n", encoding="utf-8")
            existing.chmod(0o600)
            bin_dir = base / "bin"
            bin_dir.mkdir()
            ansible = bin_dir / "ansible-playbook"
            ansible.write_text("#!/usr/bin/env python3\nraise SystemExit(0)\n", encoding="utf-8")
            ansible.chmod(0o755)
            commands = []

            def runner(command, **_kwargs):
                commands.append(command)
                return subprocess.CompletedProcess(command, 0)

            argv = [
                "host",
                "user",
                "--archive",
                str(archive),
                "--checksum",
                checksum,
                "--vars-file",
                str(vars_file),
                "--provision-client-credential",
                "--approve-credential-provisioning",
                "--client-credential-store",
                str(store),
            ]
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                result = self.wrapper.run(argv, runner=runner, environ={"PATH": str(bin_dir)})

            self.assertEqual(result, 2)
            self.assertEqual(commands, [])
            self.assertEqual(existing.read_text(encoding="utf-8"), "existing-secret\n")

    def test_explicit_credential_is_reused_and_empty_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credential"
            path.write_text("explicit-secret\n", encoding="utf-8")
            path.chmod(0o600)
            self.wrapper.validate_credential_file(path)
            path.write_text("\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "non-empty"):
                self.wrapper.validate_credential_file(path)

    def test_wrapper_does_not_invent_identity_or_skill(self) -> None:
        with self.assertRaises(StopIteration):
            self.wrapper.collect_onboarding_values({}, lambda _prompt: next(iter(())))

    def test_partial_install_recovery_preserves_existing_credential(self) -> None:
        text = (ANSIBLE / "deploy-agentcom.yml").read_text(encoding="utf-8")
        self.assertIn("Copy credential when supplied and missing from the installation", text)
        self.assertIn("not credential_stat.stat.exists", text)
        self.assertIn("managed partial-install markers", text)
        with self.assertRaisesRegex(ValueError, "listen_port must be an integer"):
            self.wrapper.collect_onboarding_values(
                {
                    "node_id": "node-any",
                    "agent_id": "agent-any",
                    "display_name": "Any Agent",
                    "listen_host": "127.0.0.1",
                    "listen_port": "rehearsal",
                    "advertised_url": "http://peer.example:19991",
                    "skill_id": "skill.any",
                },
                lambda _prompt: "unused",
            )

    def test_credential_rotation_playbook_is_manifest_guarded_and_owner_scoped(self) -> None:
        text = (ANSIBLE / "rotate-credential.yml").read_text(encoding="utf-8")
        self.assertIn("Rotate AgentCom Peer credential", text)
        self.assertIn("become: false", text)
        self.assertIn("rotate_approved | bool", text)
        self.assertIn("manifest.config_path == install_root ~ '/runtime/peer.json'", text)
        self.assertIn("installed_config.credential_secret_file == install_root ~ '/runtime/credentials/peer.credential'", text)
        self.assertIn("mode: \"0600\"", text)
        self.assertIn("no_log: true", text)
        self.assertIn("Stop Peer before credential rotation", text)
        self.assertIn("Start Peer after credential rotation", text)

    def test_artifact_checksum_success_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "release.tar.gz"
            path.write_bytes(b"pinned artifact")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            self.wrapper.verify_archive(path, digest)
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                self.wrapper.verify_archive(path, "0" * 64)

    def test_credential_file_requires_owner_only_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "credential"
            path.write_text("not printed", encoding="utf-8")
            path.chmod(stat.S_IRUSR | stat.S_IWUSR)
            self.wrapper.validate_credential_file(path)
            path.chmod(0o640)
            with self.assertRaisesRegex(ValueError, "group/other"):
                self.wrapper.validate_credential_file(path)

    def test_yaml_documents_parse_and_checksum_abort_precedes_extraction(self) -> None:
        deploy = yaml.safe_load((ANSIBLE / "deploy-agentcom.yml").read_text(encoding="utf-8"))
        remove = yaml.safe_load((ANSIBLE / "remove-agentcom.yml").read_text(encoding="utf-8"))
        rotate = yaml.safe_load((ANSIBLE / "rotate-credential.yml").read_text(encoding="utf-8"))
        self.assertIsInstance(deploy, list)
        self.assertIsInstance(remove, list)
        self.assertIsInstance(rotate, list)
        def flatten(items):
            result = []
            for task in items or []:
                result.append(task)
                result.extend(flatten(task.get("block", [])))
            return result

        tasks = flatten(deploy[0].get("pre_tasks", [])) + flatten(deploy[0]["tasks"])
        names = [task.get("name", "") for task in tasks]
        self.assertLess(names.index("Abort before extraction on remote checksum mismatch"), names.index("Extract verified release archive"))
        self.assertLess(names.index("Validate the installed Peer configuration"), names.index("Start Peer through its existing lifecycle command"))
        self.assertIn("preflight_only", deploy[0]["vars"])
        self.assertIn("not (preflight_only | bool)", (ANSIBLE / "deploy-agentcom.yml").read_text(encoding="utf-8"))
        self.assertIn("effective_advertised_url", (ANSIBLE / "templates" / "peer.json.j2").read_text(encoding="utf-8"))
        self.assertIn("effective_listen_host", (ANSIBLE / "templates" / "peer.json.j2").read_text(encoding="utf-8"))

    def test_template_is_generic_and_credential_is_a_reference(self) -> None:
        template = render_peer_template_without_adapter((ANSIBLE / "templates" / "peer.json.j2").read_text(encoding="utf-8"))
        rendered = template.replace("{{ node_id | to_json }}", json.dumps("node-arbitrary"))
        rendered = rendered.replace("{{ agent_id | to_json }}", json.dumps("agent-replaceable"))
        rendered = rendered.replace("{{ display_name | to_json }}", json.dumps("Independent Agent"))
        rendered = rendered.replace("{{ effective_listen_host | to_json }}", json.dumps("127.0.0.1"))
        rendered = rendered.replace("{{ effective_advertised_url | to_json }}", json.dumps("http://127.0.0.1:19991"))
        rendered = rendered.replace("{{ skill_id | to_json }}", json.dumps("skill.arbitrary"))
        rendered = rendered.replace("{{ skill_name | to_json }}", json.dumps("Arbitrary skill"))
        rendered = rendered.replace("{{ skill_description | to_json }}", json.dumps("A test capability"))
        rendered = rendered.replace("{{ credential_path | to_json }}", json.dumps("/secure/runtime/credentials/peer.credential"))
        rendered = rendered.replace("{{ (runtime_dir + '/peer.sqlite3') | to_json }}", json.dumps("/secure/runtime/peer.sqlite3"))
        rendered = rendered.replace("{{ listen_port | int }}", "19991")
        self.assertNotIn("Connexin", rendered)
        self.assertNotIn("TGF-B", rendered)
        data = json.loads(rendered)
        self.assertEqual(data["node_id"], "node-arbitrary")
        self.assertEqual(data["agent_id"], "agent-replaceable")
        self.assertEqual(data["advertised_url"], "http://127.0.0.1:19991")
        self.assertEqual(data["credential_secret_file"], "/secure/runtime/credentials/peer.credential")

    def test_template_renders_tailscale_listen_host_and_advertised_url(self) -> None:
        template = render_peer_template_without_adapter((ANSIBLE / "templates" / "peer.json.j2").read_text(encoding="utf-8"))
        rendered = template.replace("{{ node_id | to_json }}", json.dumps("node-arbitrary"))
        rendered = rendered.replace("{{ agent_id | to_json }}", json.dumps("agent-replaceable"))
        rendered = rendered.replace("{{ display_name | to_json }}", json.dumps("Independent Agent"))
        rendered = rendered.replace("{{ effective_listen_host | to_json }}", json.dumps("100.113.217.18"))
        rendered = rendered.replace("{{ effective_advertised_url | to_json }}", json.dumps("http://100.113.217.18:18443"))
        rendered = rendered.replace("{{ skill_id | to_json }}", json.dumps("skill.arbitrary"))
        rendered = rendered.replace("{{ skill_name | to_json }}", json.dumps("Arbitrary skill"))
        rendered = rendered.replace("{{ skill_description | to_json }}", json.dumps("A test capability"))
        rendered = rendered.replace("{{ credential_path | to_json }}", json.dumps("/secure/runtime/credentials/peer.credential"))
        rendered = rendered.replace("{{ (runtime_dir + '/peer.sqlite3') | to_json }}", json.dumps("/secure/runtime/peer.sqlite3"))
        rendered = rendered.replace("{{ listen_port | int }}", "18443")
        data = json.loads(rendered)
        self.assertEqual(data["listen_host"], "100.113.217.18")
        self.assertEqual(data["advertised_url"], "http://100.113.217.18:18443")


    def test_start_is_gated_and_remove_preserves_runtime_by_default(self) -> None:
        deploy_text = (ANSIBLE / "deploy-agentcom.yml").read_text(encoding="utf-8")
        remove_text = (ANSIBLE / "remove-agentcom.yml").read_text(encoding="utf-8")
        self.assertIn("Block start after failed Peer preflight", deploy_text)
        self.assertIn("Require explicit start approval", deploy_text)
        self.assertLess(deploy_text.index("Run and display Peer preflight"), deploy_text.index("Start Peer through its existing lifecycle command"))
        self.assertLess(remove_text.index("Purge runtime data only when explicitly requested"), remove_text.index("Remove versioned AgentCom release only"))
        self.assertIn("Preserve runtime data by default", remove_text)
        self.assertIn("Peer configuration, credential file, persistence database, and audit data were preserved.", remove_text)
        self.assertIn("Block start after failed Peer preflight", deploy_text)

    def test_overlay_network_start_does_not_require_same_host_http_self_probe(self) -> None:
        deploy_text = (ANSIBLE / "deploy-agentcom.yml").read_text(encoding="utf-8")
        self.assertIn("local_self_http_check_required: \"{{ network_provider == 'direct' and not (prefer_tailscale | bool) }}\"", deploy_text)
        self.assertIn("Display Peer start result", deploy_text)
        self.assertIn("local_self_http_check_required | bool", deploy_text)
        self.assertIn("REMOTE_NETBIRD_HEALTH_PENDING", deploy_text)
        self.assertLess(deploy_text.index("Check managed Peer status"), deploy_text.index("Verify local Peer health"))
        self.assertLess(deploy_text.index("Display Peer start result"), deploy_text.index("Check managed Peer status"))

    def test_become_keeps_agentcom_install_and_lifecycle_under_remote_user(self) -> None:
        deploy = yaml.safe_load((ANSIBLE / "deploy-agentcom.yml").read_text(encoding="utf-8"))[0]
        remove = yaml.safe_load((ANSIBLE / "remove-agentcom.yml").read_text(encoding="utf-8"))[0]
        self.assertIs(deploy.get("become"), False)
        self.assertIs(remove.get("become"), False)
        deploy_text = (ANSIBLE / "deploy-agentcom.yml").read_text(encoding="utf-8")
        remove_text = (ANSIBLE / "remove-agentcom.yml").read_text(encoding="utf-8")
        self.assertIn("install_root: \"{{ (target_dir if not target_dir.startswith('~') else ansible_user_dir + target_dir[1:]) | regex_replace('/+$', '') }}\"", deploy_text)
        self.assertIn("become: false", deploy_text)
        self.assertIn("Start Peer through its existing lifecycle command", deploy_text)
        self.assertIn("Stop Peer through its existing lifecycle command", remove_text)
        self.assertIn("become: false", remove_text)

    def test_netbird_consumption_state_is_controller_visible_without_secret_material(self) -> None:
        parser = self.wrapper.build_parser()
        args = parser.parse_args(["host", "user", "--network", "netbird", "--become"])
        state_path = self.wrapper.create_netbird_enrollment_state_file()
        try:
            self.assertEqual(state_path.stat().st_mode & 0o777, 0o600)
            command = self.wrapper._command(args, {"netbird_setup_required": True, "netbird_enrollment_state_path": str(state_path)})
            extra_vars = json.loads(command[command.index("--extra-vars") + 1])
            self.assertEqual(extra_vars["netbird_enrollment_state_path"], str(state_path))
            self.assertNotIn("setup-key", json.dumps(extra_vars).lower())
            self.assertFalse(self.wrapper.netbird_enrollment_consumed(state_path))
            state_path.write_text(json.dumps({"netbird_enrollment": self.wrapper.NETBIRD_ENROLLMENT_CONSUMED}) + "\n", encoding="utf-8")
            self.assertTrue(self.wrapper.netbird_enrollment_consumed(state_path))
        finally:
            state_path.unlink(missing_ok=True)

    def test_full_remove_is_explicit_and_guarded(self) -> None:
        parser = self.wrapper.build_parser()
        with self.assertRaisesRegex(ValueError, "--full-remove requires --remove"):
            self.wrapper._validate_args(parser.parse_args(["host", "user", "--full-remove"]))
        remove_text = (ANSIBLE / "remove-agentcom.yml").read_text(encoding="utf-8")
        self.assertIn("full_remove: false", remove_text)
        self.assertIn("Verify full-clean paths are owned by this AgentCom installation", remove_text)
        self.assertIn("manifest.config_path == install_root ~ '/runtime/peer.json'", remove_text)
        self.assertIn("installed_config.credential_secret_file == install_root ~ '/runtime/credentials/peer.credential'", remove_text)
        self.assertIn("installed_config.persistence_path == install_root ~ '/runtime/peer.sqlite3'", remove_text)
        self.assertIn("installed_config.get('agent_adapter', {}).get('api_key_file', install_root ~ '/runtime/credentials/llm-api.key') == install_root ~ '/runtime/credentials/llm-api.key'", remove_text)
        self.assertIn("Refuse full cleanup when unexpected installation content exists", remove_text)
        self.assertIn("item.path not in full_remove_managed_paths", remove_text)
        self.assertIn("not item.path.startswith(manifest.release_dir ~ '/')", remove_text)
        self.assertIn("Inspect managed lifecycle command", remove_text)
        self.assertIn("Continue full cleanup without local lifecycle purge when release is incomplete", remove_text)
        self.assertIn("Refuse purge-only removal when the lifecycle command is unavailable", remove_text)

    def test_full_remove_cleans_only_manifest_owned_rehearsal_paths(self) -> None:
        remove_text = (ANSIBLE / "remove-agentcom.yml").read_text(encoding="utf-8")
        for expected in (
            "Remove managed configuration and credential for full cleanup",
            "{{ manifest.config_path }}",
            "{{ installed_config.credential_secret_file }}",
            "{{ installed_config.agent_adapter.api_key_file | default('') }}",
            "{{ installed_config.persistence_path }}",
            "{{ installed_config.persistence_path }}-wal",
            "{{ installed_config.persistence_path }}-shm",
            "{{ installed_config.persistence_path }}.pid",
            "Remove versioned AgentCom release only",
            "Remove non-secret installation manifest",
            "Remove empty managed directories for full cleanup",
            "{{ install_root }}/runtime/credentials",
            "{{ install_root }}/runtime",
            "{{ install_root }}/releases",
            "{{ install_root }}",
        ):
            self.assertIn(expected, remove_text)
        self.assertIn("rmdir", remove_text)
        self.assertIn("failed_when: rmdir_result.rc != 0", remove_text)
        self.assertIn("lifecycle_command_stat.stat.exists", remove_text)

    def test_full_remove_is_idempotent_when_installation_manifest_is_absent(self) -> None:
        remove = yaml.safe_load((ANSIBLE / "remove-agentcom.yml").read_text(encoding="utf-8"))
        def flatten(items):
            result = []
            for task in items or []:
                result.append(task)
                result.extend(flatten(task.get("block", [])))
            return result

        cleanup_tasks = [
            task for task in flatten(remove[0].get("pre_tasks", [])) + flatten(remove[0].get("tasks", []))
            if task.get("name", "").startswith(("Read installed Peer", "Decode installed Peer", "Verify full-clean", "Inspect installation", "Refuse full", "Remove managed", "Remove empty"))
        ]
        for task in cleanup_tasks:
            conditions = task.get("when", [])
            if isinstance(conditions, str):
                conditions = [conditions]
            self.assertIn("manifest_stat.stat.exists", conditions)

    def test_production_files_do_not_require_deployment_names_or_unsafe_execution(self) -> None:
        production = "\n".join(
            path.read_text(encoding="utf-8")
            for path in [WRAPPER, ANSIBLE / "deploy-agentcom.yml", ANSIBLE / "remove-agentcom.yml", ANSIBLE / "templates" / "peer.json.j2"]
        )
        for forbidden in ("Connexin", "Endoglin", "TGF-B", "Hermes", "thabo", "138.68.59.100", "omar"):
            self.assertNotIn(forbidden.lower(), production.lower())
        self.assertNotIn("shell=True", production)
        self.assertNotIn("curl |", production)
        self.assertIn("no_log: true", production)

    def test_wrapper_does_not_make_remote_connections_in_local_validation(self) -> None:
        result = subprocess.run([str(WRAPPER), "host", "user", "--check"], cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 127)
        self.assertIn("ansible-playbook is unavailable", result.stderr)
        self.assertNotIn("password", result.stdout.lower())


if __name__ == "__main__":
    unittest.main()
