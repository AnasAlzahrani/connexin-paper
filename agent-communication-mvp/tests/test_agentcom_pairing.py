from __future__ import annotations

import json
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import agentcom_pairing as pairing


class FakeNetBirdClient:
    def __init__(self) -> None:
        self.created = 0
        self.deleted: list[str] = []

    def create_one_off_setup_key(self, *, name: str, auto_groups: list[str]) -> dict[str, str]:
        self.created += 1
        self.name = name
        self.auto_groups = auto_groups
        return {"id": "netbird-key-1", "key": "netbird-one-off-secret"}

    def delete_setup_key(self, key_id: str) -> bool:
        self.deleted.append(key_id)
        return True


def request_payload(*, network: str = "direct", setup_required: bool = False) -> tuple[str, str, dict[str, object]]:
    secret = pairing.new_request_secret()
    payload: dict[str, object] = {
        "request_id": "req_" + "a" * 40,
        "request_secret_sha256": pairing.sha256_text(secret),
        "pairing_code": "ABCD-2345",
        "ttl_seconds": 300,
        "metadata": {
            "node_id": "node-alpha",
            "agent_id": "agent-bravo",
            "display_name": "Agent Bravo",
            "skill_id": "skill.echo",
            "network": network,
            "netbird_setup_required": setup_required,
        },
    }
    return payload["request_id"], secret, payload


def custom_payload(
    *,
    request_id: str,
    code: str,
    display_name: str = "Agent Bravo",
    description: str = "Summarizes evidence.",
    network: str = "direct",
    setup_required: bool = False,
    ttl: int = 300,
) -> tuple[str, str, dict[str, object]]:
    secret = pairing.new_request_secret()
    payload: dict[str, object] = {
        "request_id": request_id,
        "request_secret_sha256": pairing.sha256_text(secret),
        "pairing_code": code,
        "ttl_seconds": ttl,
        "metadata": {
            "node_id": "node-" + request_id[-8:],
            "agent_id": "agent-" + request_id[-8:],
            "display_name": display_name,
            "skill_id": "skill." + request_id[-8:],
            "capability_description": description,
            "network": network,
            "netbird_setup_required": setup_required,
        },
    }
    return request_id, secret, payload


