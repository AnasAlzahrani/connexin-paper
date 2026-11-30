from __future__ import annotations

from agents.coordinator import CoordinatorAgent
from connectors.base import ConnectorResult, require_receiver


class CoordinatorConnector:
    identity = "coordinator"

    def __init__(self, agent: CoordinatorAgent | None = None) -> None:
        self.agent = agent or CoordinatorAgent()

    def create_analytics_request(self, task_id: str, question: str) -> ConnectorResult:
        return ConnectorResult(self.identity, self.agent.analytics_request(task_id, question))

    def accept_task(self, message: dict) -> ConnectorResult:
        require_receiver(message, self.identity)
        return ConnectorResult(self.identity, self.agent.task_ack(message["task_id"], message["payload"]["question"]))

    def accept_review(self, message: dict) -> ConnectorResult:
        require_receiver(message, self.identity)
        return ConnectorResult(self.identity, self.agent.final_response(message["task_id"], message["payload"]["review"]))
