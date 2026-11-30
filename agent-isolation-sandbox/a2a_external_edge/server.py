import json
from typing import Any

from a2a.server.request_handlers.default_request_handler import LegacyRequestHandler
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks.inmemory_task_store import InMemoryTaskStore
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    HTTPAuthSecurityScheme,
    SecurityRequirement,
    SecurityScheme,
)
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from config import edge_public_url, max_request_bytes, read_secret_file, release_version
from executor import ConnexinEdgeExecutor


SUPPORTED_SKILL = "ticket_triage"
SUPPORTED_METHOD = "SendMessage"


def build_agent_card() -> AgentCard:
    url = edge_public_url()
    auth_scheme = SecurityScheme(
        http_auth_security_scheme=HTTPAuthSecurityScheme(
            scheme="bearer",
            bearer_format="opaque",
            description="Bearer token required for SendMessage.",
        )
    )
    requirement = SecurityRequirement()
    requirement.schemes["BearerAuth"].list.extend([])
    return AgentCard(
        name="Connexin External A2A Edge",
        description="Standards-based A2A edge that forwards ticket_triage tasks to the verified Connexin Gateway workflow.",
        supported_interfaces=[
            AgentInterface(
                url=url,
                protocol_binding="JSONRPC",
                protocol_version="1.0",
            )
        ],
        version=release_version(),
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        security_schemes={"BearerAuth": auth_scheme},
        security_requirements=[requirement],
        default_input_modes=["application/json"],
        default_output_modes=["application/json"],
        skills=[
            AgentSkill(
                id=SUPPORTED_SKILL,
                name="Ticket Triage",
                description="Submit one support ticket for Connexin worker/reviewer triage through the existing Message Bus workflow.",
                tags=["ticket", "triage"],
                input_modes=["application/json"],
                output_modes=["application/json"],
                security_requirements=[requirement],
            )
        ],
    )


def json_response(status_code: int, reason: str) -> JSONResponse:
    return JSONResponse({"status": "denied", "reason": reason}, status_code=status_code)


def bearer_token(authorization: str | None) -> str | None:
    prefix = "Bearer "
    if not authorization or not authorization.startswith(prefix):
        return None
    return authorization[len(prefix) :]


def requested_skill(body: dict[str, Any]) -> str | None:
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    metadata = params.get("metadata") if isinstance(params.get("metadata"), dict) else {}
    message = params.get("message") if isinstance(params.get("message"), dict) else {}
    message_metadata = message.get("metadata") if isinstance(message.get("metadata"), dict) else {}
    return metadata.get("skill") or message_metadata.get("skill")


app = FastAPI(title="Connexin External A2A Edge")
agent_card = build_agent_card()
handler = LegacyRequestHandler(
    agent_executor=ConnexinEdgeExecutor(),
    task_store=InMemoryTaskStore(),
    agent_card=agent_card,
)
add_a2a_routes_to_fastapi(
    app,
    agent_card_routes=create_agent_card_routes(agent_card, card_url="/.well-known/agent-card.json"),
    jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url="/a2a"),
)


@app.middleware("http")
async def validate_edge_request(request: Request, call_next):
    if request.url.path != "/a2a":
        return await call_next(request)
    if request.method != "POST":
        return json_response(405, "method_not_allowed")
    content_type = request.headers.get("content-type", "")
    if "application/json" not in content_type.lower():
        return json_response(415, "unsupported_content_type")
    body_bytes = await request.body()
    if len(body_bytes) > max_request_bytes():
        return json_response(413, "request_too_large")

    allowed_token = read_secret_file("A2A_EDGE_ALLOWED_TOKEN_FILE")
    forbidden_token = read_secret_file("A2A_EDGE_FORBIDDEN_TOKEN_FILE")
    supplied = bearer_token(request.headers.get("authorization"))
    if not supplied or supplied not in {allowed_token, forbidden_token}:
        return json_response(401, "unauthorized")

    try:
        body = json.loads(body_bytes.decode("utf-8"))
    except json.JSONDecodeError:
        return json_response(400, "malformed_json")
    if not isinstance(body, dict):
        return json_response(400, "malformed_request")
    if body.get("method") == SUPPORTED_METHOD:
        skill = requested_skill(body)
        if supplied == forbidden_token:
            return json_response(403, "skill_not_permitted")
        if skill != SUPPORTED_SKILL:
            return json_response(400, "unsupported_skill")
    return await call_next(request)
