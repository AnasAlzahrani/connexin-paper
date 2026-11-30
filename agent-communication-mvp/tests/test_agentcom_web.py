from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from agentcom_artifacts import ArtifactStore
from agentcom_product import AgentRegistry, KnownAgent
from agentcom_room import RoomMember, RoomStore
from agentcom_web import AgentComWebServer, WebContext, canonical_web_agents, task_payload


def add_member(store: RoomStore, room_id: str, member: RoomMember) -> None:
    room = store.load(room_id)
    room.members[member.agent_id] = member
    store.save(room)


def write_install(root: Path, *, agent_id: str = "agent-alpha", display_name: str = "Alpha", model: str = "provider/model-a") -> None:
    runtime = root / "runtime"
    credentials = runtime / "credentials"
    credentials.mkdir(parents=True)
    key = credentials / "llm-api.key"
    key.write_text("test-secret\n", encoding="utf-8")
    key.chmod(0o600)
    config = {
        "agent_id": agent_id,
        "display_name": display_name,
        "advertised_url": "http://127.0.0.1:19001",
        "skills": [{"id": "skill.alpha", "description": "Coordinates work."}],
        "agent_adapter": {
            "provider": "openai-compatible",
            "skill_id": "skill.alpha",
            "model": model,
            "api_key_file": str(key),
            "base_url": "https://example.test/v1",
        },
    }
    config_path = runtime / "peer.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    manifest = root / ".agentcom-install.json"
    manifest.write_text(json.dumps({"config_path": str(config_path), "release_id": "test-release", "runtime_dir": str(runtime)}), encoding="utf-8")
    manifest.chmod(0o600)


