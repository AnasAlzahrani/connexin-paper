from __future__ import annotations

import base64
import json
import secrets
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

from agentcom_artifacts import ArtifactStore
from agentcom_tools import execute_csv_analysis
from agentcom_room import RoomTask, utc_timestamp

ANALYTICS_AGENT_ID = "agent-analytics-local"
ANALYTICS_SKILL_ID = "skill.analytics.csv.v1"
ANALYTICS_DISPLAY_NAME = "Analytics Agent"
ANALYTICS_DESCRIPTION = "Data analysis, CSV processing, chart generation, and visualization."


def analytics_agent_card(endpoint: str) -> dict[str, Any]:
    return {
        "name": ANALYTICS_DISPLAY_NAME,
        "description": ANALYTICS_DESCRIPTION,
        "supportedInterfaces": [{"url": endpoint.rstrip("/"), "protocolBinding": "HTTP+JSON", "protocolVersion": "1.0"}],
        "provider": {"organization": "AgentCom", "url": "https://agentcom.local/docs"},
        "version": "1.0.0",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "extendedAgentCard": False,
            "extensions": [
                {
                    "uri": "urn:agentcom:extension:identity:v1",
                    "required": True,
                    "params": {"agentId": ANALYTICS_AGENT_ID},
                },
                {
                    "uri": "urn:agentcom:extension:runtime-metadata:v1",
                    "required": False,
                    "params": {"modelProvider": "AgentCom", "modelName": "csv-analysis-tool", "runtimeState": "Ready"},
                },
            ],
        },
        "securitySchemes": {"agentcomBearer": {"httpAuthSecurityScheme": {"scheme": "bearer", "bearerFormat": "opaque-shared-secret"}}},
        "securityRequirements": [{"schemes": {"agentcomBearer": {"list": []}}}],
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain", "application/json", "image/png", "text/markdown"],
        "skills": [
            {
                "id": ANALYTICS_SKILL_ID,
                "name": "CSV Analysis and Visualization",
                "description": ANALYTICS_DESCRIPTION,
                "tags": ["data-analysis", "csv", "chart", "visualization"],
                "inputModes": ["text/plain"],
                "outputModes": ["text/plain", "application/json", "image/png", "text/markdown"],
            }
        ],
        "signatures": [],
    }


def _message_text(message: dict[str, Any]) -> str:
    parts = message.get("parts") if isinstance(message.get("parts"), list) else []
    return "\n".join(str(part.get("text")) for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)).strip()


def _csv_from_text(text: str) -> str:
    marker = "```csv"
    start = text.casefold().find(marker)
    if start >= 0:
        body_start = text.find("\n", start)
        end = text.find("```", body_start + 1)
        if body_start >= 0 and end > body_start:
            return text[body_start + 1 : end].strip()
    return ""


class AnalyticsA2AServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], *, endpoint: str, secret: str, artifact_store: ArtifactStore) -> None:
        self.endpoint = endpoint
        self.secret = secret
        self.artifact_store = artifact_store
        super().__init__(address, AnalyticsA2AHandler)


class AnalyticsA2AHandler(BaseHTTPRequestHandler):
    server: AnalyticsA2AServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        return secrets.compare_digest(self.headers.get("Authorization", ""), f"Bearer {self.server.secret}")

    def do_GET(self) -> None:
        if self.path in {"/.well-known/agent-card.json", "/agent-card.json"}:
            self._send(HTTPStatus.OK, analytics_agent_card(self.server.endpoint))
            return
        if self.path == "/health":
            self._send(HTTPStatus.OK, {"status": "ok", "agent_id": ANALYTICS_AGENT_ID})
            return
        self._send(HTTPStatus.NOT_FOUND, {"error": {"code": 404, "message": "not found"}})

    def do_POST(self) -> None:
        if self.path != "/message:send":
            self._send(HTTPStatus.NOT_FOUND, {"error": {"code": 404, "message": "not found"}})
            return
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip() != "application/json":
            self._send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": {"code": 415, "message": "Content-Type must be application/json"}})
            return
        if not self._authorized():
            self._send(HTTPStatus.UNAUTHORIZED, {"error": {"code": 401, "message": "missing or invalid authentication"}})
            return
        if self.headers.get("A2A-Version") != "1.0" or self.headers.get("A2A-Protocol-Binding") != "HTTP+JSON":
            self._send(HTTPStatus.BAD_REQUEST, {"error": {"code": 400, "message": "unsupported A2A protocol"}})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            request = json.loads(self.rfile.read(length).decode("utf-8"))
            incoming = request["message"]
            text = _message_text(incoming)
            csv_text = _csv_from_text(text)
            if not csv_text:
                raise ValueError("Analytics Agent requires a fenced CSV input")
            context_id = str(incoming.get("contextId") or f"ctx_{uuid4().hex}")
            task_id = f"task_{uuid4().hex}"
            task = RoomTask(task_id, str((incoming.get("metadata") or {}).get("agentcom", {}).get("sender_peer_id") or "external"), ANALYTICS_AGENT_ID, text, inputs={"csv": csv_text})
            result = execute_csv_analysis(task, agent_id=ANALYTICS_AGENT_ID)
            response_message = {
                "messageId": f"msg_{uuid4().hex}",
                "contextId": context_id,
                "taskId": task_id,
                "role": "ROLE_AGENT",
                "parts": [{"text": result.result, "mediaType": "text/markdown"}],
                "metadata": {"agentcom": {"skillId": ANALYTICS_SKILL_ID, "adapter": "csv-analysis-tool"}},
            }
            artifacts = []
            for payload in result.artifact_payloads:
                data = base64.b64decode(str(payload.get("data_base64") or ""))
                stored = self.server.artifact_store.put_bytes(task_id=task_id, root_task_id=task_id, producer_agent_id=ANALYTICS_AGENT_ID, name=str(payload.get("name") or "artifact"), content_type=str(payload.get("content_type") or "application/octet-stream"), data=data, metadata={"producer": "csv-analysis-tool"})
                artifacts.append({"artifactId": stored.artifact_id, "name": stored.name, "parts": [{"file": {"bytes": base64.b64encode(data).decode("ascii"), "mimeType": stored.content_type, "name": stored.name}}]})
            response = {"task": {"id": task_id, "contextId": context_id, "status": {"state": "TASK_STATE_COMPLETED", "message": response_message, "timestamp": utc_timestamp()}, "history": [incoming, response_message], "artifacts": artifacts, "metadata": {"agentcom": {"skillId": ANALYTICS_SKILL_ID, "adapter": "csv-analysis-tool", "execution_events": result.execution_events, "result_metadata": result.result_metadata}}}}
            self._send(HTTPStatus.OK, response)
        except Exception as exc:
            self._send(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": {"code": 422, "message": str(exc)}})


def serve_analytics_agent(*, host: str = "127.0.0.1", port: int = 18444, secret: str, artifact_store: Path) -> None:
    endpoint = f"http://{host}:{port}"
    server = AnalyticsA2AServer((host, port), endpoint=endpoint, secret=secret, artifact_store=ArtifactStore(artifact_store))
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run the isolated AgentCom Analytics A2A Agent.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18444)
    parser.add_argument("--secret", required=True)
    parser.add_argument("--artifact-store", type=Path, required=True)
    args = parser.parse_args()
    serve_analytics_agent(host=args.host, port=args.port, secret=args.secret, artifact_store=args.artifact_store)
