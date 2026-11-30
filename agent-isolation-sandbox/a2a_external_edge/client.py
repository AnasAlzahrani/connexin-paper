import argparse
import asyncio
import json
import time
from typing import Any
from uuid import uuid4

import httpx
from a2a.client.card_resolver import A2ACardResolver
from a2a.client.client import ClientConfig
from a2a.client.client_factory import ClientFactory
from a2a.types import Message, Part, Role, SendMessageRequest
from google.protobuf import json_format
from google.protobuf.struct_pb2 import Struct, Value

from config import allowed_remote_card_urls, read_secret_file, validate_url


def value_from_dict(data: dict[str, Any]) -> Value:
    return json_format.ParseDict(data, Value())


def struct_from_dict(data: dict[str, Any]) -> Struct:
    return json_format.ParseDict(data, Struct())


def proto_to_dict(message: Any) -> dict[str, Any]:
    return json_format.MessageToDict(message, preserving_proto_field_name=False)


def print_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, indent=2, sort_keys=True))


def validate_card(card: Any, card_url: str, skill: str) -> None:
    if card_url not in allowed_remote_card_urls():
        raise RuntimeError("remote Agent Card URL is not allowlisted")
    interfaces = list(card.supported_interfaces)
    if not any(i.protocol_binding == "JSONRPC" and i.protocol_version == "1.0" for i in interfaces):
        raise RuntimeError("remote Agent Card does not advertise JSONRPC protocol 1.0")
    if not any(s.id == skill for s in card.skills):
        raise RuntimeError("remote Agent Card does not advertise requested skill")
    if "BearerAuth" not in card.security_schemes:
        raise RuntimeError("remote Agent Card does not advertise BearerAuth")


async def fetch_card(card_url: str) -> dict[str, Any]:
    card_url = validate_url("REMOTE_AGENT_CARD_URL", card_url)
    if card_url not in allowed_remote_card_urls():
        raise RuntimeError("remote Agent Card URL is not allowlisted")
    async with httpx.AsyncClient(timeout=10.0) as httpx_client:
        resolver = A2ACardResolver(httpx_client, base_url=card_url.rsplit("/.well-known/", 1)[0])
        card = await resolver.get_agent_card(relative_card_path="/.well-known/agent-card.json")
    return proto_to_dict(card)


async def send_ticket(card_url: str, ticket: dict[str, Any], token_file_env: str, *, request_id: str) -> dict[str, Any]:
    card_url = validate_url("REMOTE_AGENT_CARD_URL", card_url)
    if card_url not in allowed_remote_card_urls():
        raise RuntimeError("remote Agent Card URL is not allowlisted")
    token = read_secret_file(token_file_env)
    start_total = time.monotonic()
    async with httpx.AsyncClient(timeout=30.0, headers={"Authorization": f"Bearer {token}"}) as httpx_client:
        resolver = A2ACardResolver(httpx_client, base_url=card_url.rsplit("/.well-known/", 1)[0])
        start_card = time.monotonic()
        card = await resolver.get_agent_card(relative_card_path="/.well-known/agent-card.json")
        sdk_client_http_latency_ms = round((time.monotonic() - start_card) * 1000, 3)
        validate_card(card, card_url, "ticket_triage")
        factory = ClientFactory(ClientConfig(httpx_client=httpx_client, supported_protocol_bindings=["JSONRPC"]))
        client = factory.create(card)
        request = SendMessageRequest(
            message=Message(
                role=Role.ROLE_USER,
                message_id=request_id,
                parts=[Part(data=value_from_dict(ticket), media_type="application/json")],
                metadata=struct_from_dict({"skill": "ticket_triage"}),
            ),
            metadata=struct_from_dict({"skill": "ticket_triage"}),
        )
        start_send = time.monotonic()
        response = None
        async for event in client.send_message(request):
            response = event
            break
        if response is None:
            raise RuntimeError("A2A SDK client returned no response event")
        sdk_send_latency_ms = round((time.monotonic() - start_send) * 1000, 3)
    total_edge_to_edge_latency_ms = round((time.monotonic() - start_total) * 1000, 3)
    response_dict = proto_to_dict(response)
    task = response_dict.get("task", {})
    metadata = task.get("metadata", {})
    metadata_latency = metadata.get("latencyMs") or metadata.get("latency_ms") or {}
    connexin_workflow_latency = (
        metadata_latency.get("connexinWorkflow")
        or metadata_latency.get("connexin_workflow")
    )
    return {
        "status": "completed" if task.get("status", {}).get("state") == "TASK_STATE_COMPLETED" else "unexpected",
        "task": task,
        "identifier_mapping": metadata.get("identifierMapping") or metadata.get("identifier_mapping"),
        "connexin": metadata.get("connexin"),
        "latency_ms": {
            "sdk_client_http": sdk_send_latency_ms,
            "agent_card_discovery": sdk_client_http_latency_ms,
            "connexin_workflow": connexin_workflow_latency,
            "total_edge_to_edge": total_edge_to_edge_latency_ms,
        },
        "raw_response": response_dict,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Official SDK Connexin external A2A client.")
    sub = parser.add_subparsers(dest="command", required=True)
    card_parser = sub.add_parser("card")
    card_parser.add_argument("--card-url", required=True)
    send_parser = sub.add_parser("send-ticket")
    send_parser.add_argument("--card-url", required=True)
    send_parser.add_argument("--token-file-env", default="A2A_EDGE_ALLOWED_TOKEN_FILE")
    send_parser.add_argument("--title", default="Login locked")
    send_parser.add_argument("--description", default="User cannot log in after password reset and account is locked.")
    send_parser.add_argument("--category", default="account_access")
    args = parser.parse_args()

    if args.command == "card":
        print_json(asyncio.run(fetch_card(args.card_url)))
        return 0
    if args.command == "send-ticket":
        result = asyncio.run(
            send_ticket(
                args.card_url,
                {"title": args.title, "description": args.description, "category": args.category},
                args.token_file_env,
                request_id=f"sdk-client-{uuid4()}",
            )
        )
        print_json(result)
        return 0 if result.get("status") == "completed" else 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
