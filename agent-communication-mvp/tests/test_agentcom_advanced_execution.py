from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentcom_artifacts import ArtifactStore
from agentcom_peer.config import load_config
from agentcom_peer.runtime import PeerRuntime
from agentcom_room import RoomMember, RoomStore
from agentcom_tools import can_execute_csv_analysis, execute_csv_analysis
from tests.test_agentcom_connector import FakeConnector, write_real_agent_config
from tests.test_agentcom_peer import free_port


CSV_SAMPLE = """month,revenue,cost
Jan,100,80
Feb,135,86
Mar,175,93
Apr,210,102
"""


class AgentComAdvancedExecutionTests(unittest.TestCase):
    def test_csv_tool_generates_real_events_and_artifact_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp) / "rooms")
            room = store.create("Advanced Work", RoomMember("agent-alpha", "Alpha", "Coordinator", "Connected"))
            room.members["agent-beta"] = RoomMember("agent-beta", "Beta", "Data analysis, CSV processing, chart generation", "Connected")
            store.save(room)
            task = store.assign_task(
                room.room_id,
                "agent-alpha",
                "agent-beta",
                "Analyze this dataset, identify trends, generate a visualization, and prepare a concise report.",
                expected_output="Markdown report with CSV, JSON, and PNG artifacts.",
                inputs={"csv": CSV_SAMPLE},
            )

            self.assertTrue(can_execute_csv_analysis(task))
            result = execute_csv_analysis(task, agent_id="agent-beta")
            self.assertIn("# Dataset Analysis Report", result.result)
            self.assertEqual(result.result_metadata["executor"], "csv_analysis_tool")
            self.assertGreaterEqual(len(result.execution_events), 6)
            content_types = {item["content_type"] for item in result.artifact_payloads}
            self.assertIn("image/png", content_types)
            self.assertIn("text/csv", content_types)
            png_payload = next(item for item in result.artifact_payloads if item["content_type"] == "image/png")
            self.assertTrue(base64.b64decode(png_payload["data_base64"]).startswith(b"\x89PNG\r\n\x1a\n"))

    def test_artifact_store_deduplicates_and_rejects_unsafe_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ArtifactStore(Path(tmp) / "artifacts")
            first = store.put_bytes(
                task_id="task-alpha",
                root_task_id="task-alpha",
                producer_agent_id="agent-beta",
                name="../report.md",
                content_type="text/markdown",
                data=b"# Report\n",
            )
            second = store.put_bytes(
                task_id="task-alpha",
                root_task_id="task-alpha",
                producer_agent_id="agent-beta",
                name="../report.md",
                content_type="text/markdown",
                data=b"# Report\n",
            )
            self.assertEqual(first.artifact_id, second.artifact_id)
            self.assertNotIn("..", first.name)
            metadata, data = store.read(first.artifact_id)
            self.assertEqual(data, b"# Report\n")
            self.assertEqual(metadata["sha256"], first.sha256)
            with self.assertRaises(ValueError):
                store.put_bytes(
                    task_id="task-alpha",
                    root_task_id="task-alpha",
                    producer_agent_id="agent-beta",
                    name="unsafe.bin",
                    content_type="application/octet-stream",
                    data=b"unsafe",
                )

    def test_room_task_persists_inputs_execution_events_and_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp) / "rooms")
            room = store.create("Persistence", RoomMember("agent-alpha", "Alpha", "Coordinator", "Connected"))
            room.members["agent-beta"] = RoomMember("agent-beta", "Beta", "Executor", "Connected")
            store.save(room)
            task = store.assign_task(room.room_id, "agent-alpha", "agent-beta", "Analyze CSV", inputs={"csv": CSV_SAMPLE})
            updated = store.update_task(
                room.room_id,
                task.task_id,
                status="COMPLETED",
                result="# Done",
                artifacts=[{"artifact_id": "artifact-one", "name": "report.md", "content_type": "text/markdown"}],
                execution_events=[{"event_id": "exec-one", "type": "EXECUTION_COMPLETED", "summary": "Done"}],
            )
            loaded = store.load(room.room_id).tasks[task.task_id]
            self.assertEqual(loaded.inputs["csv"], CSV_SAMPLE)
            self.assertEqual(loaded.progress, "Execution completed successfully.")
            self.assertEqual(loaded.history[-1]["detail"], "Task completed successfully.")
            self.assertEqual(loaded.artifacts, updated.artifacts)
            self.assertEqual(loaded.execution_events, updated.execution_events)
            self.assertNotIn("# Done", json.dumps(loaded.history))

    def test_peer_runtime_executes_csv_task_once_and_sends_artifact_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            secret = base / "llm.key"
            secret.write_text("provider-secret\n", encoding="utf-8")
            secret.chmod(0o600)
            config = load_config(write_real_agent_config(base, secret, free_port()))
            alpha_store = RoomStore(base / "alpha-rooms")
            room = alpha_store.create("Tool Work", RoomMember("agent-alpha", "Alpha", "Coordinator", "Connected"), authority_endpoint="http://alpha")
            room.members[config.peer_id] = RoomMember(config.peer_id, "Beta", "CSV analysis and chart generation", "Connected")
            alpha_store.save(room)
            task = alpha_store.assign_task(
                room.room_id,
                "agent-alpha",
                config.peer_id,
                "Analyze this CSV dataset and generate a chart.",
                inputs={"csv": CSV_SAMPLE},
            )
            credential_store = base / "client-credentials"
            credential_store.mkdir()
            (credential_store / "agent-alpha.credential").write_text("alpha-secret\n", encoding="utf-8")
            (credential_store / "agent-alpha.credential").chmod(0o600)
            payloads: list[dict] = []

            with patch.dict("os.environ", {"AGENTCOM_ROOM_STORE": str(base / "beta-rooms"), "AGENTCOM_CLIENT_CREDENTIAL_STORE": str(credential_store), "AGENTCOM_ARTIFACT_STORE": str(base / "beta-artifacts")}):
                runtime = PeerRuntime(config, connector=FakeConnector("unused"))
                runtime.store.request_connection(config.peer_id, "agent-alpha", "http://alpha", "incoming", "conn_alpha")
                runtime.store.decide_connection("conn_alpha", approve=True)

                def fake_post(_url, payload, _secret_value):
                    payloads.append(payload)
                    updated = alpha_store.update_task(
                        room.room_id,
                        task.task_id,
                        status=payload["status"],
                        result=payload.get("result", ""),
                        progress=payload.get("progress", ""),
                        result_metadata=payload.get("result_metadata", {}),
                        artifacts=payload.get("artifacts", []),
                        execution_events=payload.get("execution_events", []),
                        actor_agent_id=config.peer_id,
                    )
                    return {"room": alpha_store.load(room.room_id).to_dict(), "task_id": updated.task_id, "status": updated.status}

                runtime._post_json = fake_post  # type: ignore[method-assign]
                self.assertEqual(runtime.receive_room_projection({"sender_agent_id": "agent-alpha", "room": alpha_store.load(room.room_id).to_dict()})["task_execution"], "executed:1")
                completed = alpha_store.load(room.room_id).tasks[task.task_id]
                self.assertEqual(completed.status, "COMPLETED")
                self.assertEqual(completed.result_metadata["executor"], "csv_analysis_tool")
                self.assertTrue(completed.execution_events)
                self.assertTrue(completed.artifacts)
                final_payload = payloads[-1]
                self.assertTrue(final_payload["artifact_payloads"])
                self.assertTrue(any(item["content_type"] == "image/png" for item in final_payload["artifact_payloads"]))
                self.assertEqual(runtime.receive_room_projection({"sender_agent_id": "agent-alpha", "room": alpha_store.load(room.room_id).to_dict()})["task_execution"], "none")


if __name__ == "__main__":
    unittest.main()
