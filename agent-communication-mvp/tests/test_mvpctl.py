from __future__ import annotations

from io import StringIO
import unittest
from unittest.mock import patch

from mvpctl_lib import format_event, main, newest_event_id, parse_sse_lines, sanitize, safe_summary
from platform.app.control_plane import ControlPlane


CONNECTION_EVENT = {
    "notification_id": "note_0123456789abcdef",
    "task_id": None,
    "event": "connection.requested",
    "data": {"request_id": "conn_abc", "requester": "analytics", "target": "reviewer"},
    "created_at": "2026-08-04T00:00:00Z",
}


class MvpctlTests(unittest.TestCase):
    def test_incoming_connection_notification(self) -> None:
        output = format_event(CONNECTION_EVENT)
        self.assertIn("INCOMING A2A CONNECTION", output)
        self.assertIn("SIMULATED LOCAL EVENT", output)
        self.assertIn("./mvpctl approve conn_abc", output)

    def test_connection_approval_command(self) -> None:
        calls = []

        def fake_request(method, path, base_url):
            calls.append((method, path))
            return {"connection": []}

        stdout = StringIO()
        with patch("mvpctl_lib.request_json", fake_request):
            code = main(["approve", "conn_abc"], stdout=stdout)
        self.assertEqual(code, 0)
        self.assertEqual(calls, [("POST", "/api/connections/conn_abc/approve")])

    def test_connection_rejection_command(self) -> None:
        calls = []

        def fake_request(method, path, base_url):
            calls.append((method, path))
            return {"connection": []}

        with patch("mvpctl_lib.request_json", fake_request):
            code = main(["reject", "conn_abc"], stdout=StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(calls, [("POST", "/api/connections/conn_abc/reject")])

    def test_task_blocked_before_approval_event_label(self) -> None:
        output = format_event(
            {
                "notification_id": "note_route",
                "task_id": "task_abc",
                "event": "route.denied",
                "data": {"sender": "coordinator", "receiver": "analytics", "message_type": "analytics.request", "reason": "connection_not_approved"},
                "created_at": "2026-08-04T00:00:00Z",
            }
        )
        self.assertIn("ROUTE DENIED", output)
        self.assertIn("connection_not_approved", output)

    def test_identity_labels(self) -> None:
        self.assertIn("SIMULATED LOCAL EVENT", format_event(CONNECTION_EVENT))
        self.assertNotIn("VERIFIED TGF-B", format_event(CONNECTION_EVENT))
        invalid = format_event({"notification_id": "note_id", "task_id": None, "event": "identity.invalid", "data": {"reason": "unknown"}, "created_at": "x"})
        self.assertIn("INVALID IDENTITY", invalid)

    def test_secret_redaction(self) -> None:
        self.assertIn("[REDACTED]", safe_summary({"api_key": "abc", "payload": "ok"}))
        self.assertNotIn("abc", safe_summary({"api_key": "abc"}))

    def test_ansi_escape_sanitization(self) -> None:
        self.assertEqual(sanitize("\x1b[31mred\x1b[0m"), "red")

    def test_control_character_sanitization(self) -> None:
        self.assertEqual(sanitize("a\x00b\x07c"), "abc")

    def test_maximum_display_length(self) -> None:
        self.assertTrue(sanitize("x" * 300).endswith("...[truncated]"))

    def test_persisted_missed_notifications(self) -> None:
        control_plane = ControlPlane()
        first = control_plane.notify(None, "connection.requested", {"request_id": "conn_1", "requester": "a", "target": "b"})
        second = control_plane.notify(None, "connection.approved", {"request_id": "conn_1"})
        self.assertEqual([event["notification_id"] for event in control_plane.notifications_since(first)], [second])

    def test_newest_event_id_uses_persisted_tail(self) -> None:
        with patch(
            "mvpctl_lib.request_json",
            return_value={"events": [{"notification_id": "note_old"}, {"notification_id": "note_tail"}]},
        ):
            self.assertEqual(newest_event_id(), "note_tail")

    def test_reconnect_using_since(self) -> None:
        events = list(
            parse_sse_lines(
                [
                    "id: note_1\n",
                    "event: connection.approved\n",
                    'data: {"notification_id":"note_1","task_id":null,"event":"connection.approved","data":{"request_id":"conn_1"},"created_at":"x"}\n',
                    "\n",
                ]
            )
        )
        self.assertEqual(events[0]["notification_id"], "note_1")

    def test_watch_now_does_not_display_old_events(self) -> None:
        stdout = StringIO()
        calls = []

        def fake_request(method, path, base_url):
            calls.append((method, path))
            return {"events": [{"notification_id": "note_old"}]}

        def fake_follow(base_url, since):
            self.assertEqual(since, "note_old")
            yield {
                "notification_id": "note_new",
                "task_id": None,
                "event": "connection.approved",
                "data": {"request_id": "conn_new", "requester": "analytics", "target": "reviewer"},
                "created_at": "2026-08-04T00:00:01Z",
            }

        with patch("mvpctl_lib.request_json", fake_request), patch("mvpctl_lib.follow_events", fake_follow):
            code = main(["watch", "--follow", "--now"], stdout=stdout, stderr=StringIO())

        output = stdout.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("Watching new events only", output)
        self.assertIn("note_new", output)
        self.assertNotIn("note_old", output)
        self.assertEqual(calls, [("GET", "/api/events-log")])

    def test_watch_now_catches_event_created_during_connection_setup(self) -> None:
        stdout = StringIO()
        delivered_since = []

        def fake_request(method, path, base_url):
            return {"events": [{"notification_id": "note_cursor"}]}

        def fake_follow(base_url, since):
            delivered_since.append(since)
            yield {
                "notification_id": "note_race",
                "task_id": "task_abc",
                "event": "message.routed",
                "data": {"sender": "coordinator", "receiver": "analytics", "message_type": "analytics.request"},
                "created_at": "2026-08-04T00:00:02Z",
            }

        with patch("mvpctl_lib.request_json", fake_request), patch("mvpctl_lib.follow_events", fake_follow):
            code = main(["watch", "--follow", "--now"], stdout=stdout, stderr=StringIO())

        self.assertEqual(code, 0)
        self.assertEqual(delivered_since, ["note_cursor"])
        self.assertIn("note_race", stdout.getvalue())

    def test_watch_now_and_since_are_mutually_exclusive(self) -> None:
        stderr = StringIO()
        code = main(["watch", "--follow", "--now", "--since", "note_old"], stdout=StringIO(), stderr=stderr)
        self.assertEqual(code, 2)
        self.assertIn("--now and --since cannot be combined", stderr.getvalue())

    def test_watch_now_requires_follow(self) -> None:
        stderr = StringIO()
        code = main(["watch", "--now"], stdout=StringIO(), stderr=stderr)
        self.assertEqual(code, 2)
        self.assertIn("--now requires --follow", stderr.getvalue())

    def test_existing_history_and_since_behavior_still_work(self) -> None:
        calls = []

        def fake_request(method, path, base_url):
            calls.append((method, path))
            return {"events": []}

        with patch("mvpctl_lib.request_json", fake_request):
            self.assertEqual(main(["watch"], stdout=StringIO(), stderr=StringIO()), 0)
            self.assertEqual(main(["watch", "--since", "note_old"], stdout=StringIO(), stderr=StringIO()), 0)

        self.assertEqual(calls, [("GET", "/api/events-log"), ("GET", "/api/events-log?since=note_old")])

    def test_route_denied_and_replay_detection(self) -> None:
        route = format_event({"notification_id": "note_route", "task_id": "task", "event": "route.denied", "data": {"reason": "deny"}, "created_at": "x"})
        replay = format_event({"notification_id": "note_replay", "task_id": "task", "event": "replay.rejected", "data": {"reason": "replayed"}, "created_at": "x"})
        self.assertIn("ROUTE DENIED", route)
        self.assertIn("REPLAY ATTEMPT", replay)

    def test_cli_exit_codes(self) -> None:
        with patch("mvpctl_lib.request_json", side_effect=RuntimeError("boom")):
            self.assertEqual(main(["connections"], stdout=StringIO(), stderr=StringIO()), 1)
        self.assertEqual(main(["--help"], stdout=StringIO(), stderr=StringIO()), 0)


if __name__ == "__main__":
    unittest.main()
