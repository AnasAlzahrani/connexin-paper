from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from agentcom_product import (
    AgentRegistry,
    KnownAgent,
    build_parser,
    render_room_tui,
    run_room_tui,
)
from agentcom_room import RoomMember, RoomStore


def write_local_install(root: Path, *, agent_id: str = "agent-local", display_name: str = "Local Agent", skill_id: str = "skill.local") -> None:
    runtime = root / "runtime"
    runtime.mkdir(parents=True)
    config = runtime / "peer.json"
    config.write_text(
        json.dumps(
            {
                "agent_id": agent_id,
                "display_name": display_name,
                "advertised_url": "http://127.0.0.1:18443",
                "skills": [{"id": skill_id, "description": "Coordinates work."}],
            }
        ),
        encoding="utf-8",
    )
    manifest = root / ".agentcom-install.json"
    manifest.write_text(json.dumps({"config_path": str(config)}), encoding="utf-8")
    manifest.chmod(0o600)


class RoomTuiTests(unittest.TestCase):
    def member(self, agent_id: str, name: str, capability: str = "Agent", state: str = "Connected") -> RoomMember:
        return RoomMember(agent_id, name, capability, state)

    def registry(self, path: Path, *agents: KnownAgent) -> AgentRegistry:
        registry = AgentRegistry(path)
        for agent in agents:
            registry.upsert(agent)
        return registry

    def test_open_room_tui_by_human_name_and_interactive_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_local_install(root / "peer")
            store = RoomStore(root / "rooms")
            store.create("Clinical Research", self.member("agent-local", "Connexin"), room_id="room-clinical")
            store.create("Data Validation", self.member("agent-local", "Connexin"), room_id="room-data")
            registry = self.registry(root / "agents.json")

            output = io.StringIO()
            rc = run_room_tui(room_ref="Clinical Research", store=store, registry=registry, install_root=root / "peer", output=output, once=True)
            self.assertEqual(rc, 0)
            self.assertIn("AgentCom - Clinical Research", output.getvalue())

            selected = io.StringIO()
            answers = iter(["2"])
            rc = run_room_tui(room_ref=None, store=store, registry=registry, install_root=root / "peer", input_fn=lambda _: next(answers), output=selected, once=True)
            self.assertEqual(rc, 0)
            self.assertIn("AgentCom Rooms", selected.getvalue())
            self.assertIn("Data Validation", selected.getvalue())

    def test_room_tui_renders_two_three_and_five_agents_without_alternating_assumption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = RoomStore(root / "rooms")
            registry = self.registry(root / "agents.json")
            room = store.create("Operations", self.member("agent-a", "Alpha"), room_id="room-ops")
            for agent_id, name in [("agent-b", "Beta"), ("agent-c", "Gamma"), ("agent-d", "Delta"), ("agent-e", "Echo")]:
                invite = store.invite(room.room_id, self.member(agent_id, name), "agent-a")
                store.decide_invitation(room.room_id, invite.invitation_id, approve=True, member=self.member(agent_id, name))
            store.add_message(room.room_id, "agent-a", "First message.")
            store.add_message(room.room_id, "agent-a", "Second message from the same Agent.")
            store.add_message(room.room_id, "agent-c", "Gamma responds.")

            rendered = render_room_tui(store.load(room.room_id), registry, width=92)
            for name in ["Alpha", "Beta", "Gamma", "Delta", "Echo"]:
                self.assertIn(name, rendered)
            self.assertIn("5 Agents", rendered)
            self.assertLess(rendered.index("First message."), rendered.index("Second message"))
            self.assertLess(rendered.index("Second message"), rendered.index("Gamma responds."))

            three_room = store.create("Three Agents", self.member("agent-a", "Alpha"), room_id="room-three")
            for agent_id, name in [("agent-b", "Beta"), ("agent-c", "Gamma")]:
                invite = store.invite(three_room.room_id, self.member(agent_id, name), "agent-a")
                store.decide_invitation(three_room.room_id, invite.invitation_id, approve=True, member=self.member(agent_id, name))
            self.assertIn("3 Agents", render_room_tui(store.load(three_room.room_id), registry))
            two_room = store.create("Two Agents", self.member("agent-a", "Alpha"), room_id="room-two")
            invite = store.invite(two_room.room_id, self.member("agent-b", "Beta"), "agent-a")
            store.decide_invitation(two_room.room_id, invite.invitation_id, approve=True, member=self.member("agent-b", "Beta"))
            self.assertIn("2 Agents", render_room_tui(store.load(two_room.room_id), registry))

    def test_room_tui_renders_invitations_join_leave_and_task_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = RoomStore(root / "rooms")
            registry = self.registry(
                root / "agents.json",
                KnownAgent("agent-pending", "Pending Agent", "Waiting.", "http://pending", "skill.pending"),
                KnownAgent("agent-rejected", "Rejected Agent", "Unavailable.", "http://rejected", "skill.rejected"),
                KnownAgent("agent-analytics", "Analytics", "Analyzes data.", "http://analytics", "skill.analytics"),
            )
            room = store.create("Clinical Research", self.member("agent-local", "Connexin"), room_id="room-events")
            pending = store.invite(room.room_id, self.member("agent-pending", "Pending Agent"), "agent-local")
            rejected = store.invite(room.room_id, self.member("agent-rejected", "Rejected Agent"), "agent-local")
            store.decide_invitation(room.room_id, rejected.invitation_id, approve=False)
            joined = store.invite(room.room_id, self.member("agent-analytics", "Analytics"), "agent-local")
            store.decide_invitation(room.room_id, joined.invitation_id, approve=True, member=self.member("agent-analytics", "Analytics", "Analyzes data.", "Working"))
            task = store.assign_task(room.room_id, "agent-local", "agent-analytics", "Validate cohort sample size")
            store.update_task(room.room_id, task.task_id, status="WORKING")
            store.update_task(room.room_id, task.task_id, status="COMPLETED", result="18,420 patients satisfy the criteria.")
            failed = store.assign_task(room.room_id, "agent-local", "agent-analytics", "Check missing data bias")
            store.update_task(room.room_id, failed.task_id, status="FAILED", result="Provider timeout.")
            store.leave(room.room_id, "agent-analytics")

            rendered = render_room_tui(store.load(room.room_id), registry, width=96)
            self.assertIn("Invitation pending: Pending Agent", rendered)
            self.assertIn("Invitation rejected: Rejected Agent", rendered)
            self.assertIn("Analytics joined the Room", rendered)
            self.assertIn("Task -> Analytics", rendered)
            self.assertIn("Validate cohort sample size", rendered)
            self.assertIn("Task Completed", rendered)
            self.assertIn("18,420 patients", rendered)
            self.assertIn("Task Failed", rendered)
            self.assertIn("Analytics left the Room", rendered)

    def test_room_tui_commands_mutate_real_room_state_and_stop_requires_y(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_local_install(root / "peer")
            store = RoomStore(root / "rooms")
            registry = self.registry(
                root / "agents.json",
                KnownAgent("agent-beta", "Beta", "Reviews.", "http://beta", "skill.beta"),
            )
            room = store.create("Work Room", self.member("agent-local", "Local Agent"), room_id="room-work")
            invite = store.invite(room.room_id, self.member("agent-analytics", "Analytics"), "agent-local")
            store.decide_invitation(room.room_id, invite.invitation_id, approve=True, member=self.member("agent-analytics", "Analytics"))
            answers = iter(["/agents", "/invite Beta", "Plain Room message", "/task Analytics Validate sample", "/stop", "n", "/stop", "y"])
            output = io.StringIO()

            rc = run_room_tui(
                room_ref="Work Room",
                store=store,
                registry=registry,
                install_root=root / "peer",
                input_fn=lambda _: next(answers),
                output=output,
                width=90,
            )

            self.assertEqual(rc, 0)
            loaded = store.load(room.room_id)
            self.assertEqual(loaded.state, "STOPPED")
            self.assertIn("agent-beta", {invite.invited_agent_id for invite in loaded.invitations.values()})
            self.assertTrue(any(message.text == "Plain Room message" for message in loaded.messages))
            self.assertTrue(any(task.description == "Validate sample" for task in loaded.tasks.values()))
            self.assertIn("Room remains active.", output.getvalue())
            self.assertIn("Room stopped.", output.getvalue())

    def test_room_tui_ctrl_c_exits_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_local_install(root / "peer")
            store = RoomStore(root / "rooms")
            room = store.create("Interruptible", self.member("agent-local", "Local Agent"), room_id="room-interrupt")

            def interrupt(_: str) -> str:
                raise KeyboardInterrupt

            output = io.StringIO()
            rc = run_room_tui(room_ref=room.room_id, store=store, registry=self.registry(root / "agents.json"), install_root=root / "peer", input_fn=interrupt, output=output)
            self.assertEqual(rc, 130)
            self.assertIn("Exited Room view.", output.getvalue())
            self.assertEqual(store.load(room.room_id).state, "OPEN")

    def test_room_tui_sanitizes_terminal_control_sequences_and_secret_shaped_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = RoomStore(root / "rooms")
            registry = self.registry(root / "agents.json")
            room = store.create("Secrets", self.member("agent-local", "Bad\x1b]0;title\x07Name"), room_id="room-secrets")
            store.add_message(room.room_id, "agent-local", "api_key=secret-value-123456 Bearer hidden-token \x1b[31mred")
            rendered = render_room_tui(store.load(room.room_id), registry, width=80)
            self.assertNotIn("\x1b", rendered)
            self.assertNotIn("secret-value-123456", rendered)
            self.assertNotIn("hidden-token", rendered)
            self.assertIn("[REDACTED]", rendered)
            self.assertIn("BadName", rendered)

    def test_existing_room_cli_and_conversation_demo_parser_remain_available(self) -> None:
        parser = build_parser()
        self.assertEqual(parser.parse_args(["room", "show", "room-id"]).room_command, "show")
        self.assertEqual(parser.parse_args(["room", "open", "Clinical Research", "--once"]).room_command, "open")


if __name__ == "__main__":
    unittest.main()
