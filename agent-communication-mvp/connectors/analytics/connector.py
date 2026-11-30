from __future__ import annotations

from agents.analytics import AnalyticsAgent
from connectors.base import ConnectorResult, require_receiver


class AnalyticsConnector:
    identity = "analytics"

    def __init__(self, agent: AnalyticsAgent | None = None) -> None:
        self.agent = agent or AnalyticsAgent()

    def handle(self, message: dict) -> ConnectorResult:
        require_receiver(message, self.identity)
        return ConnectorResult(self.identity, self.agent.analyze(message["task_id"], message["payload"]["question"]))
