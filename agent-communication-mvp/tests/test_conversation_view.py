from __future__ import annotations

from datetime import UTC, datetime
import json
import unittest

from platform.app.conversation import build_conversation
from platform.app.control_plane import ControlPlane
from platform.app.pipeline import PipelineRunner
from shared.errors import RouteDenied


EXPECTED_PRIMARY = [
    ("ui", "coordinator", "task.submit"),
    ("coordinator", "analytics", "analytics.request"),
    ("analytics", "reviewer", "review.request"),
    ("reviewer", "coordinator", "review.result"),
    ("coordinator", "ui", "task.result"),
]


def payload_fingerprint(message: dict) -> str:
    return json.dumps(message["request"]["payload"], sort_keys=True)


class ConversationViewTests(unittest.TestCase):
    def test_exactly_five_primary_transported_messages(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")
        conversation = build_conversation(control_plane.conversation_trace(task["task_id"]))

        self.assertEqual(len(conversation), 5)
        self.assertEqual(
            [(message["sender"], message["receiver"], message["message_type"]) for message in conversation],
            EXPECTED_PRIMARY,
        )

    def test_unique_canonical_message_ids(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")
        conversation = build_conversation(control_plane.conversation_trace(task["task_id"]))

        canonical_ids = [message["canonical_message_id"] for message in conversation]
        self.assertEqual(len(canonical_ids), len(set(canonical_ids)))
        self.assertEqual(canonical_ids, [message["message_id"] for message in conversation])

    def test_no_duplicate_sender_receiver_type_payload_handoffs(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")
        trace = control_plane.conversation_trace(task["task_id"])
        conversation = build_conversation(trace)

        trace_fingerprints = {
            (row["sender"], row["receiver"], row["message_type"], payload_fingerprint(row))
            for row in trace
        }
        conversation_fingerprints = {
            (message["sender"], message["receiver"], message["message_type"], message["content"])
            for message in conversation
        }
        self.assertEqual(len(trace_fingerprints), 5)
        self.assertEqual(len(conversation_fingerprints), 5)

    def test_acknowledgements_remain_linked_to_correct_message(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")
        conversation = build_conversation(control_plane.conversation_trace(task["task_id"]))

        submit = conversation[0]
        final = conversation[-1]
        self.assertEqual(submit["acknowledgements"][0]["message_type"], "task.ack")
        self.assertEqual(submit["acknowledgements"][0]["in_reply_to"], submit["message_id"])
        self.assertEqual(final["acknowledgements"][0]["message_type"], "task.received")
        self.assertEqual(final["acknowledgements"][0]["in_reply_to"], final["message_id"])
        self.assertTrue(all(message["kind"] != "acknowledgement" for message in conversation))

    def test_produced_third_party_messages_are_not_mislabeled_as_replies(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")
        conversation = build_conversation(control_plane.conversation_trace(task["task_id"]))

        produced = [message for message in conversation if message["kind"] == "produced_message"]
        self.assertEqual(
            [(message["sender"], message["receiver"], message["message_type"]) for message in produced],
            [
                ("analytics", "reviewer", "review.request"),
                ("reviewer", "coordinator", "review.result"),
                ("coordinator", "ui", "task.result"),
            ],
        )
        self.assertFalse(any(message.get("replying_to") for message in produced))

    def test_artifact_appears_exactly_once(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")
        conversation = build_conversation(control_plane.conversation_trace(task["task_id"]))

        artifact_messages = [message for message in conversation if message["artifact_references"]]
        self.assertEqual(len(artifact_messages), 1)
        self.assertEqual(artifact_messages[0]["sender"], "analytics")
        self.assertEqual(artifact_messages[0]["receiver"], "reviewer")
        self.assertEqual(artifact_messages[0]["artifact_references"][0]["source"], "synthetic")

    def test_conversation_order_matches_interaction_trace(self) -> None:
        control_plane = ControlPlane()
        task = PipelineRunner(control_plane).run("Summarize synthetic activity")
        trace = control_plane.conversation_trace(task["task_id"])
        conversation = build_conversation(trace)

        self.assertEqual([message["interaction_id"] for message in conversation], [row["interaction_id"] for row in trace])
        self.assertEqual([message["message_id"] for message in conversation], [row["message_id"] for row in trace])

    def test_processing_indicator_originates_from_processing_status(self) -> None:
        control_plane = ControlPlane()
        task = control_plane.create_task("partial")
        message = {
            "schema_version": "message.v1",
            "message_id": "msg_0123456789abcdef",
            "nonce": "nonce_0123456789abcdef",
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "idempotency_key": "idem_partial_processing",
            "sender": "ui",
            "receiver": "coordinator",
            "message_type": "task.submit",
            "task_id": task.task_id,
            "payload": {"question": "x"},
        }
        interaction_id = control_plane.create_interaction(message, "trace_partial")
        control_plane.transition_interaction(interaction_id, "routed")
        control_plane.transition_interaction(interaction_id, "delivered")
        control_plane.transition_interaction(interaction_id, "received")
        control_plane.transition_interaction(interaction_id, "processing")

        statuses = build_conversation(control_plane.conversation_trace(task.task_id))[0]["technical"]["status_history"]
        self.assertIn("processing", [entry["status"] for entry in statuses])

    def test_failed_or_rejected_interaction_appears_readable(self) -> None:
        control_plane = ControlPlane()
        runner = PipelineRunner(control_plane)
        task = control_plane.create_task("reject before approval")
        message = {
            "schema_version": "message.v1",
            "message_id": "msg_0123456789abcdef",
            "nonce": "nonce_0123456789abcdef",
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "idempotency_key": "idem_rejected_conversation",
            "sender": "coordinator",
            "receiver": "analytics",
            "message_type": "analytics.request",
            "task_id": task.task_id,
            "payload": {"question": "x"},
        }
        interaction_id = control_plane.create_interaction(message, "trace_rejected")
        with self.assertRaises(RouteDenied):
            runner._send(message, interaction_id=interaction_id)

        conversation = build_conversation(control_plane.conversation_trace(task.task_id))
        self.assertEqual(len(conversation), 1)
        self.assertEqual(conversation[0]["kind"], "system_security_event")
        self.assertEqual(conversation[0]["status"], "rejected")
        self.assertIn("connection_not_approved", conversation[0]["error"])


if __name__ == "__main__":
    unittest.main()
