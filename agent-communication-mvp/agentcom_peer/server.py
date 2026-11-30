from __future__ import annotations

import json
import os
import socketserver
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from agentcom_peer.config import PeerConfig
from agentcom_peer.errors import AgentComPeerError, ContentTypeNotSupported, UnsupportedOperation
from agentcom_peer.runtime import PeerRuntime


STARTUP_PHASE_ENV = "AGENTCOM_STARTUP_PHASE_FILE"


def record_startup_phase(phase: str, detail: str = "") -> None:
    path = os.environ.get(STARTUP_PHASE_ENV)
    if not path:
        return
    payload = {"phase": phase, "time": round(time.monotonic(), 6)}
    if detail:
        payload["detail"] = detail[:200]
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, (json.dumps(payload, sort_keys=True) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except OSError:
        return


def error_payload(exc: Exception) -> dict[str, str]:
    if isinstance(exc, AgentComPeerError):
        return {"error": exc.code, "message": str(exc)}
    return {"error": "invalid_request", "message": str(exc)}


def aip193_error(exc: Exception, status: int) -> dict[str, Any]:
    code = exc.code if isinstance(exc, AgentComPeerError) else "invalid_request"
    message = str(exc)
    aip_status = exc.aip_status if isinstance(exc, AgentComPeerError) else "INVALID_ARGUMENT"
    reason_by_code = {
        "task_not_found": "TASK_NOT_FOUND",
        "task_not_cancelable": "TASK_NOT_CANCELABLE",
        "unsupported_operation": "UNSUPPORTED_OPERATION",
        "content_type_not_supported": "CONTENT_TYPE_NOT_SUPPORTED",
        "unsupported_protocol_version": "VERSION_NOT_SUPPORTED",
        "missing_or_invalid_authentication": "UNSUPPORTED_OPERATION",
        "unapproved_connection": "UNSUPPORTED_OPERATION",
        "replayed_message": "UNSUPPORTED_OPERATION",
        "unsupported_skill": "UNSUPPORTED_OPERATION",
        "incompatible_binding": "UNSUPPORTED_OPERATION",
    }
    return {
        "error": {
            "code": status,
            "status": aip_status,
            "message": message,
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                    "reason": reason_by_code.get(code, "UNSUPPORTED_OPERATION"),
                    "domain": "a2a-protocol.org",
                    "metadata": {"agentcomError": code},
                }
            ],
        }
    }


class PeerHTTPServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)

    def __init__(self, server_address: tuple[str, int], config: PeerConfig, runtime: PeerRuntime | None = None) -> None:
        record_startup_phase("SERVER_CREATING", f"{server_address[0]}:{server_address[1]}")
        super().__init__(server_address, PeerRequestHandler)
        record_startup_phase("SOCKET_BOUND", f"{server_address[0]}:{server_address[1]}")
        record_startup_phase("STORE_INITIALIZING")
        self.runtime = runtime or PeerRuntime(config)
        record_startup_phase("STORE_INITIALIZED")
        record_startup_phase("DRIVER_INITIALIZED")


