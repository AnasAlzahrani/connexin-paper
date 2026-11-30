from __future__ import annotations

from datetime import UTC, datetime
import tempfile
import unittest

from platform.app.control_plane import ControlPlane
from router.app.router import TransportRouter
from shared.errors import InvalidTaskTransition, ReplayRejected, RouteDenied
from shared.replay import ReplayGuard
from shared.state import TaskRecord


class RouterReplayStateTests(unittest.TestCase):
    def test_denied_route(self) -> None:
        with self.assertRaises(RouteDenied):
            TransportRouter().authorize("analytics", "coordinator", "analytics.request")

    def test_replay_rejection(self) -> None:
        guard = ReplayGuard()
        message = {
            "message_id": "msg_replay",
            "nonce": "nonce_replay",
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "idempotency_key": "idem_replay",
        }
        guard.check(message)
        with self.assertRaises(ReplayRejected):
            guard.check(message)

    def test_persisted_replay_detection(self) -> None:
        message = {
            "message_id": "msg_0123456789abcdef",
            "nonce": "nonce_0123456789abcdef",
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "idempotency_key": "idem_persisted_replay",
        }
        with tempfile.NamedTemporaryFile(suffix=".sqlite3") as db_file:
            ControlPlane(db_file.name).check_and_record_replay(message, max_skew_seconds=300)
            with self.assertRaises(ReplayRejected):
                ControlPlane(db_file.name).check_and_record_replay(message, max_skew_seconds=300)

    def test_invalid_task_transition(self) -> None:
        task = TaskRecord(question="x")
        with self.assertRaises(InvalidTaskTransition):
            task.transition("review_completed")


if __name__ == "__main__":
    unittest.main()
