class AgentCommunicationError(Exception):
    """Base project error."""


class RouteDenied(AgentCommunicationError):
    """Raised when a route is not allowlisted."""


class ReplayRejected(AgentCommunicationError):
    """Raised when replay protection rejects a message."""


class InvalidTaskTransition(AgentCommunicationError):
    """Raised when a task state transition is not allowed."""


class JsonContractError(AgentCommunicationError):
    """Raised when JSON parsing or validation fails."""