class AgentComWebApiTests(unittest.TestCase):
    def start_server(self, base: Path) -> tuple[AgentComWebServer, str]:
        context = WebContext(
            install_root=base / "install",
            registry=base / "agents.json",
            room_store=base / "rooms",
            credential_store=base / "credentials",
            static_root=Path.cwd() / "ui",
        )
        server = AgentComWebServer(("127.0.0.1", 0), context)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        return server, f"http://127.0.0.1:{server.server_port}"

    def stop_server(self, server: AgentComWebServer) -> None:
        server.shutdown()
        server.server_close()

    def fetch_json(self, url: str) -> dict:
        with urllib.request.urlopen(url, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def post_json(self, url: str, payload: dict) -> dict:
        request = urllib.request.Request(url, method="POST", data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def fetch_bytes(self, url: str) -> bytes:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.read()

    def test_snapshot_lists_real_agents_rooms_tasks_without_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(KnownAgent("agent-beta", "Beta", "Reviews.", "http://127.0.0.1:9", "skill.beta", model_provider="provider-b", model_name="provider-b/model-b", runtime_state="READY"))
            store = RoomStore(base / "rooms")
            room = store.create("Clinical Research", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected", "openai", "provider/model-a"), authority_endpoint="http://127.0.0.1:19001")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta", "Reviews.", "Connected", "provider-b", "provider-b/model-b"))
            task = store.assign_task(room.room_id, "agent-alpha", "agent-beta", "Review methodology", inputs={"csv": "a,b\n1,2\n"})
            store.update_task(room.room_id, task.task_id, status="COMPLETED", result="# Result\n\n- **Ready**")
            server, url = self.start_server(base)
            try:
                snapshot = self.fetch_json(url + "/api/snapshot")
            finally:
                self.stop_server(server)
            self.assertEqual(snapshot["health"]["local_agent_id"], "agent-alpha")
            self.assertEqual(snapshot["agents"][0]["model_name"], "provider/model-a")
            self.assertTrue(any(agent["model_name"] == "provider-b/model-b" for agent in snapshot["agents"]))
            self.assertEqual(snapshot["rooms"][0]["name"], "Clinical Research")
            self.assertEqual(snapshot["tasks"][0]["status"], "COMPLETED")
            self.assertEqual(snapshot["tasks"][0]["result"], "# Result\n- **Ready**")
            self.assertEqual(snapshot["tasks"][0]["inputs"]["csv"], "a,b\n1,2")
            rendered = json.dumps(snapshot)
            self.assertNotIn("test-secret", rendered)
            self.assertNotIn("api_key_file", rendered)

    def test_artifact_download_requires_visible_task_and_serves_stored_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            store = RoomStore(base / "rooms")
            room = store.create("Artifacts", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            room.members["agent-beta"] = RoomMember("agent-beta", "Beta", "Executes.", "Connected")
            store.save(room)
            task = store.assign_task(room.room_id, "agent-alpha", "agent-beta", "Produce report")
            artifact_store = ArtifactStore(base / "install" / "artifacts")
            artifact = artifact_store.put_bytes(
                task_id=task.task_id,
                root_task_id=task.task_id,
                producer_agent_id="agent-beta",
                name="report.md",
                content_type="text/markdown",
                data=b"# Report\n",
            )
            store.update_task(room.room_id, task.task_id, status="COMPLETED", result="# Report", artifacts=[artifact.to_metadata()])
            orphan = artifact_store.put_bytes(
                task_id="task-orphan",
                root_task_id="task-orphan",
                producer_agent_id="agent-beta",
                name="orphan.md",
                content_type="text/markdown",
                data=b"# Orphan\n",
            )
            server, url = self.start_server(base)
            try:
                self.assertEqual(self.fetch_bytes(url + f"/api/artifacts/{artifact.artifact_id}"), b"# Report\n")
                with self.assertRaises(urllib.error.HTTPError) as raised:
                    self.fetch_bytes(url + f"/api/artifacts/{orphan.artifact_id}")
                self.assertEqual(raised.exception.code, 403)
            finally:
                self.stop_server(server)

    def test_web_agent_discovery_uses_agent_card_registry_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            server, url = self.start_server(base)
            card = {
                "name": "Delta Analyst",
                "description": "CSV processing and visualization.",
                "version": "1.0",
                "supportedInterfaces": [{"url": "http://127.0.0.1:17777"}],
                "capabilities": {"extensions": [{"uri": "https://agentcom.dev/extensions/peer", "params": {"agentId": "agent-delta"}}]},
                "skills": [{"id": "skill.delta", "name": "Analyze", "description": "Analyze CSV data.", "tags": ["csv", "chart"]}],
            }
            try:
                with patch("agentcom_web.fetch_agent_card", return_value=card):
                    result = self.post_json(url + "/api/agents/discover", {"url": "http://127.0.0.1:17777/.well-known/agent-card.json"})
                self.assertEqual(result["agent"]["display_name"], "Delta Analyst")
                saved = AgentRegistry(base / "agents.json").load()
                self.assertEqual(saved[0].display_name, "Delta Analyst")
            finally:
                self.stop_server(server)

    def test_web_task_creation_supports_parent_child_relationships(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(KnownAgent("agent-beta", "Beta", "Analyzes data.", "http://127.0.0.1:9", "skill.beta", model_name="provider-b/model-b", runtime_state="READY"))
            store = RoomStore(base / "rooms")
            room = store.create("Workflow", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta", "Analyzes data.", "Connected"))
            parent = store.assign_task(room.room_id, "agent-alpha", "agent-beta", "Parent workflow")
            server, url = self.start_server(base)
            try:
                with patch("agentcom_web.broadcast_room_projection", return_value={}):
                    child = self.post_json(
                        url + "/api/tasks",
                        {"room_id": room.room_id, "assigned_to": "agent-beta", "routing_mode": "manual", "goal": "Child analysis", "parent_task_id": parent.task_id},
                    )["task"]
                self.assertEqual(child["parent_task_id"], parent.task_id)
                self.assertEqual(child["root_task_id"], parent.root_task_id or parent.task_id)
                with self.assertRaises(urllib.error.HTTPError) as raised:
                    self.post_json(
                        url + "/api/tasks",
                        {"room_id": room.room_id, "assigned_to": "agent-beta", "routing_mode": "manual", "goal": "Bad child", "parent_task_id": "task-missing"},
                    )
                self.assertEqual(raised.exception.code, 400)
            finally:
                self.stop_server(server)

    def test_web_task_creation_can_start_dataset_workflow_parent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(KnownAgent("agent-beta", "Beta", "Data analysis, CSV processing, chart generation.", "http://127.0.0.1:9", "skill.beta", model_name="provider-b/model-b", runtime_state="READY"))
            store = RoomStore(base / "rooms")
            room = store.create("Workflow", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta", "Data analysis, CSV processing, chart generation.", "Connected"))
            server, url = self.start_server(base)
            try:
                with patch("agentcom_web.broadcast_room_projection", return_value={}):
                    parent = self.post_json(
                        url + "/api/tasks",
                        {
                            "room_id": room.room_id,
                            "assigned_to": "__auto__",
                            "routing_mode": "auto",
                            "workflow": True,
                            "goal": "Analyze a CSV and produce report",
                            "inputs": {"csv": "month,revenue\nJan,1\nFeb,2\n"},
                        },
                    )["task"]
                self.assertEqual(parent["status"], "WORKING")
                self.assertEqual(parent["routing"]["routing_mode"], "workflow")
                snapshot = self.fetch_json(url + "/api/snapshot")
                children = [task for task in snapshot["tasks"] if task["parent_task_id"] == parent["task_id"]]
                self.assertEqual(len(children), 1)
                self.assertEqual(children[0]["inputs"]["workflow_child_key"], "analyze-data")
                self.assertEqual(children[0]["root_task_id"], parent["task_id"])
            finally:
                self.stop_server(server)

    def test_web_task_creation_accepts_explicit_workflow_spec_for_failure_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(KnownAgent("agent-beta", "Beta", "Data analysis.", "http://127.0.0.1:9", "skill.beta", runtime_state="READY"))
            store = RoomStore(base / "rooms")
            room = store.create("Workflow Failure", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta", "Data analysis.", "Connected"))
            server, url = self.start_server(base)
            try:
                workflow = {
                    "children": [
                        {
                            "key": "bad-chart",
                            "goal": "Generate chart without analysis",
                            "assigned_to": "agent-beta",
                            "required": True,
                            "inputs": {"tool": "chart_from_analysis"},
                        }
                    ]
                }
                with patch("agentcom_web.broadcast_room_projection", return_value={}):
                    parent = self.post_json(
                        url + "/api/tasks",
                        {
                            "room_id": room.room_id,
                            "workflow": workflow,
                            "goal": "Run failure workflow",
                        },
                    )["task"]
                self.assertEqual(parent["status"], "WORKING")
                snapshot = self.fetch_json(url + "/api/snapshot")
                child = next(task for task in snapshot["tasks"] if task["parent_task_id"] == parent["task_id"])
                self.assertEqual(child["inputs"]["tool"], "chart_from_analysis")
            finally:
                self.stop_server(server)

    def test_web_task_creation_uses_room_store_and_projection_broadcast(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(KnownAgent("agent-beta", "Beta", "Reviews.", "http://127.0.0.1:9", "skill.beta", model_name="provider-b/model-b", runtime_state="READY"))
            store = RoomStore(base / "rooms")
            room = store.create("Task Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta", "Reviews.", "Connected"))
            server, url = self.start_server(base)
            calls: list[str] = []
            try:
                with patch("agentcom_web.broadcast_room_projection", side_effect=lambda room, local, registry, credential_store: calls.append(room.room_id) or {}):
                    result = self.post_json(
                        url + "/api/tasks",
                        {
                            "room_id": room.room_id,
                            "assigned_to": "agent-beta",
                            "goal": "Analyze evidence",
                            "expected_output": "structured",
                            "delivery_timeout_seconds": 7,
                        },
                    )
            finally:
                self.stop_server(server)
            self.assertEqual(result["task"]["status"], "ASSIGNED")
            self.assertEqual(result["task"]["expected_output"], "structured")
            self.assertEqual(result["task"]["delivery"]["delivery_timeout_seconds"], 7)
            self.assertEqual(calls, [room.room_id])
            saved = RoomStore(base / "rooms").load(room.room_id)
            self.assertIn(result["task"]["task_id"], saved.tasks)

    def test_web_task_creation_supports_auto_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(KnownAgent("agent-beta", "Beta Research", "Research and analysis specialist.", "http://127.0.0.1:9", "skill.research", model_name="provider-b/model-b", runtime_state="READY"))
            store = RoomStore(base / "rooms")
            room = store.create("Routing Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta Research", "Research and analysis specialist.", "Connected"))
            server, url = self.start_server(base)
            try:
                with patch("agentcom_web.refresh_registry_metadata", return_value=registry.load()), patch("agentcom_web.broadcast_room_projection", return_value={}):
                    result = self.post_json(
                        url + "/api/tasks",
                        {"room_id": room.room_id, "assigned_to": "__auto__", "routing_mode": "auto", "goal": "Research analysis reliability risk", "expected_output": "structured"},
                    )
            finally:
                self.stop_server(server)
            self.assertEqual(result["task"]["assigned_to"], "agent-beta")
            self.assertEqual(result["task"]["routing"]["routing_mode"], "auto")
            self.assertEqual(result["task"]["routing"]["routing_status"], "ROUTED")

    def test_web_task_creation_returns_no_suitable_auto_route(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(KnownAgent("agent-beta", "Beta Research", "Research and analysis specialist.", "http://127.0.0.1:9", "skill.research", runtime_state="OFFLINE"))
            store = RoomStore(base / "rooms")
            room = store.create("Routing Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta Research", "Research and analysis specialist.", "Offline"))
            server, url = self.start_server(base)
            try:
                request = urllib.request.Request(
                    url + "/api/tasks",
                    method="POST",
                    data=json.dumps({"room_id": room.room_id, "assigned_to": "__auto__", "routing_mode": "auto", "goal": "Research analysis"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request, timeout=5)
                payload = json.loads(caught.exception.read().decode("utf-8"))
            finally:
                self.stop_server(server)
            self.assertEqual(caught.exception.code, 409)
            self.assertEqual(payload["routing"]["routing_status"], "NO_SUITABLE_AGENT")

    def test_web_agents_hide_endpoint_superseded_stale_identity(self) -> None:
        agents = [
            KnownAgent("agent-old", "TGF-B", "researcher", "http://example.test:18443", "skill.old", model_name="m", runtime_state="STALE"),
            KnownAgent("agent-new", "TGF-B", "researcher", "http://example.test:18443", "skill.new", model_name="m", runtime_state="READY"),
            KnownAgent("agent-other", "TGF-B", "reviewer", "http://other.test:18443", "skill.other", model_name="m", runtime_state="READY"),
        ]
        visible = canonical_web_agents(agents)
        self.assertEqual([agent.agent_id for agent in visible], ["agent-new", "agent-other"])

    def test_delivery_timeout_blocks_unacknowledged_task_and_actions_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(KnownAgent("agent-beta", "Beta", "Reviews.", "http://127.0.0.1:9", "skill.beta", runtime_state="READY"))
            store = RoomStore(base / "rooms")
            room = store.create("Timeout Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta", "Reviews.", "Connected"))
            task = store.assign_task(room.room_id, "agent-alpha", "agent-beta", "Will time out", delivery_timeout_seconds=1)
            room = store.reconcile_task_delivery(room.room_id, now=10_000_000_000)
            blocked = room.tasks[task.task_id]
            self.assertEqual(blocked.status, "BLOCKED")
            self.assertEqual(blocked.error, "delivery_timeout")
            self.assertTrue(blocked.delivery["sender_action_required"])
            retried = store.retry_task_delivery(room.room_id, task.task_id, actor_agent_id="agent-alpha")
            self.assertEqual(retried.status, "ASSIGNED")
            self.assertEqual(retried.delivery["delivery_attempts"], 2)
            self.assertEqual(retried.delivery["delivery_timeout_seconds"], 1)
            room = store.reconcile_task_delivery(room.room_id, now=10_000_000_000)
            self.assertEqual(room.tasks[task.task_id].status, "BLOCKED")
            room.members["agent-gamma"] = RoomMember("agent-gamma", "Gamma", "Reviews.", "Connected")
            store.save(room)
            reassigned = store.reassign_task(room.room_id, task.task_id, "agent-gamma", actor_agent_id="agent-alpha")
            self.assertEqual(reassigned.assignee_agent_id, "agent-gamma")
            self.assertEqual(reassigned.delivery["delivery_timeout_seconds"], 1)

    def test_web_room_archive_hides_room_from_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            store = RoomStore(base / "rooms")
            room = store.create("Archive Me", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            server, url = self.start_server(base)
            try:
                self.post_json(url + f"/api/rooms/{room.room_id}/archive", {})
                snapshot = self.fetch_json(url + "/api/snapshot")
            finally:
                self.stop_server(server)
            self.assertNotIn("Archive Me", [item["name"] for item in snapshot["rooms"]])
            self.assertEqual(RoomStore(base / "rooms").load(room.room_id).state, "STOPPED")

    def test_web_created_single_member_room_remains_visible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            server, url = self.start_server(base)
            try:
                result = self.post_json(url + "/api/rooms", {"name": "Visible Empty Room", "invite_agent_ids": []})
                snapshot = self.fetch_json(url + "/api/snapshot")
            finally:
                self.stop_server(server)
            self.assertEqual(result["room"]["name"], "Visible Empty Room")
            self.assertIn("Visible Empty Room", [item["name"] for item in snapshot["rooms"]])
            room = RoomStore(base / "rooms").load(result["room"]["room_id"])
            self.assertTrue(any(message.kind == "room.created" for message in room.messages))

    def test_event_stream_emits_snapshot_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            RoomStore(base / "rooms").create("Live Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            server, url = self.start_server(base)
            try:
                with urllib.request.urlopen(url + "/api/events", timeout=5) as response:
                    data = response.readline().decode("utf-8") + response.readline().decode("utf-8") + response.readline().decode("utf-8")
            finally:
                self.stop_server(server)
            self.assertIn("event: snapshot", data)
            self.assertIn("Live Room", data)

    def test_task_payload_redacts_secret_shaped_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp) / "rooms")
            room = store.create("Secrets", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta", "Reviews.", "Connected"))
            task = store.assign_task(room.room_id, "agent-alpha", "agent-beta", "Check redaction")
            task = store.update_task(room.room_id, task.task_id, status="COMPLETED", result="done", result_metadata={"api_key": "secret", "model": "safe/model"})
            payload = task_payload(store.load(room.room_id), task)
            self.assertEqual(payload["result_metadata"]["api_key"], "[REDACTED]")
            self.assertEqual(payload["result_metadata"]["model"], "safe/model")

    def test_web_payload_removes_malformed_surrogate_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            store = RoomStore(base / "rooms")
            room = store.create("Unicode Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001")
            add_member(store, room.room_id, RoomMember("agent-beta", "Beta", "\udcd8\udcd9researcher", "Connected"))
            server, url = self.start_server(base)
            try:
                snapshot = self.fetch_json(url + "/api/snapshot")
            finally:
                self.stop_server(server)
            rendered = json.dumps(snapshot)
            self.assertNotIn("\\udcd8", rendered)
            self.assertIn("researcher", rendered)

    def test_snapshot_marks_endpoint_identity_mismatch_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            registry = AgentRegistry(base / "agents.json")
            registry.save(
                [
                    KnownAgent(
                        "agent-old",
                        "Duplicate Name",
                        "Historical identity.",
                        "http://127.0.0.1:19002",
                        "skill.old",
                        model_name="provider/old",
                        runtime_state="READY",
                    )
                ]
            )
            refreshed_card = {
                "name": "Duplicate Name",
                "description": "Current identity.",
                "capabilities": {
                    "extensions": [
                        {"uri": "https://agentcom.dev/extensions/identity", "params": {"agentId": "agent-new"}},
                        {
                            "uri": "https://agentcom.dev/extensions/runtime",
                            "params": {"modelName": "provider/new", "runtimeState": "READY"},
                        },
                    ]
                },
                "skills": [{"id": "skill.new"}],
                "supportedInterfaces": [{"url": "http://127.0.0.1:19002"}],
            }
            server, url = self.start_server(base)
            try:
                with patch("agentcom_product.fetch_agent_card", return_value=refreshed_card):
                    snapshot = self.fetch_json(url + "/api/snapshot")
            finally:
                self.stop_server(server)
            remote = next(agent for agent in snapshot["agents"] if agent["agent_id"] == "agent-old")
            self.assertEqual(remote["runtime_state"], "Stale")
            self.assertEqual(remote["model_name"], "provider/old")

    def test_snapshot_uses_workspace_room_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_install(base / "install")
            store = RoomStore(base / "rooms")
            local = RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected")
            real = store.create("Clinical Research", local, authority_endpoint="http://alpha", room_id="room-real")
            store.invite(real.room_id, RoomMember("agent-beta", "Beta", "Reviews."), "agent-alpha")
            store.create("claw-ubuntu please review this live AgentCom workspace and reply", local, authority_endpoint="http://alpha", room_id="room-draft")
            server, url = self.start_server(base)
            try:
                snapshot = self.fetch_json(url + "/api/snapshot")
            finally:
                self.stop_server(server)
            room_names = [room["name"] for room in snapshot["rooms"]]
            self.assertEqual(room_names, ["Clinical Research"])


if __name__ == "__main__":
    unittest.main()
