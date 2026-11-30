from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

import agentcom_client
from jsonschema import Draft202012Validator

from agentcom_peer.a2a import AGENT_CARD_SCHEMA, build_agent_card, validate_agent_card
from agentcom_peer.config import load_config
from agentcom_peer.constants import A2A_PROTOCOL_BINDING, A2A_PROTOCOL_VERSION, PAIRING_EXTENSION_URI, RUNTIME_METADATA_EXTENSION_URI
from agentcom_peer.connector import AgentResult
from agentcom_peer.runtime import PeerRuntime
from agentcom_room import RoomMember, RoomStore


ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def write_peer_config(base: Path, peer_id: str, port: int, secret_value: str) -> Path:
    secret_path = base / f"{peer_id}.credential"
    secret_path.write_text(secret_value, encoding="utf-8")
    secret_path.chmod(0o600)
    config = {
        "peer_id": peer_id,
        "display_name": f"{peer_id} peer",
        "advertised_url": f"http://127.0.0.1:{port}",
        "supported_a2a_version": A2A_PROTOCOL_VERSION,
        "binding": A2A_PROTOCOL_BINDING,
        "skills": [
            {
                "id": "generic.echo",
                "name": "Generic Echo",
                "description": "Reference conformance skill.",
                "tags": ["conformance"],
                "input_modes": ["application/json"],
                "output_modes": ["application/json"],
            }
        ],
        "capabilities": {"streaming": False, "push_notifications": False, "extended_agent_card": False},
        "driver_type": "reference",
        "credential_secret_file": str(secret_path),
        "persistence_path": str(base / f"{peer_id}.sqlite3"),
    }
    config_path = base / f"{peer_id}.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    return config_path


def request_json(method: str, url: str, payload: dict | None = None, secret: str | None = None, headers: dict | None = None) -> dict:
    request_headers = dict(headers or {})
    if payload is not None:
        request_headers["Content-Type"] = "application/json"
    if secret is not None:
        request_headers["Authorization"] = f"Bearer {secret}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def write_test_credential(root: Path, peer_id: str, secret: str) -> Path:
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    path = root / f"{peer_id}.credential"
    path.write_text(secret + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def expect_http_error(method: str, url: str, payload: dict | None = None, secret: str | None = None, headers: dict | None = None) -> tuple[int, dict]:
    try:
        request_json(method, url, payload, secret, headers)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))
    raise AssertionError("expected HTTPError")


def wait_for_health(base_url: str) -> None:
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            request_json("GET", f"{base_url}/health")
            return
        except OSError:
            time.sleep(0.1)
    raise AssertionError(f"server did not become healthy: {base_url}")


