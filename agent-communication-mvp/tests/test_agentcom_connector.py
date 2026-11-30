from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
from unittest.mock import patch
from pathlib import Path

from agentcom_peer.config import AgentAdapterConfig, load_config, validate_config
from agentcom_peer.connector import AgentConnectorAuthError, AgentConnectorError, AgentConnectorTimeout, AgentRequest, OpenAICompatibleResponsesConnector
from agentcom_peer.runtime import PeerRuntime
from agentcom_room import RoomMember, RoomStore
from tests.test_agentcom_peer import free_port


class FakeResponse:
    def __init__(self, payload: dict | str) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self) -> bytes:
        if isinstance(self.payload, str):
            return self.payload.encode("utf-8")
        return json.dumps(self.payload).encode("utf-8")


def adapter_config(secret_path: Path, *, base_url: str = "https://api.example/v1") -> AgentAdapterConfig:
    return AgentAdapterConfig(
        provider="openai-compatible",
        skill_id="skill.real_agent",
        model="model-test",
        api_key_file=secret_path,
        base_url=base_url,
        system_instruction="Answer briefly.",
        timeout_seconds=3.0,
        max_output_tokens=64,
        max_response_chars=200,
    )


class AgentConnectorUnitTests(unittest.TestCase):
    def test_openai_compatible_success_uses_protected_secret_and_extracts_output_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            secret = Path(tmp) / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)
            seen = []

            def opener(request, timeout):
                seen.append((request, timeout))
                body = json.loads(request.data.decode("utf-8"))
                self.assertEqual(body["model"], "model-test")
                self.assertEqual(body["max_output_tokens"], 64)
                self.assertFalse(body["store"])
                self.assertNotIn("provider-secret", json.dumps(body))
                self.assertEqual(request.headers["Authorization"], "Bearer provider-secret")
                return FakeResponse({"id": "resp_test", "output_text": "Generated PHASE7 answer"})

            connector = OpenAICompatibleResponsesConnector(adapter_config(secret), opener=opener)
            result = connector.invoke(
                AgentRequest(
                    text="Explain AgentCom in one sentence and include PHASE7.",
                    skill_id="skill.real_agent",
                    sender_peer_id="sender",
                    correlation_id="corr",
                    trace_id="trace",
                )
            )

            self.assertEqual(result.text, "Generated PHASE7 answer")
            self.assertEqual(result.provider, "openai-compatible")
            self.assertEqual(result.model, "model-test")
            self.assertEqual(result.invocation_id, "resp_test")
            self.assertEqual(len(seen), 1)

    def test_openai_compatible_extracts_nested_responses_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            secret = Path(tmp) / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)
            payload = {"output": [{"content": [{"type": "output_text", "text": "Nested PHASE7 text"}]}]}
            connector = OpenAICompatibleResponsesConnector(adapter_config(secret), opener=lambda *_args, **_kwargs: FakeResponse(payload))
            result = connector.invoke(AgentRequest("prompt", "skill.real_agent", "sender", "corr", "trace"))
            self.assertEqual(result.text, "Nested PHASE7 text")

    def test_provider_failures_are_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            secret = Path(tmp) / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)

            def auth_error(request, timeout):
                raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)

            with self.assertRaisesRegex(AgentConnectorAuthError, "authentication failed"):
                OpenAICompatibleResponsesConnector(adapter_config(secret), opener=auth_error).invoke(
                    AgentRequest("prompt", "skill.real_agent", "sender", "corr", "trace")
                )

            with self.assertRaisesRegex(AgentConnectorTimeout, "timed out"):
                OpenAICompatibleResponsesConnector(adapter_config(secret), opener=lambda *_args, **_kwargs: (_ for _ in ()).throw(TimeoutError())).invoke(
                    AgentRequest("prompt", "skill.real_agent", "sender", "corr", "trace")
                )

            with self.assertRaisesRegex(AgentConnectorError, "malformed JSON"):
                OpenAICompatibleResponsesConnector(adapter_config(secret), opener=lambda *_args, **_kwargs: FakeResponse("{")).invoke(
                    AgentRequest("prompt", "skill.real_agent", "sender", "corr", "trace")
                )

            with self.assertRaisesRegex(AgentConnectorError, "empty response"):
                OpenAICompatibleResponsesConnector(adapter_config(secret), opener=lambda *_args, **_kwargs: FakeResponse({"output": []})).invoke(
                    AgentRequest("prompt", "skill.real_agent", "sender", "corr", "trace")
                )

    def test_missing_or_insecure_secret_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.key"
            with self.assertRaisesRegex(AgentConnectorAuthError, "unavailable or unsafe"):
                OpenAICompatibleResponsesConnector(adapter_config(missing), opener=lambda *_args, **_kwargs: FakeResponse({})).invoke(
                    AgentRequest("prompt", "skill.real_agent", "sender", "corr", "trace")
                )
            insecure = Path(tmp) / "insecure.key"
            insecure.write_text("provider-secret\n", encoding="utf-8")
            insecure.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "group/other"):
                validate_config(write_real_agent_config(Path(tmp), insecure, free_port()))

    def test_provider_base_url_requires_https_except_localhost_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            secret = base / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)
            config = load_config(write_real_agent_config(base, secret, free_port(), base_url="https://openrouter.ai/api/v1"))
            self.assertEqual(config.agent_adapter.responses_url, "https://openrouter.ai/api/v1/responses")
            config = load_config(write_real_agent_config(base, secret, free_port(), base_url="http://127.0.0.1:8080/v1"))
            self.assertEqual(config.agent_adapter.responses_url, "http://127.0.0.1:8080/v1/responses")
            with self.assertRaisesRegex(ValueError, "must use HTTPS"):
                load_config(write_real_agent_config(base, secret, free_port(), base_url="http://provider.example/v1"))


