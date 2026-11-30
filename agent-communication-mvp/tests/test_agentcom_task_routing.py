from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentcom_product import KnownAgent, route_task
from agentcom_room import RoomMember, RoomStore, render_room


class AgentComTaskRoutingTests(unittest.TestCase):
    def make_room(self, root: Path):
        store = RoomStore(root / "rooms")
        local = KnownAgent("agent-alpha", "Alpha", "Coordinates work.", "http://alpha", "skill.alpha", runtime_state="READY")
        room = store.create("Routing Lab", RoomMember(local.agent_id, local.display_name, local.capability, "Connected"), authority_endpoint=local.endpoint)
        room.members["agent-beta"] = RoomMember("agent-beta", "Beta Research", "Research and analysis specialist.", "Connected", model_name="provider/research-model")
        room.members["agent-gamma"] = RoomMember("agent-gamma", "Gamma Review", "Review checklist specialist.", "Connected")
        store.save(room)
        return store, local, store.load(room.room_id)

    def test_best_candidate_selection_uses_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, local, room = self.make_room(Path(tmp))
            agents = [
                KnownAgent("agent-beta", "Beta Research", "Research and analysis specialist.", "http://beta", "skill.research", model_name="provider/research-model", runtime_state="READY"),
                KnownAgent("agent-gamma", "Gamma Review", "Review checklist specialist.", "http://gamma", "skill.review", runtime_state="READY"),
            ]
            decision = route_task(room=room, local_agent=local, agents=agents, rooms=[room], goal="Review the research analysis reliability risk")
            self.assertEqual(decision.routing_status, "ROUTED")
            self.assertEqual(decision.selected_agent_id, "agent-beta")
            self.assertIn("matched capability", " ".join(decision.routing_factors))

    def test_stale_or_offline_candidates_are_excluded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, local, room = self.make_room(Path(tmp))
            agents = [
                KnownAgent("agent-beta", "Beta Research", "Research and analysis specialist.", "http://beta", "skill.research", runtime_state="OFFLINE"),
                KnownAgent("agent-gamma", "Gamma Review", "Review checklist specialist.", "http://gamma", "skill.review", runtime_state="READY"),
            ]
            decision = route_task(room=room, local_agent=local, agents=agents, rooms=[room], goal="Research analysis")
            self.assertNotEqual(decision.selected_agent_id, "agent-beta")
            self.assertIn("Beta Research is Offline", " ".join(decision.routing_factors))

    def test_workload_influences_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, local, room = self.make_room(Path(tmp))
            task = store.assign_task(room.room_id, local.agent_id, "agent-beta", "Existing research task")
            store.update_task(room.room_id, task.task_id, status="ACCEPTED")
            loaded = store.load(room.room_id)
            loaded.members["agent-delta"] = RoomMember("agent-delta", "Delta Research", "Research and analysis specialist.", "Connected")
            store.save(loaded)
            room = store.load(room.room_id)
            agents = [
                KnownAgent("agent-beta", "Beta Research", "Research and analysis specialist.", "http://beta", "skill.research", runtime_state="READY"),
                KnownAgent("agent-delta", "Delta Research", "Research and analysis specialist.", "http://delta", "skill.research", runtime_state="READY"),
            ]
            decision = route_task(room=room, local_agent=local, agents=agents, rooms=[room], goal="Research analysis")
            self.assertEqual(decision.selected_agent_id, "agent-delta")
            self.assertGreaterEqual(decision.candidate_count, 2)

    def test_no_suitable_candidate_when_only_local_or_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, local, room = self.make_room(Path(tmp))
            agents = [
                KnownAgent("agent-beta", "Beta Research", "Research and analysis specialist.", "http://beta", "skill.research", runtime_state="STALE"),
                KnownAgent("agent-gamma", "Gamma Review", "Review checklist specialist.", "http://gamma", "skill.review", runtime_state="OFFLINE"),
            ]
            decision = route_task(room=room, local_agent=local, agents=agents, rooms=[room], goal="Research analysis")
            self.assertEqual(decision.routing_status, "NO_SUITABLE_AGENT")
            self.assertFalse(decision.selected_agent_id)

    def test_low_confidence_route_is_explicit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _, local, room = self.make_room(Path(tmp))
            agents = [
                KnownAgent("agent-beta", "Beta Research", "Research and analysis specialist.", "http://beta", "skill.research", runtime_state="READY"),
                KnownAgent("agent-gamma", "Gamma Review", "Review checklist specialist.", "http://gamma", "skill.review", runtime_state="READY"),
            ]
            decision = route_task(room=room, local_agent=local, agents=agents, rooms=[room], goal="Unrelated formatting cleanup")
            self.assertEqual(decision.routing_status, "LOW_CONFIDENCE_ROUTE")
            self.assertEqual(decision.confidence, "low")
            self.assertTrue(decision.selected_agent_id)

    def test_general_reasoning_task_routes_to_general_research_agent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, local, room = self.make_room(Path(tmp))
            task = store.assign_task(room.room_id, local.agent_id, "agent-beta", "Existing task")
            store.update_task(room.room_id, task.task_id, status="WORKING")
            agents = [
                KnownAgent("agent-beta", "Beta Research", "researcher", "http://beta", "skill.research", runtime_state="READY"),
            ]
            decision = route_task(
                room=store.load(room.room_id),
                local_agent=local,
                agents=agents,
                rooms=[store.load(room.room_id)],
                goal="Analyze the main reliability risks in a distributed multi-agent system where agents communicate across different machines.",
            )
            self.assertEqual(decision.selected_agent_id, "agent-beta")
            self.assertIn(decision.routing_status, {"ROUTED", "LOW_CONFIDENCE_ROUTE"})
            diagnostics = decision.top_candidates[0]["diagnostics"]
            self.assertGreater(diagnostics["generic_capability"] + diagnostics["capability"], 0)

    def test_manual_assignment_remains_compatible(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, local, room = self.make_room(Path(tmp))
            task = store.assign_task(room.room_id, local.agent_id, "agent-gamma", "Manual review", routing={"routing_mode": "manual", "routing_status": "MANUAL_TARGET"})
            self.assertEqual(task.assignee_agent_id, "agent-gamma")
            self.assertEqual(store.load(room.room_id).tasks[task.task_id].routing["routing_status"], "MANUAL_TARGET")

    def test_routing_metadata_persists_and_renders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, local, room = self.make_room(Path(tmp))
            decision = route_task(
                room=room,
                local_agent=local,
                agents=[KnownAgent("agent-beta", "Beta Research", "Research and analysis specialist.", "http://beta", "skill.research", runtime_state="READY")],
                rooms=[room],
                goal="Research analysis",
            )
            task = store.assign_task(room.room_id, local.agent_id, decision.selected_agent_id, "Research analysis", routing=decision.to_dict())
            loaded = store.load(room.room_id).tasks[task.task_id]
            self.assertEqual(loaded.routing["routing_mode"], "auto")
            rendered = render_room(store.load(room.room_id))
            self.assertIn("Routing: auto ROUTED", rendered)
            self.assertIn("Auto-routed to Beta Research", rendered)


if __name__ == "__main__":
    unittest.main()