class PeerRequestHandler(BaseHTTPRequestHandler):
    server: PeerHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    @property
    def runtime(self) -> PeerRuntime:
        return self.server.runtime

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_payload(self, status: int, exc: Exception) -> None:
        self._send_json(status, aip193_error(exc, status))

    def _require_json_content_type(self) -> None:
        content_type = self.headers.get("Content-Type", "")
        if "application/json" not in content_type:
            raise ContentTypeNotSupported("Content-Type must be application/json")

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        try:
            if path == "/health":
                self._send_json(HTTPStatus.OK, {"status": "ok", "peer_id": self.runtime.config.peer_id})
            elif path in {"/.well-known/agent-card.json", "/agent-card.json"}:
                self._send_json(HTTPStatus.OK, self.runtime.card())
            elif path == "/operator/connections":
                self._send_json(HTTPStatus.OK, {"connections": self.runtime.store.connections()})
            elif path == "/operator/messages":
                self._send_json(HTTPStatus.OK, {"messages": self.runtime.store.messages()})
            elif path == "/operator/audit":
                self._send_json(HTTPStatus.OK, {"audit": self.runtime.store.audit_records()})
            elif path.startswith("/tasks/") and not path.endswith("/pushNotificationConfigs"):
                task_id = path[len("/tasks/") :]
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"))
                history_length = self._query_int("historyLength")
                self._send_json(HTTPStatus.OK, self.runtime.get_task(task_id, history_length=history_length))
            elif path == "/tasks":
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"))
                self._send_json(HTTPStatus.OK, self.runtime.list_tasks(self._query_param("contextId")))
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"detail": {"error": "not_found", "message": path}})
        except AgentComPeerError as exc:
            self._send_error_payload(exc.http_status, exc)
        except Exception as exc:
            self._send_error_payload(HTTPStatus.BAD_REQUEST, exc)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            if path == "/pairing/requests":
                self._require_json_content_type()
                payload = self._read_json()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_pairing_extension(self.headers.get("A2A-Extensions"))
                self.runtime.check_auth(self.headers.get("Authorization"), expected_peer_id=str(payload.get("requester_peer_id") or ""))
                self._send_json(HTTPStatus.OK, {"pairing": self.runtime.receive_connection_request(payload)})
                return
            if path in {"/message:send", "/a2a/message"}:
                self._require_json_content_type()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                headers = {key.lower(): value for key, value in self.headers.items()}
                payload = self._read_json()
                sender = str(payload.get("sender_peer_id") or "")
                if "message" in payload and isinstance(payload["message"], dict):
                    metadata = payload["message"].get("metadata") if isinstance(payload["message"].get("metadata"), dict) else {}
                    agentcom_metadata = metadata.get("agentcom") if isinstance(metadata.get("agentcom"), dict) else {}
                    sender = str(agentcom_metadata.get("senderPeerId") or sender)
                self.runtime.check_auth(self.headers.get("Authorization"), expected_peer_id=sender)
                response = (
                    self.runtime.receive_a2a_send_message(payload, headers)
                    if "message" in payload and isinstance(payload["message"], dict)
                    else self.runtime.receive_message(payload)
                )
                self._send_json(HTTPStatus.OK, response)
                return
            if path == "/rooms/projection":
                self._require_json_content_type()
                payload = self._read_json()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"), expected_peer_id=str(payload.get("sender_agent_id") or ""))
                self._send_json(HTTPStatus.OK, {"room": self.runtime.receive_room_projection(payload)})
                return
            if path == "/rooms/invitations":
                self._require_json_content_type()
                payload = self._read_json()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"), expected_peer_id=str(payload.get("sender_agent_id") or ""))
                self._send_json(HTTPStatus.OK, {"invitation": self.runtime.receive_room_invitation(payload)})
                return
            room_prefix = "/rooms/"
            if path.startswith(room_prefix) and "/invitations/" in path:
                self._require_json_content_type()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                payload = self._read_json()
                self.runtime.check_auth(self.headers.get("Authorization"), expected_peer_id=str(payload.get("sender_agent_id") or ""))
                rest = path[len(room_prefix) :]
                room_id, _, tail = rest.partition("/invitations/")
                invitation_id, _, action = tail.partition("/")
                if action == "approve":
                    self._send_json(HTTPStatus.OK, self.runtime.authority_decide_room_invitation(room_id, invitation_id, payload, approve=True))
                    return
                if action == "reject":
                    self._send_json(HTTPStatus.OK, self.runtime.authority_decide_room_invitation(room_id, invitation_id, payload, approve=False))
                    return
            if path.startswith(room_prefix) and path.endswith("/messages"):
                self._require_json_content_type()
                payload = self._read_json()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"), expected_peer_id=str(payload.get("sender_agent_id") or ""))
                room_id = path[len(room_prefix) : -len("/messages")]
                self._send_json(HTTPStatus.OK, self.runtime.receive_room_message(room_id, payload))
                return
            if path.startswith(room_prefix) and "/discussions/" in path and path.endswith("/turn"):
                self._require_json_content_type()
                payload = self._read_json()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"), expected_peer_id=str(payload.get("sender_agent_id") or ""))
                rest = path[len(room_prefix) :]
                room_id, _, tail = rest.partition("/discussions/")
                discussion_id = tail[: -len("/turn")]
                self._send_json(HTTPStatus.OK, self.runtime.receive_discussion_turn(room_id, discussion_id, payload))
                return
            if path.startswith(room_prefix) and "/tasks/" in path and path.endswith("/status"):
                self._require_json_content_type()
                payload = self._read_json()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"), expected_peer_id=str(payload.get("sender_agent_id") or ""))
                rest = path[len(room_prefix) :]
                room_id, _, tail = rest.partition("/tasks/")
                task_id = tail[: -len("/status")]
                self._send_json(HTTPStatus.OK, self.runtime.receive_room_task_update(room_id, task_id, payload))
                return
            if path == "/message:stream":
                self._require_json_content_type()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"))
                self._send_sse_event({"message": {"messageId": "stream-not-supported", "role": "ROLE_AGENT", "parts": [{"text": "stream acknowledged"}]}})
                return
            if path.startswith("/tasks/") and path.endswith(":cancel"):
                task_id = path[len("/tasks/") : -len(":cancel")]
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"))
                self._send_json(HTTPStatus.OK, self.runtime.cancel_task(task_id))
                return
            if "/pushNotificationConfigs" in path:
                raise UnsupportedOperation("push notifications are not supported by this peer")
            prefix = "/operator/connections/"
            if path == "/operator/connections/credentials":
                self._require_json_content_type()
                payload = self._read_json()
                self.runtime.check_protocol(self.headers.get("A2A-Version"), self.headers.get("A2A-Protocol-Binding") or "HTTP+JSON")
                self.runtime.check_auth(self.headers.get("Authorization"), expected_peer_id=str(payload.get("sender_agent_id") or ""))
                self._send_json(HTTPStatus.OK, {"credential": self.runtime.receive_connection_credential(payload)})
                return
            if path.startswith(prefix) and path.endswith("/approve"):
                request_id = path[len(prefix) : -len("/approve")]
                self._send_json(HTTPStatus.OK, {"connection": self.runtime.approve_connection(request_id)})
                return
            if path.startswith(prefix) and path.endswith("/reject"):
                request_id = path[len(prefix) : -len("/reject")]
                self._send_json(HTTPStatus.OK, {"connection": self.runtime.reject_connection(request_id)})
                return
            peer_prefix = "/operator/connections/peers/"
            if path.startswith(peer_prefix) and path.endswith("/disconnect"):
                remote_peer_id = unquote(path[len(peer_prefix) : -len("/disconnect")])
                self._send_json(HTTPStatus.OK, {"connection": self.runtime.disconnect_connection(remote_peer_id)})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": {"error": "not_found", "message": path}})
        except AgentComPeerError as exc:
            self._send_error_payload(exc.http_status, exc)
        except ValueError as exc:
            self._send_error_payload(HTTPStatus.NOT_FOUND if "unknown connection" in str(exc) else HTTPStatus.BAD_REQUEST, exc)
        except Exception as exc:
            self._send_error_payload(HTTPStatus.BAD_REQUEST, exc)

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path
        try:
            if "/pushNotificationConfigs" in path:
                raise UnsupportedOperation("push notifications are not supported by this peer")
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": {"error": "not_found", "message": path}})
        except AgentComPeerError as exc:
            self._send_error_payload(exc.http_status, exc)

    def _query_param(self, name: str) -> str:
        from urllib.parse import parse_qs

        values = parse_qs(urlparse(self.path).query).get(name, [])
        return values[0] if values else ""

    def _query_int(self, name: str) -> int | None:
        value = self._query_param(name)
        if value == "":
            return None
        try:
            return int(value)
        except ValueError:
            return None

    def _send_sse_event(self, payload: dict[str, Any]) -> None:
        import json

        body = f"event: message\ndata: {json.dumps(payload)}\n\n".encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(config: PeerConfig, runtime: PeerRuntime | None = None) -> None:
    server = PeerHTTPServer((config.listen_host, config.listen_port), config, runtime=runtime)
    record_startup_phase("SERVER_CREATED")
    record_startup_phase("READY")
    server.serve_forever()
