from __future__ import annotations

import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from agentcom_conversation import ConversationTurn
from agentcom_tui import (
    AgentComState,
    ConversationAgentDisplay,
    CursesView,
    SseWorker,
    conversation_activity_label,
    render_conversation_event_line,
    render_conversation_room,
    render_conversation_turn,
    run_pairing_operator,
    run_smoke,
    sanitize_data,
)


def message(index: int, sender: str, receiver: str, message_type: str, *, artifact: bool = False) -> dict:
    return {
        "conversation_id": f"msg_{index}",
        "sequence": index,
        "interaction_id": f"interaction_{index}",
        "task_id": "task_demo",
        "trace_id": "trace_demo",
        "message_id": f"msg_{index}",
        "canonical_message_id": f"msg_{index}",
        "in_reply_to": None if index == 1 else f"msg_{index - 1}",
        "kind": "operator_message" if sender == "ui" else "produced_message" if sender != "coordinator" or receiver == "ui" else "agent_message",
        "sender": sender,
        "receiver": receiver,
        "sender_label": sender,
        "receiver_label": receiver,
        "message_type": message_type,
        "content": f"{message_type} content",
        "timestamp": "2026-08-04T00:00:00Z",
        "sent_at": "2026-08-04T00:00:00Z",
        "status": "responded",
        "visible_statuses": ["sent", "routed", "delivered", "received", "processing", "responded"],
        "response_correlation": f"msg_{index}",
        "latency_ms": index,
        "artifact_references": [{"artifact_id": "artifact_1", "source": "synthetic"}] if artifact else [],
        "acknowledgements": [{"message_id": f"ack_{index}", "in_reply_to": f"msg_{index}", "message_type": "task.ack"}],
        "resulting_action": {"action_type": "produced_message", "summary": f"result {index}"} if index in {2, 3, 4, 5} else None,
        "error": None,
        "technical": {"status_history": [{"status": "processing"}]},
    }


CONVERSATION = [
    message(1, "ui", "coordinator", "task.submit"),
    message(2, "coordinator", "analytics", "analytics.request"),
    message(3, "analytics", "reviewer", "review.request", artifact=True),
    message(4, "reviewer", "coordinator", "review.result"),
    message(5, "coordinator", "ui", "task.result"),
]


class FakeCursesWindow:
    def __init__(self, height: int, width: int, y: int = 0, x: int = 0, events: list[str] | None = None) -> None:
        self.height = height
        self.width = width
        self.y = y
        self.x = x
        self.events = events if events is not None else []

    def getmaxyx(self):
        return self.height, self.width

    def erase(self):
        self.events.append("erase")

    def noutrefresh(self):
        self.events.append("noutrefresh")

    def border(self):
        self.events.append("border")

    def addnstr(self, y, x, text, n, attr=None):
        self._check(y, x)
        self.events.append(f"addnstr:{str(text)[:24]}")

    def addch(self, y, x, ch):
        self._check(y, x)
        self.events.append("addch")

    def _check(self, y: int, x: int) -> None:
        if y < 0 or y >= self.height or x < 0 or x >= self.width:
            raise AssertionError(f"write outside window: y={y} x={x} size={self.height}x{self.width}")


CURSES_GLYPHS = {
    "ACS_HLINE": "-",
    "ACS_VLINE": "|",
    "ACS_ULCORNER": "+",
    "ACS_URCORNER": "+",
    "ACS_LLCORNER": "+",
    "ACS_LRCORNER": "+",
}


