from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from agents.analytics_a2a import ANALYTICS_AGENT_ID, ANALYTICS_SKILL_ID, AnalyticsA2AServer
from agentcom_artifacts import ArtifactStore
from agentcom_product import KnownAgent, card_to_known_agent, route_task
from agentcom_room import RoomMember, RoomStore
from agentcom_web import agent_payload, build_action_center
from sdk.a2a_adapter import A2AAgentAdapter


class AgentComMultiAgentLiveTests(unittest.TestCase):
    def test_agent_card_projection_imports_protocol_and_all_capabilities(self) -> None:
        card = {
            "name": "Analytics Agent",
            "description": "Data analysis",
            "supportedInterfaces": [{"url": "http://127.0.0.1:18444", "protocolVersion": "1.0", "protocolBinding": "HTTP+JSON"}],
            "capabilities": {"extensions": [{"uri": "urn:agentcom:extension:identity:v1", "params": {"agentId": "agent-analytics"}}]},
            "skills": [{"id": "skill.csv", "name": "CSV Analysis", "description": "Chart generation"}, {"id": "skill.review", "name": "Visualization", "description": "Trend charts"}],
        }
        agent = card_to_known_agent(card)
        self.assertEqual(agent.protocol, "A2A")
        self.assertEqual(agent.protocol_binding, "HTTP+JSON")
        self.assertEqual(agent.skill_id, "skill.csv")
        self.assertEqual(agent.capabilities, ("CSV Analysis", "Chart generation", "Visualization", "Trend charts"))

    def test_routing_prefers_data_specialist_and_excludes_offline_agent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp) / "rooms")
            local = RoomMember("agent-local", "Connexin", "Coordinates.", "Connected")
            room = store.create("Live", local, authority_endpoint="http://127.0.0.1:1")
            room.members["agent-research"] = RoomMember("agent-research", "TGF-B", "Research and methodological reasoning.", "Connected")
            room.members["agent-analytics"] = RoomMember("agent-analytics", "Analytics Agent", "Data analysis, CSV processing, chart generation, visualization.", "Connected")
            store.save(room)
            agents = [
                KnownAgent("agent-research", "TGF-B", "Research and methodological reasoning.", "http://research", "skill.research", runtime_state="READY"),
                KnownAgent("agent-analytics", "Analytics Agent", "Data analysis, CSV processing, chart generation, visualization.", "http://analytics", "skill.analytics", runtime_state="READY", protocol="A2A", capabilities=("CSV Analysis", "Chart Generation", "Visualization")),
            ]
            data_decision = route_task(room=store.load(room.room_id), local_agent=KnownAgent("agent-local", "Connexin", "Coordinates.", "http://local", "skill.local", runtime_state="READY"), agents=agents, rooms=[store.load(room.room_id)], goal="Analyze this CSV dataset and generate a chart")
            self.assertEqual(data_decision.selected_agent_id, "agent-analytics")
            store.update_task(room.room_id, store.assign_task(room.room_id, "agent-local", "agent-research", "existing").task_id, status="WORKING")
            offline = [KnownAgent("agent-offline", "Offline", "CSV analysis", "http://offline", "skill.csv", runtime_state="OFFLINE")]
            offline_room = store.create("Offline", local, authority_endpoint="http://127.0.0.1:1")
            offline_room.members["agent-offline"] = RoomMember("agent-offline", "Offline", "CSV analysis", "Offline")
            store.save(offline_room)
            decision = route_task(room=store.load(offline_room.room_id), local_agent=KnownAgent("agent-local", "Connexin", "Coordinates.", "http://local", "skill.local", runtime_state="READY"), agents=offline, rooms=[store.load(offline_room.room_id)], goal="Analyze CSV")
            self.assertFalse(decision.selected_agent_id)
            self.assertEqual(decision.routing_status, "NO_SUITABLE_AGENT")

    def test_external_a2a_execution_returns_real_artifacts_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            secret = "analytics-secret"
            server = AnalyticsA2AServer(("127.0.0.1", 0), endpoint="http://127.0.0.1:0", secret=secret, artifact_store=ArtifactStore(root / "external-artifacts"))
            server.endpoint = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                profile = A2AAgentAdapter().discover(server.endpoint)
                self.assertEqual(profile.agent_id, ANALYTICS_AGENT_ID)
                result = A2AAgentAdapter().invoke(profile, credential=secret, sender_peer_id="agent-connexin", skill_id=ANALYTICS_SKILL_ID, text="Analyze this CSV and generate a chart.\n```csv\nmonth,value\nJan,1\nFeb,3\n```", timeout=10)
                self.assertEqual(result.state, "TASK_STATE_COMPLETED")
                self.assertIn("trend_chart.png", [item["name"] for item in result.artifacts])
                self.assertGreaterEqual(len(result.metadata["agentcom"]["execution_events"]), 4)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_agent_payload_and_action_center_project_live_work(self) -> None:
        task = {"task_id": "task-1", "goal": "Analyze CSV", "status": "WORKING", "started_at": "2026-08-17T00:00:00Z", "assigned_to": "agent-analytics", "assigned_to_name": "Analytics Agent", "room_name": "Live", "routing": {}}
        payload = agent_payload(KnownAgent("agent-analytics", "Analytics Agent", "CSV analysis", "http://analytics", "skill.csv", runtime_state="READY", protocol="A2A", capabilities=("CSV Analysis",)), tasks=[task])
        self.assertEqual(payload["runtime_state"], "Working")
        self.assertEqual(payload["active_task_count"], 1)
        actions = build_action_center([payload], [{**task, "status": "FAILED", "error": "tool_failed"}], [])
        self.assertEqual(actions[0]["kind"], "FAILED")

    def test_live_operations_surface_is_present(self) -> None:
        html = Path("ui/static/web-app.js").read_text(encoding="utf-8")
        self.assertIn("Live execution workspace", html)
        self.assertIn("Execution activity", html)
        self.assertIn("elapsedLabel", html)
        self.assertIn("workflow-strip", html)


if __name__ == "__main__":
    unittest.main()
