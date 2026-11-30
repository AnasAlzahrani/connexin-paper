from __future__ import annotations

from datetime import UTC, datetime
import tempfile
import unittest

from platform.app.control_plane import ControlPlane
from platform.app.pipeline import PipelineRunner
from shared.errors import RouteDenied


class PipelineTests(unittest.TestCase):
    def test_successful_three_agent_pipeline(self) -> None:
        control_plane = ControlPlane()
        result = PipelineRunner(control_plane).run("Summarize synthetic activity")
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["artifact"]["source"], "synthetic")
        self.assertEqual(result["review"]["status"], "approved")
        self.assertEqual(
            result["pipeline"],
            [
                "coordinator_received",
                "analytics_requested",
                "analytics_completed",
                "review_requested",
                "review_completed",
                "completed",
            ],
        )

    def test_approval_flow_records_approved_connections(self) -> None:
        control_plane = ControlPlane()
        PipelineRunner(control_plane).run("Summarize synthetic activity")
        rows = control_plane.conn.execute(
            "SELECT requester, target, status FROM connection_requests ORDER BY rowid"
        ).fetchall()
        self.assertEqual(
            [(row["requester"], row["target"], row["status"]) for row in rows],
            [
                ("coordinator", "analytics", "approved"),
                ("analytics", "reviewer", "approved"),
                ("reviewer", "coordinator", "approved"),
            ],
        )
        events = [note["event"] for note in control_plane.notifications_since()]
        self.assertEqual(events.count("connection.approved"), 3)

    def test_rejects_agent_route_before_connection_approval(self) -> None:
        control_plane = ControlPlane()
        runner = PipelineRunner(control_plane)
        message = {
            "schema_version": "message.v1",
            "message_id": "msg_0123456789abcdef",
            "nonce": "nonce_0123456789abcdef",
            "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "idempotency_key": "idem_unapproved_route",
            "sender": "coordinator",
            "receiver": "analytics",
            "message_type": "analytics.request",
            "task_id": "task_0123456789abcdef",
            "payload": {"question": "x"},
        }
        with self.assertRaises(RouteDenied):
            runner._send(message)
        audit = control_plane.route_audit()
        self.assertEqual(audit[-1]["reason"], "connection_not_approved")
        self.assertFalse(audit[-1]["allowed"])
        self.assertEqual(control_plane.conn.execute("SELECT count(*) FROM replay_records").fetchone()[0], 0)

    def test_ui_submission_is_routed_to_coordinator(self) -> None:
        control_plane = ControlPlane()
        PipelineRunner(control_plane).run("Summarize synthetic activity")
        first_route = control_plane.route_audit()[0]
        self.assertEqual(first_route["sender"], "ui")
        self.assertEqual(first_route["receiver"], "coordinator")
        self.assertEqual(first_route["message_type"], "task.submit")
        self.assertTrue(first_route["allowed"])

    def test_exactly_three_registered_agents(self) -> None:
        agents = ControlPlane().registry()
        self.assertEqual([agent["identity"] for agent in agents], ["analytics", "coordinator", "reviewer"])
        self.assertEqual(len(agents), 3)

    def test_file_backed_sqlite_wal(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".sqlite3") as db_file:
            control_plane = ControlPlane(db_file.name)
            self.assertEqual(control_plane.conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_persisted_router_audit_records(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".sqlite3") as db_file:
            control_plane = ControlPlane(db_file.name)
            PipelineRunner(control_plane).run("Summarize synthetic activity")
            reopened = ControlPlane(db_file.name)
            audit = reopened.route_audit()
            self.assertEqual(len(audit), 5)
            self.assertEqual(audit[0]["message_type"], "task.submit")
            self.assertTrue(all(row["allowed"] for row in audit))


if __name__ == "__main__":
    unittest.main()
