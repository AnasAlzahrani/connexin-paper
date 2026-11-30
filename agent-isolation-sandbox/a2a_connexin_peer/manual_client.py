import argparse
import json
import os
import re
import sys
from typing import Any
from urllib import error, request


BASE_URL = os.environ.get("CONNEXIN_A2A_BASE_URL", "http://host.docker.internal:18080").rstrip("/")
TOKEN_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN"
MAX_TITLE_LENGTH = 160
MAX_DESCRIPTION_LENGTH = 2000
MAX_CATEGORY_LENGTH = 64
CATEGORY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_. -]*$")


def request_json(
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    token: str | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    req = request.Request(f"{BASE_URL}{path}", data=data, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=20) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else {}
    except error.HTTPError as exc:
        body = exc.read().decode("utf-8")
        return exc.code, json.loads(body) if body else {}


def print_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, indent=2, sort_keys=True))


def agent_card() -> int:
    status, body = request_json("/.well-known/agent-card.json")
    print_json(
        {
            "http_status": status,
            "agent_name": body.get("name"),
            "skills": [
                skill.get("id")
                for skill in body.get("skills", [])
                if isinstance(skill, dict)
            ],
            "security_schemes": sorted(body.get("securitySchemes", {}).keys()),
        }
    )
    return 0 if status == 200 else 1


def build_a2a_payload(title: str, description: str, category: str | None) -> dict[str, Any]:
    return {
        "id": "manual-phase-2b-a-ticket",
        "method": "message/send",
        "params": {
            "metadata": {"skill": "ticket_triage"},
            "message": {
                "parts": [
                    {
                        "kind": "data",
                        "data": {
                            "title": title,
                            "description": description,
                            "category": category,
                        },
                    }
                ]
            },
        },
    }


def validate_text(value: Any, field_name: str, max_length: int, *, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"{field_name} is required")
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    cleaned = value.strip()
    if required and not cleaned:
        raise ValueError(f"{field_name} is required")
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise ValueError(f"{field_name} exceeds maximum length {max_length}")
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise ValueError(f"{field_name} contains control characters")
    return cleaned


def validate_ticket(data: dict[str, Any]) -> dict[str, str | None]:
    allowed_keys = {"title", "description", "category"}
    extra_keys = set(data) - allowed_keys
    if extra_keys:
        raise ValueError(f"unsupported ticket fields: {sorted(extra_keys)}")

    title = validate_text(data.get("title"), "title", MAX_TITLE_LENGTH)
    description = validate_text(data.get("description"), "description", MAX_DESCRIPTION_LENGTH)
    category = validate_text(data.get("category"), "category", MAX_CATEGORY_LENGTH, required=False)
    if category is not None and not CATEGORY_PATTERN.fullmatch(category):
        raise ValueError("category contains unsupported characters")
    return {
        "title": title,
        "description": description,
        "category": category,
    }


def send_triage(title: str, description: str, category: str | None) -> int:
    token = os.environ.get(TOKEN_ENV_VAR)
    if not token:
        print(f"ERROR: {TOKEN_ENV_VAR} is required for authenticated A2A triage", file=sys.stderr)
        return 1

    status, body = request_json(
        "/a2a",
        method="POST",
        payload=build_a2a_payload(title, description, category),
        token=token,
    )
    result = body.get("result", {}).get("result", {})
    print_json(
        {
            "http_status": status,
            "status": body.get("status"),
            "workflow": body.get("skill") or body.get("workflow"),
            "trace_id": body.get("trace_id"),
            "task_id": body.get("task_id"),
            "review_status": result.get("status"),
            "priority": result.get("priority"),
            "recommended_action": result.get("recommended_action"),
            "message_bus_path": body.get("message_bus_path"),
        }
    )
    return 0 if status == 200 and body.get("status") == "completed" else 1


def triage(args: argparse.Namespace) -> int:
    try:
        ticket = validate_ticket(
            {
                "title": args.title,
                "description": args.description,
                "category": args.category,
            }
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return send_triage(
        str(ticket["title"]),
        str(ticket["description"]),
        ticket["category"],
    )


def triage_stdin() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("stdin payload must be a JSON object")
        ticket = validate_ticket(payload)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"ERROR: invalid stdin ticket payload: {exc}", file=sys.stderr)
        return 1
    return send_triage(
        str(ticket["title"]),
        str(ticket["description"]),
        ticket["category"],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Manual Connexin A2A client for Phase 2B-A.")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("agent-card", help="Fetch the public Connexin Agent Card.")

    triage_parser = subparsers.add_parser("triage", help="Send one authenticated ticket_triage A2A request.")
    triage_parser.add_argument("--title", required=True)
    triage_parser.add_argument("--description", required=True)
    triage_parser.add_argument("--category", default=None)

    subparsers.add_parser("triage-stdin", help="Read one ticket JSON object from stdin and send ticket_triage.")

    subparsers.add_parser("help", help="Show this help text.")

    args = parser.parse_args()
    if args.command == "agent-card":
        return agent_card()
    if args.command == "triage":
        return triage(args)
    if args.command == "triage-stdin":
        return triage_stdin()

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
