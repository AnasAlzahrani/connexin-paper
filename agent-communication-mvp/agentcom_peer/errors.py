from __future__ import annotations


class AgentComPeerError(Exception):
    code = "agentcom_peer_error"
    http_status = 400
    aip_status = "INVALID_ARGUMENT"


class UnreachablePeer(AgentComPeerError):
    code = "unreachable_peer"


class UnsupportedProtocolVersion(AgentComPeerError):
    code = "unsupported_protocol_version"
    http_status = 400
    aip_status = "INVALID_ARGUMENT"


class IncompatibleBinding(AgentComPeerError):
    code = "incompatible_binding"
    http_status = 409


class AuthenticationError(AgentComPeerError):
    code = "missing_or_invalid_authentication"
    http_status = 401
    aip_status = "UNAUTHENTICATED"


class UnapprovedConnection(AgentComPeerError):
    code = "unapproved_connection"
    http_status = 403
    aip_status = "PERMISSION_DENIED"


class ReplayedMessage(AgentComPeerError):
    code = "replayed_message"
    http_status = 409
    aip_status = "ALREADY_EXISTS"


class UnsupportedSkill(AgentComPeerError):
    code = "unsupported_skill"
    http_status = 422
    aip_status = "INVALID_ARGUMENT"


class TaskNotFound(AgentComPeerError):
    code = "task_not_found"
    http_status = 404
    aip_status = "NOT_FOUND"


class TaskNotCancelable(AgentComPeerError):
    code = "task_not_cancelable"
    http_status = 409
    aip_status = "FAILED_PRECONDITION"


class UnsupportedOperation(AgentComPeerError):
    code = "unsupported_operation"
    http_status = 400
    aip_status = "INVALID_ARGUMENT"


class ContentTypeNotSupported(AgentComPeerError):
    code = "content_type_not_supported"
    http_status = 415
    aip_status = "INVALID_ARGUMENT"
