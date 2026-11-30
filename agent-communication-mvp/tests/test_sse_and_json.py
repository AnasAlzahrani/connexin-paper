from __future__ import annotations

import json
from pathlib import Path
import unittest

from platform.app.control_plane import ControlPlane
from platform.app.pipeline import PipelineRunner
from shared.errors import JsonContractError
from shared.json_contracts import load_contract, validate_contract


ROOT = Path(__file__).resolve().parents[1]


def format_sse(notification: dict) -> str:
    return f"id: {notification['notification_id']}\nevent: {notification['event']}\ndata: {json.dumps(notification)}\n\n"


class SseAndJsonTests(unittest.TestCase):
    def test_sse_notification(self) -> None:
        control_plane = ControlPlane()
        note_id = control_plane.notify("task_0123456789abcdef", "task.state_changed", {"state": "submitted"})
        notification = control_plane.notifications_since()[0]
        encoded = format_sse(notification)
        self.assertIn(f"id: {note_id}", encoded)
        self.assertIn("event: task.state_changed", encoded)
        self.assertIn('"state": "submitted"', encoded)

    def test_json_parsing(self) -> None:
        for name in ("message.v1.json", "task.v1.json", "notification.v1.json"):
            parsed = load_contract(ROOT / "contracts" / name)
            self.assertEqual(parsed["$schema"], "https://json-schema.org/draft/2020-12/schema")

    def test_json_schema_validation(self) -> None:
        control_plane = ControlPlane()
        runner = PipelineRunner(control_plane)
        task = runner.run("Summarize synthetic activity")
        submit_message = {
            "schema_version": "message.v1",
            "message_id": "msg_0123456789abcdef",
            "nonce": "nonce_0123456789abcdef",
            "timestamp": task["created_at"],
            "idempotency_key": "idem_schema_validation",
            "sender": "ui",
            "receiver": "coordinator",
            "message_type": "task.submit",
            "task_id": task["task_id"],
            "payload": {"question": task["question"]},
        }
        notification = control_plane.notifications_since()[0]

        validate_contract(load_contract(ROOT / "contracts" / "task.v1.json"), task)
        validate_contract(load_contract(ROOT / "contracts" / "message.v1.json"), submit_message)
        validate_contract(load_contract(ROOT / "contracts" / "notification.v1.json"), notification)

        invalid_task = dict(task)
        invalid_task["state"] = "not_a_state"
        with self.assertRaises(JsonContractError):
            validate_contract(load_contract(ROOT / "contracts" / "task.v1.json"), invalid_task)


if __name__ == "__main__":
    unittest.main()
