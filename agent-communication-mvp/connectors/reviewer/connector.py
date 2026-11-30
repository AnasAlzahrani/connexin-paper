from __future__ import annotations

from agents.reviewer import ReviewerAgent
from connectors.base import ConnectorResult, require_receiver


class ReviewerConnector:
    identity = "reviewer"

    def __init__(self, agent: ReviewerAgent | None = None) -> None:
        self.agent = agent or ReviewerAgent()

    def handle(self, message: dict) -> ConnectorResult:
        require_receiver(message, self.identity)
        return ConnectorResult(self.identity, self.agent.review(message["task_id"], message["payload"]["artifact"]))
