from __future__ import annotations

import json
import os
import base64
import tempfile
import threading
import unittest
from pathlib import Path

from agentcom_artifacts import ArtifactStore
from agentcom_product import AgentRegistry, KnownAgent
from agentcom_room import RoomMember, RoomStore
from agentcom_web import AgentComWebServer, WebContext
from tests.test_agentcom_web import add_member, write_install


try:
    from playwright.sync_api import sync_playwright
except Exception:  # pragma: no cover - exercised only when browser deps are installed.
    sync_playwright = None


def browser_tests_enabled() -> bool:
    return os.environ.get("AGENTCOM_RUN_BROWSER_TESTS") == "1" and sync_playwright is not None


@unittest.skipUnless(browser_tests_enabled(), "set AGENTCOM_RUN_BROWSER_TESTS=1 with Playwright installed to run browser tests")
class AgentComWebBrowserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        write_install(self.base / "install")
        registry = AgentRegistry(self.base / "agents.json")
        registry.save(
            [
                KnownAgent("agent-beta", "Beta Reviewer", "Reviews task output.", "http://127.0.0.1:9", "skill.beta", model_name="provider-b/model-b", runtime_state="OFFLINE"),
                KnownAgent("agent-gamma", "Gamma Analyst", "Analyzes evidence.", "http://127.0.0.1:9", "skill.gamma", model_name="provider-c/model-c", runtime_state="OFFLINE"),
            ]
        )
        store = RoomStore(self.base / "rooms")
        room = store.create("Browser Acceptance Room", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected", "provider-a", "provider/model-a"), authority_endpoint="http://127.0.0.1:19001")
        add_member(store, room.room_id, RoomMember("agent-beta", "Beta Reviewer", "Reviews.", "Connected", "provider-b", "provider-b/model-b"))
        task = store.assign_task(
            room.room_id,
            "agent-alpha",
            "agent-beta",
            "Review browser workflow",
            routing={
                "routing_mode": "auto",
                "routing_status": "ROUTED",
                "selected_agent_id": "agent-beta",
                "selected_agent_name": "Beta Reviewer",
                "confidence": "high",
                "routing_reason_summary": "Auto-routed to Beta Reviewer with high confidence.",
                "routing_factors": ["matched capability: review", "ready and reachable"],
                "top_candidates": [{"agent_id": "agent-beta", "agent_name": "Beta Reviewer", "score": 8.5, "runtime_state": "Ready"}],
            },
        )
        store.update_task(room.room_id, task.task_id, status="WORKING", progress="Executor started")
        artifact_store = ArtifactStore(self.base / "install" / "artifacts")
        artifact = artifact_store.put_bytes(
            task_id="task-advanced-browser",
            root_task_id="task-advanced-browser",
            producer_agent_id="agent-beta",
            name="chart.png",
            content_type="image/png",
            data=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgaAAAAQQAAYcqf6QAAAAASUVORK5CYII="),
        )
        advanced = store.assign_task(
            room.room_id,
            "agent-alpha",
            "agent-beta",
            "Analyze dataset and produce artifacts",
            task_id="task-advanced-browser",
            inputs={"csv": "month,value\nJan,1\nFeb,2\n"},
        )
        store.update_task(
            room.room_id,
            advanced.task_id,
            status="COMPLETED",
            result="# Analysis Report\n\n- **Trend** increased\n- `chart.png` produced",
            artifacts=[artifact.to_metadata()],
            execution_events=[
                {"event_id": "exec-browser-1", "timestamp": "2026-01-01T00:00:00Z", "category": "TOOL", "type": "TOOL_COMPLETED", "status": "COMPLETED", "summary": "CSV Analyzer completed.", "tool_name": "CSV Analyzer", "duration_ms": 12},
                {"event_id": "exec-browser-2", "timestamp": "2026-01-01T00:00:01Z", "category": "ARTIFACT", "type": "ARTIFACT_CREATED", "status": "AVAILABLE", "summary": "PNG chart created.", "tool_name": "CSV Analyzer"},
            ],
        )
        workflow_parent = store.assign_task(
            room.room_id,
            "agent-alpha",
            "agent-alpha",
            "Parent dataset workflow",
            task_id="task-workflow-parent",
            inputs={"workflow": {"children": [{"key": "analysis", "goal": "Analyze", "assigned_to": "agent-beta"}, {"key": "report", "goal": "Report", "assigned_to": "agent-alpha", "depends_on": ["analysis"]}]}},
            routing={"routing_mode": "workflow", "routing_status": "COORDINATOR"},
        )
        store.update_task(room.room_id, workflow_parent.task_id, status="WORKING", progress="Workflow started.", result_metadata={"workflow": {"status": "RUNNING", "children": {"analysis": "task-workflow-analysis", "report": "task-workflow-report"}}})
        child = store.assign_task(room.room_id, "agent-alpha", "agent-beta", "Analyze child", task_id="task-workflow-analysis", root_task_id=workflow_parent.task_id, parent_task_id=workflow_parent.task_id)
        store.update_task(room.room_id, child.task_id, status="COMPLETED", result="Analysis complete", artifacts=[{"artifact_id": "artifact-workflow-analysis", "task_id": child.task_id, "name": "analysis.json", "content_type": "application/json", "transfer_status": "AVAILABLE"}])
        store.assign_task(room.room_id, "agent-alpha", "agent-alpha", "Report child", task_id="task-workflow-report", root_task_id=workflow_parent.task_id, parent_task_id=workflow_parent.task_id, inputs={"artifact_refs": [{"artifact_id": "artifact-workflow-analysis", "task_id": child.task_id, "name": "analysis.json"}]})
        store.assign_task(room.room_id, "agent-alpha", "agent-beta", "Delivery timeout fixture", delivery_timeout_seconds=1)
        store.reconcile_task_delivery(room.room_id, now=10_000_000_000)
        store.create("claw-ubuntu please review this live AgentCom workspace and reply", RoomMember("agent-alpha", "Alpha", "Coordinates.", "Connected"), authority_endpoint="http://127.0.0.1:19001", room_id="room-draft")
        self.server = AgentComWebServer(
            ("127.0.0.1", 0),
            WebContext(
                install_root=self.base / "install",
                registry=self.base / "agents.json",
                room_store=self.base / "rooms",
                credential_store=self.base / "credentials",
                static_root=Path.cwd() / "ui",
            ),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def run_in_page(self, callback):
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.goto(self.url, wait_until="networkidle")
                return callback(page)
            finally:
                browser.close()

    def test_rendered_app_search_composer_and_modals(self) -> None:
        def scenario(page):
            self.assertIn("AGENTCOM", page.locator(".topbar").inner_text())
            self.assertIn("Beta Reviewer", page.locator(".agent-list").inner_text())
            self.assertNotIn("claw-ubuntu please review this live", page.locator(".room-list").inner_text())

            page.locator("#global-search").fill("Beta")
            self.assertIn("Beta Reviewer", page.locator(".agent-list").inner_text())
            self.assertNotIn("Gamma Analyst", page.locator(".agent-list").inner_text())
            page.locator("#global-search").fill("")

            page.locator("[data-agent='agent-beta']").click()
            self.assertTrue(page.locator(".agent-profile-modal").is_visible())
            self.assertIn("Beta Reviewer", page.locator(".agent-profile-modal").inner_text())
            page.keyboard.press("Escape")
            page.locator("#add-agent-button").click()
            self.assertTrue(page.locator("#agent-modal").is_visible())
            page.locator("#agent-modal input[name='url']").fill("http://127.0.0.1:9000/.well-known/agent-card.json")
            self.assertEqual(page.locator("#agent-modal input[name='url']").input_value(), "http://127.0.0.1:9000/.well-known/agent-card.json")
            page.keyboard.press("Escape")

            page.locator("[data-tab='messages']").click()
            text = "AgentCom discussion test with working tasks NIDSTWCQjk quick joking connection"
            page.locator("#message-form input").fill(text)
            self.assertEqual(page.locator("#message-form input").input_value(), text)

            page.locator("#new-room-button").click()
            self.assertTrue(page.locator("#room-modal").is_visible())
            page.locator("#room-modal input[name='name']").fill("Browser New Room")
            self.assertEqual(page.locator("#room-modal input[name='name']").input_value(), "Browser New Room")
            page.keyboard.press("Escape")
            self.assertEqual(page.locator("#room-modal").count(), 0)

            page.locator("#archive-room-button").click()
            self.assertTrue(page.locator("#archive-room-modal").is_visible())
            self.assertIn('Delete "Browser Acceptance Room"?', page.locator("#archive-room-modal").inner_text())
            page.keyboard.press("Escape")
            self.assertEqual(page.locator("#archive-room-modal").count(), 0)

            page.locator("[data-tab='tasks']").click()
            page.locator("[data-task]").filter(has_text="Review browser workflow").click()
            self.assertIn("Auto Route", page.locator(".detail-panel").inner_text())
            self.assertIn("Auto-routed to Beta Reviewer", page.locator(".detail-panel").inner_text())
            page.locator("[data-task]").filter(has_text="Delivery timeout fixture").click()
            self.assertIn("Delivery timed out", page.locator(".detail-panel").inner_text())
            self.assertTrue(page.locator("#retry-task-button").is_visible())
            self.assertTrue(page.locator("#reassign-task-button").is_visible())
            self.assertTrue(page.locator("#cancel-task-button").is_visible())
            page.locator("#new-task-button").click()
            self.assertTrue(page.locator("#task-modal").is_visible())
            self.assertIn("Auto Route", page.locator("#task-modal select[name='assigned_to']").inner_text())
            self.assertEqual(page.locator("#task-modal input[name='delivery_timeout_seconds']").input_value(), "900")
            page.locator("#task-modal textarea[name='goal']").fill("Review task modal typing NIDSTWCQjk")
            self.assertEqual(page.locator("#task-modal textarea[name='goal']").input_value(), "Review task modal typing NIDSTWCQjk")
            page.locator("#task-modal textarea[name='csv_input']").fill("month,value\\nJan,1\\nFeb,2")
            self.assertEqual(page.locator("#task-modal textarea[name='csv_input']").input_value(), "month,value\\nJan,1\\nFeb,2")
            page.evaluate("""async () => {
              await fetch('/api/rooms', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({name: 'Modal Persistence Live Refresh', invite_agent_ids: []})
              });
            }""")
            page.wait_for_timeout(1200)
            self.assertEqual(page.locator("#task-modal textarea[name='goal']").input_value(), "Review task modal typing NIDSTWCQjk")
            page.keyboard.press("Escape")
            self.assertEqual(page.locator("#task-modal").count(), 0)

        self.run_in_page(scenario)

    def test_advanced_task_detail_renders_markdown_execution_and_artifacts(self) -> None:
        def scenario(page):
            page.locator("[data-task='task-advanced-browser']").click()
            detail = page.locator(".detail-panel")
            self.assertIn("Analysis Report", detail.inner_text())
            self.assertIn("CSV Analyzer completed", detail.inner_text())
            self.assertIn("PNG chart created", detail.inner_text())
            self.assertTrue(page.locator(".markdown-body strong").first.is_visible())
            self.assertTrue(page.locator(".markdown-body code").first.is_visible())
            self.assertTrue(page.locator(".artifact-card").first.is_visible())
            self.assertTrue(page.locator(".artifact-image").first.is_visible())
            page.locator("[data-tab='activity']").click()
            self.assertIn("CSV Analyzer completed", page.locator(".activity-feed").inner_text())

        self.run_in_page(scenario)

    def test_workflow_parent_renders_subtask_hierarchy(self) -> None:
        def scenario(page):
            page.locator("[data-task='task-workflow-parent']").click()
            detail = page.locator(".detail-panel")
            self.assertIn("Parent dataset workflow", detail.inner_text())
            self.assertIn("Subtasks", detail.inner_text())
            self.assertIn("Analyze child", detail.inner_text())
            page.locator(".subtask-row[data-task='task-workflow-analysis']").click()
            self.assertIn("analysis.json", page.locator(".detail-panel").inner_text())

        self.run_in_page(scenario)

    def test_typography_and_scrollbar_styles_are_applied(self) -> None:
        def scenario(page):
            styles = page.evaluate(
                """() => {
                  const body = getComputedStyle(document.body);
                  const title = getComputedStyle(document.querySelector('.brand-mark'));
                  const meta = getComputedStyle(document.querySelector('.agent-card small'));
                  const scroller = getComputedStyle(document.querySelector('.task-list'));
                  return {
                    bodyFont: body.fontFamily,
                    bodyWeight: body.fontWeight,
                    titleWeight: title.fontWeight,
                    primary: body.getPropertyValue('--text-primary').trim(),
                    secondary: body.getPropertyValue('--text-secondary').trim(),
                    muted: body.getPropertyValue('--text-muted').trim(),
                    label: body.getPropertyValue('--text-label').trim(),
                    scrollbarColor: scroller.scrollbarColor,
                    scrollbarWidth: scroller.scrollbarWidth,
                    metaColor: meta.color
                  };
                }"""
            )
            self.assertIn("Inter", styles["bodyFont"])
            self.assertLessEqual(int(styles["titleWeight"]), 800)
            self.assertNotEqual(styles["primary"], styles["secondary"])
            self.assertNotEqual(styles["secondary"], styles["muted"])
            self.assertTrue(styles["label"])
            self.assertEqual(styles["scrollbarWidth"], "thin")
            self.assertNotEqual(styles["scrollbarColor"], "auto")

        self.run_in_page(scenario)

    def test_responsive_layout_has_no_horizontal_corruption(self) -> None:
        viewports = [(1920, 1080), (1440, 900), (1280, 800), (1024, 768), (768, 1024)]

        def scenario(page):
            results = {}
            for width, height in viewports:
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(100)
                metrics = page.evaluate(
                    """() => ({
                      scrollW: Math.max(document.body.scrollWidth, document.documentElement.scrollWidth),
                      composer: document.querySelector('.composer')?.getBoundingClientRect().toJSON(),
                      workspace: document.querySelector('.workspace')?.getBoundingClientRect().toJSON(),
                      details: document.querySelector('.details')?.getBoundingClientRect().toJSON()
                    })"""
                )
                results[f"{width}x{height}"] = metrics
                self.assertLessEqual(metrics["scrollW"], width + 1, json.dumps(metrics))
                self.assertGreater(metrics["composer"]["width"], 250, json.dumps(metrics))
                self.assertGreater(metrics["workspace"]["width"], 320, json.dumps(metrics))
                if width <= 900:
                    self.assertGreaterEqual(metrics["details"]["y"], metrics["workspace"]["y"] + metrics["workspace"]["height"] - 1, json.dumps(metrics))
            return results

        self.run_in_page(scenario)


if __name__ == "__main__":
    unittest.main()
