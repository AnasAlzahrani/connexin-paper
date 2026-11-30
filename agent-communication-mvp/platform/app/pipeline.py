from __future__ import annotations

from uuid import uuid4

from connectors.analytics import AnalyticsConnector
from connectors.coordinator import CoordinatorConnector
from connectors.reviewer import ReviewerConnector
from connectors.ui import UiConnector
from platform.app.control_plane import ControlPlane
from router.app.router import RouteDecision, TransportRouter
from shared.errors import ReplayRejected, RouteDenied
from shared.replay import ReplayGuard
from shared.state import TaskRecord, utc_now


CONNECTION_REQUIRED_ROUTES = {
    ("coordinator", "analytics", "analytics.request"),
    ("analytics", "reviewer", "review.request"),
    ("reviewer", "coordinator", "review.result"),
}


class PipelineRunner:
    def __init__(self, control_plane: ControlPlane, router: TransportRouter | None = None, replay_guard: ReplayGuard | None = None) -> None:
        self.control_plane = control_plane
        self.router = router or TransportRouter()
        self.replay_guard = replay_guard or ReplayGuard()
        self.coordinator = CoordinatorConnector()
        self.analytics = AnalyticsConnector()
        self.reviewer = ReviewerConnector()
        self.ui = UiConnector()
        for identity in ("coordinator", "analytics", "reviewer"):
            self.control_plane.mark_present(identity)

    def _send(self, message: dict, interaction_id: str | None = None) -> dict:
        try:
            decision = self.router.route(message)
        except RouteDenied:
            decision = self.router.decisions[-1]
            self.control_plane.record_route_decision(message.get("task_id"), decision)
            if interaction_id:
                self.control_plane.transition_interaction(interaction_id, "rejected", error=decision.reason)
            raise

        route_key = (message["sender"], message["receiver"], message["message_type"])
        if route_key in CONNECTION_REQUIRED_ROUTES and not self.control_plane.approved_connection_exists(message["sender"], message["receiver"]):
            decision = RouteDecision(
                sender=message["sender"],
                receiver=message["receiver"],
                message_type=message["message_type"],
                allowed=False,
                reason="connection_not_approved",
            )
            self.router.decisions.append(decision)
            self.control_plane.record_route_decision(message.get("task_id"), decision)
            if interaction_id:
                self.control_plane.transition_interaction(interaction_id, "rejected", error=decision.reason)
            raise RouteDenied(f"connection not approved: {message['sender']} -> {message['receiver']}")

        try:
            self.control_plane.check_and_record_replay(message, self.replay_guard.max_skew_seconds)
        except ReplayRejected as exc:
            self.control_plane.notify(
                message.get("task_id"),
                "replay.rejected",
                {
                    "sender": message.get("sender"),
                    "receiver": message.get("receiver"),
                    "message_type": message.get("message_type"),
                    "message_id": message.get("message_id"),
                    "reason": str(exc),
                    "identity_status": "SIMULATED LOCAL EVENT",
                },
            )
            if interaction_id:
                self.control_plane.transition_interaction(interaction_id, "rejected", error=str(exc))
            raise
        self.control_plane.record_route_decision(message.get("task_id"), decision)
        if interaction_id:
            self.control_plane.transition_interaction(interaction_id, "routed")
            self.control_plane.transition_interaction(interaction_id, "delivered")
        self.control_plane.notify(message.get("task_id"), "message.routed", {"sender": message["sender"], "receiver": message["receiver"], "message_type": message["message_type"]})
        return message

    def run(self, question: str) -> dict:
        task = self.control_plane.create_task(question)
        trace_id = f"trace_{uuid4().hex}"
        submit_message = self._ui_submit_message(task.task_id, question)
        submit_interaction = self._start_exchange(submit_message, trace_id)
        coordinator_ack = self._invoke_connector(submit_interaction, submit_message, self.coordinator.accept_task)

        self._approve_connection("coordinator", "analytics")
        self._approve_connection("analytics", "reviewer")
        self._approve_connection("reviewer", "coordinator")
        self._transition(task, "coordinator_received")

        analytics_request = self.coordinator.create_analytics_request(task.task_id, question).message
        analytics_request["in_reply_to"] = coordinator_ack["message_id"]
        analytics_interaction = self._start_exchange(analytics_request, trace_id, in_reply_to=coordinator_ack["message_id"])
        self._transition(task, "analytics_requested")

        review_request = self._invoke_connector(analytics_interaction, analytics_request, self.analytics.handle)
        review_request["in_reply_to"] = analytics_request["message_id"]
        task.artifact = review_request["payload"]["artifact"]
        self._transition(task, "analytics_completed")

        self._transition(task, "review_requested")
        review_interaction = self._start_exchange(review_request, trace_id, in_reply_to=analytics_request["message_id"])
        review_result = self._invoke_connector(review_interaction, review_request, self.reviewer.handle)
        review_result["in_reply_to"] = review_request["message_id"]
        task.review = review_result["payload"]["review"]
        self._transition(task, "review_completed")

        coordinator_review_interaction = self._start_exchange(review_result, trace_id, in_reply_to=review_request["message_id"])
        final_message = self._invoke_connector(coordinator_review_interaction, review_result, self.coordinator.accept_review)
        final_message["in_reply_to"] = review_result["message_id"]
        final_interaction = self._start_exchange(final_message, trace_id, in_reply_to=review_result["message_id"])
        self._invoke_connector(final_interaction, final_message, self.ui.handle)
        self._transition(task, "completed")
        return self.control_plane.task_to_dict(task)

    def _transition(self, task: TaskRecord, state: str) -> None:
        task.transition(state)
        self.control_plane.save_task(task)

    def _approve_connection(self, requester: str, target: str) -> None:
        request_id = self.control_plane.request_connection(requester, target)
        self.control_plane.decide_connection(request_id, approved=True)

    def _start_exchange(self, message: dict, trace_id: str, in_reply_to: str | None = None) -> str:
        interaction_id = self.control_plane.create_interaction(message, trace_id, in_reply_to=in_reply_to)
        self._send(message, interaction_id=interaction_id)
        return interaction_id

    def _invoke_connector(self, interaction_id: str, message: dict, handler) -> dict:
        self.control_plane.transition_interaction(interaction_id, "received")
        self.control_plane.transition_interaction(interaction_id, "processing")
        try:
            response = handler(message).message
        except Exception as exc:
            self.control_plane.transition_interaction(interaction_id, "failed", error=str(exc))
            raise
        response["in_reply_to"] = message["message_id"]
        self.control_plane.transition_interaction(interaction_id, "responded", response=response)
        return response

    def _ui_submit_message(self, task_id: str, question: str) -> dict:
        return {
            "schema_version": "message.v1",
            "message_id": f"msg_{uuid4().hex}",
            "nonce": f"nonce_{uuid4().hex}",
            "timestamp": utc_now(),
            "idempotency_key": f"idem_{task_id}_submit",
            "sender": "ui",
            "receiver": "coordinator",
            "message_type": "task.submit",
            "task_id": task_id,
            "payload": {"question": question},
        }