class FakeClient:
    def __init__(self, events: list[dict] | None = None, connections: list[dict] | None = None) -> None:
        self.approved: list[str] = []
        self.rejected: list[str] = []
        self.created_questions: list[str] = []
        self.follow_calls: list[str | None] = []
        self.follow_fail_once = False
        self.events = events or [
            {"notification_id": "note_old", "task_id": None, "event": "connection.approved", "data": {}, "created_at": "old"},
            {"notification_id": "note_task", "task_id": "task_demo", "event": "task.state_changed", "data": {"state": "completed"}, "created_at": "new"},
        ]
        self._connections = connections or [
            {
                "request_id": "conn_1",
                "requester": "coordinator",
                "target": "analytics",
                "status": "requested",
                "created_at": "now",
                "identity_status": "SIMULATED LOCAL EVENT",
                "source_environment": "local synthetic demo",
            }
        ]

    def health(self):
        return {"status": "ok"}

    def agents(self):
        return [
            {"identity": "analytics", "name": "Analytics", "stage": "analysis", "present": True},
            {"identity": "coordinator", "name": "Coordinator", "stage": "intake", "present": True},
            {"identity": "reviewer", "name": "Reviewer", "stage": "review", "present": True},
        ]

    def connections(self):
        return list(self._connections)

    def events_log(self, since=None):
        if since == "note_old":
            return self.events[1:]
        return self.events

    def follow_events(self, since=None):
        self.follow_calls.append(since)
        if self.follow_fail_once:
            self.follow_fail_once = False
            raise RuntimeError("temporary disconnect")
        yield {"notification_id": "note_live", "task_id": "task_demo", "event": "interaction.status_changed", "data": {"status": "received", "receiver": "analytics"}, "created_at": "live"}

    def conversation(self, task_id):
        return list(CONVERSATION)

    def trace(self, task_id):
        return [{"interaction_id": item["interaction_id"], "delivery_status": item["status"]} for item in CONVERSATION]

    def route_audit(self, task_id):
        return [{"sender": "ui", "receiver": "coordinator", "allowed": True}]

    def approve(self, request_id):
        self.approved.append(request_id)

    def reject(self, request_id):
        self.rejected.append(request_id)

    def create_task(self, question):
        self.created_questions.append(question)
        return {"task_id": "task_demo", "state": "completed"}


