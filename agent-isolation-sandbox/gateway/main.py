import hmac
import os
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from fastapi import Body, Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

app = FastAPI()

MESSAGE_BUS_URL = "http://message_bus:8080"
TOKEN_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN"
TOKEN_FILE_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN_FILE"
VERSION_ENV_VAR = "CONNEXIN_RELEASE_VERSION"


def gateway_token() -> str | None:
    token_file = os.environ.get(TOKEN_FILE_ENV_VAR, "").strip()
    if token_file:
        try:
            value = Path(token_file).read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return value or None
    return os.environ.get(TOKEN_ENV_VAR)


class TicketPayload(BaseModel):
    title: str
    description: str
    category: str | None = None


class A2ARequest(BaseModel):
    method: str
    params: dict[str, Any] = Field(default_factory=dict)
    skill: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    id: str | int | None = None


def require_gateway_auth(authorization: str | None = Header(default=None)) -> None:
    expected_token = gateway_token()
    if not expected_token:
        raise HTTPException(
            status_code=401,
            detail={"status": "denied", "reason": "gateway_token_not_configured"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    prefix = "Bearer "
    if not authorization or not authorization.startswith(prefix):
        raise HTTPException(
            status_code=401,
            detail={"status": "denied", "reason": "unauthorized"},
            headers={"WWW-Authenticate": "Bearer"},
        )

    supplied_token = authorization[len(prefix) :]
    if not hmac.compare_digest(supplied_token, expected_token):
        raise HTTPException(
            status_code=401,
            detail={"status": "denied", "reason": "unauthorized"},
            headers={"WWW-Authenticate": "Bearer"},
        )


@app.get("/health")
def health():
    return {"service": "gateway", "status": "online"}


@app.get("/.well-known/agent-card.json")
def agent_card():
    return {
        "name": "Connexin",
        "description": "A Message Bus-mediated ticket triage agent with worker and reviewer roles.",
        "url": "http://localhost:18080/a2a",
        "version": os.environ.get(VERSION_ENV_VAR, "development"),
        "protocolVersion": "1.0.0",
        "defaultInputModes": ["application/json", "text/plain"],
        "defaultOutputModes": ["application/json"],
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
        },
        "securitySchemes": {
            "BearerAuth": {
                "type": "http",
                "scheme": "bearer",
            }
        },
        "security": [{"BearerAuth": []}],
        "skills": [
            {
                "id": "ticket_triage",
                "name": "Ticket Triage",
                "description": "Classifies a support ticket using a rule-based worker and reviewer approval flow.",
                "inputModes": ["application/json", "text/plain"],
                "outputModes": ["application/json"],
            }
        ],
    }


def execute_ticket_workflow(ticket: TicketPayload) -> dict[str, Any]:
    trace_id = str(uuid4())
    task_id = str(uuid4())
    publish_payload = {
        "trace_id": trace_id,
        "task_id": task_id,
        "sender": "gateway",
        "receiver": "worker",
        "message_type": "ticket_triage_request",
        "payload": {
            "ticket": {
                "title": ticket.title,
                "description": ticket.description,
                "category": ticket.category,
            }
        },
    }

    try:
        with httpx.Client(timeout=5.0) as client:
            publish_response = client.post(f"{MESSAGE_BUS_URL}/publish", json=publish_payload)
            publish_body = publish_response.json()
            if publish_response.status_code >= 400:
                raise HTTPException(
                    status_code=publish_response.status_code,
                    detail={
                        "trace_id": trace_id,
                        "task_id": task_id,
                        "publish_status": publish_body.get("status", "unknown"),
                        "message_bus_response": publish_body,
                    },
                )

            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                messages_response = client.get(f"{MESSAGE_BUS_URL}/messages/gateway")
                messages_response.raise_for_status()
                messages = messages_response.json().get("messages", [])
                for message in messages:
                    if (
                        message.get("trace_id") == trace_id
                        and message.get("task_id") == task_id
                        and message.get("message_type") == "ticket_triage_result"
                    ):
                        ack_payload = {
                            "trace_id": trace_id,
                            "task_id": task_id,
                            "agent": "gateway",
                            "message_id": message["message_id"],
                        }
                        client.post(f"{MESSAGE_BUS_URL}/ack", json=ack_payload)
                        return {
                            "trace_id": trace_id,
                            "task_id": task_id,
                            "status": "completed",
                            "workflow": "ticket_triage",
                            "result": message.get("payload", {}),
                            "message_bus_path": [
                                "gateway->message_bus->worker",
                                "worker->message_bus->reviewer",
                                "reviewer->message_bus->gateway",
                            ],
                        }
                time.sleep(0.25)
    except HTTPException:
        raise
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail={"status": "error", "reason": "message_bus_unreachable"},
        ) from exc

    raise HTTPException(
        status_code=504,
        detail={
            "trace_id": trace_id,
            "task_id": task_id,
            "status": "timeout",
            "reason": "ticket_triage_result_not_received",
        },
    )