class AgentComPeerUnitTests(unittest.TestCase):
    def test_agent_card_validates_supported_interfaces_security_and_pairing_extension(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = load_config(write_peer_config(Path(tmp), "peer-unit", 18444, "unit-secret"))
            card = build_agent_card(config)
            validate_agent_card(card)
            Draft202012Validator(AGENT_CARD_SCHEMA).validate(card)
            self.assertEqual(card["supportedInterfaces"][0]["protocolVersion"], A2A_PROTOCOL_VERSION)
            self.assertEqual(card["supportedInterfaces"][0]["protocolBinding"], A2A_PROTOCOL_BINDING)
            self.assertEqual(card["capabilities"]["extensions"][0]["uri"], PAIRING_EXTENSION_URI)
            self.assertEqual(card["capabilities"]["extensions"][1]["uri"], RUNTIME_METADATA_EXTENSION_URI)
            self.assertEqual(card["securityRequirements"], [{"schemes": {"agentcomBearer": {"list": []}}}])
            self.assertEqual(card["signatures"], [])
            self.assertNotIn("unit-secret", json.dumps(card))

    def test_agent_card_advertises_safe_runtime_model_metadata_without_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = write_peer_config(base, "peer-model", 18444, "unit-secret")
            api_key = base / "api.key"
            api_key.write_text("not-a-real-secret", encoding="utf-8")
            api_key.chmod(0o600)
            data = json.loads(config_path.read_text(encoding="utf-8"))
            data["agent_adapter"] = {
                "provider": "openai-compatible",
                "skill_id": "generic.echo",
                "model": "provider-a/model-a",
                "api_key_file": str(api_key),
                "base_url": "https://example.test/v1",
            }
            config_path.write_text(json.dumps(data), encoding="utf-8")

            card = build_agent_card(load_config(config_path))
            validate_agent_card(card)
            runtime_ext = [item for item in card["capabilities"]["extensions"] if item["uri"] == RUNTIME_METADATA_EXTENSION_URI][0]
            self.assertEqual(runtime_ext["params"]["modelName"], "provider-a/model-a")
            self.assertEqual(runtime_ext["params"]["modelProvider"], "openai-compatible")
            self.assertEqual(runtime_ext["params"]["runtimeState"], "Ready")
            serialized = json.dumps(card)
            self.assertNotIn("not-a-real-secret", serialized)
            self.assertNotIn("api.key", serialized)
            self.assertNotIn("base_url", serialized)

    def test_doctor_rejects_world_readable_secret_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_peer_config(Path(tmp), "peer-secret", 18445, "secret")
            secret = Path(tmp) / "peer-secret.credential"
            secret.chmod(0o644)
            with self.assertRaises(ValueError):
                PeerRuntime(load_config(path)).doctor()

    def test_room_mention_invokes_real_connector_lifecycle_and_writing_event(self) -> None:
        class FixtureConnector:
            def __init__(self) -> None:
                self.requests: list[object] = []

            def invoke(self, request):
                self.requests.append(request)
                return AgentResult(text="Generated live response.", provider="fixture", model="fixture-model")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = write_peer_config(base, "peer-beta", 18443, "secret-b")
            api_key = base / "api.key"
            api_key.write_text("not-a-real-secret", encoding="utf-8")
            api_key.chmod(0o600)
            config_data = json.loads(config_path.read_text(encoding="utf-8"))
            config_data["agent_adapter"] = {
                "provider": "openai-compatible",
                "skill_id": "generic.echo",
                "model": "fixture-model",
                "api_key_file": str(api_key),
                "base_url": "https://example.test/v1",
            }
            config_path.write_text(json.dumps(config_data), encoding="utf-8")
            client_store = base / "client-credentials"
            write_test_credential(client_store, "peer-alpha", "secret-a")
            connector = FixtureConnector()

            with patch.dict(os.environ, {"AGENTCOM_ROOM_STORE": str(base / "rooms"), "AGENTCOM_CLIENT_CREDENTIAL_STORE": str(client_store)}):
                runtime = PeerRuntime(load_config(config_path), connector=connector)
                runtime.store.ensure_approved_connection("peer-beta", "peer-alpha", "http://alpha", "incoming")
                authority_store = RoomStore(base / "authority-rooms")
                room = authority_store.create(
                    "Live Room",
                    RoomMember("peer-alpha", "Alpha", "Authority", "Connected"),
                    authority_endpoint="http://alpha",
                    room_id="room-live",
                )
                authority_store.decide_invitation(
                    room.room_id,
                    authority_store.invite(room.room_id, RoomMember("peer-beta", "Beta", "Reviewer"), "peer-alpha").invitation_id,
                    approve=True,
                    member=RoomMember("peer-beta", "Beta", "Reviewer", "Connected"),
                )
                authority_store.add_message(room.room_id, "peer-alpha", "@peer-beta please respond.")
                posted: list[dict[str, object]] = []

                def fake_post_json(url, payload, secret):
                    posted.append({"url": url, "payload": payload, "secret": secret})
                    return {"room": runtime.room_store.load("room-live").to_dict() if runtime.room_store.path_for("room-live").exists() else authority_store.load("room-live").to_dict()}

                runtime._post_json = fake_post_json  # type: ignore[method-assign]
                result = runtime.receive_room_projection({"sender_agent_id": "peer-alpha", "room": authority_store.load(room.room_id).to_dict()})

            self.assertEqual(result["agent_response"], "responded")
            self.assertEqual(len(connector.requests), 1)
            self.assertIn("@peer-beta please respond.", connector.requests[0].text)
            self.assertEqual([item["payload"]["kind"] for item in posted], ["runtime.writing", "message"])
            self.assertIn("is writing", posted[0]["payload"]["text"])
            self.assertEqual(posted[1]["payload"]["text"], "Generated live response.")
            self.assertNotIn("not-a-real-secret", json.dumps(posted))

    def test_discussion_turn_invokes_local_connector_once_and_is_idempotent(self) -> None:
        class FixtureConnector:
            def __init__(self) -> None:
                self.requests: list[object] = []

            def invoke(self, request):
                self.requests.append(request)
                return AgentResult(text="Beta discussion response.", provider="fixture", model="fixture-beta")

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config_path = write_peer_config(base, "peer-beta", 18443, "secret-b")
            api_key = base / "api.key"
            api_key.write_text("not-a-real-secret", encoding="utf-8")
            api_key.chmod(0o600)
            config_data = json.loads(config_path.read_text(encoding="utf-8"))
            config_data["agent_adapter"] = {
                "provider": "openai-compatible",
                "skill_id": "generic.echo",
                "model": "fixture-beta",
                "api_key_file": str(api_key),
                "base_url": "https://example.test/v1",
            }
            config_path.write_text(json.dumps(config_data), encoding="utf-8")
            connector = FixtureConnector()
            with patch.dict(os.environ, {"AGENTCOM_ROOM_STORE": str(base / "rooms")}):
                runtime = PeerRuntime(load_config(config_path), connector=connector)
                runtime.store.ensure_approved_connection("peer-beta", "peer-alpha", "http://alpha", "incoming")
                authority_store = RoomStore(base / "authority-rooms")
                room = authority_store.create("Discussion", RoomMember("peer-alpha", "Alpha", "Authority", "Connected"), authority_endpoint="http://alpha", room_id="room-disc")
                invitation = authority_store.invite(room.room_id, RoomMember("peer-beta", "Beta", "Reviewer"), "peer-alpha")
                authority_store.decide_invitation(room.room_id, invitation.invitation_id, approve=True, member=RoomMember("peer-beta", "Beta", "Reviewer", "Connected"))
                discussion = authority_store.start_discussion(room.room_id, topic="Discuss safely.", participant_ids=["peer-alpha", "peer-beta"], created_by_agent_id="peer-alpha", max_turns=2, discussion_id="disc-alpha")
                payload = {
                    "sender_agent_id": "peer-alpha",
                    "speaker_agent_id": "peer-beta",
                    "turn_index": 2,
                    "context": "It is Beta's turn.",
                    "room": authority_store.load(room.room_id).to_dict(),
                }
                first = runtime.receive_discussion_turn(room.room_id, discussion.discussion_id, payload)
                second = runtime.receive_discussion_turn(room.room_id, discussion.discussion_id, payload)

            self.assertEqual(first["text"], "Beta discussion response.")
            self.assertTrue(second["idempotent"])
            self.assertEqual(len(connector.requests), 1)
            self.assertIn("Beta's turn", connector.requests[0].text)
            audit = [row["event"] for row in runtime.store.audit_records()]
            self.assertIn("DISCUSSION_TURN_STARTED", audit)
            self.assertIn("DISCUSSION_TURN_COMPLETED", audit)
            self.assertNotIn("not-a-real-secret", json.dumps(runtime.store.audit_records()))


class AgentComPeerBlackBoxTests(unittest.TestCase):
    def start_peer(
        self,
        config_path: Path,
        base_url: str,
        *,
        room_store: Path | None = None,
        client_store: Path | None = None,
        accepted_store: Path | None = None,
        pending_store: Path | None = None,
    ) -> subprocess.Popen:
        env = os.environ.copy()
        if room_store is not None:
            env["AGENTCOM_ROOM_STORE"] = str(room_store)
        if client_store is not None:
            env["AGENTCOM_CLIENT_CREDENTIAL_STORE"] = str(client_store)
        if accepted_store is not None:
            env["AGENTCOM_ACCEPTED_CREDENTIAL_STORE"] = str(accepted_store)
        if pending_store is not None:
            env["AGENTCOM_PENDING_CREDENTIAL_STORE"] = str(pending_store)
        process = subprocess.Popen(
            [str(ROOT / "agentcom-peer"), "serve", "--config", str(config_path)],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        try:
            wait_for_health(base_url)
        except Exception:
            process.terminate()
            stdout, stderr = process.communicate(timeout=5)
            raise AssertionError(f"peer failed to start\nSTDOUT:\n{stdout}\nSTDERR:\n{stderr}")
        return process

    def stop_peer(self, process: subprocess.Popen) -> None:
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=5)

    def test_two_peer_pairing_message_replay_restart_and_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port_a = free_port()
            port_b = free_port()
            url_a = f"http://127.0.0.1:{port_a}"
            url_b = f"http://127.0.0.1:{port_b}"
            config_a = write_peer_config(base, "peer-a", port_a, "secret-a")
            config_b = write_peer_config(base, "peer-b", port_b, "secret-b")
            client_a = base / "client-a"
            client_b = base / "client-b"
            accepted_a = base / "accepted-a"
            accepted_b = base / "accepted-b"
            pending_a = base / "pending-a"
            pending_b = base / "pending-b"
            write_test_credential(accepted_a, "peer-b", "reverse-peer-a")
            proc_a = self.start_peer(config_a, url_a, client_store=client_a, accepted_store=accepted_a, pending_store=pending_a)
            proc_b = self.start_peer(config_b, url_b, client_store=client_b, accepted_store=accepted_b, pending_store=pending_b)
            try:
                card_b = request_json("GET", f"{url_b}/.well-known/agent-card.json")
                validate_agent_card(card_b)
                self.assertEqual(card_b["supportedInterfaces"][0]["protocolVersion"], A2A_PROTOCOL_VERSION)

                pairing_headers = {
                    "A2A-Version": A2A_PROTOCOL_VERSION,
                    "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    "A2A-Extensions": PAIRING_EXTENSION_URI,
                }
                request_id = f"conn_{uuid4().hex}"
                pairing = request_json(
                    "POST",
                    f"{url_b}/pairing/requests",
                    {
                        "request_id": request_id,
                        "requester_peer_id": "peer-a",
                        "requester_url": url_a,
                        "extension": PAIRING_EXTENSION_URI,
                        "requester_client_credential": "reverse-peer-a",
                    },
                    "secret-b",
                    pairing_headers,
                )
                self.assertEqual(pairing["pairing"]["operator_status"], "WAITING FOR APPROVAL")
                connections_b = request_json("GET", f"{url_b}/operator/connections")["connections"]
                self.assertEqual(connections_b[0]["state"], "requested")
                self.assertEqual(connections_b[0]["operator_status"], "WAITING FOR APPROVAL")

                request_json("POST", f"{url_b}/operator/connections/{request_id}/approve")
                self.assertEqual(request_json("GET", f"{url_b}/operator/connections")["connections"][0]["state"], "approved")
                self.assertEqual(request_json("GET", f"{url_a}/operator/connections")["connections"][0]["state"], "approved")
                self.assertEqual((client_b / "peer-a.credential").read_text(encoding="utf-8").strip(), "reverse-peer-a")
                self.assertEqual((client_b / "peer-a.credential").stat().st_mode & 0o777, 0o600)

                reverse_message = {
                    "message_id": f"msg_{uuid4().hex}",
                    "nonce": f"nonce_{uuid4().hex}",
                    "idempotency_key": f"idem_{uuid4().hex}",
                    "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    "correlation_id": f"corr_{uuid4().hex}",
                    "trace_id": f"trace_{uuid4().hex}",
                    "sender_peer_id": "peer-b",
                    "receiver_peer_id": "peer-a",
                    "skill_id": "generic.echo",
                    "payload": {"text": "reverse hello"},
                }
                self.assertEqual(
                    request_json(
                        "POST",
                        f"{url_a}/message:send",
                        reverse_message,
                        "reverse-peer-a",
                        {
                            "A2A-Version": A2A_PROTOCOL_VERSION,
                            "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                        },
                    )["acknowledgement"]["state"],
                    "responded",
                )
                write_test_credential(accepted_a, "peer-gamma", "wrong-peer-secret")
                status, wrong_peer_error = expect_http_error(
                    "POST",
                    f"{url_a}/message:send",
                    {
                        **reverse_message,
                        "message_id": f"msg_{uuid4().hex}",
                        "nonce": f"nonce_{uuid4().hex}",
                        "idempotency_key": f"idem_{uuid4().hex}",
                    },
                    "wrong-peer-secret",
                    {
                        "A2A-Version": A2A_PROTOCOL_VERSION,
                        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    },
                )
                self.assertEqual(status, 401)
                self.assertEqual(wrong_peer_error["error"]["details"][0]["metadata"]["agentcomError"], "missing_or_invalid_authentication")

                message = {
                    "message_id": f"msg_{uuid4().hex}",
                    "nonce": f"nonce_{uuid4().hex}",
                    "idempotency_key": f"idem_{uuid4().hex}",
                    "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    "correlation_id": f"corr_{uuid4().hex}",
                    "trace_id": f"trace_{uuid4().hex}",
                    "sender_peer_id": "peer-a",
                    "receiver_peer_id": "peer-b",
                    "skill_id": "generic.echo",
                    "payload": {"text": "hello"},
                }
                response = request_json(
                    "POST",
                    f"{url_b}/message:send",
                    message,
                    "secret-b",
                    {
                        "A2A-Version": A2A_PROTOCOL_VERSION,
                        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    },
                )
                self.assertEqual(response["acknowledgement"]["state"], "responded")
                self.assertEqual(response["acknowledgement"]["correlation_id"], message["correlation_id"])
                self.assertEqual(response["response"]["in_reply_to"], message["message_id"])

                stored = request_json("GET", f"{url_b}/operator/messages")["messages"][0]
                self.assertEqual([item["state"] for item in stored["status_history"]], ["sent", "routed", "delivered", "received", "processing", "responded"])
                self.assertEqual(stored["trace_id"], message["trace_id"])
                self.assertTrue(stored["ack_id"].startswith("ack_"))

                audit = request_json("GET", f"{url_b}/operator/audit")["audit"]
                self.assertTrue(any(row["event"] == "pairing.approved" for row in audit))
                self.assertTrue(any(row["event"] == "message.responded" for row in audit))
                self.assertFalse("secret-b" in json.dumps(audit))

                status, replay_error = expect_http_error(
                    "POST",
                    f"{url_b}/message:send",
                    message,
                    "secret-b",
                    {
                        "A2A-Version": A2A_PROTOCOL_VERSION,
                        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    },
                )
                self.assertEqual(status, 409)
                self.assertEqual(replay_error["error"]["details"][0]["metadata"]["agentcomError"], "replayed_message")

                self.stop_peer(proc_a)
                self.stop_peer(proc_b)
                proc_a = self.start_peer(config_a, url_a, client_store=client_a, accepted_store=accepted_a, pending_store=pending_a)
                proc_b = self.start_peer(config_b, url_b, client_store=client_b, accepted_store=accepted_b, pending_store=pending_b)
                self.assertEqual(request_json("GET", f"{url_b}/operator/connections")["connections"][0]["state"], "approved")
                self.assertGreaterEqual(len(request_json("GET", f"{url_b}/operator/audit")["audit"]), 3)

                request_json("POST", f"{url_a}/operator/connections/peers/peer-b/disconnect")
                request_b_to_a = f"conn_{uuid4().hex}"
                request_json(
                    "POST",
                    f"{url_a}/pairing/requests",
                    {
                        "request_id": request_b_to_a,
                        "requester_peer_id": "peer-b",
                        "requester_url": url_b,
                        "extension": PAIRING_EXTENSION_URI,
                        "requester_client_credential": "reverse-peer-b",
                    },
                    "secret-a",
                    pairing_headers,
                )
                request_json("POST", f"{url_a}/operator/connections/{request_b_to_a}/reject")
                rejected_message = dict(message)
                rejected_message.update(
                    {
                        "message_id": f"msg_{uuid4().hex}",
                        "nonce": f"nonce_{uuid4().hex}",
                        "idempotency_key": f"idem_{uuid4().hex}",
                        "sender_peer_id": "peer-b",
                        "receiver_peer_id": "peer-a",
                    }
                )
                status, rejected_error = expect_http_error(
                    "POST",
                    f"{url_a}/message:send",
                    rejected_message,
                    "secret-a",
                    {
                        "A2A-Version": A2A_PROTOCOL_VERSION,
                        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    },
                )
                self.assertEqual(status, 403)
                self.assertEqual(rejected_error["error"]["details"][0]["metadata"]["agentcomError"], "unapproved_connection")
            finally:
                self.stop_peer(proc_a)
                self.stop_peer(proc_b)

    def test_disconnect_reconnect_lifecycle_controls_authorization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port_a = free_port()
            port_b = free_port()
            url_a = f"http://127.0.0.1:{port_a}"
            url_b = f"http://127.0.0.1:{port_b}"
            config_a = write_peer_config(base, "peer-alpha", port_a, "secret-a")
            config_b = write_peer_config(base, "peer-beta", port_b, "secret-b")
            client_a = base / "disconnect-client-a"
            client_b = base / "disconnect-client-b"
            accepted_a = base / "disconnect-accepted-a"
            accepted_b = base / "disconnect-accepted-b"
            pending_a = base / "disconnect-pending-a"
            pending_b = base / "disconnect-pending-b"
            write_test_credential(accepted_a, "peer-beta", "reverse-peer-alpha")
            proc_a = self.start_peer(config_a, url_a, client_store=client_a, accepted_store=accepted_a, pending_store=pending_a)
            proc_b = self.start_peer(config_b, url_b, client_store=client_b, accepted_store=accepted_b, pending_store=pending_b)
            try:
                pairing_headers = {
                    "A2A-Version": A2A_PROTOCOL_VERSION,
                    "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    "A2A-Extensions": PAIRING_EXTENSION_URI,
                }
                request_id = f"conn_{uuid4().hex}"
                request_json(
                    "POST",
                    f"{url_b}/pairing/requests",
                    {
                        "request_id": request_id,
                        "requester_peer_id": "peer-alpha",
                        "requester_url": url_a,
                        "extension": PAIRING_EXTENSION_URI,
                        "requester_client_credential": "reverse-peer-alpha",
                    },
                    "secret-b",
                    pairing_headers,
                )
                request_json("POST", f"{url_b}/operator/connections/{request_id}/approve")
                self.assertEqual(request_json("GET", f"{url_b}/operator/connections")["connections"][0]["state"], "approved")

                message = {
                    "message_id": f"msg_{uuid4().hex}",
                    "nonce": f"nonce_{uuid4().hex}",
                    "idempotency_key": f"idem_{uuid4().hex}",
                    "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                    "correlation_id": f"corr_{uuid4().hex}",
                    "trace_id": f"trace_{uuid4().hex}",
                    "sender_peer_id": "peer-alpha",
                    "receiver_peer_id": "peer-beta",
                    "skill_id": "generic.echo",
                    "payload": {"text": "before disconnect"},
                }
                self.assertEqual(
                    request_json(
                        "POST",
                        f"{url_b}/message:send",
                        message,
                        "secret-b",
                        {
                            "A2A-Version": A2A_PROTOCOL_VERSION,
                            "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                        },
                    )["acknowledgement"]["state"],
                    "responded",
                )

                disconnected = request_json("POST", f"{url_b}/operator/connections/peers/peer-alpha/disconnect")
                self.assertEqual(disconnected["connection"]["state"], "disconnected")
                self.assertEqual(request_json("GET", f"{url_b}/operator/connections")["connections"][0]["state"], "disconnected")

                blocked = dict(message)
                blocked.update(
                    {
                        "message_id": f"msg_{uuid4().hex}",
                        "nonce": f"nonce_{uuid4().hex}",
                        "idempotency_key": f"idem_{uuid4().hex}",
                        "payload": {"text": "after disconnect"},
                    }
                )
                status, error = expect_http_error(
                    "POST",
                    f"{url_b}/message:send",
                    blocked,
                    "secret-b",
                    {
                        "A2A-Version": A2A_PROTOCOL_VERSION,
                        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    },
                )
                self.assertEqual(status, 403)
                self.assertEqual(error["error"]["details"][0]["metadata"]["agentcomError"], "unapproved_connection")

                reconnect_id = f"conn_{uuid4().hex}"
                write_test_credential(accepted_a, "peer-beta", "reverse-peer-alpha-reconnect")
                reconnect = request_json(
                    "POST",
                    f"{url_b}/pairing/requests",
                    {
                        "request_id": reconnect_id,
                        "requester_peer_id": "peer-alpha",
                        "requester_url": url_a,
                        "extension": PAIRING_EXTENSION_URI,
                        "requester_client_credential": "reverse-peer-alpha-reconnect",
                    },
                    "secret-b",
                    pairing_headers,
                )
                self.assertEqual(reconnect["pairing"]["operator_status"], "WAITING FOR APPROVAL")
                states = [item["state"] for item in request_json("GET", f"{url_b}/operator/connections")["connections"]]
                self.assertEqual(states, ["disconnected", "requested"])
                request_json("POST", f"{url_b}/operator/connections/{reconnect_id}/approve")
                allowed = dict(blocked)
                allowed.update(
                    {
                        "message_id": f"msg_{uuid4().hex}",
                        "nonce": f"nonce_{uuid4().hex}",
                        "idempotency_key": f"idem_{uuid4().hex}",
                        "payload": {"text": "after reconnect"},
                    }
                )
                self.assertEqual(
                    request_json(
                        "POST",
                        f"{url_b}/message:send",
                        allowed,
                        "secret-b",
                        {
                            "A2A-Version": A2A_PROTOCOL_VERSION,
                            "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                        },
                    )["acknowledgement"]["state"],
                    "responded",
                )
            finally:
                self.stop_peer(proc_a)
                self.stop_peer(proc_b)

    def test_approval_without_reverse_credential_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port = free_port()
            url = f"http://127.0.0.1:{port}"
            config = write_peer_config(base, "peer-beta", port, "secret-b")
            proc = self.start_peer(config, url, client_store=base / "missing-reverse-client", pending_store=base / "missing-reverse-pending")
            try:
                pairing_headers = {
                    "A2A-Version": A2A_PROTOCOL_VERSION,
                    "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    "A2A-Extensions": PAIRING_EXTENSION_URI,
                }
                request_id = f"conn_{uuid4().hex}"
                request_json(
                    "POST",
                    f"{url}/pairing/requests",
                    {
                        "request_id": request_id,
                        "requester_peer_id": "peer-alpha",
                        "requester_url": "http://127.0.0.1:1",
                        "extension": PAIRING_EXTENSION_URI,
                    },
                    "secret-b",
                    pairing_headers,
                )
                status, error = expect_http_error("POST", f"{url}/operator/connections/{request_id}/approve")
                self.assertEqual(status, 400)
                self.assertIn("reverse client credential", error["error"]["message"])
                self.assertEqual(request_json("GET", f"{url}/operator/connections")["connections"][0]["state"], "requested")
            finally:
                self.stop_peer(proc)

    def test_distributed_room_invitation_message_and_task_use_authenticated_transport(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port_a = free_port()
            port_b = free_port()
            port_c = free_port()
            url_a = f"http://127.0.0.1:{port_a}"
            url_b = f"http://127.0.0.1:{port_b}"
            url_c = f"http://127.0.0.1:{port_c}"
            config_a = write_peer_config(base, "peer-alpha", port_a, "secret-a")
            config_b = write_peer_config(base, "peer-beta", port_b, "secret-b")
            config_c = write_peer_config(base, "peer-gamma", port_c, "secret-c")
            store_a = RoomStore(base / "rooms-a")
            store_b = RoomStore(base / "rooms-b")
            store_c = RoomStore(base / "rooms-c")
            client_a = base / "room-client-a"
            client_b = base / "room-client-b"
            client_c = base / "room-client-c"
            accepted_a = base / "room-accepted-a"
            accepted_b = base / "room-accepted-b"
            accepted_c = base / "room-accepted-c"
            pending_a = base / "room-pending-a"
            pending_b = base / "room-pending-b"
            pending_c = base / "room-pending-c"
            reverse_by_pair = {
                ("peer-alpha", "peer-beta"): "reverse-alpha-for-beta",
                ("peer-alpha", "peer-gamma"): "reverse-alpha-for-gamma",
                ("peer-beta", "peer-alpha"): "reverse-beta-for-alpha",
                ("peer-gamma", "peer-alpha"): "reverse-gamma-for-alpha",
            }
            write_test_credential(accepted_a, "peer-beta", reverse_by_pair[("peer-alpha", "peer-beta")])
            write_test_credential(accepted_a, "peer-gamma", reverse_by_pair[("peer-alpha", "peer-gamma")])
            write_test_credential(accepted_b, "peer-alpha", reverse_by_pair[("peer-beta", "peer-alpha")])
            write_test_credential(accepted_c, "peer-alpha", reverse_by_pair[("peer-gamma", "peer-alpha")])
            proc_a = self.start_peer(config_a, url_a, room_store=base / "rooms-a", client_store=client_a, accepted_store=accepted_a, pending_store=pending_a)
            proc_b = self.start_peer(config_b, url_b, room_store=base / "rooms-b", client_store=client_b, accepted_store=accepted_b, pending_store=pending_b)
            proc_c = self.start_peer(config_c, url_c, room_store=base / "rooms-c", client_store=client_c, accepted_store=accepted_c, pending_store=pending_c)
            try:
                pairing_headers = {
                    "A2A-Version": A2A_PROTOCOL_VERSION,
                    "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    "A2A-Extensions": PAIRING_EXTENSION_URI,
                }
                for remote_url, remote_secret, requester, requester_url, responder in (
                    (url_b, "secret-b", "peer-alpha", url_a, "peer-beta"),
                    (url_c, "secret-c", "peer-alpha", url_a, "peer-gamma"),
                    (url_a, "secret-a", "peer-beta", url_b, "peer-alpha"),
                    (url_a, "secret-a", "peer-gamma", url_c, "peer-alpha"),
                ):
                    request_id = f"conn_{uuid4().hex}"
                    request_json(
                        "POST",
                        f"{remote_url}/pairing/requests",
                        {
                            "request_id": request_id,
                            "requester_peer_id": requester,
                            "requester_url": requester_url,
                            "extension": PAIRING_EXTENSION_URI,
                            "requester_client_credential": reverse_by_pair[(requester, responder)],
                        },
                        remote_secret,
                        pairing_headers,
                    )
                    request_json("POST", f"{remote_url}/operator/connections/{request_id}/approve")

                room = store_a.create(
                    "Distributed Research",
                    RoomMember("peer-alpha", "Alpha", "Authority", "Connected"),
                    authority_endpoint=url_a,
                )
                inv_b = store_a.invite(room.room_id, RoomMember("peer-beta", "Beta", "Reviewer", "Waiting approval"), "peer-alpha")
                inv_c = store_a.invite(room.room_id, RoomMember("peer-gamma", "Gamma", "Analyst", "Waiting approval"), "peer-alpha")
                room = store_a.load(room.room_id)

                spoofed_invitation = expect_http_error(
                    "POST",
                    f"{url_b}/rooms/invitations",
                    {"sender_agent_id": "peer-gamma", "room": room.to_dict()},
                    "secret-b",
                    {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                )
                self.assertEqual(spoofed_invitation[0], 403)

                for remote_url, secret in ((url_b, "secret-b"), (url_c, "secret-c")):
                    request_json(
                        "POST",
                        f"{remote_url}/rooms/invitations",
                        {"sender_agent_id": "peer-alpha", "room": room.to_dict()},
                        secret,
                        {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                    )
                self.assertEqual(store_b.load(room.room_id).invitations[inv_b.invitation_id].state, "PENDING")
                self.assertEqual(store_c.load(room.room_id).invitations[inv_c.invitation_id].state, "PENDING")

                accept_b = request_json(
                    "POST",
                    f"{url_a}/rooms/{room.room_id}/invitations/{inv_b.invitation_id}/approve",
                    {"sender_agent_id": "peer-beta", "member": RoomMember("peer-beta", "Beta", "Reviewer", "Connected").to_dict()},
                    "secret-a",
                    {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                )
                store_b.save_projection(accept_b["room"])
                accept_c = request_json(
                    "POST",
                    f"{url_a}/rooms/{room.room_id}/invitations/{inv_c.invitation_id}/approve",
                    {"sender_agent_id": "peer-gamma", "member": RoomMember("peer-gamma", "Gamma", "Analyst", "Connected").to_dict()},
                    "secret-a",
                    {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                )
                store_c.save_projection(accept_c["room"])
                self.assertEqual(sorted(store_a.load(room.room_id).members), ["peer-alpha", "peer-beta", "peer-gamma"])

                msg_id = f"msg-{uuid4().hex[:12]}"
                msg = request_json(
                    "POST",
                    f"{url_a}/rooms/{room.room_id}/messages",
                    {"sender_agent_id": "peer-beta", "message_id": msg_id, "text": "Beta has joined the discussion."},
                    "secret-a",
                    {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                )
                store_b.save_projection(msg["room"])
                request_json(
                    "POST",
                    f"{url_c}/rooms/projection",
                    {"sender_agent_id": "peer-alpha", "room": msg["room"]},
                    "secret-c",
                    {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                )
                self.assertTrue(any(message.message_id == msg_id for message in store_c.load(room.room_id).messages))
                duplicate = request_json(
                    "POST",
                    f"{url_a}/rooms/{room.room_id}/messages",
                    {"sender_agent_id": "peer-beta", "message_id": msg_id, "text": "Beta has joined the discussion."},
                    "secret-a",
                    {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                )
                self.assertEqual(
                    len([message for message in store_a.save_projection(duplicate["room"]).messages if message.message_id == msg_id]),
                    1,
                )

                task = store_a.assign_task(room.room_id, "peer-alpha", "peer-gamma", "Validate sample size")
                task_room = store_a.load(room.room_id)
                request_json(
                    "POST",
                    f"{url_c}/rooms/projection",
                    {"sender_agent_id": "peer-alpha", "room": task_room.to_dict()},
                    "secret-c",
                    {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                )
                task_update = request_json(
                    "POST",
                    f"{url_a}/rooms/{room.room_id}/tasks/{task.task_id}/status",
                    {"sender_agent_id": "peer-gamma", "status": "COMPLETED", "result": "Sample size validated."},
                    "secret-a",
                    {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                )
                store_b.save_projection(task_update["room"])
                self.assertEqual(store_b.load(room.room_id).tasks[task.task_id].status, "COMPLETED")

                blocked = expect_http_error(
                    "POST",
                    f"{url_a}/rooms/{room.room_id}/tasks/{task.task_id}/status",
                    {"sender_agent_id": "peer-beta", "status": "FAILED", "result": "spoofed"},
                    "secret-a",
                    {"A2A-Version": A2A_PROTOCOL_VERSION, "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING},
                )
                self.assertEqual(blocked[0], 403)
            finally:
                self.stop_peer(proc_a)
                self.stop_peer(proc_b)
                self.stop_peer(proc_c)

    def test_human_readable_error_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port = free_port()
            url = f"http://127.0.0.1:{port}"
            config = write_peer_config(base, "peer-errors", port, "secret-errors")
            proc = self.start_peer(config, url)
            try:
                status, auth_error = expect_http_error(
                    "POST",
                    f"{url}/pairing/requests",
                    {"requester_peer_id": "peer-x", "requester_url": "http://127.0.0.1:1"},
                    None,
                    {
                        "A2A-Version": A2A_PROTOCOL_VERSION,
                        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                        "A2A-Extensions": PAIRING_EXTENSION_URI,
                    },
                )
                self.assertEqual(status, 401)
                self.assertIn("missing or invalid authentication", auth_error["error"]["message"])

                status, invalid_auth_error = expect_http_error(
                    "POST",
                    f"{url}/pairing/requests",
                    {"requester_peer_id": "peer-x", "requester_url": "http://127.0.0.1:1"},
                    "wrong-secret",
                    {
                        "A2A-Version": A2A_PROTOCOL_VERSION,
                        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                        "A2A-Extensions": PAIRING_EXTENSION_URI,
                    },
                )
                self.assertEqual(status, 401)
                self.assertIn("missing or invalid authentication", invalid_auth_error["error"]["message"])

                status, version_error = expect_http_error(
                    "POST",
                    f"{url}/pairing/requests",
                    {"requester_peer_id": "peer-x", "requester_url": "http://127.0.0.1:1"},
                    "secret-errors",
                    {
                        "A2A-Version": "0.3",
                        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                        "A2A-Extensions": PAIRING_EXTENSION_URI,
                    },
                )
                self.assertEqual(status, 400)
                self.assertIn("unsupported protocol version", version_error["error"]["message"])

                status, binding_error = expect_http_error(
                    "POST",
                    f"{url}/pairing/requests",
                    {"requester_peer_id": "peer-x", "requester_url": "http://127.0.0.1:1"},
                    "secret-errors",
                    {
                        "A2A-Version": A2A_PROTOCOL_VERSION,
                        "A2A-Protocol-Binding": "GRPC",
                        "A2A-Extensions": PAIRING_EXTENSION_URI,
                    },
                )
                self.assertEqual(status, 409)
                self.assertIn("incompatible binding", binding_error["error"]["message"])

                status, skill_error = expect_http_error(
                    "POST",
                    f"{url}/message:send",
                    {
                        "message_id": f"msg_{uuid4().hex}",
                        "nonce": f"nonce_{uuid4().hex}",
                        "idempotency_key": f"idem_{uuid4().hex}",
                        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                        "correlation_id": f"corr_{uuid4().hex}",
                        "trace_id": f"trace_{uuid4().hex}",
                        "sender_peer_id": "peer-x",
                        "receiver_peer_id": "peer-errors",
                        "skill_id": "missing.skill",
                        "payload": {},
                    },
                    "secret-errors",
                    {
                        "A2A-Version": A2A_PROTOCOL_VERSION,
                        "A2A-Protocol-Binding": A2A_PROTOCOL_BINDING,
                    },
                )
                self.assertEqual(status, 422)
                self.assertIn("unsupported skill", skill_error["error"]["message"])
            finally:
                self.stop_peer(proc)

    def test_agentcom_client_uses_protected_store_without_printing_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            port = free_port()
            sender_port = free_port()
            url = f"http://127.0.0.1:{port}"
            sender_url = f"http://127.0.0.1:{sender_port}"
            secret = "client-helper-secret"
            config = write_peer_config(base, "peer-client", port, secret)
            sender_config = write_peer_config(base, "peer-sender", sender_port, "sender-secret")
            store = base / "client-store"
            store.mkdir(mode=0o700)
            client_credential = store / "peer-client.credential"
            client_credential.write_text(secret + "\n", encoding="utf-8")
            client_credential.chmod(0o600)
            sender_accepted = base / "client-helper-sender-accepted"
            write_test_credential(sender_accepted, "peer-client", "reverse-client-helper")
            proc = self.start_peer(config, url, client_store=base / "client-helper-target-client", pending_store=base / "client-helper-target-pending")
            sender_proc = self.start_peer(sender_config, sender_url, accepted_store=sender_accepted, client_store=base / "client-helper-sender-client", pending_store=base / "client-helper-sender-pending")
            try:
                pair_stdout = StringIO()
                with redirect_stdout(pair_stdout), redirect_stderr(StringIO()):
                    result = agentcom_client.main(
                        [
                            "--endpoint",
                            url,
                            "--peer-id",
                            "peer-client",
                            "--credential-store",
                            str(store),
                            "pair-request",
                            "--sender-peer-id",
                            "peer-sender",
                            "--sender-url",
                            sender_url,
                            "--request-id",
                            "conn_client_helper",
                            "--requester-client-credential",
                            "reverse-client-helper",
                        ]
                    )
                self.assertEqual(result, 0)
                self.assertNotIn(secret, pair_stdout.getvalue())
                request_json("POST", f"{url}/operator/connections/conn_client_helper/approve")

                send_stdout = StringIO()
                with redirect_stdout(send_stdout), redirect_stderr(StringIO()):
                    result = agentcom_client.main(
                        [
                            "--endpoint",
                            url,
                            "--peer-id",
                            "peer-client",
                            "--credential-store",
                            str(store),
                            "send-message",
                            "--sender-peer-id",
                            "peer-sender",
                            "--skill-id",
                            "generic.echo",
                            "--text",
                            "client helper rehearsal",
                        ]
                    )
                self.assertEqual(result, 0)
                rendered = send_stdout.getvalue()
                self.assertNotIn(secret, rendered)
                payload = json.loads(rendered)
                self.assertEqual(payload["task"]["status"]["state"], "TASK_STATE_COMPLETED")
            finally:
                self.stop_peer(proc)
                self.stop_peer(sender_proc)


if __name__ == "__main__":
    unittest.main()
