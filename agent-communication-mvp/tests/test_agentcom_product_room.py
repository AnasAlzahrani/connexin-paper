from __future__ import annotations

import argparse
import io
import json
import os
import pty
import select
import stat
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from agentcom_product import (
    AgentRegistry,
    KnownAgent,
    ProductError,
    broadcast_room_projection,
    command_connect,
    command_credentials,
    command_disconnect,
    command_room,
    connect_to_agent,
    connection_operator,
    import_agent_credential,
    card_to_known_agent,
    list_rooms,
    model_label,
    pending_room_invitations,
    read_agent_credential,
    render_workspace_home,
    render_room_tui,
    render_agent_list,
    run_discussion_session,
    repair_connection_credentials,
    run_workspace,
    setup_openrouter,
    WorkspaceState,
    workspace_control_action,
    workspace_sidebar_rooms,
    workspace_accept_invitations,
)
from agentcom_peer.constants import RUNTIME_METADATA_EXTENSION_URI
from agentcom_room import RoomInvitation, RoomMember, RoomStore, render_room
from agentcom_workflow import advance_workflows


class ProductConnectTests(unittest.TestCase):
    def write_install(self, root: Path, agent: KnownAgent) -> None:
        runtime = root / "runtime"
        runtime.mkdir(parents=True)
        config = runtime / "peer.json"
        config.write_text(
            json.dumps(
                {
                    "agent_id": agent.agent_id,
                    "display_name": agent.display_name,
                    "advertised_url": agent.endpoint,
                    "skills": [{"id": agent.skill_id, "description": agent.capability}],
                }
            ),
            encoding="utf-8",
        )
        (root / ".agentcom-install.json").write_text(json.dumps({"config_path": str(config)}), encoding="utf-8")
        (root / ".agentcom-install.json").chmod(0o600)

    def run_agentcom_pty(self, home: Path, text: str, *, timeout: float = 8.0) -> str:
        return self.run_agentcom_pty_keys(home, text.encode("utf-8") + b"\n", timeout=timeout)

    def run_agentcom_pty_keys(self, home: Path, keys: bytes, *, timeout: float = 8.0, args: list[str] | None = None) -> str:
        master, slave = pty.openpty()
        env = os.environ.copy()
        env["HOME"] = str(home)
        env["TERM"] = "xterm"
        proc = subprocess.Popen(
            [str(Path.cwd() / "agentcom")] + (args or []),
            cwd=Path.cwd(),
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            close_fds=True,
        )
        os.close(slave)
        captured = bytearray()
        deadline = time.monotonic() + timeout
        try:
            ready_seen = False
            while time.monotonic() < deadline and not ready_seen:
                readable, _, _ = select.select([master], [], [], 0.1)
                if readable:
                    chunk = os.read(master, 4096)
                    captured.extend(chunk)
                    ready_seen = b"Type your message" in captured
            self.assertTrue(ready_seen, captured.decode(errors="replace"))
            os.write(master, keys)
            time.sleep(0.5)
            while time.monotonic() < min(deadline, time.monotonic() + 0.5):
                readable, _, _ = select.select([master], [], [], 0.1)
                if readable:
                    chunk = os.read(master, 4096)
                    captured.extend(chunk)
            os.write(master, b"\x03")
            exit_deadline = time.monotonic() + 3
            while proc.poll() is None and time.monotonic() < exit_deadline:
                readable, _, _ = select.select([master], [], [], 0.1)
                if readable:
                    captured.extend(os.read(master, 4096))
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=3)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=3)
            os.close(master)
        return captured.decode(errors="replace")

    def test_registry_discovers_human_names_and_unicode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = AgentRegistry(Path(tmp) / "agents.json")
            registry.upsert(KnownAgent("agent-alpha", "Research Assistant", "Searches papers.", "http://agent-a", "skill.alpha"))
            registry.upsert(KnownAgent("agent-arabic", "مساعد الأبحاث", "يلخص النتائج.", "http://agent-b", "skill.arabic"))

            self.assertEqual(registry.resolve("Research Assistant").agent_id, "agent-alpha")
            self.assertEqual(registry.resolve("مساعد الأبحاث").agent_id, "agent-arabic")
            rendered = render_agent_list(registry.load())
            self.assertIn("Research Assistant", rendered)
            self.assertIn("مساعد الأبحاث", rendered)
            self.assertEqual((Path(tmp) / "agents.json").stat().st_mode & 0o777, 0o600)

    def test_workspace_launches_home_screen_with_rooms_agents_and_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha Agent", "Coordinates.", "http://alpha", "skill.alpha")
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(KnownAgent("agent-beta", "Beta Agent", "Reviews.", "http://beta", "skill.beta"))
            install_root = base / "install"
            self.write_install(install_root, local)
            config_path = json.loads((install_root / ".agentcom-install.json").read_text(encoding="utf-8"))["config_path"]
            config = json.loads(Path(config_path).read_text(encoding="utf-8"))
            config["agent_adapter"] = {
                "provider": "openai-compatible",
                "skill_id": "skill.alpha",
                "model": "fixture/model",
                "api_key_file": str(base / "api.key"),
                "base_url": "https://example.test/v1",
            }
            Path(config_path).write_text(json.dumps(config), encoding="utf-8")
            store = RoomStore(base / "rooms")
            store.create("Planning", RoomMember("agent-alpha", "Alpha Agent", "Coordinates.", "Connected"), authority_endpoint="http://alpha")

            rendered = render_workspace_home(store, registry, install_root)
            self.assertIn("AGENTCOM", rendered)
            self.assertIn("Alpha Agent", rendered)
            self.assertIn("fixture/model", rendered)
            self.assertIn("Planning", rendered)
            self.assertIn("Beta Agent", rendered)
            self.assertIn("Model unavailable", rendered)
            self.assertNotIn("Reviews.", rendered)

            output = io.StringIO()
            self.assertEqual(
                run_workspace(
                    store=store,
                    registry=registry,
                    install_root=install_root,
                    credential_store=base / "credentials",
                    output=output,
                    once=True,
                ),
                0,
            )
            self.assertIn("AGENTCOM", output.getvalue())

    def test_agent_card_runtime_metadata_populates_remote_model_without_capability_fallback(self) -> None:
        card = {
            "name": "Beta",
            "description": "Reviews work.",
            "supportedInterfaces": [{"url": "http://beta", "protocolBinding": "HTTP+JSON", "protocolVersion": "1.0"}],
            "capabilities": {
                "extensions": [
                    {"uri": "urn:agentcom:extension:pairing:v1", "description": "pairing", "required": True, "params": {"agentId": "agent-beta"}},
                    {
                        "uri": RUNTIME_METADATA_EXTENSION_URI,
                        "description": "runtime",
                        "required": False,
                        "params": {"modelProvider": "provider-b", "modelName": "provider-b/model-b", "runtimeState": "Ready"},
                    },
                ]
            },
            "skills": [{"id": "skill.beta", "description": "Reviews work."}],
        }
        agent = card_to_known_agent(card)
        self.assertEqual(agent.model_provider, "provider-b")
        self.assertEqual(agent.model_name, "provider-b/model-b")
        self.assertEqual(agent.runtime_state, "READY")
        self.assertEqual(model_label(agent), "provider-b/model-b")
        self.assertNotEqual(model_label(agent), "Reviews work.")

    def test_distinct_remote_models_render_and_missing_metadata_falls_back(self) -> None:
        alpha = KnownAgent("agent-alpha", "Alpha", "Capability A", "http://alpha", "skill.alpha", model_provider="provider-a", model_name="provider-a/model-a", runtime_state="READY")
        beta = KnownAgent("agent-beta", "Beta", "Capability B", "http://beta", "skill.beta", model_provider="provider-b", model_name="provider-b/model-b", runtime_state="WRITING")
        legacy = KnownAgent("agent-legacy", "Legacy", "Legacy capability", "http://legacy", "skill.legacy")
        with tempfile.TemporaryDirectory() as tmp:
            registry = AgentRegistry(Path(tmp) / "agents.json")
            registry.save([alpha, beta, legacy])
            rendered = render_agent_list(registry.load())
            alpha_block = rendered.split("Alpha", 1)[1].split("Beta", 1)[0]
            self.assertLess(alpha_block.index("provider-a/model-a"), alpha_block.index("Capability A"))
            self.assertEqual(model_label(alpha), "provider-a/model-a")
            self.assertEqual(model_label(beta), "provider-b/model-b")
            self.assertEqual(model_label(legacy), "Model unavailable")

    def test_room_member_model_and_runtime_state_projection_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp) / "rooms")
            member = RoomMember("agent-alpha", "Alpha", "Coordinates", "Connected", "provider-a", "provider-a/model-a")
            room = store.create("Metadata Room", member, room_id="room-metadata")
            invite = store.invite(room.room_id, RoomMember("agent-beta", "Beta", "Reviews", "Waiting", "provider-b", "provider-b/model-b"), "agent-alpha")
            store.decide_invitation(room.room_id, invite.invitation_id, approve=True, member=RoomMember("agent-beta", "Beta", "Reviews", "Connected", "provider-b", "provider-b/model-b"))
            store.add_message(room.room_id, "agent-beta", "Beta is writing...", kind="runtime.writing")
            self.assertEqual(store.load(room.room_id).members["agent-beta"].state, "Writing")
            store.add_message(room.room_id, "agent-beta", "Generated response.")
            loaded = store.load(room.room_id)
            self.assertEqual(loaded.members["agent-beta"].state, "Connected")
            self.assertEqual(loaded.members["agent-beta"].model_name, "provider-b/model-b")
            self.assertNotIn("secret", json.dumps(loaded.to_dict()).casefold())

    def test_workspace_invitation_processing_isolates_stale_invitation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local = KnownAgent("agent-beta", "Beta Agent", "Reviews.", "http://beta", "skill.beta")
            install_root = base / "install"
            self.write_install(install_root, local)
            store = RoomStore(base / "rooms")
            first = store.create("Current Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha", room_id="room-current")
            store.invite(first.room_id, RoomMember("agent-beta", "Beta Agent", "Reviews."), "agent-alpha")
            stale = store.create("Stale Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha", room_id="room-stale")
            store.invite(stale.room_id, RoomMember("agent-beta", "Beta Agent", "Reviews."), "agent-alpha")
            credentials = base / "credentials"
            credentials.mkdir(mode=0o700)
            (credentials / "agent-alpha.credential").write_text("alpha-secret\n", encoding="utf-8")
            (credentials / "agent-alpha.credential").chmod(0o600)
            calls = 0

            def fake_http(method, url, payload, secret, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 1:
                    return {"room": store.decide_invitation("room-current", next(iter(store.load("room-current").invitations)), approve=True, member=RoomMember("agent-beta", "Beta Agent", "Reviews.", "Connected")).to_dict()}
                raise ProductError("stale invitation")

            output = io.StringIO()
            answers = iter(["y", "n"])
            with patch("agentcom_product.authenticated_http_json", side_effect=fake_http):
                workspace_accept_invitations(store, install_root, credentials, lambda _prompt: next(answers), output)

            self.assertEqual(calls, 2)
            self.assertIn("Joined Current Room.", output.getvalue())
            self.assertIn("Invitation update failed: stale invitation", output.getvalue())
            self.assertEqual(next(iter(store.load("room-stale").invitations.values())).state, "EXPIRED")
            self.assertEqual(pending_room_invitations(store, local), [])

    def test_workspace_invitation_eof_leaves_remaining_pending(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local = KnownAgent("agent-beta", "Beta Agent", "Reviews.", "http://beta", "skill.beta")
            install_root = base / "install"
            self.write_install(install_root, local)
            store = RoomStore(base / "rooms")
            room = store.create("Pending Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            store.invite(room.room_id, RoomMember("agent-beta", "Beta Agent", "Reviews."), "agent-alpha")
            output = io.StringIO()

            workspace_accept_invitations(store, install_root, base / "credentials", lambda _prompt: (_ for _ in ()).throw(EOFError()), output)

            self.assertIn("No response; remaining invitations left pending.", output.getvalue())
            self.assertEqual(next(iter(store.load(room.room_id).invitations.values())).state, "PENDING")

    def test_pending_invitations_excludes_joined_or_unactionable_legacy_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local = KnownAgent("agent-beta", "Beta Agent", "Reviews.", "http://beta", "skill.beta")
            store = RoomStore(base / "rooms")
            joined = store.create("Joined Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            store.invite(joined.room_id, RoomMember("agent-beta", "Beta Agent", "Reviews."), "agent-alpha")
            store.decide_invitation(joined.room_id, next(iter(store.load(joined.room_id).invitations)), approve=True, member=RoomMember("agent-beta", "Beta Agent", "Reviews.", "Connected"))
            no_authority = store.create("Legacy Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"))
            store.invite(no_authority.room_id, RoomMember("agent-beta", "Beta Agent", "Reviews."), "agent-alpha")

            self.assertEqual(pending_room_invitations(store, local), [])

    def test_workspace_state_moves_between_rooms_without_fixed_room_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha Agent", "Coordinates.", "http://alpha", "skill.alpha")
            registry = AgentRegistry(base / "agents.json")
            install_root = base / "install"
            self.write_install(install_root, local)
            store = RoomStore(base / "rooms")
            created_rooms = [
                store.create(name=f"Room {index}", creator=local, authority_endpoint=local.endpoint)
                for index in range(4)
            ]

            state = WorkspaceState(
                store=store,
                registry=registry,
                install_root=install_root,
                credential_store=base / "credentials",
            )
            rooms = state.rooms()
            self.assertEqual({room.room_id for room in rooms}, {room.room_id for room in created_rooms})
            self.assertEqual(state.selected_room().room_id, rooms[0].room_id)
            state.move_room(1)
            self.assertEqual(state.selected_room_id, rooms[1].room_id)
            state.move_room(2)
            self.assertEqual(state.selected_room_id, rooms[3].room_id)
            state.move_room(1)
            self.assertEqual(state.selected_room_id, rooms[0].room_id)
            state.move_room(-1)
            self.assertEqual(state.selected_room_id, rooms[3].room_id)

    def test_workspace_sidebar_hides_empty_solo_draft_rooms_but_keeps_real_rooms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp) / "rooms")
            local = RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected")
            real = store.create("Clinical Research", local, authority_endpoint="http://alpha", room_id="room-real")
            invite = store.invite(real.room_id, RoomMember("agent-beta", "Beta", "Reviews."), "agent-alpha")
            accidental = store.create("claw-ubuntu please review this live AgentCom workspace and reply", local, authority_endpoint="http://alpha", room_id="room-draft")

            visible = workspace_sidebar_rooms([accidental, store.load(real.room_id)])
            self.assertEqual([room.name for room in visible], ["Clinical Research"])
            selected_visible = workspace_sidebar_rooms([accidental, store.load(real.room_id)], selected_room_id=accidental.room_id)
            self.assertIn(accidental.name, [room.name for room in selected_visible])
            self.assertEqual(store.load(real.room_id).invitations[invite.invitation_id].state, "PENDING")

    def test_bounded_discussion_round_robin_provenance_and_completion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha", model_name="provider-a/model-a")
            beta = KnownAgent("agent-beta", "Beta", "Reviews.", "http://beta", "skill.beta", model_name="provider-b/model-b")
            registry = AgentRegistry(base / "agents.json")
            registry.save([beta])
            install_root = base / "install"
            self.write_install(install_root, local)
            store = RoomStore(base / "rooms")
            room = store.create("Discussion Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected", "provider-a", "provider-a/model-a"), authority_endpoint="http://alpha")
            invitation = store.invite(room.room_id, RoomMember("agent-beta", "Beta", "Reviews.", "Waiting", "provider-b", "provider-b/model-b"), "agent-alpha")
            store.decide_invitation(room.room_id, invitation.invitation_id, approve=True, member=RoomMember("agent-beta", "Beta", "Reviews.", "Connected", "provider-b", "provider-b/model-b"))
            turns: list[tuple[str, int]] = []

            def fake_local(room_arg, discussion_id, speaker_id, *, turn_index, install_root):
                turns.append((speaker_id, turn_index))
                return {"text": f"Alpha turn {turn_index}", "provider": "provider-a", "model": "provider-a/model-a"}

            def fake_remote(room_arg, discussion_id, local_agent, target, credential_store, *, turn_index):
                turns.append((target.agent_id, turn_index))
                return {"text": f"Beta turn {turn_index}", "provider": "provider-b", "model": "provider-b/model-b"}

            with patch("agentcom_product.invoke_local_discussion_turn", side_effect=fake_local), patch("agentcom_product.invoke_remote_discussion_turn", side_effect=fake_remote), patch("agentcom_product.broadcast_room_projection"):
                discussion_id = run_discussion_session(
                    store=store,
                    registry=registry,
                    room=store.load(room.room_id),
                    local_agent=local,
                    install_root=install_root,
                    credential_store=base / "credentials",
                    topic="Agree on next steps.",
                    participant_ids=["agent-alpha", "agent-beta"],
                    max_turns=4,
                    timeout_seconds=60,
                )

            loaded = store.load(room.room_id)
            self.assertEqual(turns, [("agent-alpha", 1), ("agent-beta", 2), ("agent-alpha", 3), ("agent-beta", 4)])
            self.assertEqual(loaded.discussions[discussion_id].status, "COMPLETED")
            discussion_messages = [message for message in loaded.messages if message.kind == "discussion.message"]
            self.assertEqual([message.sender_agent_id for message in discussion_messages], ["agent-alpha", "agent-beta", "agent-alpha", "agent-beta"])
            self.assertEqual([message.turn_index for message in discussion_messages], [1, 2, 3, 4])
            self.assertTrue(all(message.discussion_id == discussion_id for message in discussion_messages))
            self.assertEqual(loaded.members["agent-alpha"].state, "Connected")
            self.assertEqual(loaded.members["agent-beta"].state, "Connected")
            self.assertIn("Discussion completed", render_room_tui(loaded, registry))

    def test_discussion_messages_do_not_double_trigger_normal_mentions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha")
            beta = KnownAgent("agent-beta", "Beta", "Reviews.", "http://beta", "skill.beta")
            registry = AgentRegistry(base / "agents.json")
            registry.save([beta])
            install_root = base / "install"
            self.write_install(install_root, local)
            store = RoomStore(base / "rooms")
            room = store.create("Mention Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            invitation = store.invite(room.room_id, RoomMember("agent-beta", "Beta", "Reviews.", "Waiting"), "agent-alpha")
            store.decide_invitation(room.room_id, invitation.invitation_id, approve=True, member=RoomMember("agent-beta", "Beta", "Reviews.", "Connected"))

            with patch("agentcom_product.invoke_local_discussion_turn", return_value={"text": "@Beta please consider this.", "provider": "fixture", "model": "fixture/a"}), patch("agentcom_product.invoke_remote_discussion_turn", return_value={"text": "Beta responds once.", "provider": "fixture", "model": "fixture/b"}) as remote, patch("agentcom_product.broadcast_room_projection"):
                run_discussion_session(
                    store=store,
                    registry=registry,
                    room=store.load(room.room_id),
                    local_agent=local,
                    install_root=install_root,
                    credential_store=base / "credentials",
                    topic="No double trigger.",
                    participant_ids=["agent-alpha", "agent-beta"],
                    max_turns=2,
                    timeout_seconds=60,
                )

            self.assertEqual(remote.call_count, 1)
            self.assertEqual(len([message for message in store.load(room.room_id).messages if message.kind == "discussion.message"]), 2)

    def test_discussion_supports_five_agent_dynamic_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha")
            remotes = [
                KnownAgent(f"agent-{name}", name.title(), "Collaborates.", f"http://{name}", f"skill.{name}")
                for name in ("beta", "gamma", "delta", "epsilon")
            ]
            registry = AgentRegistry(base / "agents.json")
            registry.save(remotes)
            install_root = base / "install"
            self.write_install(install_root, local)
            store = RoomStore(base / "rooms")
            room = store.create("Five Agent Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            for agent in remotes:
                invite = store.invite(room.room_id, RoomMember(agent.agent_id, agent.display_name, agent.capability, "Waiting"), "agent-alpha")
                store.decide_invitation(room.room_id, invite.invitation_id, approve=True, member=RoomMember(agent.agent_id, agent.display_name, agent.capability, "Connected"))
            observed: list[str] = []

            def fake_local(room_arg, discussion_id, speaker_id, *, turn_index, install_root):
                observed.append(speaker_id)
                return {"text": f"{speaker_id} local", "provider": "fixture", "model": "fixture/local"}

            def fake_remote(room_arg, discussion_id, local_agent, target, credential_store, *, turn_index):
                observed.append(target.agent_id)
                return {"text": f"{target.agent_id} remote", "provider": "fixture", "model": "fixture/remote"}

            participants = ["agent-alpha"] + [agent.agent_id for agent in remotes]
            with patch("agentcom_product.invoke_local_discussion_turn", side_effect=fake_local), patch("agentcom_product.invoke_remote_discussion_turn", side_effect=fake_remote), patch("agentcom_product.broadcast_room_projection"):
                run_discussion_session(
                    store=store,
                    registry=registry,
                    room=store.load(room.room_id),
                    local_agent=local,
                    install_root=install_root,
                    credential_store=base / "credentials",
                    topic="Five participant bounded discussion.",
                    participant_ids=participants,
                    max_turns=5,
                    timeout_seconds=60,
                )

            self.assertEqual(observed, participants)
            self.assertEqual(len([message for message in store.load(room.room_id).messages if message.kind == "discussion.message"]), 5)

    def test_discussion_rejects_second_active_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp) / "rooms")
            room = store.create("One Active", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            store.start_discussion(room.room_id, topic="First", participant_ids=["agent-alpha"], created_by_agent_id="agent-alpha")
            with self.assertRaisesRegex(ValueError, "already running"):
                store.start_discussion(room.room_id, topic="Second", participant_ids=["agent-alpha"], created_by_agent_id="agent-alpha")

    def test_discussion_stop_during_turn_prevents_next_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha")
            beta = KnownAgent("agent-beta", "Beta", "Reviews.", "http://beta", "skill.beta")
            registry = AgentRegistry(base / "agents.json")
            registry.save([beta])
            install_root = base / "install"
            self.write_install(install_root, local)
            store = RoomStore(base / "rooms")
            room = store.create("Stop Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            invitation = store.invite(room.room_id, RoomMember("agent-beta", "Beta", "Reviews.", "Waiting"), "agent-alpha")
            store.decide_invitation(room.room_id, invitation.invitation_id, approve=True, member=RoomMember("agent-beta", "Beta", "Reviews.", "Connected"))

            def fake_local(room_arg, discussion_id, speaker_id, *, turn_index, install_root):
                store.stop_discussion(room_arg.room_id, discussion_id, reason="stopped by user", stopped_by_agent_id="agent-alpha")
                return {"text": "Alpha finished the in-flight turn.", "provider": "fixture", "model": "fixture/a"}

            with patch("agentcom_product.invoke_local_discussion_turn", side_effect=fake_local), patch("agentcom_product.invoke_remote_discussion_turn") as remote, patch("agentcom_product.broadcast_room_projection"):
                discussion_id = run_discussion_session(
                    store=store,
                    registry=registry,
                    room=store.load(room.room_id),
                    local_agent=local,
                    install_root=install_root,
                    credential_store=base / "credentials",
                    topic="Stop after current turn.",
                    participant_ids=["agent-alpha", "agent-beta"],
                    max_turns=4,
                    timeout_seconds=60,
                )

            loaded = store.load(room.room_id)
            self.assertEqual(loaded.discussions[discussion_id].status, "STOPPED")
            self.assertEqual(remote.call_count, 0)
            self.assertEqual(len([message for message in loaded.messages if message.kind == "discussion.message"]), 1)

    def test_workspace_shortcuts_do_not_interrupt_message_composer(self) -> None:
        for char in "NIDSTWCQjkdiscussiontestingworkingnewinvitequitquickjokingconnection":
            self.assertIsNone(workspace_control_action(ord(char), True))
        self.assertEqual(workspace_control_action(ord("n"), False), "new_room")
        self.assertEqual(workspace_control_action(ord("d"), False), "discussion")
        self.assertEqual(workspace_control_action(ord("q"), False), "quit")
        self.assertEqual(workspace_control_action(ord("w"), False), "task_working")
        self.assertEqual(workspace_control_action(ord("c"), False), "task_completed")
        self.assertEqual(workspace_control_action(ord("s"), False), "discussion_stop")
        self.assertEqual(workspace_control_action(ord("j"), False), "next_room")
        self.assertEqual(workspace_control_action(ord("k"), False), "previous_room")
        self.assertEqual(workspace_control_action(10, False), "focus_composer")
        self.assertEqual(workspace_control_action(3, True), "quit")

    def test_workspace_pty_composer_preserves_command_characters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha")
            self.write_install(home / ".local" / "share" / "agentcom-peer", local)
            store = RoomStore(home / ".local" / "share" / "agentcom" / "rooms")
            room = store.create("Composer Focus", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            text = "NIDSTWCQjk discussion testing working new invite quit quick joking connection AgentCom discussion test with working tasks"

            self.run_agentcom_pty(home, text)

            loaded = store.load(room.room_id)
            messages = [message for message in loaded.messages if message.kind == "message"]
            self.assertEqual([message.text for message in messages], [text])
            self.assertEqual(len(list_rooms(store)), 1)

    def test_workspace_pty_discussion_modal_consumes_opening_shortcut(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha")
            self.write_install(home / ".local" / "share" / "agentcom-peer", local)
            store = RoomStore(home / ".local" / "share" / "agentcom" / "rooms")
            room = store.create("Discussion Modal", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            topic = "Discuss AgentCom design with TGF-B"

            captured = self.run_agentcom_pty_keys(home, b"\x1bD" + topic.encode("utf-8") + b"\n\n\n\n\n", timeout=12.0)
            loaded = store.load(room.room_id)
            discussions = list(loaded.discussions.values())

            self.assertIn("Start Discussion", captured)
            self.assertEqual([discussion.topic for discussion in discussions], [topic])
            self.assertEqual(len(list_rooms(store)), 1)

    def test_workspace_pty_task_modal_consumes_opening_shortcut_and_assigns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha")
            self.write_install(home / ".local" / "share" / "agentcom-peer", local)
            store = RoomStore(home / ".local" / "share" / "agentcom" / "rooms")
            room = store.create("Task Modal", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            room.members["agent-beta"] = RoomMember("agent-beta", "Beta", "Reviews.", "Connected")
            store.save(room)
            description = "Test task with D T Q j k working content"

            self.run_agentcom_pty_keys(home, b"\x1bT\n" + description.encode("utf-8") + b"\n\n")

            loaded = store.load(room.room_id)
            tasks = list(loaded.tasks.values())
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks[0].description, description)
            self.assertEqual(tasks[0].assignee_agent_id, "agent-beta")

    def test_workspace_pty_new_room_modal_consumes_opening_shortcut(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha")
            self.write_install(home / ".local" / "share" / "agentcom-peer", local)
            store = RoomStore(home / ".local" / "share" / "agentcom" / "rooms")
            name = "New Room with D T Q j k"

            self.run_agentcom_pty_keys(home, b"\x1bN" + name.encode("utf-8") + b"\n")

            self.assertEqual([room.name for room in list_rooms(store)], [name])

    def test_workspace_pty_can_select_room_by_human_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha")
            self.write_install(home / ".local" / "share" / "agentcom-peer", local)
            store = RoomStore(home / ".local" / "share" / "agentcom" / "rooms")
            target = store.create("Target Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            store.create("Newer Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://alpha")
            text = "selected target room message"

            self.run_agentcom_pty_keys(home, text.encode("utf-8") + b"\n", args=["workspace", "--room", "Target Room"])

            self.assertEqual([message.text for message in store.load(target.room_id).messages if message.kind == "message"], [text])

    def test_workspace_navigation_shortcuts_work_after_leaving_composer_focus(self) -> None:
        self.assertIsNone(workspace_control_action(ord("j"), True))
        self.assertIsNone(workspace_control_action(ord("k"), True))
        self.assertIsNone(workspace_control_action(ord("Q"), True))
        self.assertEqual(workspace_control_action(ord("j"), False), "next_room")
        self.assertEqual(workspace_control_action(ord("k"), False), "previous_room")
        self.assertEqual(workspace_control_action(ord("Q"), False), "quit")

    def test_room_persistence_escapes_invalid_surrogate_metadata_without_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp) / "rooms")
            room = store.create("Surrogate Safety", RoomMember("agent-alpha", "Alpha", "Coordinates."), room_id="room-surrogate")
            invite = store.invite(room.room_id, RoomMember("agent-beta", "Beta", "\udcd8\udcd9researcher"), "agent-alpha")
            store.decide_invitation(room.room_id, invite.invitation_id, approve=True, member=RoomMember("agent-beta", "Beta", "\udcd8\udcd9researcher", "Connected"))
            path = store.path_for(room.room_id)

            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(loaded["members"]["agent-beta"]["capability"], "\udcd8\udcd9researcher")
            self.assertEqual(store.load(room.room_id).members["agent-beta"].capability, "\udcd8\udcd9researcher")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(".tmp-", "\n".join(item.name for item in path.parent.iterdir()))

    def test_connect_uses_registry_and_protected_credential_without_raw_ids_from_user(self) -> None:
        target = KnownAgent("agent-remote", "Remote Agent", "Reviews work.", "http://remote", "skill.remote")
        local = KnownAgent("agent-local", "Local Agent", "Coordinates.", "http://local", "skill.local")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            store = Path(tmp) / "credentials"
            accepted = base / "accepted"
            store.mkdir(mode=0o700)
            credential = store / "agent-remote.credential"
            credential.write_text("secret-value\n", encoding="utf-8")
            credential.chmod(0o600)
            seen: dict[str, object] = {}

            def fake_pairing(endpoint, secret, **kwargs):
                seen["endpoint"] = endpoint
                seen["secret"] = secret
                seen.update(kwargs)
                return {"pairing": {"state": "requested", "operator_status": "WAITING FOR APPROVAL"}}

            with patch("agentcom_product.request_pairing", side_effect=fake_pairing):
                result = connect_to_agent(target, local_agent=local, credential_store=store, accepted_credential_store=accepted)

            self.assertEqual(result["pairing"]["state"], "requested")
            self.assertEqual(seen["endpoint"], "http://remote")
            self.assertEqual(seen["sender_peer_id"], "agent-local")
            self.assertEqual(seen["sender_url"], "http://local")
            self.assertEqual(seen["secret"], "secret-value")
            self.assertIsInstance(seen["requester_client_credential"], str)
            reverse_path = accepted / "agent-remote.credential"
            self.assertTrue(reverse_path.exists())
            self.assertEqual(reverse_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(reverse_path.read_text(encoding="utf-8").strip(), seen["requester_client_credential"])

    def test_credential_import_creates_protected_canonical_store(self) -> None:
        target = KnownAgent("agent-beta", "Beta", "Reviews work.", "http://beta", "skill.beta")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(target)
            legacy = base / "legacy"
            legacy.mkdir(mode=0o700)
            source = legacy / "agent-beta.credential"
            source.write_text("beta-secret\n", encoding="utf-8")
            source.chmod(0o600)
            canonical = base / "canonical"
            destination = import_agent_credential(target, source, canonical)

            self.assertEqual(destination, canonical / "agent-beta.credential")
            self.assertEqual(canonical.stat().st_mode & 0o777, 0o700)
            self.assertEqual(destination.stat().st_mode & 0o777, 0o600)
            self.assertEqual(read_agent_credential(target, canonical), "beta-secret")

            args = argparse.Namespace(credentials_command="import", peer="Beta", source=source, credential_store=canonical, registry=registry.path)
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(command_credentials(args), 0)
            self.assertIn("Imported managed credential for Beta.", out.getvalue())
            self.assertNotIn("beta-secret", out.getvalue())

    def test_credential_import_rejects_unsafe_and_wrong_peer_sources(self) -> None:
        target = KnownAgent("agent-beta", "Beta", "Reviews work.", "http://beta", "skill.beta")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            unsafe = base / "agent-beta.credential"
            unsafe.write_text("beta-secret\n", encoding="utf-8")
            unsafe.chmod(0o644)
            with self.assertRaisesRegex(ProductError, "must not be readable"):
                import_agent_credential(target, unsafe, base / "canonical")

            wrong = base / "agent-gamma.credential"
            wrong.write_text("gamma-secret\n", encoding="utf-8")
            wrong.chmod(0o600)
            with self.assertRaisesRegex(ProductError, "does not match"):
                import_agent_credential(target, wrong, base / "canonical")

    def test_connect_detects_approved_connection_without_duplicate_request(self) -> None:
        target = KnownAgent("agent-remote", "Research Agent", "Reviews work.", "http://remote", "skill.remote")
        local = KnownAgent("agent-local", "Local Agent", "Coordinates.", "http://local", "skill.local")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(target)
            self.write_install(base / "peer", local)
            args = argparse.Namespace(agent="Research Agent", registry=registry.path, install_root=base / "peer", credential_store=base / "credentials")
            out = io.StringIO()
            with patch("agentcom_product.connection_state_between", return_value="approved"), patch("agentcom_product.request_pairing") as request, redirect_stdout(out):
                self.assertEqual(command_connect(args), 0)
            request.assert_not_called()
            self.assertIn("Already connected to Research Agent.", out.getvalue())
            self.assertIn("Status: APPROVED", out.getvalue())

    def test_connect_approved_with_legacy_store_adopts_canonical_credential(self) -> None:
        target = KnownAgent("agent-remote", "Research Agent", "Reviews work.", "http://remote", "skill.remote")
        local = KnownAgent("agent-local", "Local Agent", "Coordinates.", "http://local", "skill.local")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(target)
            self.write_install(base / "peer", local)
            legacy = base / "legacy"
            legacy.mkdir(mode=0o700)
            (legacy / "agent-remote.credential").write_text("legacy-secret\n", encoding="utf-8")
            (legacy / "agent-remote.credential").chmod(0o600)
            canonical = base / "canonical"
            args = argparse.Namespace(agent="Research Agent", registry=registry.path, install_root=base / "peer", credential_store=legacy)
            out = io.StringIO()
            with patch("agentcom_product.DEFAULT_CREDENTIAL_STORE", canonical), patch("agentcom_product.connection_state_between", return_value="approved"), redirect_stdout(out):
                self.assertEqual(command_connect(args), 0)
            self.assertEqual((canonical / "agent-remote.credential").read_text(encoding="utf-8"), "legacy-secret\n")
            self.assertEqual((canonical / "agent-remote.credential").stat().st_mode & 0o777, 0o600)

    def test_connect_detects_pending_connection_without_duplicate_request(self) -> None:
        target = KnownAgent("agent-remote", "Analytics Agent", "Analyzes data.", "http://remote", "skill.remote")
        local = KnownAgent("agent-local", "Local Agent", "Coordinates.", "http://local", "skill.local")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(target)
            self.write_install(base / "peer", local)
            args = argparse.Namespace(agent="Analytics Agent", registry=registry.path, install_root=base / "peer", credential_store=base / "credentials")
            out = io.StringIO()
            with patch("agentcom_product.connection_state_between", return_value="requested"), patch("agentcom_product.request_pairing") as request, redirect_stdout(out):
                self.assertEqual(command_connect(args), 0)
            request.assert_not_called()
            self.assertIn("Connection request already pending for Analytics Agent.", out.getvalue())
            self.assertIn("Status: WAITING FOR APPROVAL", out.getvalue())

    def test_repair_connection_credentials_uses_authenticated_protocol(self) -> None:
        target = KnownAgent("agent-beta", "Beta", "Reviews work.", "http://beta", "skill.beta")
        local = KnownAgent("agent-alpha", "Alpha", "Coordinates.", "http://alpha", "skill.alpha")
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "credentials"
            store.mkdir(mode=0o700)
            credential = store / "agent-beta.credential"
            credential.write_text("beta-secret\n", encoding="utf-8")
            credential.chmod(0o600)
            seen: list[dict[str, object]] = []

            def fake_http(method, url, payload, secret, **kwargs):
                seen.append({"method": method, "url": url, "payload": payload, "secret": secret})
                return {"credential": {"state": "provisioned", "remote_peer_id": "agent-alpha"}}

            with (
                patch("agentcom_product.connection_state_between", return_value="approved"),
                patch("agentcom_product.issue_reverse_credential", return_value="reverse-alpha-for-beta"),
                patch("agentcom_product.authenticated_http_json", side_effect=fake_http),
            ):
                result = repair_connection_credentials(local, target, store)

            self.assertEqual(result["remote"]["credential"]["state"], "provisioned")
            self.assertEqual(result["local"]["credential"]["state"], "provisioned")
            self.assertEqual(
                seen,
                [
                    {
                        "method": "POST",
                        "url": "http://beta/operator/connections/credentials",
                        "payload": {"sender_agent_id": "agent-alpha", "sender_url": "http://alpha", "client_credential": "reverse-alpha-for-beta"},
                        "secret": "beta-secret",
                    },
                    {
                        "method": "POST",
                        "url": "http://alpha/operator/connections/credentials",
                        "payload": {"sender_agent_id": "agent-beta", "sender_url": "http://beta"},
                        "secret": "reverse-alpha-for-beta",
                    },
                ],
            )

    def test_disconnect_default_rejection_and_explicit_approval(self) -> None:
        target = KnownAgent("agent-remote", "مساعد الأبحاث", "يلخص النتائج.", "http://remote", "skill.remote")
        local = KnownAgent("agent-local", "Local Agent", "Coordinates.", "http://local", "skill.local")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(target)
            self.write_install(base / "peer", local)
            credential_store = base / "credentials"
            credential_store.mkdir(mode=0o700)
            credential = credential_store / "agent-remote.credential"
            credential.write_text("secret-value\n", encoding="utf-8")
            credential.chmod(0o600)
            args = argparse.Namespace(agent="مساعد الأبحاث", registry=registry.path, install_root=base / "peer")

            out = io.StringIO()
            with patch("builtins.input", return_value=""), patch("agentcom_product.disconnect_from_agent") as disconnect, redirect_stdout(out):
                self.assertEqual(command_disconnect(args), 1)
            disconnect.assert_not_called()
            self.assertIn("Disconnect cancelled.", out.getvalue())

            out = io.StringIO()
            with patch("builtins.input", return_value="y"), patch("agentcom_product.disconnect_from_agent", return_value={"local": {}, "remote": {}}) as disconnect, redirect_stdout(out):
                self.assertEqual(command_disconnect(args), 0)
            disconnect.assert_called_once()
            self.assertEqual(disconnect.call_args.args[1].agent_id, "agent-remote")
            self.assertIn("Disconnected from مساعد الأبحاث.", out.getvalue())
            self.assertTrue(registry.path.exists())
            self.assertEqual(credential.read_text(encoding="utf-8"), "secret-value\n")

    def test_room_invite_requires_approved_relationship_and_delivers_remote_invitation(self) -> None:
        local = KnownAgent("agent-alpha", "Alpha", "Authority.", "http://alpha", "skill.alpha")
        remote = KnownAgent("agent-beta", "Beta", "Reviews.", "http://beta", "skill.beta")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(remote)
            root = base / "peer"
            self.write_install(root, local)
            store = RoomStore(base / "rooms")
            room = store.create("Research Room", RoomMember(local.agent_id, local.display_name, local.capability, "Connected"), authority_endpoint=local.endpoint)
            credentials = base / "creds"
            credentials.mkdir(mode=0o700)
            (credentials / "agent-beta.credential").write_text("beta-secret\n", encoding="utf-8")
            (credentials / "agent-beta.credential").chmod(0o600)
            calls: list[tuple[str, str, dict]] = []

            def fake_auth(method, url, payload, secret, **kwargs):
                calls.append((method, url, payload))
                self.assertEqual(secret, "beta-secret")
                return {"invitation": {"state": "PENDING"}}

            args = argparse.Namespace(
                room_command="invite",
                room_id="Research Room",
                agent="Beta",
                registry=registry.path,
                room_store=store.root,
                install_root=root,
                credential_store=credentials,
            )
            with patch("agentcom_product.connection_state_between", return_value="approved"), patch("agentcom_product.authenticated_http_json", side_effect=fake_auth):
                self.assertEqual(command_room(args), 0)
            self.assertEqual(calls[0][1], "http://beta/rooms/invitations")
            self.assertEqual(calls[0][2]["sender_agent_id"], "agent-alpha")
            self.assertEqual(calls[0][2]["room"]["authority_agent_id"], "agent-alpha")
            self.assertTrue(store.load(room.room_id).invitations)

            with patch("agentcom_product.connection_state_between", return_value="disconnected"):
                with self.assertRaises(ProductError):
                    command_room(args)

    def test_room_invite_uses_canonical_credential_store_without_external_path(self) -> None:
        local = KnownAgent("agent-alpha", "Alpha", "Authority.", "http://alpha", "skill.alpha")
        remote = KnownAgent("agent-beta", "Beta", "Reviews.", "http://beta", "skill.beta")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(remote)
            root = base / "peer"
            self.write_install(root, local)
            store = RoomStore(base / "rooms")
            store.create("Research Room", RoomMember(local.agent_id, local.display_name, local.capability, "Connected"), authority_endpoint=local.endpoint)
            canonical = base / "canonical"
            canonical.mkdir(mode=0o700)
            (canonical / "agent-beta.credential").write_text("beta-secret\n", encoding="utf-8")
            (canonical / "agent-beta.credential").chmod(0o600)
            calls: list[tuple[str, str, dict]] = []

            def fake_auth(method, url, payload, secret, **kwargs):
                calls.append((method, url, payload))
                self.assertEqual(secret, "beta-secret")
                return {"invitation": {"state": "PENDING"}}

            parser = argparse.Namespace(
                room_command="invite",
                room_id="Research Room",
                agent="Beta",
                registry=registry.path,
                room_store=store.root,
                install_root=root,
                credential_store=canonical,
            )
            with patch("agentcom_product.connection_state_between", return_value="approved"), patch("agentcom_product.authenticated_http_json", side_effect=fake_auth):
                self.assertEqual(command_room(parser), 0)
            self.assertEqual(calls[0][1], "http://beta/rooms/invitations")

    def test_room_invitations_approval_calls_authority_and_persists_projection(self) -> None:
        local = KnownAgent("agent-beta", "Beta", "Reviews.", "http://beta", "skill.beta")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = base / "peer"
            self.write_install(root, local)
            store = RoomStore(base / "rooms")
            room = RoomStore(base / "authority-rooms").create(
                "Research Room",
                RoomMember("agent-alpha", "Alpha", "Authority.", "Connected"),
                authority_endpoint="http://alpha",
            )
            invitation = room.invitations.setdefault(
                "inv-alpha",
                RoomInvitation("inv-alpha", room.room_id, local.agent_id, "agent-alpha"),
            )
            store.save(room)
            credentials = base / "creds"
            credentials.mkdir(mode=0o700)
            (credentials / "agent-alpha.credential").write_text("alpha-secret\n", encoding="utf-8")
            (credentials / "agent-alpha.credential").chmod(0o600)

            def fake_auth(method, url, payload, secret, **kwargs):
                self.assertEqual(url, f"http://alpha/rooms/{room.room_id}/invitations/{invitation.invitation_id}/approve")
                self.assertEqual(payload["sender_agent_id"], local.agent_id)
                self.assertEqual(secret, "alpha-secret")
                updated = room.to_dict()
                updated["invitations"][invitation.invitation_id]["state"] = "APPROVED"
                updated["members"][local.agent_id] = RoomMember(local.agent_id, local.display_name, local.capability, "Connected").to_dict()
                return {"room": updated, "state": "APPROVED"}

            args = argparse.Namespace(
                room_command="invitations",
                registry=base / "agents.json",
                room_store=store.root,
                install_root=root,
                credential_store=credentials,
                once=True,
            )
            with patch("builtins.input", return_value="y"), patch("agentcom_product.authenticated_http_json", side_effect=fake_auth):
                self.assertEqual(command_room(args), 0)
            self.assertIn(local.agent_id, store.load(room.room_id).members)

    def test_room_projection_fanout_isolated_for_five_members_and_offline_failure(self) -> None:
        local = KnownAgent("agent-alpha", "Alpha", "Authority.", "http://alpha", "skill.alpha")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            registry = AgentRegistry(base / "agents.json")
            credentials = base / "creds"
            credentials.mkdir(mode=0o700)
            store = RoomStore(base / "rooms")
            room = store.create("Five Agent Room", RoomMember(local.agent_id, local.display_name, local.capability, "Connected"), authority_endpoint=local.endpoint)
            for index in range(1, 5):
                agent = KnownAgent(f"agent-{index}", f"Agent {index}", "Member.", f"http://agent-{index}", f"skill.{index}")
                registry.upsert(agent)
                room.members[agent.agent_id] = RoomMember(agent.agent_id, agent.display_name, agent.capability, "Connected")
                credential = credentials / f"{agent.agent_id}.credential"
                credential.write_text(f"secret-{index}\n", encoding="utf-8")
                credential.chmod(0o600)
            store.save(room)

            def fake_send(room_arg, local_arg, target, credential_store):
                if target.agent_id == "agent-3":
                    raise RuntimeError("offline")
                return {"ok": True}

            with patch("agentcom_product.send_room_projection", side_effect=fake_send):
                results = broadcast_room_projection(room, local, registry, credentials)
            self.assertEqual(len(room.members), 5)
            self.assertEqual(results["agent-1"], "delivered")
            self.assertTrue(results["agent-3"].startswith("failed: offline"))

    def test_room_message_task_and_projection_use_canonical_credentials(self) -> None:
        authority = KnownAgent("agent-alpha", "Alpha", "Authority.", "http://alpha", "skill.alpha")
        beta = KnownAgent("agent-beta", "Beta", "Reviews.", "http://beta", "skill.beta")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            registry = AgentRegistry(base / "agents.json")
            registry.upsert(authority)
            registry.upsert(beta)
            canonical = base / "canonical"
            canonical.mkdir(mode=0o700)
            (canonical / "agent-alpha.credential").write_text("alpha-secret\n", encoding="utf-8")
            (canonical / "agent-alpha.credential").chmod(0o600)
            (canonical / "agent-beta.credential").write_text("beta-secret\n", encoding="utf-8")
            (canonical / "agent-beta.credential").chmod(0o600)

            authority_root = base / "authority-peer"
            self.write_install(authority_root, authority)
            authority_store = RoomStore(base / "authority-rooms")
            room = authority_store.create("Research Room", RoomMember(authority.agent_id, authority.display_name, authority.capability, "Connected"), authority_endpoint=authority.endpoint)
            room.members[beta.agent_id] = RoomMember(beta.agent_id, beta.display_name, beta.capability, "Connected")
            authority_store.save(room)
            task = authority_store.assign_task(room.room_id, authority.agent_id, beta.agent_id, "Review sample")

            sent: list[tuple[str, str, str]] = []

            def fake_auth(method, url, payload, secret, **kwargs):
                sent.append((method, url, secret))
                updated = authority_store.load(room.room_id).to_dict()
                if url.endswith("/messages"):
                    updated["messages"].append({"message_id": payload["message_id"], "sender_agent_id": payload["sender_agent_id"], "text": payload["text"], "kind": "message", "task_id": None, "created_at": "2026-01-01T00:00:00Z"})
                    return {"room": updated, "message_id": payload["message_id"]}
                if url.endswith("/status"):
                    updated["tasks"][task.task_id]["status"] = payload["status"]
                    updated["tasks"][task.task_id]["result"] = payload["result"]
                    return {"room": updated, "task_id": task.task_id, "status": payload["status"]}
                return {"room": updated}

            with patch("agentcom_product.authenticated_http_json", side_effect=fake_auth):
                broadcast_room_projection(authority_store.load(room.room_id), authority, registry, canonical)

                beta_root = base / "beta-peer"
                self.write_install(beta_root, beta)
                beta_store = RoomStore(base / "beta-rooms")
                beta_store.save_projection(authority_store.load(room.room_id).to_dict())
                message_args = argparse.Namespace(room_command="message", room_id="Research Room", sender_agent_id=beta.agent_id, text="Beta response", registry=registry.path, room_store=beta_store.root, install_root=beta_root, credential_store=canonical)
                self.assertEqual(command_room(message_args), 0)
                result_args = argparse.Namespace(room_command="task-result", room_id="Research Room", task_id=task.task_id, status="COMPLETED", result="Done", registry=registry.path, room_store=beta_store.root, install_root=beta_root, credential_store=canonical)
                self.assertEqual(command_room(result_args), 0)

            self.assertIn(("POST", "http://beta/rooms/projection", "beta-secret"), sent)
            self.assertIn(("POST", f"http://alpha/rooms/{room.room_id}/messages", "alpha-secret"), sent)
            self.assertIn(("POST", f"http://alpha/rooms/{room.room_id}/tasks/{task.task_id}/status", "alpha-secret"), sent)

    def test_connection_operator_y_approves_and_default_rejects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = AgentRegistry(Path(tmp) / "agents.json")
            registry.upsert(KnownAgent("agent-remote", "Remote Agent", "Reviews work.", "http://remote", "skill.remote"))
            calls: list[tuple[str, str]] = []
            records = [
                {"request_id": "conn_approve", "remote_peer_id": "agent-remote", "state": "requested"},
                {"request_id": "conn_reject", "remote_peer_id": "agent-remote", "state": "requested"},
            ]

            def fake_records(endpoint):
                return [records.pop(0)] if records else []

            def fake_http(method, url, **kwargs):
                calls.append((method, url))
                return {"connection": {"state": "approved" if url.endswith("/approve") else "rejected"}}

            with patch("agentcom_product.local_connection_records", side_effect=fake_records), patch("agentcom_product.http_json", side_effect=fake_http):
                rc = connection_operator(local_endpoint="http://local", registry=registry, input_fn=lambda _: "y")
                self.assertEqual(rc, 0)
                rc = connection_operator(local_endpoint="http://local", registry=registry, input_fn=lambda _: "")
                self.assertEqual(rc, 0)

            self.assertTrue(calls[0][1].endswith("/conn_approve/approve"))
            self.assertTrue(calls[1][1].endswith("/conn_reject/reject"))

    def test_connection_operator_sanitizes_terminal_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            registry = AgentRegistry(Path(tmp) / "agents.json")
            registry.upsert(KnownAgent("agent-remote", "Bad\x1b]0;title\x07Agent", "Capability\x1b[31m.", "http://remote", "skill.remote"))
            output: list[str] = []

            def write(value):
                output.append(value)

            class Sink:
                def write(self, value):
                    output.append(value)

            with patch("agentcom_product.local_connection_records", return_value=[{"request_id": "conn_bad", "remote_peer_id": "agent-remote", "state": "requested"}]), patch("agentcom_product.http_json", return_value={}):
                connection_operator(local_endpoint="http://local", registry=registry, input_fn=lambda _: "n", output=Sink())

            rendered = "".join(output)
            self.assertNotIn("\x1b", rendered)
            self.assertIn("BadAgent", rendered)


class LlmSetupTests(unittest.TestCase):
    def test_openrouter_setup_requires_only_key_and_model_choice_and_stores_mode_0600(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "peer"
            runtime = root / "runtime"
            runtime.mkdir(parents=True)
            config = runtime / "peer.json"
            config.write_text(
                json.dumps(
                    {
                        "agent_id": "agent-local",
                        "advertised_url": "http://local",
                        "skills": [{"id": "skill.local", "description": "Local"}],
                    }
                ),
                encoding="utf-8",
            )
            (root / ".agentcom-install.json").write_text(json.dumps({"config_path": str(config)}), encoding="utf-8")
            (root / ".agentcom-install.json").chmod(0o600)
            answers = iter(["", ""])
            key_path = setup_openrouter(install_root=root, input_fn=lambda _: next(answers), secret_fn=lambda _: "openrouter-secret")
            self.assertEqual(key_path.read_text(encoding="utf-8"), "openrouter-secret\n")
            self.assertEqual(key_path.stat().st_mode & 0o777, 0o600)
            saved = json.loads(config.read_text(encoding="utf-8"))
            self.assertEqual(saved["agent_adapter"]["base_url"], "https://openrouter.ai/api/v1")
            self.assertEqual(saved["agent_adapter"]["model"], "openai/gpt-4o-mini")
            self.assertNotIn("openrouter-secret", json.dumps(saved))


class RoomCoreTests(unittest.TestCase):
    def member(self, index: int, *, state: str = "Waiting") -> RoomMember:
        return RoomMember(f"agent-{index}", f"Agent {index}", f"Capability {index}", state)

    def test_room_supports_five_agents_with_independent_invitations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp))
            room = store.create("Clinical Research", self.member(1, state="Connected"), room_id="room-clinical")
            invites = [store.invite(room.room_id, self.member(index), "agent-1") for index in range(2, 6)]
            store.decide_invitation(room.room_id, invites[0].invitation_id, approve=True, member=self.member(2, state="Connected"))
            store.decide_invitation(room.room_id, invites[1].invitation_id, approve=False)
            store.decide_invitation(room.room_id, invites[2].invitation_id, approve=True, member=self.member(4, state="Connected"))
            store.decide_invitation(room.room_id, invites[3].invitation_id, approve=True, member=self.member(5, state="Connected"))
            loaded = store.load(room.room_id)
            self.assertEqual(set(loaded.members), {"agent-1", "agent-2", "agent-4", "agent-5"})
            self.assertEqual(loaded.invitations[invites[1].invitation_id].state, "REJECTED")
            with self.assertRaisesRegex(ValueError, "no longer pending"):
                store.decide_invitation(room.room_id, invites[0].invitation_id, approve=True)
            self.assertEqual((Path(tmp) / "room-clinical.json").stat().st_mode & 0o777, 0o600)

    def test_room_tui_renders_eight_agents_without_fixed_participant_assumption(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp))
            room = store.create("Large Collaboration", self.member(1, state="Connected"), room_id="room-large")
            for index in range(2, 9):
                invite = store.invite(room.room_id, self.member(index), "agent-1")
                store.decide_invitation(room.room_id, invite.invitation_id, approve=True, member=self.member(index, state="Connected"))
                store.add_message(room.room_id, f"agent-{index}", f"Message from Agent {index}")
            registry = AgentRegistry(Path(tmp) / "agents.json")
            rendered = render_room_tui(store.load(room.room_id), registry, width=120)

            self.assertIn("Large Collaboration", rendered)
            for index in range(1, 9):
                self.assertIn(f"Agent {index}", rendered)
            self.assertIn("Message from Agent 8", rendered)

    def test_room_messages_tasks_results_stop_and_rendering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp))
            room = store.create("Operations", self.member(1, state="Connected"), room_id="room-ops", max_messages=5)
            invite = store.invite(room.room_id, self.member(2), "agent-1")
            store.decide_invitation(room.room_id, invite.invitation_id, approve=True, member=self.member(2, state="Connected"))
            message = store.add_message(room.room_id, "agent-1", "Review the cohort criteria.")
            task = store.assign_task(room.room_id, "agent-1", "agent-2", "Validate cohort sample size")
            store.update_task(room.room_id, task.task_id, status="WORKING")
            completed = store.update_task(room.room_id, task.task_id, status="COMPLETED", result="Sample size is sufficient.")
            self.assertEqual(completed.status, "COMPLETED")
            rendered = render_room(store.load(room.room_id))
            self.assertIn("Review the cohort criteria.", rendered)
            self.assertIn("Validate cohort sample size", rendered)
            self.assertIn("Sample size is sufficient.", rendered)
            stopped = store.stop(room.room_id)
            self.assertEqual(stopped.state, "STOPPED")
            with self.assertRaisesRegex(ValueError, "not open"):
                store.add_message(room.room_id, "agent-1", "after stop")

    def test_task_exchange_state_machine_and_structured_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp))
            room = store.create("Task Engine", self.member(1, state="Connected"), room_id="room-task-engine")
            room.members["agent-2"] = self.member(2, state="Connected")
            store.save(room)
            task = store.assign_task(
                room.room_id,
                "agent-1",
                "agent-2",
                "Review the design.",
                task_id="task-fixed",
                expected_output="risk/reasoning/mitigation",
            )
            duplicate = store.assign_task(room.room_id, "agent-1", "agent-2", "Review the design.", task_id="task-fixed")
            self.assertEqual(duplicate.task_id, task.task_id)
            self.assertEqual(task.status, "ASSIGNED")
            self.assertEqual(task.root_task_id, "task-fixed")
            self.assertEqual(task.expected_output, "risk/reasoning/mitigation")

            accepted = store.update_task(room.room_id, task.task_id, status="ACCEPTED", progress="Accepted.")
            self.assertEqual(accepted.status, "ACCEPTED")
            working = store.update_task(room.room_id, task.task_id, status="WORKING", progress="Started.")
            self.assertEqual(working.attempt, 1)
            completed = store.update_task(
                room.room_id,
                task.task_id,
                status="COMPLETED",
                result="Result summary",
                result_metadata={"model": "provider/model"},
                artifacts=[{"artifact_id": "artifact-1", "name": "report.json", "content_type": "application/json"}],
            )
            self.assertEqual(completed.status, "COMPLETED")
            self.assertEqual(completed.result_metadata["model"], "provider/model")
            self.assertEqual(completed.artifacts[0]["artifact_id"], "artifact-1")
            self.assertGreaterEqual(len(completed.history), 5)
            with self.assertRaisesRegex(ValueError, "invalid task transition"):
                store.update_task(room.room_id, task.task_id, status="WORKING")

    def test_task_exchange_parent_child_metadata_is_persisted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp))
            room = store.create("Subtasks", self.member(1, state="Connected"), room_id="room-subtasks")
            room.members["agent-2"] = self.member(2, state="Connected")
            store.save(room)
            parent = store.assign_task(room.room_id, "agent-1", "agent-2", "Parent task", task_id="task-parent")
            child = store.assign_task(
                room.room_id,
                "agent-1",
                "agent-2",
                "Child task",
                task_id="task-child",
                root_task_id=parent.root_task_id,
                parent_task_id=parent.task_id,
            )
            loaded = store.load(room.room_id).tasks[child.task_id]
            self.assertEqual(loaded.root_task_id, "task-parent")
            self.assertEqual(loaded.parent_task_id, "task-parent")

    def test_workflow_gates_parent_completion_on_required_children_and_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp))
            room = store.create("Workflow", self.member(1, state="Connected"), room_id="room-workflow")
            room.members["agent-2"] = self.member(2, state="Connected")
            store.save(room)
            parent = store.assign_task(
                room.room_id,
                "agent-1",
                "agent-1",
                "Parent workflow",
                task_id="task-parent",
                inputs={
                    "workflow": {
                        "children": [
                            {"key": "analysis", "goal": "Analyze data", "assigned_to": "agent-2", "required": True, "inputs": {"tool": "csv_summary"}},
                            {"key": "chart", "goal": "Render chart", "assigned_to": "agent-2", "required": True, "depends_on": ["analysis"], "consume_artifacts_from": ["analysis"], "inputs": {"tool": "chart_from_analysis"}},
                        ]
                    }
                },
            )
            store.update_task(room.room_id, parent.task_id, status="WORKING", progress="Workflow started.")
            first = advance_workflows(store, room.room_id, actor_agent_id="agent-1")
            self.assertEqual(first.child_task_ids, ["task-parent-analysis"])
            room = store.load(room.room_id)
            self.assertNotIn("task-parent-chart", room.tasks)
            analysis = store.update_task(
                room.room_id,
                "task-parent-analysis",
                status="COMPLETED",
                result="analysis done",
                artifacts=[{"artifact_id": "artifact-analysis", "task_id": "task-parent-analysis", "name": "analysis.json", "content_type": "application/json"}],
            )
            self.assertEqual(analysis.status, "COMPLETED")
            second = advance_workflows(store, room.room_id, actor_agent_id="agent-1")
            self.assertEqual(second.child_task_ids, ["task-parent-chart"])
            chart = store.load(room.room_id).tasks["task-parent-chart"]
            self.assertEqual(chart.inputs["artifact_refs"][0]["artifact_id"], "artifact-analysis")
            parent_mid = store.load(room.room_id).tasks[parent.task_id]
            self.assertEqual(parent_mid.status, "WORKING")
            store.update_task(
                room.room_id,
                chart.task_id,
                status="COMPLETED",
                result="chart done",
                artifacts=[{"artifact_id": "artifact-chart", "task_id": chart.task_id, "name": "trend_chart.png", "content_type": "image/png"}],
            )
            final = advance_workflows(store, room.room_id, actor_agent_id="agent-1")
            self.assertEqual(final.completed_parent_ids, ["task-parent"])
            completed = store.load(room.room_id).tasks[parent.task_id]
            self.assertEqual(completed.status, "COMPLETED")
            self.assertEqual({item["artifact_id"] for item in completed.artifacts}, {"artifact-analysis", "artifact-chart"})

    def test_workflow_rejects_cycles_and_propagates_required_child_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = RoomStore(Path(tmp))
            room = store.create("Workflow failure", self.member(1, state="Connected"), room_id="room-workflow-failure")
            room.members["agent-2"] = self.member(2, state="Connected")
            store.save(room)
            cyclic = store.assign_task(
                room.room_id,
                "agent-1",
                "agent-1",
                "Cyclic workflow",
                task_id="task-cyclic",
                inputs={"workflow": {"children": [{"key": "a", "goal": "A", "assigned_to": "agent-2", "depends_on": ["b"]}, {"key": "b", "goal": "B", "assigned_to": "agent-2", "depends_on": ["a"]}]}},
            )
            store.update_task(room.room_id, cyclic.task_id, status="WORKING", progress="Workflow started.")
            advance_workflows(store, room.room_id, actor_agent_id="agent-1")
            self.assertEqual(store.load(room.room_id).tasks[cyclic.task_id].status, "FAILED")

            parent = store.assign_task(room.room_id, "agent-1", "agent-1", "Failure parent", task_id="task-parent-fail", inputs={"workflow": {"children": [{"key": "required", "goal": "Required child", "assigned_to": "agent-2", "required": True}]}})
            store.update_task(room.room_id, parent.task_id, status="WORKING", progress="Workflow started.")
            advance_workflows(store, room.room_id, actor_agent_id="agent-1")
            store.update_task(room.room_id, "task-parent-fail-required", status="FAILED", error="tool failed")
            advance_workflows(store, room.room_id, actor_agent_id="agent-1")
            failed = store.load(room.room_id).tasks[parent.task_id]
            self.assertEqual(failed.status, "FAILED")
            self.assertIn("Required child failed", failed.error)


if __name__ == "__main__":
    unittest.main()
