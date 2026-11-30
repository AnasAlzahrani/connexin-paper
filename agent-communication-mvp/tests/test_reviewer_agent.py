from __future__ import annotations

import unittest
from unittest.mock import patch

from agents.analytics.agent import AnalyticsAgent
from agents.reviewer.agent import ReviewerAgent
from platform.app.control_plane import ControlPlane
from platform.app.pipeline import PipelineRunner


class ReviewerAgentTests(unittest.TestCase):
    def artifact(self):
        return AnalyticsAgent().analyze("qualification", "Synthetic review qualification")["payload"]["artifact"]

    def review(self, artifact):
        result = ReviewerAgent().review("qualification", artifact)
        self.assertEqual(result["sender"], "reviewer")
        self.assertEqual(result["receiver"], "coordinator")
        return result["payload"]["review"]

    def test_actual_analytics_artifact_passes_every_check(self):
        result = self.review(self.artifact())
        self.assertEqual(result["status"], "approved")
        self.assertTrue(all(result["checks"].values()))

    def test_missing_metadata_cannot_be_approved(self):
        for value in (None, "", "   ", 7):
            with self.subTest(value=value):
                artifact = self.artifact()
                artifact["artifact_id"] = value
                result = self.review(artifact)
                self.assertEqual(result["status"], "rejected")
                self.assertFalse(result["checks"]["metadata_present"])

    def test_count_must_be_a_positive_integer(self):
        for value in (None, True, False, "7", 0, -1, 1.5):
            with self.subTest(value=value):
                artifact = self.artifact()
                artifact["record_count"] = value
                result = self.review(artifact)
                self.assertEqual(result["status"], "rejected")
                self.assertFalse(result["checks"]["record_count_present"])

    def test_non_synthetic_and_invalid_artifacts_are_rejected(self):
        artifact = self.artifact()
        artifact["source"] = "production"
        for value in (artifact, {}, None, []):
            with self.subTest(value=value):
                self.assertEqual(self.review(value)["status"], "rejected")

    def test_invalid_metrics_never_pass_or_crash(self):
        for value in (None, [], {}, {"min": 2, "average": 1, "max": 3},
                      {"min": 2, "average": 4, "max": 3},
                      {"min": 1, "average": float("nan"), "max": 3},
                      {"min": 1, "average": True, "max": 3},
                      {"min": 1, "average": "2", "max": 3},
                      {"min": 1, "average": 2, "max": 10 ** 400}):
            with self.subTest(value=value):
                artifact = self.artifact()
                artifact["metrics"] = value
                result = self.review(artifact)
                self.assertEqual(result["status"], "rejected")
                self.assertFalse(result["checks"]["metrics_well_formed"])

    def test_pipeline_retains_rejection_in_final_coordinator_delivery(self):
        original = AnalyticsAgent.analyze
        def incomplete(agent, task_id, question):
            message = original(agent, task_id, question)
            del message["payload"]["artifact"]["artifact_id"]
            return message
        control = ControlPlane()
        try:
            with patch.object(AnalyticsAgent, "analyze", incomplete):
                result = PipelineRunner(control).run("Reject missing synthetic metadata")
            # Completed describes delivery of the decision, not artifact approval.
            self.assertEqual(result["state"], "completed")
            self.assertEqual(result["review"]["status"], "rejected")
            self.assertFalse(result["review"]["checks"]["metadata_present"])
            self.assertEqual([a["identity"] for a in control.registry()], ["analytics", "coordinator", "reviewer"])
            self.assertTrue(all(row["allowed"] for row in control.route_audit()))
        finally:
            control.conn.close()


if __name__ == "__main__":
    unittest.main()
