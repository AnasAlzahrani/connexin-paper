import argparse
import json
import os
import socket
import sys
import urllib.error
import urllib.request


DEFAULT_BASE_URL = "http://100.77.94.95:18080"
BASE_URL = os.environ.get("CONNEXIN_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
TOKEN_ENV_VAR = "CONNEXIN_GATEWAY_TOKEN"
TIMEOUT_SECONDS = 15


def fail(message: str) -> int:
    print(f"FAIL: {message}")
    return 1


def endpoint(path: str) -> str:
    return f"{BASE_URL}{path}"


def friendly_error(exc: BaseException) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 401:
            return "authentication failed: missing or invalid token."
        return f"HTTP {exc.code}: Connexin returned an error."
    if isinstance(exc, TimeoutError) or isinstance(exc, socket.timeout):
        return "timeout: check Tailscale/firewall/port."
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, ConnectionRefusedError):
            return "connection refused: check Connexin gateway/container."
        if isinstance(reason, TimeoutError) or isinstance(reason, socket.timeout):
            return "timeout: check Tailscale/firewall/port."
        return f"connection error: {reason}"
    if isinstance(exc, ConnectionRefusedError):
        return "connection refused: check Connexin gateway/container."
    return str(exc)


def get_json(path: str) -> dict:
    request = urllib.request.Request(endpoint(path), method="GET")
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(path: str, payload: dict, token: str) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        endpoint(path),
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def command_check(_: argparse.Namespace) -> int:
    return run_check()


def run_check() -> int:
    health_status = "FAIL"
    card_status = "FAIL"
    agent_name = None
    skills: list[str] = []

    try:
        health = get_json("/health")
        if health.get("service") == "gateway" and health.get("status") == "online":
            health_status = "PASS"
    except Exception as exc:
        print(f"health_error: {friendly_error(exc)}")

    try:
        card = get_json("/.well-known/agent-card.json")
        if card.get("name"):
            card_status = "PASS"
        agent_name = card.get("name")
        skills = [
            skill.get("id")
            for skill in card.get("skills", [])
            if isinstance(skill, dict) and skill.get("id")
        ]
    except Exception as exc:
        print(f"agent_card_error: {friendly_error(exc)}")

    print(f"base_url: {BASE_URL}")
    print(f"health: {health_status}")
    print(f"agent_card: {card_status}")
    if agent_name:
        print(f"agent_name: {agent_name}")
    if skills:
        print(f"skills: {', '.join(skills)}")

    return 0 if health_status == "PASS" and card_status == "PASS" else 1


def print_triage_response(response: dict) -> int:
    result = response.get("result", {}).get("result", {})
    print(f"status: {response.get('status')}")
    print(f"trace_id: {response.get('trace_id')}")
    print(f"task_id: {response.get('task_id')}")
    print(f"review_status: {result.get('status')}")
    print(f"priority: {result.get('priority')}")
    print(f"recommended_action: {result.get('recommended_action')}")
    message_bus_path = response.get("message_bus_path", [])
    if message_bus_path:
        print("message_bus_path:")
        for hop in message_bus_path:
            print(f"  - {hop}")

    return 0 if response.get("status") == "completed" else 1


def build_triage_payload(args: argparse.Namespace) -> dict:
    return {
        "id": "endoglin-connexin-cli-ticket",
        "method": "message/send",
        "params": {
            "metadata": {"skill": "ticket_triage"},
            "message": {
                "parts": [
                    {
                        "kind": "data",
                        "data": {
                            "title": args.title,
                            "description": args.description,
                            "category": args.category,
                        },
                    }
                ]
            },
        },
    }


def command_triage(args: argparse.Namespace) -> int:
    token = os.environ.get(TOKEN_ENV_VAR)
    if not token:
        return fail(f"{TOKEN_ENV_VAR} is required for triage")

    try:
        response = post_json("/a2a", build_triage_payload(args), token)
    except Exception as exc:
        return fail(friendly_error(exc))

    if args.json:
        print(json.dumps(response, indent=2))
        return 0

    return print_triage_response(response)


def command_demo(_: argparse.Namespace) -> int:
    check_status = run_check()
    if check_status != 0:
        return check_status

    token = os.environ.get(TOKEN_ENV_VAR)
    if not token:
        return fail(
            "CONNEXIN_GATEWAY_TOKEN is required for demo triage. "
            "Set it with: read -s CONNEXIN_GATEWAY_TOKEN; export CONNEXIN_GATEWAY_TOKEN"
        )

    demo_args = argparse.Namespace(
        title="Login locked",
        description="User cannot log in after password reset and account is locked",
        category="account_access",
        json=False,
    )
    try:
        response = post_json("/a2a", build_triage_payload(demo_args), token)
    except Exception as exc:
        return fail(friendly_error(exc))

    return print_triage_response(response)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Endoglin-side Connexin A2A CLI client")
    subparsers = parser.add_subparsers(dest="command", required=True)

    check = subparsers.add_parser("check", help="Check Connexin health and Agent Card")
    check.set_defaults(func=command_check)

    triage = subparsers.add_parser("triage", help="Send a ticket_triage A2A request")
    triage.add_argument("--title", required=True)
    triage.add_argument("--description", required=True)
    triage.add_argument("--category")
    triage.add_argument("--json", action="store_true", help="Print full JSON response")
    triage.set_defaults(func=command_triage)

    demo = subparsers.add_parser("demo", help="Run connection check and sample ticket triage")
    demo.set_defaults(func=command_demo)

    return parser.parse_args()


def main() -> int:
    args = parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
