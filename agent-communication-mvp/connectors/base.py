from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ConnectorResult:
    identity: str
    message: dict


class ConnectorBoundaryError(ValueError):
    pass


def require_receiver(message: dict, identity: str) -> None:
    if message.get("receiver") != identity:
        raise ConnectorBoundaryError(f"message receiver must be {identity}")
