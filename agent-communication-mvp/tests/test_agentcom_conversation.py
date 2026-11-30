from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from agentcom_conversation import ConversationError, ConversationRunner, ConversationStore, LocalAgent, format_transcript
from agentcom_peer.connector import AgentConnector, AgentConnectorError, AgentRequest, AgentResult


class FakeLocalConnector(AgentConnector):
    def __init__(self, *, error: Exception | None = None, delay: float = 0.0) -> None:
        self.error = error
        self.delay = delay
        self.calls: list[AgentRequest] = []

    def invoke(self, request: AgentRequest) -> AgentResult:
        self.calls.append(request)
        if self.delay:
            time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return AgentResult(
            text=f"Coordinator generated turn from context: {request.text[-80:]}",
            provider="openai-compatible",
            model="mock-local",
            invocation_id=f"local_{len(self.calls)}",
        )


class FakeRemoteSender:
    def __init__(self, *, task_state: str = "TASK_STATE_COMPLETED", error: Exception | None = None) -> None:
        self.task_state = task_state
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def __call__(self, text: str, conversation_id: str) -> dict:
        self.calls.append((text, conversation_id))
        if self.error is not None:
            raise self.error
        return {
            "task": {
                "id": f"task_{len(self.calls)}",
                "metadata": {"agentcom": {"adapter": "openai-compatible", "model": "mock-remote"}},
                "status": {
                    "state": self.task_state,
                    "message": {
                        "parts": [{"text": f"Reviewer generated response using context: {text[-80:]}", "mediaType": "text/plain"}]
                    },
                },
            }
        }


def make_runner(base: Path, local_connector: FakeLocalConnector | None = None, remote_sender: FakeRemoteSender | None = None) -> ConversationRunner:
    local = LocalAgent("connexin-coordinator", local_connector or FakeLocalConnector())
    return ConversationRunner(
        local_agent=local,
        remote_sender=remote_sender or FakeRemoteSender(),
        local_agent_id="connexin-coordinator",
        remote_agent_id="tgfb-reviewer",
        remote_skill_id="skill.review",
        store=ConversationStore(base),
        per_turn_timeout_seconds=0.05,
        total_timeout_seconds=2.0,
        max_context_chars=1000,
    )


class ConversationSessionTests(unittest.TestCase):
    def test_conversation_creation_turn_ordering_context_and_formatting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = FakeLocalConnector()
            remote = FakeRemoteSender()
            session = make_runner(Path(tmp), local, remote).run(topic="Assess layer separation.", max_turns=4, conversation_id="conv_unit")

            self.assertEqual(session.status, "COMPLETED")
            self.assertEqual([turn.turn_number for turn in session.turns], [1, 2, 3, 4])
            self.assertEqual([turn.sender_agent_id for turn in session.turns], ["connexin-coordinator", "tgfb-reviewer", "connexin-coordinator", "tgfb-reviewer"])
            self.assertEqual(len(local.calls), 2)
            self.assertEqual(len(remote.calls), 2)
            self.assertIn("Assess layer separation.", local.calls[0].text)
            self.assertIn("[1] connexin-coordinator / Coordinator", remote.calls[0][0])
            self.assertIn("[2] tgfb-reviewer / Reviewer", local.calls[1].text)
            self.assertIn("[3] connexin-coordinator / Coordinator", remote.calls[1][0])

            rendered = format_transcript(session)
            self.assertIn("Conversation: conv_unit", rendered)
            self.assertIn("[4] tgfb-reviewer / Reviewer", rendered)
            self.assertIn("State: COMPLETED", rendered)

            saved = json.loads((Path(tmp) / "conv_unit.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["conversation_id"], "conv_unit")
            self.assertEqual(saved["status"], "COMPLETED")
            self.assertEqual(len(saved["turns"]), 4)
            self.assertEqual((Path(tmp) / "conv_unit.json").stat().st_mode & 0o777, 0o600)

    def test_max_turns_bounds_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = FakeLocalConnector()
            remote = FakeRemoteSender()
            session = make_runner(Path(tmp), local, remote).run(topic="Bounded topic.", max_turns=2, conversation_id="conv_bound")
            self.assertEqual(session.status, "COMPLETED")
            self.assertEqual(len(session.turns), 2)
            self.assertEqual(len(local.calls), 1)
            self.assertEqual(len(remote.calls), 1)

    def test_local_llm_failure_sets_safe_failure_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = FakeLocalConnector(error=AgentConnectorError("provider failed safely"))
            with self.assertRaises(AgentConnectorError):
                make_runner(Path(tmp), local).run(topic="Failure topic.", max_turns=1, conversation_id="conv_local_fail")
            saved = json.loads((Path(tmp) / "conv_local_fail.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "FAILED")
            self.assertEqual(saved["failure_reason"], "provider failed safely")
            self.assertNotIn("api-key", json.dumps(saved))

    def test_timeout_sets_failure_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = FakeLocalConnector(delay=0.08)
            with self.assertRaisesRegex(ConversationError, "timeout"):
                make_runner(Path(tmp), local).run(topic="Timeout topic.", max_turns=1, conversation_id="conv_timeout")
            saved = json.loads((Path(tmp) / "conv_timeout.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "FAILED")
            self.assertIn("timeout", saved["failure_reason"])

    def test_remote_a2a_failure_sets_safe_failure_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            remote = FakeRemoteSender(error=ConversationError("remote A2A failed"))
            with self.assertRaisesRegex(ConversationError, "remote A2A failed"):
                make_runner(Path(tmp), remote_sender=remote).run(topic="Remote failure.", max_turns=2, conversation_id="conv_remote_fail")
            saved = json.loads((Path(tmp) / "conv_remote_fail.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "FAILED")
            self.assertEqual(saved["failure_reason"], "remote A2A failed")

    def test_remote_agent_failed_task_sets_failure_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            remote = FakeRemoteSender(task_state="TASK_STATE_FAILED")
            with self.assertRaisesRegex(ConversationError, "non-completed"):
                make_runner(Path(tmp), remote_sender=remote).run(topic="Remote agent failure.", max_turns=2, conversation_id="conv_remote_agent_fail")
            saved = json.loads((Path(tmp) / "conv_remote_agent_fail.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["status"], "FAILED")

    def test_events_are_non_secret_and_ordered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            session = make_runner(Path(tmp)).run(topic="Secret redaction.", max_turns=2, conversation_id="conv_events")
            events = [event["event"] for event in session.events]
            self.assertIn("CONVERSATION_STARTED", events)
            self.assertIn("TURN_STARTED", events)
            self.assertIn("LOCAL_AGENT_INVOCATION_STARTED", events)
            self.assertIn("LOCAL_AGENT_INVOCATION_COMPLETED", events)
            self.assertIn("REMOTE_A2A_SENT", events)
            self.assertIn("REMOTE_A2A_COMPLETED", events)
            self.assertIn("TURN_COMPLETED", events)
            self.assertIn("CONVERSATION_COMPLETED", events)
            self.assertNotIn("provider-secret", json.dumps(session.to_dict()))


if __name__ == "__main__":
    unittest.main()