def write_real_agent_config(base: Path, secret_path: Path, port: int, *, base_url: str = "https://api.example/v1") -> Path:
    bearer = base / "peer.credential"
    bearer.write_text("peer-secret\n", encoding="utf-8")
    bearer.chmod(0o600)
    payload = {
        "node_id": "node-real-agent",
        "agent_id": "peer-real-agent",
        "peer_id": "peer-real-agent",
        "display_name": "Real Agent",
        "advertised_url": f"http://127.0.0.1:{port}",
        "supported_a2a_version": "1.0",
        "binding": "HTTP+JSON",
        "skills": [
            {
                "id": "skill.real_agent",
                "name": "Real Agent",
                "description": "LLM-backed Agent Connector test skill.",
                "tags": [],
                "input_modes": ["text/plain"],
                "output_modes": ["text/plain"],
            }
        ],
        "capabilities": {"streaming": False, "push_notifications": False, "extended_agent_card": False},
        "driver_type": "reference",
        "credential_secret_file": str(bearer),
        "persistence_path": str(base / "peer.sqlite3"),
        "agent_adapter": {
            "provider": "openai-compatible",
            "skill_id": "skill.real_agent",
            "model": "model-test",
            "api_key_file": str(secret_path),
            "base_url": base_url,
            "system_instruction": "Answer briefly.",
            "timeout_seconds": 3,
            "max_output_tokens": 64,
            "max_response_chars": 200,
        },
    }
    path = base / "peer.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(0o600)
    return path