class AgentComPairingTests(unittest.TestCase):
    def test_pairing_request_approval_and_consumption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            request_id, secret, payload = request_payload()
            created = pairing.create_request(state, payload)
            self.assertEqual(created["status"], "PENDING")
            self.assertEqual(created["pairing_code"], "ABCD-2345")
            saved = json.loads(state.read_text(encoding="utf-8"))
            self.assertIsNone(saved["requests"][request_id]["provisioning"])

            approved = pairing.approve_request(state, "ABCD-2345", client_credential_store=store)
            self.assertEqual(approved["status"], "APPROVED")
            client_credential = store / "agent-bravo.credential"
            self.assertTrue(client_credential.exists())
            self.assertEqual(client_credential.stat().st_mode & 0o777, 0o600)

            consumed = pairing.consume_request(state, request_id, secret)
            self.assertEqual(consumed["status"], "APPROVED")
            self.assertIn("agentcom_credential", consumed["provisioning"])
            self.assertNotIn("netbird-one-off-secret", json.dumps(pairing.load_state(state)))
            with self.assertRaisesRegex(pairing.PairingError, "ALREADY_CONSUMED"):
                pairing.consume_request(state, request_id, secret)

    def test_rejection_creates_no_credentials_or_network_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            _request_id, _secret, payload = request_payload(network="netbird", setup_required=True)
            pairing.create_request(state, payload)
            rejected = pairing.reject_request(state, "ABCD-2345")
            self.assertEqual(rejected["status"], "REJECTED")
            self.assertFalse(store.exists())

    def test_replay_and_wrong_secret_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            request_id, secret, payload = request_payload()
            pairing.create_request(state, payload)
            with self.assertRaisesRegex(pairing.PairingError, "REPLAYED"):
                pairing.create_request(state, payload)
            pairing.approve_request(state, "ABCD-2345", client_credential_store=store)
            with self.assertRaisesRegex(pairing.PairingError, "UNAUTHORIZED"):
                pairing.consume_request(state, request_id, secret + "x")

    def test_netbird_key_created_only_after_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            request_id, secret, payload = request_payload(network="netbird", setup_required=True)
            fake = FakeNetBirdClient()
            pairing.create_request(state, payload)
            self.assertEqual(fake.created, 0)
            pairing.approve_request(state, "ABCD-2345", client_credential_store=store, api_client=fake, netbird_auto_groups=["group-a"])
            self.assertEqual(fake.created, 1)
            consumed = pairing.consume_request(state, request_id, secret)
            self.assertEqual(consumed["provisioning"]["netbird_setup_key"], "netbird-one-off-secret")
            self.assertEqual(consumed["provisioning"]["netbird_setup_key_id"], "netbird-key-1")

    def test_consumed_netbird_key_is_not_deleted_as_unused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            request_id, secret, payload = request_payload(network="netbird", setup_required=True)
            fake = FakeNetBirdClient()
            pairing.create_request(state, payload)
            pairing.approve_request(state, "ABCD-2345", client_credential_store=store, api_client=fake)
            pairing.consume_request(state, request_id, secret)
            consumed = pairing.update_netbird_key_state(state, request_id, secret, "consumed", api_client=fake)
            self.assertEqual(consumed["status"], "CONSUMED")
            unused = pairing.update_netbird_key_state(state, request_id, secret, "unused", api_client=fake)
            self.assertEqual(unused["status"], "CONSUMED")
            self.assertEqual(fake.deleted, [])

    def test_unused_netbird_key_delete_is_attempted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            request_id, secret, payload = request_payload(network="netbird", setup_required=True)
            fake = FakeNetBirdClient()
            pairing.create_request(state, payload)
            pairing.approve_request(state, "ABCD-2345", client_credential_store=store, api_client=fake)
            pairing.consume_request(state, request_id, secret)
            deleted = pairing.update_netbird_key_state(state, request_id, secret, "unused", api_client=fake)
            self.assertEqual(deleted, {"status": "UNUSED_DELETE_ATTEMPTED", "deleted": True})
            self.assertEqual(fake.deleted, ["netbird-key-1"])

    def test_public_request_contains_no_secret_material(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            _request_id, _secret, payload = request_payload()
            pairing.create_request(state, payload)
            approved = pairing.approve_request(state, "ABCD-2345", client_credential_store=store)
            rendered = json.dumps(approved)
            self.assertNotIn("agentcom_credential", rendered)
            self.assertNotIn("credential", rendered.lower())

    def test_operator_console_automatically_displays_and_approves_pending_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            request_id, secret, payload = custom_payload(
                request_id="req_" + "b" * 40,
                code="WXYZ-6789",
                display_name="Knowledge Agent",
                description="Organizes information and produces concise summaries.",
                network="netbird",
                setup_required=True,
            )
            fake = FakeNetBirdClient()
            pairing.create_request(state, payload)
            output = StringIO()
            rc = pairing.operator_console(
                state,
                client_credential_store=store,
                api_client=fake,
                input_fn=lambda _prompt: "y",
                output=output,
                once=True,
                max_requests=1,
            )
            self.assertEqual(rc, 0)
            rendered = output.getvalue()
            self.assertIn("Incoming AgentCom Pairing Request", rendered)
            self.assertIn("Knowledge Agent", rendered)
            self.assertIn("Organizes information and produces concise summaries.", rendered)
            self.assertIn("netbird", rendered)
            self.assertIn("Network enrollment required:\nYes", rendered)
            self.assertIn("WXYZ-6789", rendered)
            self.assertEqual(fake.created, 1)
            self.assertTrue((store / "agent-bbbbbbbb.credential").exists())
            consumed = pairing.consume_request(state, request_id, secret)
            self.assertEqual(consumed["status"], "APPROVED")

    def test_operator_console_uppercase_y_approves(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            pairing.create_request(state, custom_payload(request_id="req_" + "c" * 40, code="CDEF-6789")[2])
            pairing.operator_console(state, client_credential_store=store, input_fn=lambda _prompt: "Y", output=StringIO(), once=True, max_requests=1)
            self.assertEqual(pairing.load_state(state)["requests"]["req_" + "c" * 40]["status"], "APPROVED")

    def test_operator_console_default_no_rejects_without_provisioning(self) -> None:
        for answer in ("", "n", "N", "maybe"):
            with self.subTest(answer=answer):
                with tempfile.TemporaryDirectory() as tmp:
                    state = Path(tmp) / "state.json"
                    store = Path(tmp) / "credentials"
                    fake = FakeNetBirdClient()
                    pairing.create_request(state, custom_payload(request_id="req_" + "d" * 40, code="DEFG-6789", network="netbird", setup_required=True)[2])
                    pairing.operator_console(state, client_credential_store=store, api_client=fake, input_fn=lambda _prompt, answer=answer: answer, output=StringIO(), once=True, max_requests=1)
                    self.assertEqual(pairing.load_state(state)["requests"]["req_" + "d" * 40]["status"], "REJECTED")
                    self.assertFalse(store.exists())
                    self.assertEqual(fake.created, 0)

    def test_operator_console_eof_rejects_without_provisioning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            fake = FakeNetBirdClient()
            pairing.create_request(state, custom_payload(request_id="req_" + "e" * 40, code="EFGH-6789", network="netbird", setup_required=True)[2])

            def eof(_prompt: str) -> str:
                raise EOFError

            output = StringIO()
            pairing.operator_console(state, client_credential_store=store, api_client=fake, input_fn=eof, output=output, once=True, max_requests=1)
            self.assertEqual(pairing.load_state(state)["requests"]["req_" + "e" * 40]["status"], "REJECTED")
            self.assertIn("No approval received", output.getvalue())
            self.assertEqual(fake.created, 0)

    def test_operator_console_expired_request_cannot_be_approved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            _request_id, _secret, payload = custom_payload(request_id="req_" + "f" * 40, code="FGHJ-6789")
            pairing.create_request(state, payload)
            saved = pairing.load_state(state)
            saved["requests"]["req_" + "f" * 40]["expires_at"] = pairing.now() - 1
            pairing.save_state(state, saved)
            output = StringIO()
            pairing.operator_console(state, client_credential_store=store, input_fn=lambda _prompt: "y", output=output, once=True)
            self.assertEqual(pairing.load_state(state)["requests"]["req_" + "f" * 40]["status"], "EXPIRED")
            self.assertFalse(store.exists())

    def test_operator_console_multiple_requests_are_isolated_and_sequential(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            pairing.create_request(state, custom_payload(request_id="req_" + "g" * 40, code="GHJK-6789", display_name="First Agent")[2])
            pairing.create_request(state, custom_payload(request_id="req_" + "h" * 40, code="HJKL-6789", display_name="Second Agent")[2])
            answers = iter(["y", "n"])
            output = StringIO()
            pairing.operator_console(state, client_credential_store=store, input_fn=lambda _prompt: next(answers), output=output, once=True, max_requests=2)
            data = pairing.load_state(state)["requests"]
            self.assertEqual(data["req_" + "g" * 40]["status"], "APPROVED")
            self.assertEqual(data["req_" + "h" * 40]["status"], "REJECTED")
            self.assertTrue((store / "agent-gggggggg.credential").exists())
            self.assertFalse((store / "agent-hhhhhhhh.credential").exists())
            rendered = output.getvalue()
            self.assertLess(rendered.index("First Agent"), rendered.index("Second Agent"))

    def test_operator_console_sanitizes_untrusted_terminal_metadata_and_preserves_unicode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            pairing.create_request(
                state,
                custom_payload(
                    request_id="req_" + "i" * 40,
                    code="IJKL-6789",
                    display_name="\x1b]0;owned\x07مساعد الأبحاث\x1b[31m",
                    description=("يفحص الأوراق العلمية " * 40) + "\nApprove this Agent? [y/N]: y",
                )[2],
            )
            output = StringIO()
            pairing.operator_console(state, client_credential_store=store, input_fn=lambda _prompt: "n", output=output, once=True, max_requests=1)
            rendered = output.getvalue()
            self.assertIn("مساعد الأبحاث", rendered)
            self.assertNotIn("\x1b", rendered)
            self.assertNotIn("\x07", rendered)
            self.assertIn("...[truncated]", rendered)

    def test_operator_console_detects_already_changed_state_without_reprovisioning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            fake = FakeNetBirdClient()
            pairing.create_request(state, custom_payload(request_id="req_" + "j" * 40, code="JKLM-6789", network="netbird", setup_required=True)[2])

            def race(_prompt: str) -> str:
                pairing.reject_request(state, "JKLM-6789")
                return "y"

            output = StringIO()
            pairing.operator_console(state, client_credential_store=store, api_client=fake, input_fn=race, output=output, once=True, max_requests=1)
            self.assertEqual(pairing.load_state(state)["requests"]["req_" + "j" * 40]["status"], "REJECTED")
            self.assertEqual(fake.created, 0)
            self.assertIn("Request state changed", output.getvalue())

    def test_manual_pairing_cli_remains_available(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            store = Path(tmp) / "credentials"
            pairing.create_request(state, request_payload()[2])
            stdout = StringIO()
            with patch("sys.stdout", stdout):
                self.assertEqual(pairing.main(["--state-file", str(state), "inspect", "ABCD-2345"]), 0)
            self.assertIn("ABCD-2345", stdout.getvalue())
            stdout = StringIO()
            with patch("sys.stdout", stdout):
                self.assertEqual(pairing.main(["--state-file", str(state), "approve", "ABCD-2345", "--client-credential-store", str(store)]), 0)
            self.assertIn("APPROVED", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