class AgentComTuiTests(unittest.TestCase):
    def state(self) -> AgentComState:
        state = AgentComState(FakeClient())
        state.load_initial_history()
        return state

    def test_product_level_operator_command_uses_controller_profile(self) -> None:
        import argparse
        import json

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = base / "controller.json"
            state = base / "state.json"
            store = base / "credentials"
            token = base / "netbird.token"
            config.write_text(
                json.dumps(
                    {
                        "pairing_state_file": str(state),
                        "client_credential_store": str(store),
                        "netbird_api_token_file": str(token),
                        "netbird_auto_groups": ["group-a"],
                        "poll_interval": 0.25,
                    }
                ),
                encoding="utf-8",
            )
            seen: dict[str, object] = {}

            def fake_operator_console(state_file, **kwargs):
                seen["state_file"] = state_file
                seen.update(kwargs)
                return 0

            with patch("agentcom_tui.operator_console", side_effect=fake_operator_console):
                rc = run_pairing_operator(
                    argparse.Namespace(
                        controller_config=config,
                        pairing_poll_interval=2.0,
                        pairing_once=False,
                        pairing_max_requests=None,
                    )
                )
            self.assertEqual(rc, 0)
            self.assertEqual(seen["state_file"], state)
            self.assertEqual(seen["client_credential_store"], store)
            self.assertEqual(seen["netbird_api_token_file"], token)
            self.assertEqual(seen["netbird_auto_groups"], ["group-a"])
            self.assertEqual(seen["poll_interval"], 0.25)

    def test_successful_startup_and_exactly_three_product_agents(self) -> None:
        state = self.state()
        self.assertTrue(state.connected)
        self.assertEqual(state.health_label, "ok")
        self.assertEqual([agent["identity"] for agent in state.agents], ["analytics", "coordinator", "reviewer"])
        self.assertEqual(state.present_agent_count(), 3)

    def test_conversation_room_renders_agents_roles_turns_status_and_bounds(self) -> None:
        turns = [
            ConversationTurn("turn_2", 2, "tgfb-rehearsal-agent", "connexin-coordinator", "Reviewer", "Remote critique", "now", task_state="TASK_STATE_COMPLETED"),
            ConversationTurn("turn_1", 1, "connexin-coordinator", "tgfb-rehearsal-agent", "Coordinator", "Local proposal", "now"),
        ]
        rendered = render_conversation_room(
            room="architecture-review",
            agents=[
                ConversationAgentDisplay("Connexin", "Coordinator", "Local", "local"),
                ConversationAgentDisplay("TGF-B", "Reviewer", "Connected via AgentCom", "connected"),
            ],
            turns=turns,
            status="COMPLETED",
            max_turns=4,
            activity="Conversation completed",
            width=72,
        )
        self.assertIn("Room: architecture-review", rendered)
        self.assertIn("Connexin", rendered)
        self.assertIn("Coordinator", rendered)
        self.assertIn("TGF-B", rendered)
        self.assertIn("Reviewer", rendered)
        self.assertLess(rendered.index("[1] connexin-coordinator"), rendered.index("[2] tgfb-rehearsal-agent"))
        self.assertIn("Status:\nCOMPLETED", rendered)
        self.assertIn("Turns:\n2 / 4", rendered)

    def test_conversation_event_mapping_uses_real_internal_events(self) -> None:
        self.assertEqual(conversation_activity_label({"event": "LOCAL_AGENT_INVOCATION_STARTED", "agent_id": "connexin-coordinator", "turn_number": 1}), "Local agent is thinking...")
        self.assertEqual(conversation_activity_label({"event": "REMOTE_A2A_SENT", "agent_id": "connexin-coordinator", "turn_number": 2}), "Sending to remote agent...")
        self.assertEqual(conversation_activity_label({"event": "REMOTE_A2A_COMPLETED", "agent_id": "tgfb-rehearsal-agent", "turn_number": 2}), "Response received from remote agent")
        self.assertIn("Turn 4 completed", render_conversation_event_line({"event": "TURN_COMPLETED", "agent_id": "tgfb-rehearsal-agent", "turn_number": 4}))

    def test_conversation_rendering_wraps_long_text_to_terminal_width(self) -> None:
        turn = ConversationTurn("turn_1", 1, "connexin-coordinator", "tgfb-rehearsal-agent", "Coordinator", "alpha " * 30, "now")
        rendered = render_conversation_turn(turn, width=42)
        for line in rendered.splitlines():
            self.assertLessEqual(len(line), 42)

    def test_conversation_rendering_redacts_secret_shaped_content(self) -> None:
        turn = ConversationTurn("turn_1", 1, "connexin-coordinator", "tgfb-rehearsal-agent", "Coordinator", "api_key=secret-value-1234567890 should not show", "now")
        rendered = render_conversation_room(
            room="room",
            agents=[ConversationAgentDisplay("Connexin", "Coordinator", "Local", "local")],
            turns=[turn],
            status="RUNNING",
            max_turns=4,
            activity="LOCAL_AGENT_INVOCATION_STARTED",
            width=80,
        )
        self.assertNotIn("secret-value-1234567890", rendered)
        self.assertIn("[REDACTED]", rendered)

    def test_limited_initial_history_and_persisted_cursor_resume(self) -> None:
        state = AgentComState(FakeClient())
        state.load_initial_history(limit=1)
        self.assertEqual([event["notification_id"] for event in state.events], ["note_task"])
        self.assertEqual(state.last_event_id, "note_task")

    def test_conversation_ordering_and_five_unique_transport_messages(self) -> None:
        state = self.state()
        messages = state.current_conversation()
        self.assertEqual(len(messages), 5)
        self.assertEqual([m["message_type"] for m in messages], ["task.submit", "analytics.request", "review.request", "review.result", "task.result"])
        self.assertEqual(len({m["canonical_message_id"] for m in messages}), 5)

    def test_no_duplicate_message_cards_and_mapping_rules(self) -> None:
        state = self.state()
        messages = state.current_conversation()
        fingerprints = {(m["sender"], m["receiver"], m["message_type"], m["content"]) for m in messages}
        self.assertEqual(len(fingerprints), 5)
        self.assertTrue(all(m["acknowledgements"] for m in messages))
        produced = [m for m in messages if m["kind"] == "produced_message"]
        self.assertNotIn("reply", [m.get("resulting_action", {}).get("action_type") for m in produced])

    def test_artifact_displayed_once(self) -> None:
        messages = self.state().current_conversation()
        self.assertEqual(sum(1 for m in messages if m["artifact_references"]), 1)
        self.assertEqual([m for m in messages if m["artifact_references"]][0]["sender"], "analytics")

    def test_incoming_connection_modal_and_approve_reject_actions(self) -> None:
        state = self.state()
        state.apply_event({"notification_id": "note_conn", "task_id": None, "event": "connection.requested", "data": {"request_id": "conn_1"}, "created_at": "now"})
        self.assertEqual(state.modal_connection_id, "conn_1")
        state.approve_selected_connection()
        self.assertEqual(state.client.approved, ["conn_1"])
        state.modal_connection_id = "conn_1"
        state.reject_selected_connection()
        self.assertEqual(state.client.rejected, ["conn_1"])

    def test_startup_history_requested_then_approved_opens_no_modal(self) -> None:
        client = FakeClient(
            events=[
                {"notification_id": "note_req", "task_id": None, "event": "connection.requested", "data": {"request_id": "conn_1"}, "created_at": "old"},
                {"notification_id": "note_ok", "task_id": None, "event": "connection.approved", "data": {"request_id": "conn_1"}, "created_at": "old"},
            ],
            connections=[{"request_id": "conn_1", "requester": "coordinator", "target": "analytics", "status": "approved"}],
        )
        state = AgentComState(client)
        state.load_initial_history()
        self.assertIsNone(state.modal_connection_id)
        self.assertEqual(len(state.pending_connections()), 0)

    def test_startup_history_requested_then_rejected_opens_no_modal(self) -> None:
        client = FakeClient(
            events=[
                {"notification_id": "note_req", "task_id": None, "event": "connection.requested", "data": {"request_id": "conn_1"}, "created_at": "old"},
                {"notification_id": "note_no", "task_id": None, "event": "connection.denied", "data": {"request_id": "conn_1"}, "created_at": "old"},
            ],
            connections=[{"request_id": "conn_1", "requester": "coordinator", "target": "analytics", "status": "denied"}],
        )
        state = AgentComState(client)
        state.load_initial_history()
        self.assertIsNone(state.modal_connection_id)
        self.assertEqual(len(state.pending_connections()), 0)

    def test_no_pending_connections_means_no_modal(self) -> None:
        state = AgentComState(FakeClient(connections=[{"request_id": "conn_1", "requester": "coordinator", "target": "analytics", "status": "approved"}]))
        state.load_initial_history()
        state.apply_event({"notification_id": "note_conn", "task_id": None, "event": "connection.requested", "data": {"request_id": "conn_1"}, "created_at": "live"})
        self.assertIsNone(state.modal_connection_id)
        self.assertEqual(state.connection_state_label(), "1 approved")

    def test_historical_pending_request_is_silent_and_opens_no_modal(self) -> None:
        state = AgentComState(
            FakeClient(
                events=[
                    {
                        "notification_id": "note_req",
                        "task_id": None,
                        "event": "connection.requested",
                        "data": {"request_id": "conn_1"},
                        "created_at": "old",
                    }
                ],
                connections=[{"request_id": "conn_1", "requester": "coordinator", "target": "analytics", "status": "requested"}],
            )
        )
        with patch("agentcom_tui.curses.beep", side_effect=AssertionError("beep called")), patch(
            "agentcom_tui.curses.flash", side_effect=AssertionError("flash called")
        ):
            state.load_initial_history()
        self.assertIsNone(state.modal_connection_id)
        self.assertEqual(len(state.pending_connections()), 1)

    def test_new_live_pending_request_opens_one_stable_modal(self) -> None:
        state = self.state()
        opened = state.apply_event({"notification_id": "note_conn", "task_id": None, "event": "connection.requested", "data": {"request_id": "conn_1"}, "created_at": "live"})
        self.assertTrue(opened)
        self.assertEqual(state.modal_connection_id, "conn_1")
        state.apply_event({"notification_id": "note_task_live", "task_id": "task_demo", "event": "interaction.status_changed", "data": {"status": "processing", "receiver": "analytics"}, "created_at": "live"})
        self.assertEqual(state.modal_connection_id, "conn_1")

    def test_resolving_exact_request_closes_modal(self) -> None:
        state = self.state()
        state.apply_event({"notification_id": "note_conn", "task_id": None, "event": "connection.requested", "data": {"request_id": "conn_1"}, "created_at": "live"})
        self.assertEqual(state.modal_connection_id, "conn_1")
        state.apply_event({"notification_id": "note_conn_other", "task_id": None, "event": "connection.approved", "data": {"request_id": "conn_other"}, "created_at": "live"})
        self.assertEqual(state.modal_connection_id, "conn_1")
        state.apply_event({"notification_id": "note_conn_done", "task_id": None, "event": "connection.approved", "data": {"request_id": "conn_1"}, "created_at": "live"})
        self.assertIsNone(state.modal_connection_id)

    def test_duplicate_event_id_does_not_trigger_another_modal(self) -> None:
        state = self.state()
        event = {"notification_id": "note_conn", "task_id": None, "event": "connection.requested", "data": {"request_id": "conn_1"}, "created_at": "live"}
        self.assertTrue(state.apply_event(event))
        state.modal_connection_id = None
        self.assertFalse(state.apply_event(event))
        self.assertIsNone(state.modal_connection_id)

    def test_task_composer_submission_uses_backend(self) -> None:
        state = self.state()
        task = state.submit_task("local prompt")
        self.assertEqual(task["task_id"], "task_demo")
        self.assertEqual(state.client.created_questions, ["local prompt"])
        self.assertEqual(len(state.current_conversation()), 5)

    def test_backend_unavailable_returns_clear_nonzero_startup(self) -> None:
        class DownClient:
            def __init__(self, base_url):
                pass

            def health(self):
                raise RuntimeError("connection refused")

        with patch("agentcom_tui.BackendClient", DownClient):
            self.assertEqual(run_smoke("http://127.0.0.1:18081"), 1)

    def test_activity_records_are_derived_from_real_message_state(self) -> None:
        state = self.state()
        records = state.activity_records()
        self.assertTrue(records)
        self.assertTrue(all("handle " in record.operation for record in records))
        self.assertTrue(all(record.task_id == "task_demo" for record in records))

    def test_sse_live_update_and_reconnect(self) -> None:
        client = FakeClient()
        client.follow_fail_once = True
        state = AgentComState(client)
        state.last_event_id = "note_task"
        updates: queue.Queue[dict] = queue.Queue()
        stop = threading.Event()
        worker = SseWorker(state, updates, stop)
        thread = threading.Thread(target=worker.run, daemon=True)
        thread.start()
        try:
            event = updates.get(timeout=3)
            while event.get("agentcom_control"):
                event = updates.get(timeout=3)
        finally:
            stop.set()
            thread.join(timeout=2)
        self.assertEqual(event["notification_id"], "note_live")
        self.assertIn("note_task", client.follow_calls)

    def test_background_event_ingestion_never_calls_curses_drawing(self) -> None:
        client = FakeClient()
        state = AgentComState(client)
        updates: queue.Queue[dict] = queue.Queue()
        stop = threading.Event()
        with patch("agentcom_tui.CursesView.draw", side_effect=AssertionError("draw called from worker")):
            worker = SseWorker(state, updates, stop)
            thread = threading.Thread(target=worker.run, daemon=True)
            thread.start()
            try:
                event = updates.get(timeout=3)
            finally:
                stop.set()
                thread.join(timeout=2)
        self.assertTrue(event.get("agentcom_control") or event.get("notification_id"))
        self.assertIsNone(state.last_event_id)

    def test_main_ui_thread_drains_updates_and_draws_stable_complete_frame(self) -> None:
        state = self.state()
        state.modal_connection_id = "conn_1"
        updates: queue.Queue[dict] = queue.Queue()
        stop = threading.Event()
        screen = FakeCursesWindow(30, 120)
        modal_windows: list[FakeCursesWindow] = []

        def fake_newwin(h, w, y, x):
            win = FakeCursesWindow(h, w, y, x, screen.events)
            modal_windows.append(win)
            return win

        view = CursesView(state, updates, stop)
        with patch.multiple("agentcom_tui.curses", create=True, **CURSES_GLYPHS), patch("agentcom_tui.curses.newwin", side_effect=fake_newwin), patch(
            "agentcom_tui.curses.doupdate"
        ) as doupdate:
            view.draw(screen)
        self.assertEqual(doupdate.call_count, 1)
        self.assertIn("erase", screen.events)
        self.assertIn("noutrefresh", screen.events)
        self.assertTrue(modal_windows)
        self.assertLess(screen.events.index("erase"), screen.events.index("noutrefresh"))

    def test_main_ui_thread_does_not_draw_stale_modal_when_pending_is_zero(self) -> None:
        state = AgentComState(FakeClient(connections=[{"request_id": "conn_1", "requester": "coordinator", "target": "analytics", "status": "approved"}]))
        state.load_initial_history()
        state.modal_connection_id = "conn_1"
        screen = FakeCursesWindow(30, 120)
        view = CursesView(state, queue.Queue(), threading.Event())
        with patch.multiple("agentcom_tui.curses", create=True, **CURSES_GLYPHS), patch(
            "agentcom_tui.curses.newwin", side_effect=AssertionError("stale modal drawn")
        ), patch("agentcom_tui.curses.doupdate"):
            view.draw(screen)

    def test_terminal_resize_draw_uses_bounded_too_small_frame(self) -> None:
        state = self.state()
        screen = FakeCursesWindow(12, 80)
        view = CursesView(state, queue.Queue(), threading.Event())
        with patch("agentcom_tui.curses.newwin", side_effect=AssertionError("modal/window should not be created")), patch(
            "agentcom_tui.curses.doupdate"
        ) as doupdate:
            view.draw(screen)
        self.assertEqual(doupdate.call_count, 1)
        self.assertTrue(any(event.startswith("addnstr:Terminal too small for") for event in screen.events))

    def test_resize_key_is_handled_without_worker_rendering(self) -> None:
        state = self.state()
        view = CursesView(state, queue.Queue(), threading.Event())
        with patch("agentcom_tui.curses.KEY_RESIZE", 410):
            view.handle_key(FakeCursesWindow(20, 80), 410)
        self.assertEqual(state.status_line, "Terminal resized")

    def test_failed_and_rejected_messages_are_readable_events(self) -> None:
        state = self.state()
        state.apply_event({"notification_id": "note_failed", "task_id": "task_demo", "event": "interaction.status_changed", "data": {"status": "failed", "receiver": "reviewer"}, "created_at": "now"})
        self.assertIn("failed", state.status_line)

    def test_keyboard_navigation_and_help_screen(self) -> None:
        state = self.state()
        state.handle_key_name("T")
        self.assertEqual(state.view, "trace")
        state.handle_key_name("E")
        self.assertEqual(state.view, "evidence")
        state.handle_key_name("C")
        self.assertEqual(state.view, "conversation")
        state.handle_key_name("?")
        self.assertTrue(state.help_open)
        state.handle_key_name("TAB")
        self.assertEqual(state.selected_panel, "activity")
        state.handle_key_name("Q")
        self.assertTrue(state.stopped)

    def test_secret_redaction_and_control_character_sanitization(self) -> None:
        cleaned = sanitize_data({"payload": "\x1b[31mhello\x00", "api_key": "abc"})
        self.assertEqual(cleaned["payload"], "hello")
        self.assertIn("[REDACTED]", cleaned["api_key"])
        self.assertNotIn("abc", cleaned["api_key"])

    def test_clean_shutdown_flag(self) -> None:
        state = self.state()
        state.handle_key_name("Q")
        self.assertTrue(state.stopped)


if __name__ == "__main__":
    unittest.main()