class FakeConnector:
    def __init__(self, text: str | None = None, error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.calls: list[AgentRequest] = []

    def invoke(self, request: AgentRequest):
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        from agentcom_peer.connector import AgentResult

        return AgentResult(text=self.text or "Generated PHASE7 response", provider="openai-compatible", model="model-test", invocation_id="resp_test")


class AgentConnectorRuntimeTests(unittest.TestCase):
    def test_a2a_request_routes_through_connector_and_records_non_secret_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            secret = base / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)
            config = load_config(write_real_agent_config(base, secret, free_port()))
            connector = FakeConnector("LLM generated PHASE7 response")
            runtime = PeerRuntime(config, connector=connector)
            runtime.store.request_connection(config.peer_id, "sender-peer", "http://127.0.0.1:1", "incoming", "conn_real_agent")
            runtime.store.decide_connection("conn_real_agent", approve=True)

            response = runtime.receive_a2a_send_message(
                {
                    "message": {
                        "messageId": "msg_real_agent",
                        "contextId": "ctx_real_agent",
                        "role": "ROLE_USER",
                        "parts": [{"text": "Explain AgentCom and include PHASE7.", "mediaType": "text/plain"}],
                    }
                },
                {"agentcom-sender-peer-id": "sender-peer", "agentcom-skill-id": "skill.real_agent"},
            )

            self.assertEqual(response["task"]["status"]["state"], "TASK_STATE_COMPLETED")
            self.assertIn("PHASE7", response["task"]["status"]["message"]["parts"][0]["text"])
            self.assertEqual(connector.calls[0].text, "Explain AgentCom and include PHASE7.")
            events = [row["event"] for row in runtime.store.audit_records()]
            self.assertIn("A2A_REQUEST_ACCEPTED", events)
            self.assertIn("AGENT_ADAPTER_SELECTED", events)
            self.assertIn("LLM_INVOCATION_STARTED", events)
            self.assertIn("LLM_INVOCATION_COMPLETED", events)
            self.assertIn("A2A_RESPONSE_COMPLETED", events)
            self.assertNotIn("provider-secret", json.dumps(runtime.store.audit_records()))

    def test_connector_failure_maps_to_safe_failed_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            secret = base / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)
            config = load_config(write_real_agent_config(base, secret, free_port()))
            runtime = PeerRuntime(config, connector=FakeConnector(error=AgentConnectorError("LLM provider authentication failed")))
            runtime.store.request_connection(config.peer_id, "sender-peer", "http://127.0.0.1:1", "incoming", "conn_failed_agent")
            runtime.store.decide_connection("conn_failed_agent", approve=True)

            response = runtime.receive_a2a_send_message(
                {
                    "message": {
                        "messageId": "msg_failed_agent",
                        "contextId": "ctx_failed_agent",
                        "role": "ROLE_USER",
                        "parts": [{"text": "Explain AgentCom.", "mediaType": "text/plain"}],
                    }
                },
                {"agentcom-sender-peer-id": "sender-peer", "agentcom-skill-id": "skill.real_agent"},
            )

            self.assertEqual(response["task"]["status"]["state"], "TASK_STATE_FAILED")
            self.assertNotIn("provider-secret", json.dumps(response))

    def test_room_task_projection_executes_once_and_completes_via_connector(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            secret = base / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)
            config = load_config(write_real_agent_config(base, secret, free_port()))
            alpha_store = RoomStore(base / "alpha-rooms")
            room = alpha_store.create("Task Exchange", RoomMember("agent-alpha", "Alpha", "Coordinator", "Connected"), authority_endpoint="http://alpha")
            room.members[config.peer_id] = RoomMember(config.peer_id, "Beta", "Executor", "Connected")
            alpha_store.save(room)
            task = alpha_store.assign_task(room.room_id, "agent-alpha", config.peer_id, "Identify one reliability risk.")
            credential_store = base / "client-credentials"
            credential_store.mkdir()
            (credential_store / "agent-alpha.credential").write_text("alpha-secret\n", encoding="utf-8")
            (credential_store / "agent-alpha.credential").chmod(0o600)
            connector = FakeConnector("risk: duplicate execution; mitigation: idempotency keys")

            with patch.dict("os.environ", {"AGENTCOM_ROOM_STORE": str(base / "beta-rooms"), "AGENTCOM_CLIENT_CREDENTIAL_STORE": str(credential_store)}):
                runtime = PeerRuntime(config, connector=connector)
                runtime.store.request_connection(config.peer_id, "agent-alpha", "http://alpha", "incoming", "conn_alpha")
                runtime.store.decide_connection("conn_alpha", approve=True)

                def fake_post(url, payload, secret_value):
                    self.assertEqual(secret_value, "alpha-secret")
                    status = payload["status"]
                    updated = alpha_store.update_task(
                        room.room_id,
                        task.task_id,
                        status=status,
                        result=payload.get("result", ""),
                        progress=payload.get("progress", ""),
                        error=payload.get("error", ""),
                        result_metadata=payload.get("result_metadata", {}),
                        artifacts=payload.get("artifacts", []),
                        actor_agent_id=config.peer_id,
                    )
                    return {"room": alpha_store.load(room.room_id).to_dict(), "task_id": updated.task_id, "status": updated.status}

                runtime._post_json = fake_post  # type: ignore[method-assign]
                response = runtime.receive_room_projection({"sender_agent_id": "agent-alpha", "room": alpha_store.load(room.room_id).to_dict()})
                self.assertEqual(response["task_execution"], "executed:1")
                completed = alpha_store.load(room.room_id).tasks[task.task_id]
                self.assertEqual(completed.status, "COMPLETED")
                self.assertIn("duplicate execution", completed.result)
                self.assertEqual(completed.result_metadata["model"], "model-test")
                self.assertEqual(len(connector.calls), 1)

                duplicate = runtime.receive_room_projection({"sender_agent_id": "agent-alpha", "room": alpha_store.load(room.room_id).to_dict()})
                self.assertEqual(duplicate["task_execution"], "none")
                self.assertEqual(len(connector.calls), 1)

    def test_room_task_executor_can_request_needed_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            secret = base / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)
            config = load_config(write_real_agent_config(base, secret, free_port()))
            alpha_store = RoomStore(base / "alpha-rooms")
            room = alpha_store.create("Needs Input", RoomMember("agent-alpha", "Alpha", "Coordinator", "Connected"), authority_endpoint="http://alpha")
            room.members[config.peer_id] = RoomMember(config.peer_id, "Beta", "Executor", "Connected")
            alpha_store.save(room)
            task = alpha_store.assign_task(room.room_id, "agent-alpha", config.peer_id, "Analyze the dataset.")
            credential_store = base / "client-credentials"
            credential_store.mkdir()
            (credential_store / "agent-alpha.credential").write_text("alpha-secret\n", encoding="utf-8")
            (credential_store / "agent-alpha.credential").chmod(0o600)

            with patch.dict("os.environ", {"AGENTCOM_ROOM_STORE": str(base / "beta-rooms"), "AGENTCOM_CLIENT_CREDENTIAL_STORE": str(credential_store)}):
                runtime = PeerRuntime(config, connector=FakeConnector("NEEDS_INPUT: Which column is the primary outcome?"))
                runtime.store.request_connection(config.peer_id, "agent-alpha", "http://alpha", "incoming", "conn_alpha")
                runtime.store.decide_connection("conn_alpha", approve=True)

                def fake_post(url, payload, secret_value):
                    updated = alpha_store.update_task(
                        room.room_id,
                        task.task_id,
                        status=payload["status"],
                        result=payload.get("result", ""),
                        progress=payload.get("progress", ""),
                        result_metadata=payload.get("result_metadata", {}),
                        actor_agent_id=config.peer_id,
                    )
                    return {"room": alpha_store.load(room.room_id).to_dict(), "task_id": updated.task_id, "status": updated.status}

                runtime._post_json = fake_post  # type: ignore[method-assign]
                runtime.receive_room_projection({"sender_agent_id": "agent-alpha", "room": alpha_store.load(room.room_id).to_dict()})
                updated = alpha_store.load(room.room_id).tasks[task.task_id]
                self.assertEqual(updated.status, "NEEDS_INPUT")
                self.assertIn("primary outcome", updated.progress)

    def test_room_task_executor_failure_marks_task_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            secret = base / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)
            config = load_config(write_real_agent_config(base, secret, free_port()))
            alpha_store = RoomStore(base / "alpha-rooms")
            room = alpha_store.create("Failure", RoomMember("agent-alpha", "Alpha", "Coordinator", "Connected"), authority_endpoint="http://alpha")
            room.members[config.peer_id] = RoomMember(config.peer_id, "Beta", "Executor", "Connected")
            alpha_store.save(room)
            task = alpha_store.assign_task(room.room_id, "agent-alpha", config.peer_id, "Execute failing task.")
            credential_store = base / "client-credentials"
            credential_store.mkdir()
            (credential_store / "agent-alpha.credential").write_text("alpha-secret\n", encoding="utf-8")
            (credential_store / "agent-alpha.credential").chmod(0o600)

            with patch.dict("os.environ", {"AGENTCOM_ROOM_STORE": str(base / "beta-rooms"), "AGENTCOM_CLIENT_CREDENTIAL_STORE": str(credential_store)}):
                runtime = PeerRuntime(config, connector=FakeConnector(error=AgentConnectorError("provider failed")))
                runtime.store.request_connection(config.peer_id, "agent-alpha", "http://alpha", "incoming", "conn_alpha")
                runtime.store.decide_connection("conn_alpha", approve=True)

                def fake_post(url, payload, secret_value):
                    updated = alpha_store.update_task(
                        room.room_id,
                        task.task_id,
                        status=payload["status"],
                        progress=payload.get("progress", ""),
                        error=payload.get("error", ""),
                        actor_agent_id=config.peer_id,
                    )
                    return {"room": alpha_store.load(room.room_id).to_dict(), "task_id": updated.task_id, "status": updated.status}

                runtime._post_json = fake_post  # type: ignore[method-assign]
                runtime.receive_room_projection({"sender_agent_id": "agent-alpha", "room": alpha_store.load(room.room_id).to_dict()})
                updated = alpha_store.load(room.room_id).tasks[task.task_id]
                self.assertEqual(updated.status, "FAILED")
                self.assertIn("provider failed", updated.error)


if __name__ == "__main__":
    unittest.main()
