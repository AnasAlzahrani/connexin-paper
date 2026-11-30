from __future__ import annotations

from datetime import UTC, datetime
import tempfile
import unittest

from platform.app.control_plane import ControlPlane, INTERACTION_TRANSITIONS
from platform.app.pipeline import PipelineRunner
from shared.errors import RouteDenied


EXPECTED_TRACE = [
    ("ui", "coordinator", "task.submit"),
    ("coordinator", "analytics", "analytics.request"),
    ("analytics", "reviewer", "review.request"),
    ("reviewer", "coordinator", "review.result"),
    ("coordinator", "ui", "task.result"),
]


class InteractionTests(unittest.TestCase):
    def test_complete_trace_records_acknowledged_interactions(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")

        trace = control_plane.conversation_trace(task["task_id"])

        self.assertEqual(
            [(row["sender"], row["receiver"], row["message_type"]) for row in trace],
            EXPECTED_TRACE,
        )
        self.assertTrue(all(row["delivery_status"] == "responded" for row in trace))
        self.assertTrue(all(row["received_at"] for row in trace))
        self.assertTrue(all(row["responded_at"] for row in trace))
        self.assertTrue(all(row["latency_ms"] is not None for row in trace))
        self.assertEqual(trace[0]["response"]["message_type"], "task.ack")
        self.assertEqual(trace[1]["response"]["message_type"], "review.request")
        self.assertEqual(trace[2]["response"]["message_type"], "review.result")
        self.assertEqual(trace[3]["response"]["message_type"], "task.result")
        self.assertEqual(trace[4]["response"]["message_type"], "task.received")

    def test_every_response_is_correlated_to_request(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")

        for interaction in control_plane.conversation_trace(task["task_id"]):
            self.assertIsNotNone(interaction["response"])
            self.assertEqual(interaction["response"]["in_reply_to"], interaction["message_id"])

    def test_interaction_statuses_follow_allowed_order(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")

        for interaction in control_plane.conversation_trace(task["task_id"]):
            statuses = [entry["status"] for entry in interaction["status_history"]]
            self.assertEqual(statuses, ["sent", "routed", "delivered", "received", "processing", "responded"])
            for current, next_status in zip(statuses, statuses[1:]):
                self.assertIn(next_status, INTERACTION_TRANSITIONS[current])

    def test_interaction_records_survive_database_reopen(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".sqlite3") as db_file:
            control_plane = ControlPlane(db_file.name)
            task = PipelineRunner(control_plane).run("Summarize synthetic activity")
            expected = control_plane.conversation_trace(task["task_id"])
            control_plane.conn.close()

            reopened = ControlPlane(db_file.name)
            actual = reopened.conversation_trace(task["task_id"])
            self.assertEqual(len(actual), 5)
            self.assertEqual(
                [(row["interaction_id"], row["delivery_status"]) for row in actual],
                [(row["interaction_id"], row["delivery_status"]) for row in expected],
            )
            self.assertEqual(actual[1]["artifact_references"][0]["source"], "synthetic")

    def test_sse_events_match_persisted_interaction_transitions(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")

        events_by_interaction: dict[str, list[str]] = {}
        for notification in control_plane.notifications_since():
            if notification["event"] == "interaction.status_changed":
                interaction_id = notification["data"]["interaction_id"]
                events_by_interaction.setdefault(interaction_id, []).append(notification["data"]["status"])

        for interaction in control_plane.conversation_trace(task["task_id"]):
            self.assertEqual(
                events_by_interaction[interaction["interaction_id"]],
                [entry["status"] for entry in interaction["status_history"]],
            )

    def test_rejected_messages_are_persisted_and_visible(self) -> None:
        control_plane = ControlPlane()
        runner = PipelineRunner(control_plane)
        task = control_plane.create_task("reject before approval")
        message = {
            "schema_version": "message.v1",
            "message_id": "msg_0123456789abcdef",
            "nonce": "nonce_0123456789abcdef",
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "idempotency_key": "idem_rejected_interaction",
            "sender": "coordinator",
            "receiver": "analytics",
            "message_type": "analytics.request",
            "task_id": task.task_id,
            "payload": {"question": "x"},
        }
        interaction_id = control_plane.create_interaction(message, "trace_rejected")

        with self.assertRaises(RouteDenied):
            runner._send(message, interaction_id=interaction_id)

        interaction = control_plane.interaction(interaction_id)
        self.assertIsNotNone(interaction)
        assert interaction is not None
        self.assertEqual(interaction["delivery_status"], "rejected")
        self.assertEqual(interaction["error"], "connection_not_approved")
        self.assertEqual([entry["status"] for entry in interaction["status_history"]], ["sent", "rejected"])
        self.assertEqual(control_plane.conversation_trace(task.task_id)[0]["interaction_id"], interaction_id)


if __name__ == "__main__":
    unittest.main()