@app.post("/run-test", dependencies=[Depends(require_gateway_auth)])
def run_test():
    trace_id = str(uuid4())
    task_id = str(uuid4())
    payload = {
        "trace_id": trace_id,
        "task_id": task_id,
        "sender": "gateway",
        "receiver": "worker",
        "message_type": "test_message",
        "payload": {"content": "step_2_test"},
    }

    try:
        with httpx.Client(timeout=5.0) as client:
            response = client.post(f"{MESSAGE_BUS_URL}/publish", json=payload)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=502,
            detail={"status": "error", "reason": "message_bus_unreachable"},
        ) from exc

    message_bus_response = response.json()
    publish_status = message_bus_response.get("status", "unknown")
    if response.status_code >= 400:
        raise HTTPException(
            status_code=response.status_code,
            detail={
                "trace_id": trace_id,
                "task_id": task_id,
                "publish_status": publish_status,
                "message_bus_response": message_bus_response,
            },
        )

    return {
        "trace_id": trace_id,
        "task_id": task_id,
        "publish_status": publish_status,
        "message_bus_response": message_bus_response,
    }


@app.post("/run-ticket-workflow", dependencies=[Depends(require_gateway_auth)])
def run_ticket_workflow(ticket: TicketPayload):
    return execute_ticket_workflow(ticket)


def a2a_skill(request: A2ARequest) -> str | None:
    params = request.params or {}
    params_metadata = params.get("metadata") if isinstance(params.get("metadata"), dict) else {}
    message = params.get("message") if isinstance(params.get("message"), dict) else {}
    message_metadata = message.get("metadata") if isinstance(message.get("metadata"), dict) else {}
    return (
        request.skill
        or request.metadata.get("skill")
        or params.get("skill")
        or params_metadata.get("skill")
        or message_metadata.get("skill")
    )


def extract_part_content(part: Any) -> Any:
    if isinstance(part, str):
        return part
    if not isinstance(part, dict):
        return None
    for key in ("data", "json", "text"):
        if key in part:
            return part[key]
    return None


def normalize_a2a_ticket(request: A2ARequest) -> TicketPayload:
    params = request.params or {}
    candidate: Any = params.get("ticket") or params.get("input")

    message = params.get("message") if isinstance(params.get("message"), dict) else {}
    if candidate is None and message:
        parts = message.get("parts", [])
        if isinstance(parts, list):
            for part in parts:
                candidate = extract_part_content(part)
                if candidate is not None:
                    break
        if candidate is None:
            candidate = message.get("text") or message.get("content")

    if candidate is None:
        candidate = params.get("text") or params.get("content")

    if isinstance(candidate, dict):
        title = str(candidate.get("title") or "").strip()
        description = str(candidate.get("description") or candidate.get("content") or "").strip()
        category_value = candidate.get("category")
        category = str(category_value).strip() if category_value is not None else None
    elif isinstance(candidate, str):
        title = candidate.strip().splitlines()[0][:120] if candidate.strip() else "A2A ticket"
        description = candidate.strip()
        category = None
    else:
        title = ""
        description = ""
        category = None

    if not title or not description:
        raise HTTPException(
            status_code=400,
            detail={"status": "denied", "reason": "invalid_ticket_payload"},
        )

    return TicketPayload(title=title, description=description, category=category)


@app.post("/a2a", dependencies=[Depends(require_gateway_auth)])
def a2a_endpoint(request: A2ARequest = Body(...)):
    if request.method != "message/send":
        raise HTTPException(
            status_code=400,
            detail={"status": "denied", "reason": "unsupported_a2a_method"},
        )

    if a2a_skill(request) != "ticket_triage":
        raise HTTPException(
            status_code=400,
            detail={"status": "denied", "reason": "unsupported_a2a_skill"},
        )

    workflow_response = execute_ticket_workflow(normalize_a2a_ticket(request))
    return {
        "id": request.id,
        "status": "completed",
        "method": "message/send",
        "skill": "ticket_triage",
        "trace_id": workflow_response["trace_id"],
        "task_id": workflow_response["task_id"],
        "result": workflow_response["result"],
        "message_bus_path": workflow_response["message_bus_path"],
        "note": "Connexin processed this A2A request through the internal Message Bus workflow.",
    }
